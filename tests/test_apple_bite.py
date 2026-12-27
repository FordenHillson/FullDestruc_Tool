"""Automated Blender 5.2 headless tests for FullDestruc_Tool Phase 1 (Apple Bite v2)."""

from __future__ import annotations

import bmesh
import bpy
from mathutils import Vector

import FullDestruc_Tool as fdt
from FullDestruc_Tool.core import apple_bite, session, vault, zone_shield
from FullDestruc_Tool.ui import qt_bridge


def _reset_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    # Re-ensure addon properties are available on fresh scene
    if not hasattr(bpy.context.scene, "fdt_settings"):
        fdt.register()


def _make_box(name: str, location=(0.0, 0.0, 0.0), scale=(2.0, 2.0, 2.0)) -> bpy.types.Object:
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = Vector(location)
    obj.scale = Vector(scale)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def test_1_enter_exit_cancel_lifecycle() -> None:
    _reset_scene()
    ctx = bpy.context
    wall = _make_box("Wall_Test", location=(0, 0, 0), scale=(4, 0.5, 3))

    ok, msg, sess = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok and sess is not None, f"Enter failed: {msg}"
    assert session.has_active_session(ctx.scene)

    ok, msg, cutter = apple_bite.add_box_cutter(ctx, location=(0.5, 0, 0), size=1.5)
    assert ok and cutter is not None, f"Add box cutter failed: {msg}"

    ok, msg = apple_bite.exit_session(ctx)
    assert ok, f"Exit failed: {msg}"
    assert not session.has_active_session(ctx.scene), "Session flag stayed active after exit!"

    # Start another session on a new object and cancel it to verify clean restore
    pillar = _make_box("Pillar_Test", location=(5, 0, 0), scale=(1, 1, 3))
    ok, msg, sess2 = apple_bite.enter_session(ctx, target_objects=[pillar])
    assert ok and sess2 is not None, f"Second enter failed: {msg}"

    ok, msg = apple_bite.cancel_session(ctx)
    assert ok, f"Cancel failed: {msg}"
    assert not session.has_active_session(ctx.scene)
    assert pillar.name in ctx.scene.collection.objects, "Original object was not restored on cancel!"
    assert not zone_shield.is_protected_object(pillar), "Protected flag should be removed on restore!"


def test_2_multi_object_cutting_and_cutter_naming() -> None:
    _reset_scene()
    ctx = bpy.context
    wall = _make_box("Building_Wall", location=(0, 0, 0), scale=(4, 0.4, 3))
    pillar = _make_box("Building_Pillar", location=(0.5, 0, 0), scale=(0.6, 0.6, 3))
    floor = _make_box("Building_Floor", location=(0, 0, -1.2), scale=(4, 4, 0.4))

    ok, msg, sess = apple_bite.enter_session(ctx, target_objects=[wall, pillar, floor])
    assert ok and sess is not None, f"Multi-object enter failed: {msg}"
    assert len(sess.target_names) == 3

    # Box cutter named ID-A_VIS-!B intersecting Wall & Pillar
    ok, msg, c_box = apple_bite.add_box_cutter(ctx, location=(0.5, 0, 0), size=1.6, name="ID-A_VIS-!B")
    assert ok and c_box is not None, f"Box cutter failed: {msg}"

    # Custom mesh cutter keeps its own name intersecting Floor
    custom_mesh = _make_box("MyCustomCutter", location=(0, 0, -1.2), scale=(1.5, 1.5, 1.5))
    ok, msg, added = apple_bite.add_custom_mesh_cutters(ctx, [custom_mesh])
    assert ok and len(added) == 1, f"Custom mesh cutter failed: {msg}"

    ok, msg, baked = apple_bite.apply_session(ctx, keep_result=True, keep_pieces=True)
    assert ok, f"Apply failed: {msg}"
    names = [o.name for o in baked]
    # Multi-target prefixes <orig>_<cutter_name> to prevent .001 collisions
    assert any(n == "Building_Wall_ID-A_VIS-!B" for n in names), f"Missing multi-target Wall piece in {names}"
    assert any(n == "Building_Floor_MyCustomCutter" for n in names), f"Missing Floor custom piece in {names}"
    assert any(n.endswith("_Cut") for n in names), f"Missing Cut main meshes in {names}"


def test_3_apply_with_excluded_vault_and_blender52_attributes() -> None:
    _reset_scene()
    ctx = bpy.context
    wall = _make_box("Concrete_Wall", location=(0, 0, 0), scale=(4, 0.5, 3))

    ok, msg, sess = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok and sess is not None, f"Enter failed: {msg}"

    # Enable rough edge to test FDT_GN_RoughCutter in Blender 5.2
    ctx.scene.fdt_settings.enable_rough = True
    ctx.scene.fdt_settings.rough_strength = 0.05
    ctx.scene.fdt_settings.rough_voxel_size = 0.08

    ok, msg, _cutter = apple_bite.add_box_cutter(ctx, location=(0, 0, 0), size=1.8, name="Corner_Rough")
    assert ok, f"Add cutter failed: {msg}"

    # Explicitly exclude AND hide Original Vault (reproducing the exact Red_Panda Apply bug!)
    cols = sess.get_collections()
    vault_col = cols["vault"]
    vault_lc = vault.find_layer_collection(ctx.view_layer, vault_col)
    assert vault_col is not None and vault_lc is not None
    vault_col.hide_viewport = True
    vault_lc.hide_viewport = True
    vault_lc.exclude = True
    ctx.view_layer.update()

    ok, msg, baked = apple_bite.apply_session(ctx, keep_result=True, keep_pieces=True)
    assert ok, f"Apply with excluded vault failed: {msg}"
    assert len(baked) >= 2, f"Expected both Cut main mesh and Corner_Rough piece, got {len(baked)}"

    # Verify vault stays hidden after apply
    assert vault_col.hide_viewport is True, "Vault should remain hidden after Apply!"

    # Verify Blender 5.2 attributes: UVMap0, cut material, and freestyle_edge
    piece = next((o for o in baked if o.name == "Corner_Rough"), None)
    assert piece is not None, f"Corner_Rough piece missing from {[o.name for o in baked]}"
    mesh = piece.data
    assert len(mesh.polygons) > 0, "Baked piece has 0 polygons!"
    assert "UVMap0" in mesh.attributes or "UVMap0" in mesh.uv_layers, "UVMap0 missing on baked piece!"
    fs_attr = mesh.attributes.get("freestyle_edge")
    assert fs_attr is not None and fs_attr.domain == "EDGE", "Blender 5.2 freestyle_edge attribute missing!"
    fs_vals = [False] * len(mesh.edges)
    fs_attr.data.foreach_get("value", fs_vals)
    assert any(fs_vals), "No cut border edges were marked as freestyle_edge!"


def test_4_protected_vault_shield() -> None:
    _reset_scene()
    ctx = bpy.context
    wall = _make_box("House_Wall_FDST_ID-A", location=(0, 0, 0), scale=(3, 0.4, 3))

    ok, msg, sess = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok and sess is not None, f"Enter failed: {msg}"

    cols = sess.get_collections()
    vault_col = cols["vault"]
    assert zone_shield.is_protected_collection(vault_col)
    assert zone_shield.is_protected_object(wall)

    # Simulate a Zone Visibility pass checking all objects in view_layer
    controllable = zone_shield.filter_unprotected_objects(ctx.view_layer.objects)
    assert wall not in controllable, "Protected original leaked into Zone Visibility!"
    assert vault_col.hide_viewport is True, "Protected vault should remain hidden!"


def test_5_registration_reload_and_pyside_check() -> None:
    # Ensure clean unregister -> register cycle (no modal/handler leaks)
    fdt.unregister()
    fdt.register()
    assert hasattr(bpy.types.Scene, "fdt_settings")
    # Note: --factory-startup skips user extension site-packages; verify bridge flag is boolean
    assert isinstance(qt_bridge.PYSIDE_AVAILABLE, bool)


def test_6_smart_step1_detection() -> None:
    _reset_scene()
    ctx = bpy.context

    # Nothing selected -> NONE
    info = apple_bite.detect_step1_action(ctx)
    assert info["mode"] == "NONE", f"Expected NONE, got {info}"

    # Normal mesh selected -> START
    wall = _make_box("Smart_Wall", location=(0, 0, 0), scale=(4, 0.5, 3))
    apple_bite.safe_select_objects(ctx, [wall], active=wall)
    info = apple_bite.detect_step1_action(ctx)
    assert info["mode"] == "START" and len(info["targets"]) == 1, f"Expected START, got {info}"

    # Enter, cut, apply -> baked mesh selected -> REEDIT!
    ok, msg, sess = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok and sess is not None, msg
    sid = sess.session_id
    ok, msg, _ = apple_bite.add_box_cutter(ctx, size=1.5)
    assert ok, msg
    ok, msg, baked = apple_bite.apply_session(ctx)
    assert ok and len(baked) >= 2, msg

    apple_bite.safe_select_objects(ctx, [baked[0]], active=baked[0])
    info = apple_bite.detect_step1_action(ctx)
    assert info["mode"] == "BOTH" and info["session_id"] == sid, f"Expected BOTH for {sid}, got {info}"


def test_11_cut_further_on_already_applied_mesh() -> None:
    _reset_scene()
    ctx = bpy.context
    wall = _make_box("MultiStage_Wall", location=(0, 0, 0), scale=(6, 0.5, 3))

    # Stage 1: Cut Pass 1 and Apply
    ok, msg, sess1 = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok and sess1 is not None, msg
    ok, msg, _ = apple_bite.add_box_cutter(ctx, location=(-1.5, 0, 0), size=1.4, name="Stage1_Left")
    assert ok, msg
    ok, msg, baked1 = apple_bite.apply_session(ctx)
    assert ok and len(baked1) == 2, msg

    main_cut = next(o for o in baked1 if o.name.endswith("_Cut"))
    apple_bite.safe_select_objects(ctx, [main_cut], active=main_cut)
    info = apple_bite.detect_step1_action(ctx)
    assert info["mode"] == "BOTH" and info["session_id"] == sess1.session_id

    # Stage 2: Cut further on the already-applied main_cut!
    ok, msg, sess2 = apple_bite.enter_session(ctx, target_objects=info["targets"])
    assert ok and sess2 is not None and sess2.session_id != sess1.session_id, msg
    ok, msg, _ = apple_bite.add_box_cutter(ctx, location=(1.5, 0, 0), size=1.4, name="Stage2_Right")
    assert ok, msg
    ok, msg, baked2 = apple_bite.apply_session(ctx)
    assert ok and any(o.name == "Stage2_Right" for o in baked2), f"Missing Stage2_Right in {[o.name for o in baked2]}"


def test_7_cutter_spawns_at_building_center_with_brush_color() -> None:
    _reset_scene()
    ctx = bpy.context
    ctx.scene.cursor.location = Vector((0.0, 0.0, 0.0))
    wall = _make_box("Far_Wall", location=(10.0, 5.0, 2.0), scale=(4, 0.5, 3))

    ok, msg, _sess = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok, msg

    blue = (0.20, 0.65, 1.00, 1.0)
    ok, msg, cutter = apple_bite.add_box_cutter(ctx, location=None, size=1.6, color=blue)
    assert ok and cutter is not None, msg
    dist = (cutter.location - Vector((10.0, 5.0, 2.0))).length
    assert dist < 0.01, f"Expected cutter at building center (10,5,2), got {cutter.location}"
    assert abs(cutter.color[2] - blue[2]) < 0.01, f"Expected blue color, got {tuple(cutter.color)}"


def test_8_cutter_list_mute_rename_color_delete() -> None:
    _reset_scene()
    ctx = bpy.context
    wall = _make_box("Manage_Wall", location=(0, 0, 0), scale=(4, 0.5, 3))
    ok, msg, _sess = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok, msg

    ok, msg, c1 = apple_bite.add_box_cutter(ctx, size=1.5)
    assert ok and c1 is not None, msg
    assert c1.name == "Cut_01", f"Expected default Cut_01, got {c1.name}"

    # Free-form rename + repaint
    ok, msg, new_name = apple_bite.rename_cutter(ctx, c1, "ID-B_VIS-!A")
    assert ok and new_name == "ID-B_VIS-!A" and c1.name == "ID-B_VIS-!A", msg
    green = (0.25, 0.88, 0.42, 1.0)
    assert apple_bite.set_cutters_color(ctx, [c1], green) == 1
    assert abs(c1.color[1] - green[1]) < 0.01

    # Mute cutter -> summary shows 0 active cutters, 1 muted
    ok, is_muted = apple_bite.toggle_cutter_mute(ctx, new_name)
    assert ok and is_muted is True
    summary = apple_bite.get_apply_preview_summary(ctx.scene)
    assert summary["active_cutters"] == 0 and summary["muted_cutters"] == 1, f"Bad summary: {summary}"

    # Unmute -> 1 active
    ok, is_muted = apple_bite.toggle_cutter_mute(ctx, new_name)
    assert ok and is_muted is False
    summary = apple_bite.get_apply_preview_summary(ctx.scene)
    assert summary["active_cutters"] == 1 and summary["piece_count"] == 1, f"Bad summary: {summary}"

    # Delete cutter -> 0 cutters left
    ok, msg = apple_bite.delete_cutter(ctx, new_name)
    assert ok, msg
    assert new_name not in bpy.data.objects
    assert len(session.load_session(ctx.scene).cutters) == 0


def test_9_reedit_after_apply_overwrites_final_cleanly() -> None:
    _reset_scene()
    ctx = bpy.context
    wall = _make_box("Reedit_Wall", location=(0, 0, 0), scale=(6, 0.5, 3))
    ok, msg, sess = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok and sess is not None, msg
    sid = sess.session_id

    ok, msg, _c1 = apple_bite.add_box_cutter(ctx, location=(-1.2, 0, 0), size=1.4, name="Piece_Left")
    assert ok, msg
    ok, msg, baked1 = apple_bite.apply_session(ctx)
    assert ok and len(baked1) == 2, f"Expected 2 objects on first Apply, got {len(baked1)}"

    # Re-edit session: Final collection must be hidden, Vault MUST stay hidden!
    ok, msg, resumed = apple_bite.resume_session(ctx, sid)
    assert ok and resumed is not None, msg
    cols = resumed.get_collections()
    assert cols["final"] is not None and cols["final"].hide_viewport is True, "Final col should hide during re-edit!"
    assert cols["vault"] is not None and cols["vault"].hide_viewport is True, "Vault col MUST stay hidden!"

    # Add second cutter and re-Apply -> cleanly overwrites Final (3 objects, no duplicates!)
    ok, msg, _c2 = apple_bite.add_box_cutter(ctx, location=(1.2, 0, 0), size=1.4, name="Piece_Right")
    assert ok, msg
    ok, msg, baked2 = apple_bite.apply_session(ctx)
    assert ok and len(baked2) == 3, f"Expected 3 objects (Cut + Piece_Left + Piece_Right), got {len(baked2)}"
    final_col = bpy.data.collections.get(f"FDT_Final_{sid}")
    assert final_col is not None and final_col.hide_viewport is False
    assert len(final_col.objects) == 3, f"Old baked objects were not overwritten! Count={len(final_col.objects)}"


class _MockUILayout:
    """Minimal mock of bpy.types.UILayout to catch NameError/AttributeError in Panel.draw()."""

    def __init__(self):
        self.operators: list[str] = []
        self.popovers: list[str] = []
        self.scale_x = 1.0
        self.scale_y = 1.0
        self.enabled = True
        self.alert = False

    def box(self):
        return self

    def row(self, align=False):
        return self

    def column(self, align=False):
        return self

    def split(self, factor=0.0, align=False):
        return self

    def grid_flow(self, **kwargs):
        return self

    def separator(self, **kwargs):
        return None

    def label(self, text="", **kwargs):
        return None

    def popover(self, panel="", **kwargs):
        self.popovers.append(str(panel))
        return None

    def prop(self, data, prop_name, **kwargs):
        assert hasattr(data, prop_name), f"Missing property '{prop_name}' on {data}"
        return None

    def template_list(self, listtype_name, list_id, dataptr, propname, active_dataptr, active_propname, **kwargs):
        assert hasattr(dataptr, propname), f"Missing list property '{propname}' on {dataptr}"
        assert hasattr(active_dataptr, active_propname), f"Missing index property '{active_propname}' on {active_dataptr}"
        self.lists = getattr(self, "lists", [])
        self.lists.append((listtype_name, kwargs.get("rows"), kwargs.get("maxrows")))
        return None

    def operator(self, op_id, text="", **kwargs):
        self.operators.append(op_id)

        class _OpProps:
            pass

        return _OpProps()


def test_10_panel_draw_renders_apply_button_without_errors() -> None:
    from FullDestruc_Tool.ui.panel_n import FDT_PT_main_panel

    class _DummyPanel:
        _draw_step1_idle = FDT_PT_main_panel._draw_step1_idle
        _draw_step2_and_step3_active = FDT_PT_main_panel._draw_step2_and_step3_active

    _reset_scene()
    ctx = bpy.context

    # 1. Idle state draw
    panel = _DummyPanel()
    mock_idle = _MockUILayout()
    panel.layout = mock_idle
    FDT_PT_main_panel.draw(panel, ctx)
    assert "fdt.applebite_smart_start" in mock_idle.operators

    # 2. Active session with cutter -> compact default (Layers collapsed) renders Apply, Exit, Cancel & Popovers
    wall = _make_box("Panel_Wall", location=(0, 0, 0), scale=(4, 0.5, 3))
    ok, msg, _ = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok, msg
    ok, msg, c1 = apple_bite.add_box_cutter(ctx, size=1.5)
    assert ok and c1 is not None, msg
    assert len(ctx.scene.fdt_settings.cutter_layer_items) == 1
    assert ctx.scene.fdt_settings.cutter_layer_items[0].name == c1.name

    ctx.scene.fdt_settings.ui_show_cutter_layers = False
    mock_collapsed = _MockUILayout()
    panel.layout = mock_collapsed
    FDT_PT_main_panel.draw(panel, ctx)
    assert "fdt.applebite_apply" in mock_collapsed.operators, "Apply button was NOT drawn in N-Panel!"
    assert "fdt.applebite_exit" in mock_collapsed.operators, "Exit button was NOT drawn in N-Panel!"
    assert "fdt.applebite_cancel" in mock_collapsed.operators, "Cancel button was NOT drawn in N-Panel!"
    assert "FDT_PT_popover_settings" in mock_collapsed.popovers
    assert "FDT_PT_popover_palette" in mock_collapsed.popovers
    assert "FDT_PT_popover_output" in mock_collapsed.popovers

    # 3. Expanding Cutter Layers MUST render scrollable FDT_UL_cutter_layers UIList cleanly
    ctx.scene.fdt_settings.ui_show_cutter_layers = True
    mock_active = _MockUILayout()
    panel.layout = mock_active
    FDT_PT_main_panel.draw(panel, ctx)
    assert any(lt == "FDT_UL_cutter_layers" for lt, _, _ in getattr(mock_active, "lists", [])), (
        "Scrollable FDT_UL_cutter_layers UIList was NOT drawn in N-Panel!"
    )
    ctx.scene.fdt_settings.ui_show_cutter_layers = False


def test_12_adjacent_box_cutter_overlap_no_sliver() -> None:
    _reset_scene()
    ctx = bpy.context
    # 4m x 2m x 2m block split completely into 2 flush cutters -> 0 leftover main mesh!
    wall = _make_box("Flush_Wall", location=(0.0, 0.0, 0.0), scale=(4.0, 2.0, 2.0))
    ok, msg, _sess = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok, msg

    # Place Cutter 1 covering left half (-1.05, 0, 0), width 2.2m
    ok, msg, c_a = apple_bite.add_box_cutter(ctx, location=(-1.05, 0.0, 0.0), size=2.2, name="Half_Left")
    assert ok and c_a is not None, msg

    # Add adjacent Box along +X -> auto-overlaps by 0.05m and uses Active Brush Color!
    blue = (0.20, 0.65, 1.00, 1.0)
    from FullDestruc_Tool.props import set_active_color_silent

    set_active_color_silent(ctx.scene.fdt_settings, blue)
    ok, msg, c_b = apple_bite.add_adjacent_box_cutter(ctx, direction="+X", overlap=0.05, size=2.2)
    assert ok and c_b is not None, msg
    assert abs(c_b.color[2] - blue[2]) < 0.01, f"Expected Active Brush Color blue, got {tuple(c_b.color)}"
    dx = c_b.matrix_world.translation.x - c_a.matrix_world.translation.x
    assert abs(dx - (2.2 - 0.05)) < 0.01, f"Expected step 2.15m, got {dx}"
    ok, msg, _ = apple_bite.rename_cutter(ctx, c_b, "Half_Right")
    assert ok, msg

    # Apply: because Left and Right overlap by 5cm and cover the full 4m wall, ZERO leftover _Cut sliver!
    ok, msg, baked = apple_bite.apply_session(ctx, keep_result=True, keep_pieces=True)
    assert ok, msg
    names = {o.name for o in baked}
    assert not any(n.endswith("_Cut") for n in names), f"Unexpected leftover sliver in {names}"
    assert names == {"Half_Left", "Half_Right"}, f"Expected verbatim names, got {names}"


def test_13_cutter_gear_gizmo_and_wheel_menu() -> None:
    from FullDestruc_Tool.ui.cutter_gizmo import (
        FDT_GGT_cutter_gear,
        FDT_MT_cutter_wheel,
        _compute_axis_segments,
    )

    _reset_scene()
    ctx = bpy.context
    wall = _make_box("Gear_Wall", location=(0, 0, 0), scale=(4, 2, 2))
    assert FDT_GGT_cutter_gear.poll(ctx) is False, "Gear gizmo should NOT show before entering session"

    ok, msg, _ = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok, msg
    ok, msg, cutter = apple_bite.add_box_cutter(ctx, size=1.5)
    assert ok and cutter is not None, msg

    # Active object is now cutter -> Gear gizmo MUST poll True!
    assert FDT_GGT_cutter_gear.poll(ctx) is True, "Gear gizmo should show when cutter is active!"

    # 3D axis segments should compute all 6 directions cleanly
    segs = _compute_axis_segments(cutter)
    assert len(segs) == 6 and {s[0] for s in segs} == {"+X", "-X", "+Y", "-Y", "+Z", "-Z"}

    # Wheel menu draw smoke test
    class _MockPieLayout(_MockUILayout):
        def menu_pie(self):
            return self

    class _DummyMenu:
        pass

    m = _DummyMenu()
    mock_pie = _MockPieLayout()
    m.layout = mock_pie
    FDT_MT_cutter_wheel.draw(m, ctx)
    assert "fdt.applebite_pick_axis" in mock_pie.operators, "Wheel menu missing 3D axis picker!"
    assert "fdt.cutter_name_color_popup" in mock_pie.operators, "Wheel menu missing Name/Color popup!"


def test_14_custom_radial_wheel_hit_test_and_geometry() -> None:
    import math
    from FullDestruc_Tool.ui import wheel_menu

    cx, cy = 500.0, 400.0
    # Center deadzone -> None
    assert wheel_menu.hit_test_wheel(cx, cy, cx, cy) is None
    assert wheel_menu.hit_test_wheel(cx + 10.0, cy - 5.0, cx, cy) is None

    # Far outside -> None
    assert wheel_menu.hit_test_wheel(cx + 400.0, cy, cx, cy) is None

    # Slice 0 (top-right, ~60 deg) -> index 0 ("pick_axis")
    r_mid = (wheel_menu.INNER_RADIUS + wheel_menu.OUTER_RADIUS) * 0.5
    x0 = cx + r_mid * math.cos(math.radians(60.0))
    y0 = cy + r_mid * math.sin(math.radians(60.0))
    assert wheel_menu.hit_test_wheel(x0, y0, cx, cy) == 0
    assert wheel_menu.WHEEL_ITEMS[0].id == "pick_axis"

    # Geometry builders produce non-empty triangles & outlines
    tris, outline = wheel_menu.build_wedge_geometry(cx, cy, 44.0, 132.0, 0.0, 1.0, steps=16)
    assert len(tris) == 16 * 6 and len(outline) == 34
    hub_tris, hub_ring = wheel_menu.build_disk_geometry(cx, cy, 40.0, steps=24)
    assert len(hub_tris) == 24 * 3 and len(hub_ring) == 24


def test_15_wheel_name_color_slice_hit_test() -> None:
    import math
    from FullDestruc_Tool.ui import wheel_menu

    cx, cy = 500.0, 400.0
    a0, a1 = wheel_menu._slice_angles(wheel_menu.STYLE_SLICE_INDEX, len(wheel_menu.WHEEL_ITEMS))
    r_mid = (wheel_menu.INNER_RADIUS + wheel_menu.OUTER_RADIUS) * 0.5
    amid = (a0 + a1) * 0.5
    mx = cx + r_mid * math.cos(amid)
    my = cy + r_mid * math.sin(amid)
    hit = wheel_menu.hit_test_wheel(mx, my, cx, cy)
    assert hit == wheel_menu.STYLE_SLICE_INDEX
    assert wheel_menu.WHEEL_ITEMS[hit].id == "name_color"


def test_16_view_mode_wheel_hit_tests() -> None:
    import math

    from FullDestruc_Tool.ui import wheel_menu

    cx, cy = 500.0, 400.0
    r_mid = (wheel_menu.VIEW_WHEEL_INNER + wheel_menu.VIEW_WHEEL_OUTER) * 0.5

    def at(deg: float, radius: float = r_mid) -> tuple[float, float]:
        a = math.radians(deg)
        return cx + radius * math.cos(a), cy + radius * math.sin(a)

    # Center deadzone and far outside -> nothing
    assert wheel_menu.hit_test_view_wheel(cx, cy, cx, cy) is None
    assert wheel_menu.hit_test_view_wheel(*at(90.0, radius=10.0), cx, cy) is None
    assert wheel_menu.hit_test_view_wheel(*at(90.0, radius=400.0), cx, cy) is None

    # Three dedicated wedges: All (top), Piece Only (left), Hole Only (right/bottom)
    for deg, expected in ((90.0, "ALL"), (210.0, "PIECES"), (330.0, "MAIN")):
        mx, my = at(deg)
        assert wheel_menu.hit_test_view_wheel(mx, my, cx, cy) == expected, f"At {deg} deg"

    # Hole splits into Solid / Wire; other wedges are not sub-modes
    for deg, expected in ((300.0, "MAIN"), (0.0, "MAIN_WIRE")):
        mx, my = at(deg)
        assert wheel_menu.hit_test_hole_split(mx, my, cx, cy) == expected, f"Hole at {deg} deg"
    assert wheel_menu.hit_test_hole_split(*at(90.0), cx, cy) is None
    assert wheel_menu.hit_test_hole_split(*at(210.0), cx, cy) is None


def test_17_per_cutter_rough_cut_independence() -> None:
    _reset_scene()
    ctx = bpy.context
    wall = _make_box("SplitRough_Wall", location=(0, 0, 0), scale=(6, 0.5, 3))
    ok, msg, _ = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok, msg

    # Add two cutters while global rough is OFF -> both start smooth
    ok, msg, c1 = apple_bite.add_box_cutter(ctx, location=(-1.2, 0, 0), size=1.4)
    assert ok and c1 is not None, msg
    ok, msg, c2 = apple_bite.add_box_cutter(ctx, location=(1.2, 0, 0), size=1.4)
    assert ok and c2 is not None, msg

    assert c1.modifiers.get("FDT_RoughCutter") is None
    assert c2.modifiers.get("FDT_RoughCutter") is None

    # Turn ON Rough ONLY for c1 -> c1 gets FDT_RoughCutter, c2 stays flat/smooth!
    ok, is_rough = apple_bite.toggle_cutter_rough(ctx, c1.name)
    assert ok and is_rough is True
    assert c1.modifiers.get("FDT_RoughCutter") is not None, "c1 should have FDT_RoughCutter!"
    assert c2.modifiers.get("FDT_RoughCutter") is None, "c2 MUST stay smooth!"

    # Toggle c1 OFF again -> both smooth
    ok, is_rough = apple_bite.toggle_cutter_rough(ctx, c1.name)
    assert ok and is_rough is False
    assert c1.modifiers.get("FDT_RoughCutter") is None


def test_18_per_cutter_free_naming_and_outliner_f2_reconcile() -> None:
    _reset_scene()
    ctx = bpy.context
    scene = ctx.scene
    wall = _make_box("GameWall_LOD0", location=(0, 0, 0), scale=(6, 0.5, 3))

    ok, msg, _sess = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok, msg

    # 1. Default short names: Cut_01, Cut_02
    ok, msg, c1 = apple_bite.add_box_cutter(ctx, location=(-1.5, 0, 0), size=1.4)
    assert ok and c1 is not None and c1.name == "Cut_01", (msg, c1.name if c1 else None)
    ok, msg, c2 = apple_bite.add_box_cutter(ctx, location=(1.5, 0, 0), size=1.4)
    assert ok and c2 is not None and c2.name == "Cut_02", (msg, c2.name if c2 else None)

    # 2. Free-form rename via UI property / API
    apple_bite.safe_select_objects(ctx, [c1], active=c1)
    scene.fdt_settings.selected_cutter_name = "ID-A_VIS-!B#C"
    assert c1.name == "ID-A_VIS-!B#C"
    assert scene.fdt_settings.selected_cutter_name == "ID-A_VIS-!B#C"

    # 3. Direct Outliner F2 rename simulation (raw c2.name mutation) -> reconciled via fdt_cutter_id!
    c2.name = "ID-B_VIS-!A"
    sess_loaded = session.load_session(scene)
    assert sess_loaded is not None
    assert {c.name for c in sess_loaded.cutters} == {"ID-A_VIS-!B#C", "ID-B_VIS-!A"}, [c.name for c in sess_loaded.cutters]
    session.save_session(scene, sess_loaded)

    # 4. Single-target Apply -> exact verbatim names with ZERO .001 collisions!
    ok, msg, baked = apple_bite.apply_session(ctx)
    assert ok, msg
    names = {o.name for o in baked}
    assert "ID-A_VIS-!B#C" in names, f"Expected exact name ID-A_VIS-!B#C, got {names}"
    assert "ID-B_VIS-!A" in names, f"Expected exact name ID-B_VIS-!A, got {names}"
    assert "GameWall_LOD0_Cut" in names, f"Expected main cut mesh, got {names}"


def test_19_reedit_and_pause_name_round_trip() -> None:
    _reset_scene()
    ctx = bpy.context
    wall = _make_box("RoundTrip_Wall", location=(0, 0, 0), scale=(4, 0.5, 3))

    ok, msg, sess = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok and sess is not None, msg
    sid = sess.session_id

    ok, msg, c1 = apple_bite.add_box_cutter(ctx, location=(0, 0, 0), size=1.4, name="ID-A_VIS-!B")
    assert ok and c1 is not None, msg
    ok, msg, baked1 = apple_bite.apply_session(ctx)
    assert ok and any(o.name == "ID-A_VIS-!B" for o in baked1), [o.name for o in baked1]

    # 1. Re-edit -> cutter recovers exact name 'ID-A_VIS-!B' (no .001!)
    ok, msg, res = apple_bite.resume_session(ctx, sid)
    assert ok and res is not None, msg
    assert [c.name for c in res.cutters] == ["ID-A_VIS-!B"], [c.name for c in res.cutters]

    # 2. Pause without Apply -> Final piece recovers exact name 'ID-A_VIS-!B' (no .001!)
    ok, msg = apple_bite.exit_session(ctx)
    assert ok, msg
    final_col = bpy.data.collections.get(f"FDT_Final_{sid}")
    assert final_col is not None and "ID-A_VIS-!B" in {o.name for o in final_col.objects}, [o.name for o in final_col.objects]

    # 3. Re-edit again -> rename cutter to 'ID-X#Y' -> Apply -> Final piece is 'ID-X#Y'!
    ok, msg, res2 = apple_bite.resume_session(ctx, sid)
    assert ok and res2 is not None, msg
    c_re = bpy.data.objects.get("ID-A_VIS-!B")
    assert c_re is not None
    ok, msg, _ = apple_bite.rename_cutter(ctx, c_re, "ID-X#Y")
    assert ok, msg
    ok, msg, baked2 = apple_bite.apply_session(ctx)
    assert ok and "ID-X#Y" in {o.name for o in baked2}, [o.name for o in baked2]


def test_20_edge_band_inward_rough_cut() -> None:
    from FullDestruc_Tool.core import geonodes

    _reset_scene()
    ctx = bpy.context
    wall = _make_box("EdgeRough_Wall", location=(0, 0, 0), scale=(6, 0.5, 3))
    ok, msg, _ = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok, msg

    # Two independent 2x2x2 box cutters
    ok, msg, c1 = apple_bite.add_box_cutter(ctx, location=(-1.5, 0, 0), size=2.0)
    assert ok and c1 is not None, msg
    ok, msg, c2 = apple_bite.add_box_cutter(ctx, location=(1.5, 0, 0), size=2.0)
    assert ok and c2 is not None, msg

    ok, r1 = apple_bite.toggle_cutter_rough(ctx, c1.name)
    assert ok and r1 is True
    ok, r2 = apple_bite.toggle_cutter_rough(ctx, c2.name)
    assert ok and r2 is True

    # Configure c1 and c2 with different per-cutter rough settings
    c1.fdt_rough.inward_depth = 0.0
    c1.fdt_rough.jaggedness = 0.45
    c1.fdt_rough.noise_scale = 1.5
    c1.fdt_rough.detail = 2
    c1.fdt_rough.seed = 1.0

    c2.fdt_rough.inward_depth = 0.5
    c2.fdt_rough.jaggedness = 0.65
    c2.fdt_rough.noise_scale = 2.5
    c2.fdt_rough.detail = 1
    c2.fdt_rough.seed = 7.0

    apple_bite.rebuild_session(ctx)

    mod1 = c1.modifiers.get("FDT_RoughCutter")
    assert mod1 is not None and mod1.node_group is not None
    assert int(mod1.node_group.get("fdt_gn_version", 1)) == geonodes.ROUGH_CUTTER_VERSION

    input_names = {
        item.name
        for item in mod1.node_group.interface.items_tree
        if item.item_type == "SOCKET" and item.in_out == "INPUT"
    }
    for expected in ("Geometry", "Inward Depth", "Jaggedness", "Noise Scale", "Detail", "Seed"):
        assert expected in input_names, f"Missing socket: {expected}"

    def _eval_local_mesh(obj):
        deps = ctx.evaluated_depsgraph_get()
        eval_obj = obj.evaluated_get(deps)
        mesh = eval_obj.to_mesh()
        try:
            return [tuple(v.co) for v in mesh.vertices], len(mesh.polygons)
        finally:
            eval_obj.to_mesh_clear()

    # 1. Per-cutter independence: c1 (Detail=2, full size) vs c2 (Detail=1, scaled inward)
    v1_0, p1 = _eval_local_mesh(c1)
    v2, p2 = _eval_local_mesh(c2)
    assert 8 <= p1 <= 260, f"Expected low-poly planar cleavage facets on c1, got {p1}"
    assert 6 <= p2 <= 160, f"Expected ultra low-poly planar cleavage facets on c2, got {p2}"
    max_abs_1 = max(max(abs(x), abs(y), abs(z)) for x, y, z in v1_0)
    max_abs_2 = max(max(abs(x), abs(y), abs(z)) for x, y, z in v2)
    assert max_abs_1 <= 1.0005 and max_abs_1 > 0.85, f"c1 at Inward Depth=0 should span full box: {max_abs_1:.4f}"
    assert max_abs_2 < 0.65, f"c2 at Inward Depth=0.5 should scale inward (~0.575): {max_abs_2:.4f}"

    # 2. Inward Depth scales c1 uniformly inward while preserving jagged shape (ratio ~ 1 - 0.5*0.85 = 0.575)
    c1.fdt_rough.inward_depth = 0.5
    apple_bite.rebuild_session(ctx)
    v1_half, _ = _eval_local_mesh(c1)
    max_abs_1_half = max(max(abs(x), abs(y), abs(z)) for x, y, z in v1_half)
    expected_scale = 1.0 - 0.5 * 0.85
    assert abs((max_abs_1_half / max_abs_1) - expected_scale) < 0.03, (
        f"Expected uniform inward scale {expected_scale:.3f}, got {max_abs_1_half / max_abs_1:.3f}"
    )

    # 3. Rough wireframe visibility: active tweak shows WIRE; idle hides black rough wire as BOUNDS
    assert c1.display_type == "WIRE", f"Expected WIRE while tweaking rough settings, got {c1.display_type}"
    apple_bite._ROUGH_WIRE_PREVIEW_UNTIL.clear()
    apple_bite.rebuild_session(ctx)
    assert c1.display_type == "BOUNDS", f"Expected BOUNDS when rough cutter is idle, got {c1.display_type}"


def test_21_painting_active_color_and_baked_object_color() -> None:
    from FullDestruc_Tool.props import set_active_color_silent

    _reset_scene()
    ctx = bpy.context
    scene = ctx.scene
    wall = _make_box("Paint_Wall", location=(0, 0, 0), scale=(6, 0.5, 3))
    ok, msg, _sess = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok, msg

    orange = (1.00, 0.50, 0.12, 1.0)
    blue = (0.20, 0.65, 1.00, 1.0)
    pink = (1.00, 0.36, 0.68, 1.0)

    # 1. Paint brush = Orange -> new cutter c1 gets Orange
    set_active_color_silent(scene.fdt_settings, orange)
    ok, msg, c1 = apple_bite.add_box_cutter(ctx, location=(-1.5, 0, 0), size=1.4, name="Orange_Cut")
    assert ok and c1 is not None, msg
    assert abs(c1.color[0] - orange[0]) < 0.01

    # 2. Switch brush to Blue (without repainting c1 when silent), then click c1 -> brush STAYS Blue!
    set_active_color_silent(scene.fdt_settings, blue)
    apple_bite.safe_select_objects(ctx, [c1], active=c1)
    # Top strip shows selected cutter's Orange color while Active Brush Color stays Blue
    assert abs(scene.fdt_settings.selected_cutter_color[0] - orange[0]) < 0.01
    assert abs(scene.fdt_settings.active_cutter_color[2] - blue[2]) < 0.01

    # 3. Adding a new box uses Active Brush Color (Blue), NOT the clicked Orange cutter!
    ok, msg, c2 = apple_bite.add_box_cutter(ctx, location=(1.5, 0, 0), size=1.4, name="Blue_Cut")
    assert ok and c2 is not None, msg
    assert abs(c2.color[2] - blue[2]) < 0.01

    # 4. Explicitly painting selected_cutter_color -> Pink paints selected cutter AND sets Brush Color = Pink
    apple_bite.safe_select_objects(ctx, [c2], active=c2)
    scene.fdt_settings.selected_cutter_color = pink
    assert abs(c2.color[0] - pink[0]) < 0.01 and abs(c2.color[2] - pink[2]) < 0.01
    assert abs(scene.fdt_settings.active_cutter_color[2] - pink[2]) < 0.01

    # 5. Apply -> baked Final pieces inherit Object.color from their cutters!
    ok, msg, baked = apple_bite.apply_session(ctx)
    assert ok, msg
    p_orange = next((o for o in baked if o.name == "Orange_Cut"), None)
    p_pink = next((o for o in baked if o.name == "Blue_Cut"), None)
    assert p_orange is not None and abs(p_orange.color[0] - orange[0]) < 0.01 and abs(p_orange.color[1] - orange[1]) < 0.01
    assert p_pink is not None and abs(p_pink.color[0] - pink[0]) < 0.01 and abs(p_pink.color[2] - pink[2]) < 0.01


def test_22_piece_only_filter_and_legacy_zone_fallback() -> None:
    from FullDestruc_Tool.core import gpu_preview

    _reset_scene()
    ctx = bpy.context
    scene = ctx.scene
    wall = _make_box("Filter_Wall", location=(0, 0, 0), scale=(6, 0.5, 3))
    ok, msg, _sess = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok, msg

    ok, msg, c1 = apple_bite.add_box_cutter(ctx, location=(-1.5, 0, 0), size=1.4, name="Cut_Left")
    assert ok and c1 is not None, msg
    ok, msg, c2 = apple_bite.add_box_cutter(ctx, location=(1.5, 0, 0), size=1.4, name="Cut_Right")
    assert ok and c2 is not None, msg

    # 1. Piece Only filters directly by selected cutter name(s)
    apple_bite.safe_select_objects(ctx, [c1], active=c1)
    assert gpu_preview.get_selected_cutter_names() == {"Cut_Left"}
    apple_bite.safe_select_objects(ctx, [c1, c2], active=c2)
    assert gpu_preview.get_selected_cutter_names() == {"Cut_Left", "Cut_Right"}

    # 2. Legacy session JSON with 'zone': 'B' and NO 'color'/'cid' maps cleanly to Sky Blue fallback
    legacy_dict = {
        "session_id": "Legacy_1",
        "root_col_name": "FDT_Pass_Legacy_1",
        "vault_col_name": "FDT_Vault_Legacy_1",
        "cutters_col_name": "FDT_Cutters_Legacy_1",
        "results_col_name": "FDT_Results_Legacy_1",
        "pieces_col_name": "FDT_Pieces_Legacy_1",
        "target_names": ["Wall"],
        "cutters": [{"name": "Cutter_Legacy_ID-B_01", "zone": "B", "muted": False, "rough": False}],
    }
    parsed = session.AppleBiteSession.from_dict(legacy_dict)
    assert len(parsed.cutters) == 1
    expected_blue = session.legacy_zone_to_color("B")
    assert parsed.cutters[0].color == expected_blue
    assert parsed.cutters[0].label == "Cutter_Legacy_ID-B_01"


def test_23_next_box_spawns_cube_and_duplicate_cutter() -> None:
    from FullDestruc_Tool.props import set_active_color_silent

    _reset_scene()
    ctx = bpy.context
    scene = ctx.scene

    wall = _make_box("DupNext_Wall", location=(0, 0, 0), scale=(8, 0.5, 3))
    ok, msg, sess = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok and sess is not None, msg

    # 1. Create a non-box custom cutter (16-segment cylinder -> 32 verts, 18 faces)
    cyl_mesh = bpy.data.meshes.new("CylCutter_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=16, radius1=0.8, radius2=0.8, depth=2.0)
    bm.to_mesh(cyl_mesh)
    bm.free()
    cyl_obj = bpy.data.objects.new("CylCutter", cyl_mesh)
    cyl_obj.location = Vector((-1.5, 0.0, 0.0))
    scene.collection.objects.link(cyl_obj)
    ok, msg, added = apple_bite.add_custom_mesh_cutters(ctx, [cyl_obj])
    assert ok and len(added) == 1, msg
    assert len(cyl_obj.data.vertices) > 8

    # Next Box from a custom/drawn cutter MUST spawn a standard uniform Cube (8v/6f, settings.cutter_size)!
    blue = (0.20, 0.65, 1.00, 1.0)
    set_active_color_silent(scene.fdt_settings, blue)
    ok, msg, next_box = apple_bite.add_adjacent_box_cutter(ctx, direction="+X", overlap=0.05)
    assert ok and next_box is not None, msg
    assert len(next_box.data.vertices) == 8 and len(next_box.data.polygons) == 6, (
        f"Next Box should be a pure 8v/6f cube, got {len(next_box.data.vertices)}v/{len(next_box.data.polygons)}f"
    )
    expected_sz = float(scene.fdt_settings.cutter_size)
    assert all(abs(d - expected_sz) < 0.01 for d in next_box.dimensions), (
        f"Next Box should be a uniform {expected_sz}m cube, got {tuple(next_box.dimensions)}"
    )
    assert abs(next_box.color[2] - blue[2]) < 0.01

    # 2. Ctrl+D operator core (duplicate_selected_cutters): independent mesh, sequential name, registered in session
    apple_bite.safe_select_objects(ctx, [next_box], active=next_box)
    ok, msg, dups = apple_bite.duplicate_selected_cutters(ctx)
    assert ok and len(dups) == 1, msg
    dup = dups[0]
    assert dup.data is not next_box.data, "Duplicated cutter must have its own independent mesh data!"
    assert abs(dup.color[2] - blue[2]) < 0.01
    dup.location.x += 1.8

    sess_now = session.load_session(scene)
    assert sess_now is not None and len(sess_now.cutters) == 3
    assert any(c.name == dup.name for c in sess_now.cutters)

    # 3. Shift+D / Alt+D simulation: duplicate object directly inside FDT_Cutters_* and call adopt_duplicated_cutters
    cutters_col = sess_now.get_collections()["cutters"]
    raw_copy = bpy.data.objects.new(f"{next_box.name}.001", next_box.data)  # linked mesh like Alt+D
    raw_copy.matrix_world = next_box.matrix_world.copy()
    raw_copy.location.x -= 3.5
    raw_copy[apple_bite.CUTTER_PROP] = True
    raw_copy[apple_bite.CUTTER_COLOR_PROP] = [0.25, 0.88, 0.42, 1.0]
    raw_copy[apple_bite.OBJ_SESSION_ID_PROP] = sess_now.session_id
    cutters_col.objects.link(raw_copy)

    adopted = apple_bite.adopt_duplicated_cutters(scene)
    assert len(adopted) == 1 and adopted[0] == raw_copy, f"Expected raw_copy adopted, got {adopted}"
    assert raw_copy.data is not next_box.data, "Linked duplicate should be made single-user on adopt!"
    assert not raw_copy.name.endswith(".001"), f"Expected clean sequential name, got {raw_copy.name}"
    sess_after = session.load_session(scene)
    assert sess_after is not None and len(sess_after.cutters) == 4
    assert len(scene.fdt_settings.cutter_layer_items) == 4


def test_24_reedit_performance_no_quadratic_lag_and_single_submit():
    """Re-edit on a populated scene must not incur O(N^2) per-frame lag or double async submits."""
    import time
    from FullDestruc_Tool.core import live_sync
    from FullDestruc_Tool.ui import cutter_gizmo

    _reset_scene()
    ctx = bpy.context
    scene = ctx.scene

    # Populate 500 background scene objects so reedit_hidden_names is non-trivial
    bg_mesh = bpy.data.meshes.new("BG_Prop_Mesh")
    bg_mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    bg_objs = []
    for i in range(500):
        o = bpy.data.objects.new(f"BG_Prop_{i:04d}", bg_mesh)
        scene.collection.objects.link(o)
        bg_objs.append(o)

    bldg = _make_box("PerfBuilding", scale=(4.0, 4.0, 4.0))
    apple_bite.safe_select_objects(ctx, [bldg], active=bldg)

    ok, msg, sess = apple_bite.enter_session(ctx)
    assert ok and sess is not None, msg
    ok, msg, cutter = apple_bite.add_box_cutter(ctx)
    assert ok and cutter is not None, msg
    for _ in range(50):
        if live_sync._gpu_poll_timer() is None:
            break
        time.sleep(0.01)

    ok, msg, baked = apple_bite.apply_session(ctx)
    assert ok and baked, msg

    # Track async job submissions during resume_session (must be exactly 1, not 2!)
    submit_count = 0
    orig_submit_delta = apple_bite.submit_rust_session_async_delta

    def _counting_submit(*args, **kwargs):
        nonlocal submit_count
        submit_count += 1
        return orig_submit_delta(*args, **kwargs)

    apple_bite.submit_rust_session_async_delta = _counting_submit
    try:
        apple_bite.safe_select_objects(ctx, [baked[0]], active=baked[0])
        ok, msg, sess2 = apple_bite.resume_session(ctx, sess.session_id)
    finally:
        apple_bite.submit_rust_session_async_delta = orig_submit_delta

    assert ok and sess2 is not None, msg
    assert len(sess2.reedit_hidden_names) >= 500, f"Expected >=500 isolated objects, got {len(sess2.reedit_hidden_names)}"
    assert submit_count <= 1, f"Expected at most 1 async submit on resume_session, got {submit_count}"

    # Verify per-frame hot-path calls stay sub-millisecond even with 500+ reedit_hidden_names
    N = 100
    t0 = time.perf_counter()
    for _ in range(N):
        assert session.has_active_session(scene) is True
        cutter_gizmo.FDT_GGT_cutter_gear.poll(ctx)
        apple_bite.get_apply_preview_summary(scene)
    per_tick_ms = (time.perf_counter() - t0) * 1000.0 / N
    assert per_tick_ms < 2.0, f"Per-frame Re-edit hot path too slow: {per_tick_ms:.2f} ms/tick"

    # Verify O(N) load_session(scene) is also fast (< 2 ms)
    t0 = time.perf_counter()
    for _ in range(20):
        loaded = session.load_session(scene)
        assert loaded is not None
    load_ms = (time.perf_counter() - t0) * 1000.0 / 20
    assert load_ms < 2.0, f"load_session too slow with 500 hidden objects: {load_ms:.2f} ms"

    # Verify Exit restores all 500 background objects cleanly
    ok, msg = apple_bite.exit_session(ctx)
    assert ok, msg
    still_hidden = [o.name for o in bg_objs if o.hide_get()]
    assert not still_hidden, f"Expected all background objects restored, {len(still_hidden)} still hidden"


def test_25_unified_collection_hierarchy_and_ephemeral_active() -> None:
    """Verify _FDT_History + single FDT_Final_<Root> across Cut Further passes and ephemeral _FDT_Active cleanup."""
    _reset_scene()
    ctx = bpy.context
    wall = _make_box("Tower_A", location=(0, 0, 0), scale=(6, 0.5, 3))

    # Pass 1: Enter -> _FDT_Active exists, _FDT_History is excluded
    ok, msg, sess1 = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok and sess1 is not None, msg
    assert bpy.data.collections.get(session.ACTIVE_ROOT_NAME) is not None
    hist_root = bpy.data.collections.get(session.HISTORY_ROOT_NAME)
    assert hist_root is not None
    hist_lc = vault.find_layer_collection(ctx.view_layer, hist_root)
    assert hist_lc is not None and hist_lc.exclude is True

    ok, msg, _ = apple_bite.add_box_cutter(ctx, location=(-1.5, 0, 0), size=1.4, name="Pass1_Cut")
    assert ok, msg
    ok, msg, baked1 = apple_bite.apply_session(ctx)
    assert ok and len(baked1) == 2, msg

    # After Apply: _FDT_Active, Results, Pieces must be completely deleted!
    assert bpy.data.collections.get(session.ACTIVE_ROOT_NAME) is None, "_FDT_Active should be removed after Apply"
    assert bpy.data.collections.get(sess1.results_col_name) is None, "Results col should be deleted after Apply"
    assert bpy.data.collections.get(sess1.pieces_col_name) is None, "Pieces col should be deleted after Apply"

    # Only 2 top-level FDT collections: FDT_Final_<Root> and _FDT_History
    top_fdt = [c.name for c in ctx.scene.collection.children if "FDT" in c.name]
    assert set(top_fdt) == {f"FDT_Final_{sess1.session_id}", session.HISTORY_ROOT_NAME}, f"Unexpected top cols: {top_fdt}"

    # Pass 2 (Cut Further) on main cut piece
    main_cut = next(o for o in baked1 if o.name.endswith("_Cut"))
    ok, msg, sess2 = apple_bite.enter_session(ctx, target_objects=[main_cut])
    assert ok and sess2 is not None, msg
    assert sess2.root_session_id == sess1.session_id
    assert sess2.parent_session_id == sess1.session_id
    assert sess2.pass_index == 2
    assert sess2.final_col_name == sess1.final_col_name

    ok, msg, _ = apple_bite.add_box_cutter(ctx, location=(1.5, 0, 0), size=1.4, name="Pass2_Cut")
    assert ok, msg
    ok, msg, baked2 = apple_bite.apply_session(ctx)
    assert ok and len(baked2) == 2, msg

    # Still ONLY ONE FDT_Final_<Root> collection containing Pass 1's Piece + Pass 2's 2 pieces (= 3 total)!
    final_cols = [c.name for c in bpy.data.collections if c.name.startswith("FDT_Final_")]
    assert final_cols == [f"FDT_Final_{sess1.session_id}"], f"Expected single Final col, got {final_cols}"
    final_col = bpy.data.collections[final_cols[0]]
    assert len(final_col.objects) == 3, f"Expected 3 active pieces in shared Final, got {[o.name for o in final_col.objects]}"
    assert bpy.data.collections.get(session.ACTIVE_ROOT_NAME) is None

    # Verify Cut History tree & scene families browser
    tree = session.get_cut_history_tree(ctx.scene, sess2.session_id)
    assert tree["root_id"] == sess1.session_id
    assert [n["session_id"] for n in tree["nodes"]] == [sess1.session_id, sess2.session_id]
    assert tree["nodes"][1]["depth"] == 1 and tree["nodes"][1]["is_selected"] is True

    families = session.list_cut_families(ctx.scene)
    assert len(families) == 1 and families[0]["pass_count"] == 2 and families[0]["baked_count"] == 3


def test_26_undo_pass_step_back_and_earlier_reedit_rollback() -> None:
    """Verify stepping back 1 pass and safe earlier-pass Re-edit with descendant rollback."""
    _reset_scene()
    ctx = bpy.context
    wall = _make_box("StepBack_Wall", location=(0, 0, 0), scale=(8, 0.5, 3))

    # Pass 1 -> Pass 2 -> Pass 3
    ok, _, s1 = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok and s1 is not None
    apple_bite.add_box_cutter(ctx, location=(-2.5, 0, 0), size=1.2, name="Cut_P1")
    ok, _, b1 = apple_bite.apply_session(ctx)
    assert ok and len(b1) == 2

    cut1 = next(o for o in b1 if o.name.endswith("_Cut"))
    ok, _, s2 = apple_bite.enter_session(ctx, target_objects=[cut1])
    assert ok and s2 is not None
    apple_bite.add_box_cutter(ctx, location=(0.0, 0, 0), size=1.2, name="Cut_P2")
    ok, _, b2 = apple_bite.apply_session(ctx)
    assert ok and len(b2) == 2

    cut2 = next(o for o in b2 if o.name.endswith("_Cut"))
    ok, _, s3 = apple_bite.enter_session(ctx, target_objects=[cut2])
    assert ok and s3 is not None
    apple_bite.add_box_cutter(ctx, location=(2.5, 0, 0), size=1.2, name="Cut_P3")
    ok, _, b3 = apple_bite.apply_session(ctx)
    assert ok and len(b3) == 2

    final_col = bpy.data.collections[f"FDT_Final_{s1.session_id}"]
    assert len(final_col.objects) == 4  # Cut_P1 + Cut_P2 + Cut_P3 + Cut3

    # Step back Pass 3 only -> Cut2 returns to FDT_Final, leaving 3 pieces
    ok, msg, restored3 = apple_bite.undo_pass(ctx, s3.session_id)
    assert ok and len(restored3) == 1, msg
    assert restored3[0].name in final_col.objects
    assert len(final_col.objects) == 3
    assert session.load_stored_session_by_id(s3.session_id) is None
    assert session.load_stored_session_by_id(s2.session_id) is not None

    # Trying to Re-edit Pass 1 WITHOUT rollback_descendants must be safely blocked!
    ok, msg, res = apple_bite.resume_session(ctx, s1.session_id, rollback_descendants=False)
    assert not ok and res is None, "Expected Re-edit of Pass 1 to block while Pass 2 exists!"

    # Re-edit Pass 1 WITH rollback_descendants=True cleanly rolls back Pass 2 and opens Pass 1!
    ok, msg, res = apple_bite.resume_session(ctx, s1.session_id, rollback_descendants=True)
    assert ok and res is not None and res.session_id == s1.session_id, msg
    assert session.load_stored_session_by_id(s2.session_id) is None
    ok, msg, b1_re = apple_bite.apply_session(ctx)
    assert ok and len(b1_re) == 2, msg
    assert len(final_col.objects) == 2


def test_27_freeze_family_keeps_final_and_clears_history() -> None:
    """Verify Freeze removes _FDT_History backups & tags while preserving all baked Final meshes."""
    _reset_scene()
    ctx = bpy.context
    wall = _make_box("Freeze_Wall", location=(0, 0, 0), scale=(5, 0.5, 3))

    ok, _, s1 = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok and s1 is not None
    apple_bite.add_box_cutter(ctx, location=(0, 0, 0), size=1.4)
    ok, _, b1 = apple_bite.apply_session(ctx)
    assert ok and len(b1) == 2
    baked_names = {o.name for o in b1}

    ok, msg, kept = apple_bite.freeze_family(ctx, s1.session_id)
    assert ok and kept == 2, msg

    # History completely purged, Final intact and untagged
    assert bpy.data.collections.get(session.HISTORY_ROOT_NAME) is None
    assert session.load_stored_session_by_id(s1.session_id) is None
    final_col = bpy.data.collections.get(f"FDT_Final_{s1.session_id}")
    assert final_col is not None
    assert {o.name for o in final_col.objects} == baked_names
    for obj in final_col.objects:
        assert session.OBJ_SESSION_ID_PROP not in obj


def test_28_migrate_legacy_collections_to_new_structure() -> None:
    """Verify 1-click migration consolidates legacy FDT_Bite_* + scattered FDT_Final_* into _FDT_History + 1 Final."""
    _reset_scene()
    ctx = bpy.context
    import json

    # Synthesize a 2-pass legacy setup (FDT_Bite_OldBldg + FDT_Final_OldBldg -> FDT_Bite_OldBldg_A + FDT_Final_OldBldg_A)
    orig = _make_box("OldBldg", location=(0, 0, 0), scale=(4, 0.5, 3))
    bite1 = vault.get_or_create_collection("FDT_Bite_OldBldg", parent=ctx.scene.collection)
    v1 = vault.create_vault_collection(ctx.view_layer, "OldBldg", parent_col=bite1)
    c1_col = vault.get_or_create_collection("FDT_Cutters_OldBldg", parent=bite1)
    r1_col = vault.get_or_create_collection("FDT_Results_OldBldg", parent=bite1)
    p1_col = vault.get_or_create_collection("FDT_Pieces_OldBldg", parent=bite1)
    vault.store_originals_in_vault(ctx.view_layer, v1, [orig])
    c1 = _make_box("Cutter_Old_A", location=(-1, 0, 0), scale=(1, 1, 1))
    c1["fdt_is_cutter"] = True
    c1["fdt_cutter_zone"] = "A"
    vault.move_object_to_collection(c1, c1_col)

    fin1 = vault.get_or_create_collection("FDT_Final_OldBldg", parent=ctx.scene.collection)
    p1_cut = _make_box("OldBldg_Cut", location=(1, 0, 0), scale=(2, 0.5, 3))
    p1_cut[session.OBJ_SESSION_ID_PROP] = "OldBldg"
    vault.move_object_to_collection(p1_cut, fin1)
    p1_zoneA = _make_box("OldBldg_FDST_ID-A", location=(-1, 0, 0), scale=(1, 0.5, 3))
    p1_zoneA[session.OBJ_SESSION_ID_PROP] = "OldBldg"

    s1 = session.AppleBiteSession(
        session_id="OldBldg",
        root_col_name=bite1.name,
        vault_col_name=v1.name,
        cutters_col_name=c1_col.name,
        results_col_name=r1_col.name,
        pieces_col_name=p1_col.name,
        final_col_name=fin1.name,
        target_names=[orig.name],
        cutters=[session.CutterEntry(name=c1.name, color=session.legacy_zone_to_color("A"))],
    )
    bite1[session.SESSION_COL_META_PROP] = json.dumps(s1.to_dict())

    # Legacy Pass 2 (Cut Further on p1_zoneA)
    bite2 = vault.get_or_create_collection("FDT_Bite_OldBldg_A", parent=ctx.scene.collection)
    v2 = vault.create_vault_collection(ctx.view_layer, "OldBldg_A", parent_col=bite2)
    c2_col = vault.get_or_create_collection("FDT_Cutters_OldBldg_A", parent=bite2)
    r2_col = vault.get_or_create_collection("FDT_Results_OldBldg_A", parent=bite2)
    p2_col = vault.get_or_create_collection("FDT_Pieces_OldBldg_A", parent=bite2)
    vault.store_originals_in_vault(ctx.view_layer, v2, [p1_zoneA])
    c2 = _make_box("Cutter_Old_B", location=(-1, 0, 0.5), scale=(0.5, 1, 1))
    c2["fdt_is_cutter"] = True
    c2["fdt_cutter_zone"] = "B"
    vault.move_object_to_collection(c2, c2_col)

    fin2 = vault.get_or_create_collection("FDT_Final_OldBldg_A", parent=ctx.scene.collection)
    p2_b = _make_box("OldBldg_FDST_ID-B", location=(-1, 0, 0.5), scale=(0.5, 0.5, 1))
    p2_b[session.OBJ_SESSION_ID_PROP] = "OldBldg_A"
    vault.move_object_to_collection(p2_b, fin2)

    s2 = session.AppleBiteSession(
        session_id="OldBldg_A",
        root_col_name=bite2.name,
        vault_col_name=v2.name,
        cutters_col_name=c2_col.name,
        results_col_name=r2_col.name,
        pieces_col_name=p2_col.name,
        final_col_name=fin2.name,
        target_names=[p1_zoneA.name],
        cutters=[session.CutterEntry(name=c2.name, color=session.legacy_zone_to_color("B"))],
    )
    bite2[session.SESSION_COL_META_PROP] = json.dumps(s2.to_dict())

    assert session.has_legacy_sessions(ctx.scene) is True

    # Run 1-click migration!
    ok, msg, count = apple_bite.migrate_legacy_sessions(ctx)
    assert ok and count == 2, msg
    assert session.has_legacy_sessions(ctx.scene) is False
    assert bpy.data.collections.get("FDT_Bite_OldBldg") is None
    assert bpy.data.collections.get("FDT_Bite_OldBldg_A") is None
    assert bpy.data.collections.get("FDT_Final_OldBldg_A") is None
    assert bpy.data.collections.get("FDT_Results_OldBldg") is None
    assert bpy.data.collections.get("FDT_Pieces_OldBldg_A") is None

    # All active baked pieces consolidated into FDT_Final_OldBldg
    unified_final = bpy.data.collections.get("FDT_Final_OldBldg")
    assert unified_final is not None
    assert {o.name for o in unified_final.objects} == {"OldBldg_Cut", "OldBldg_FDST_ID-B"}

    # Step back Pass 2 works seamlessly on migrated history!
    ok, msg, restored = apple_bite.undo_pass(ctx, "OldBldg_A")
    assert ok and len(restored) == 1 and restored[0].name == "OldBldg_FDST_ID-A", msg
    assert {o.name for o in unified_final.objects} == {"OldBldg_Cut", "OldBldg_FDST_ID-A"}


def test_29_apply_dissolves_cut_triangulation_and_preserves_untouched_quads() -> None:
    """Verify Apple Bite Apply & Cap Fill keep clean planar faces without excess CDT triangulation."""
    from mathutils import Matrix
    from FullDestruc_Tool.core import cap_fill
    from FullDestruc_Tool.core.geonodes import ORIG_ATTR_NAME

    _reset_scene()
    ctx = bpy.context

    # 1. Direct BMesh unit check for _dissolve_cut_triangulation_in_bmesh:
    #    - 4-tri flat cut cap with interior Steiner vertex -> merges into 1 clean quad
    #    - 2-tri cut-touched orig wall next to 1 untouched orig quad -> merges the 2 tris into 1 quad,
    #      leaving the untouched neighbor quad completely separate!
    #    - 2 non-coplanar (rough) cut cap triangles -> NOT merged
    bm = bmesh.new()
    orig_layer = bm.faces.layers.float.new(ORIG_ATTR_NAME)

    # Cut cap (z = 0, x in [0, 1], y in [0, 1]) split into 4 triangles around center Steiner vertex
    c0 = bm.verts.new((0.0, 0.0, 0.0))
    c1 = bm.verts.new((1.0, 0.0, 0.0))
    c2 = bm.verts.new((1.0, 1.0, 0.0))
    c3 = bm.verts.new((0.0, 1.0, 0.0))
    cc = bm.verts.new((0.5, 0.5, 0.0))
    for tri in ((c0, c1, cc), (c1, c2, cc), (c2, c3, cc), (c3, c0, cc)):
        f = bm.faces.new(tri)
        f[orig_layer] = 0.0

    # Cut-touched original face (y = 0 wall, x in [0, 1], z in [-1, 0]) split into 2 triangles
    w0 = bm.verts.new((0.0, 0.0, -1.0))
    w1 = bm.verts.new((1.0, 0.0, -1.0))
    for tri in ((w0, w1, c1), (w0, c1, c0)):
        f = bm.faces.new(tri)
        f[orig_layer] = 1.0

    # Untouched coplanar original quad directly below (y = 0 wall, x in [0, 1], z in [-2, -1])
    u0 = bm.verts.new((0.0, 0.0, -2.0))
    u1 = bm.verts.new((1.0, 0.0, -2.0))
    f_untouched = bm.faces.new((u0, u1, w1, w0))
    f_untouched[orig_layer] = 1.0

    # Non-coplanar (rough/angled) cut cap pair (separate island, tilted 30 deg)
    r0 = bm.verts.new((5.0, 0.0, 0.0))
    r1 = bm.verts.new((6.0, 0.0, 0.0))
    r2 = bm.verts.new((5.5, 1.0, 0.0))
    r3 = bm.verts.new((6.5, 1.0, 0.5))
    f_r0 = bm.faces.new((r0, r1, r2))
    f_r0[orig_layer] = 0.0
    f_r1 = bm.faces.new((r1, r3, r2))
    f_r1[orig_layer] = 0.0

    apple_bite._dissolve_cut_triangulation_in_bmesh(bm, orig_layer, None, [])

    cut_faces = [f for f in bm.faces if f[orig_layer] < 0.5]
    orig_faces = [f for f in bm.faces if f[orig_layer] >= 0.5]
    # Cut faces: 1 merged flat quad + 2 non-coplanar rough triangles = 3 faces (was 6!)
    assert len(cut_faces) == 3, f"Expected 3 cut faces (1 merged quad + 2 rough tris), got {len(cut_faces)}"
    assert any(len(f.verts) == 4 for f in cut_faces), "Flat 4-tri cut cap should merge into a clean 4-gon!"
    # Orig faces: 1 merged cut-touched quad + 1 untouched neighbor quad = 2 quads (never merged together!)
    assert len(orig_faces) == 2, f"Expected 2 orig quads (cut-touched + untouched), got {len(orig_faces)}"
    assert all(len(f.verts) == 4 for f in orig_faces), (
        f"Expected both orig faces to be quads, got {[len(f.verts) for f in orig_faces]}"
    )
    bm.free()

    # 2. Direct BMesh unit check for cap_fill._triangulate_and_create_cap_faces:
    #    6-vertex planar loop must produce 1 clean 6-gon instead of 4 triangles.
    bm_cap = bmesh.new()
    cap_orig = bm_cap.faces.layers.float.new(ORIG_ATTR_NAME)
    hex_pts = [
        (0.0, 0.0, 0.0),
        (1.0, 0.0, 0.0),
        (1.5, 0.5, 0.0),
        (1.0, 1.0, 0.0),
        (0.0, 1.0, 0.0),
        (-0.5, 0.5, 0.0),
    ]
    hex_verts = [bm_cap.verts.new(p) for p in hex_pts]
    n_created = cap_fill._triangulate_and_create_cap_faces(
        bm=bm_cap,
        cycle=hex_verts,
        desired_normal=Vector((0.0, 0.0, 1.0)),
        u_axis=Vector((1.0, 0.0, 0.0)),
        v_axis=Vector((0.0, 1.0, 0.0)),
        origin=Vector((0.0, 0.0, 0.0)),
        cut_mat_slot=0,
        orig_layer=cap_orig,
        nrm_layer=None,
        uv_layers=[],
        matrix_world=Matrix.Identity(4),
        uv_scale=0.5,
    )
    assert n_created == 1 and len(bm_cap.faces) == 1 and len(bm_cap.faces[0].verts) == 6, (
        f"Expected 1 clean 6-gon cap face, got n_created={n_created}, faces={len(bm_cap.faces)}"
    )
    bm_cap.free()

    # 3. End-to-end Apple Bite Apply on a clean box: cut piece should be a clean 6-face box (not 12+ tris)
    wall = _make_box("CleanBox_Test", location=(0, 0, 0), scale=(4, 2, 2))
    ok, msg, _sess = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok, f"Enter failed: {msg}"
    ok, msg, _cutter = apple_bite.add_box_cutter(ctx, location=(1.5, 0, 0), size=1.5, name="CleanSlice")
    assert ok, f"Add cutter failed: {msg}"
    ok, msg, baked = apple_bite.apply_session(ctx, keep_result=True, keep_pieces=True)
    assert ok and len(baked) >= 2, f"Apply failed: {msg}"

    piece = next((o for o in baked if o.name == "CleanSlice"), None)
    assert piece is not None
    assert len(piece.data.polygons) == 6, (
        f"Clean planar box slice should dissolve to 6 clean faces, got {len(piece.data.polygons)}"
    )
    fs_attr = piece.data.attributes.get("freestyle_edge")
    assert fs_attr is not None, "freestyle_edge missing after triangulation dissolve!"


def test_30_edit_source_mode_topology_and_apply() -> None:
    """Non-destructive Edit Source mode reveals Vault, locks Cutters, and Apply bakes the NEW topology."""
    from FullDestruc_Tool.core import rust_bridge
    from FullDestruc_Tool.ui import viewport_hud

    _reset_scene()
    ctx = bpy.context
    scene = ctx.scene

    # 4m x 2m x 2m box (X in [-2, 2], Z in [-1, 1])
    wall = _make_box("EditSrc_Wall", location=(0, 0, 0), scale=(4, 2, 2))
    ok, msg, sess = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok and sess is not None, msg
    ok, msg, cutter = apple_bite.add_box_cutter(ctx, location=(1.5, 0, 0), size=1.4, name="Cut_A")
    assert ok and cutter is not None, msg

    # 1. Enter Edit Source mode
    ok, msg = apple_bite.enter_edit_source_mode(ctx)
    assert ok, msg
    sess_now = session.load_session(scene)
    assert sess_now is not None and sess_now.editing_source is True
    assert cutter.hide_select is True, "Cutter should be non-selectable while editing source"
    cols = sess_now.get_collections()
    active_root = bpy.data.collections.get(session.ACTIVE_ROOT_NAME)
    assert active_root is not None and cols["vault"].name in active_root.children
    assert cols["results"].hide_viewport is True
    # Viewport Dock resolves to APPLE_EDIT_SOURCE
    dock_mode, _dock_state = viewport_hud._resolve_dock_mode(ctx)
    assert dock_mode == "APPLE_EDIT_SOURCE", f"Expected APPLE_EDIT_SOURCE dock mode, got {dock_mode}"

    # 2. Edit source topology: extrude top face up by +3.0m (max Z jumps from 1.0 -> 4.0)
    if ctx.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bm = bmesh.new()
    bm.from_mesh(wall.data)
    top_faces = [f for f in bm.faces if f.normal.z > 0.5]
    assert top_faces, "Expected top face on wall"
    ret = bmesh.ops.extrude_face_region(bm, geom=top_faces)
    extruded_verts = [g for g in ret["geom"] if isinstance(g, bmesh.types.BMVert)]
    bmesh.ops.translate(bm, verts=extruded_verts, vec=(0.0, 0.0, 3.0))
    bm.to_mesh(wall.data)
    bm.free()
    wall.data.update()
    assert len(wall.data.vertices) == 12, f"Expected 12 verts after extrude, got {len(wall.data.vertices)}"

    # 3. Exit Edit Source -> Vault parked back under Pass, Cutter selectable again
    ok, msg = apple_bite.exit_edit_source_mode(ctx, rebuild=True)
    assert ok, msg
    sess_after = session.load_session(scene)
    assert sess_after is not None and sess_after.editing_source is False
    assert cutter.hide_select is False, "Cutter selectability must be restored"
    assert cols["vault"].name in cols["root"].children

    # 4. Apply -> Baked Main mesh MUST have the extruded top (max world Z ~ 4.0, NOT old 1.0!)
    ok, msg, baked = apple_bite.apply_session(ctx, keep_result=True, keep_pieces=True)
    assert ok and len(baked) >= 2, msg
    main_obj = next((o for o in baked if o.name.endswith("_Cut")), None)
    assert main_obj is not None
    max_z = max((main_obj.matrix_world @ v.co).z for v in main_obj.data.vertices)
    assert max_z > 3.5, f"Expected baked mesh to preserve extruded topology (max_z > 3.5), got {max_z:.3f}"
    assert rust_bridge.compute_mesh_fingerprint(main_obj, include_pointer=False)


def test_31_apply_directly_from_edit_source_and_manual_vault_edit() -> None:
    """Apply directly from Edit Source auto-commits; manual Vault vertex-move updates both RUST & EXACT."""
    for solver in ("RUST", "EXACT"):
        _reset_scene()
        ctx = bpy.context
        scene = ctx.scene
        scene.fdt_settings.boolean_solver = solver

        wall = _make_box(f"DirectSrc_{solver}", location=(0, 0, 0), scale=(4, 2, 2))
        ok, msg, _sess = apple_bite.enter_session(ctx, target_objects=[wall])
        assert ok, msg
        ok, msg, _cutter = apple_bite.add_box_cutter(ctx, location=(1.5, 0, 0), size=1.2, name="Cut_B")
        assert ok, msg

        # Enter Edit Source, shift vertices (SAME vert & poly count!) -> Apply directly without Back to Cut
        ok, msg = apple_bite.enter_edit_source_mode(ctx)
        assert ok, msg
        if ctx.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        for v in wall.data.vertices:
            if v.co.z > 0.0:
                v.co.z += 2.5
        wall.data.update()

        ok, msg, baked = apple_bite.apply_session(ctx, keep_result=True, keep_pieces=True)
        assert ok and len(baked) >= 2, f"[{solver}] Apply directly from Edit Source failed: {msg}"
        main_obj = next((o for o in baked if o.name.endswith("_Cut")), None)
        assert main_obj is not None
        max_z = max((main_obj.matrix_world @ v.co).z for v in main_obj.data.vertices)
        assert max_z > 3.0, f"[{solver}] Direct Apply lost same-count vertex edit (max_z={max_z:.3f})"

        # Manual Vault edit (same vert/poly count) on Re-edit -> Apply must ALSO pick up new geometry!
        sid = session.find_session_id_for_object(main_obj)
        assert sid is not None
        ok, msg, sess2 = apple_bite.resume_session(ctx, sid)
        assert ok and sess2 is not None, msg
        orig = sess2.get_target_objects()[0]
        for v in orig.data.vertices:
            if v.co.z > 0.0:
                v.co.z += 2.0
        orig.data.update()

        ok, msg, baked2 = apple_bite.apply_session(ctx, keep_result=True, keep_pieces=True)
        assert ok and len(baked2) >= 2, f"[{solver}] Apply after manual Vault edit failed: {msg}"
        main2 = next((o for o in baked2 if o.name.endswith("_Cut")), None)
        assert main2 is not None
        max_z2 = max((main2.matrix_world @ v.co).z for v in main2.data.vertices)
        assert max_z2 > 5.0, f"[{solver}] Manual Vault edit was ignored on Apply (max_z={max_z2:.3f})"


def test_32_pause_zero_cutters_auto_sync_and_final_edit_guard() -> None:
    """0-cutter Pause auto-syncs FDT_Res_* edits to Vault; editing FDT_Final_* triggers Poka-Yoke detection."""
    _reset_scene()
    ctx = bpy.context
    scene = ctx.scene

    # Part A: Pause with 0 cutters -> edit FDT_Res_* -> Resume -> auto-synced into Vault!
    wall = _make_box("ZeroCut_Wall", location=(0, 0, 0), scale=(4, 2, 2))
    ok, msg, sess = apple_bite.enter_session(ctx, target_objects=[wall])
    assert ok and sess is not None, msg
    sid = sess.session_id

    ok, msg = apple_bite.exit_session(ctx)
    assert ok, msg

    res_col = bpy.data.collections.get(sess.results_col_name)
    assert res_col is not None and len(res_col.objects) == 1
    res_obj = list(res_col.objects)[0]
    for v in res_obj.data.vertices:
        if v.co.z > 0.0:
            v.co.z += 3.0
    res_obj.data.update()

    stored = session.load_stored_session_by_id(sid)
    assert stored is not None and apple_bite.can_auto_sync_res_edits(stored)
    assert res_obj.name in apple_bite.detect_external_mesh_edits(stored)

    ok, msg, resumed = apple_bite.resume_session(ctx, sid)
    assert ok and resumed is not None, msg
    orig = resumed.get_target_objects()[0]
    orig_max_z = max((orig.matrix_world @ v.co).z for v in orig.data.vertices)
    assert orig_max_z > 3.5, f"Expected 0-cutter FDT_Res_* edit synced to Vault, got max_z={orig_max_z:.3f}"

    # Part B: Add cutter -> Apply -> edit FDT_Final_* -> detect_external_mesh_edits flags it!
    ok, msg, _cutter = apple_bite.add_box_cutter(ctx, location=(1.5, 0, 0), size=1.4, name="Cut_Guard")
    assert ok, msg
    ok, msg, baked = apple_bite.apply_session(ctx, keep_result=True, keep_pieces=True)
    assert ok and len(baked) >= 2, msg
    main_final = next((o for o in baked if o.name.endswith("_Cut")), None)
    assert main_final is not None

    stored_after = session.load_stored_session_by_id(sid)
    assert stored_after is not None
    assert apple_bite.detect_external_mesh_edits(stored_after) == [], "Freshly baked mesh should not be flagged"

    # Simulate user editing topology on baked Final piece
    main_final.data.vertices[0].co.x -= 0.75
    main_final.data.update()
    edited_list = apple_bite.detect_external_mesh_edits(stored_after)
    assert main_final.name in edited_list, f"Expected {main_final.name} flagged by Poka-Yoke guard, got {edited_list}"
    assert not apple_bite.can_auto_sync_res_edits(stored_after)


ALL_TESTS = [
    test_1_enter_exit_cancel_lifecycle,
    test_2_multi_object_cutting_and_cutter_naming,
    test_3_apply_with_excluded_vault_and_blender52_attributes,
    test_4_protected_vault_shield,
    test_5_registration_reload_and_pyside_check,
    test_6_smart_step1_detection,
    test_7_cutter_spawns_at_building_center_with_brush_color,
    test_8_cutter_list_mute_rename_color_delete,
    test_9_reedit_after_apply_overwrites_final_cleanly,
    test_10_panel_draw_renders_apply_button_without_errors,
    test_11_cut_further_on_already_applied_mesh,
    test_12_adjacent_box_cutter_overlap_no_sliver,
    test_13_cutter_gear_gizmo_and_wheel_menu,
    test_14_custom_radial_wheel_hit_test_and_geometry,
    test_15_wheel_name_color_slice_hit_test,
    test_16_view_mode_wheel_hit_tests,
    test_17_per_cutter_rough_cut_independence,
    test_18_per_cutter_free_naming_and_outliner_f2_reconcile,
    test_19_reedit_and_pause_name_round_trip,
    test_20_edge_band_inward_rough_cut,
    test_21_painting_active_color_and_baked_object_color,
    test_22_piece_only_filter_and_legacy_zone_fallback,
    test_23_next_box_spawns_cube_and_duplicate_cutter,
    test_24_reedit_performance_no_quadratic_lag_and_single_submit,
    test_25_unified_collection_hierarchy_and_ephemeral_active,
    test_26_undo_pass_step_back_and_earlier_reedit_rollback,
    test_27_freeze_family_keeps_final_and_clears_history,
    test_28_migrate_legacy_collections_to_new_structure,
    test_29_apply_dissolves_cut_triangulation_and_preserves_untouched_quads,
    test_30_edit_source_mode_topology_and_apply,
    test_31_apply_directly_from_edit_source_and_manual_vault_edit,
    test_32_pause_zero_cutters_auto_sync_and_final_edit_guard,
]
