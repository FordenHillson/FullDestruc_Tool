"""Minimal, Single-Screen Guided N-Panel with Popovers & Colored Icons (Blender 5.2+)."""

from __future__ import annotations

import bpy

from ..core import apple_bite, rust_bridge
from ..core.session import load_session_readonly, normalize_rgba
from ..ops import apple_bite_ops
from ..ops.material_picker import draw_cut_material_row
from . import icons
from .panel_batch import draw_batch as draw_batch_section
from .panel_damage import draw_damage as draw_damage_section
from .panel_rebar import draw as draw_rebar_section
from .panel_fracture import draw_fracture as draw_fracture_section
from .panel_tools import draw_brick as draw_brick_section
from .panel_tools import draw_cleanup as draw_cleanup_section
from .panel_tools import draw_naming as draw_naming_section


# Zen UV-style left tool rail: (tool_id, custom_icon_name, blender_fallback_icon)
_TOOL_TABS: tuple[tuple[str, str, str], ...] = (
    ("APPLE_BITE", "tool_apple_bite", "MOD_BOOLEAN"),
    ("FRACTURE", "", "MOD_EXPLODE"),
    ("DAMAGE", "tool_damage", "MOD_DECIM"),
    ("BRICK", "", "MOD_BUILD"),
    ("REBAR", "tool_rebar", "MOD_CURVE"),
    ("NAMING", "rename_pen", "SORTALPHA"),
    ("CLEANUP", "tool_cleanup", "BRUSH_DATA"),
    ("BATCH", "", "EXPORT"),
)


_CUTTER_LIST_SYNC_PENDING = False


def _deferred_sync_cutter_list() -> float | None:
    global _CUTTER_LIST_SYNC_PENDING
    _CUTTER_LIST_SYNC_PENDING = False
    scene = getattr(getattr(bpy, "context", None), "scene", None)
    if scene is not None:
        from ..props import sync_cutter_layer_items

        sync_cutter_layer_items(scene)
    wm = getattr(getattr(bpy, "context", None), "window_manager", None)
    if wm is not None:
        for win in wm.windows:
            screen = getattr(win, "screen", None)
            if screen is None:
                continue
            for area in screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
    return None


def _schedule_cutter_list_sync() -> None:
    """Defer syncing CollectionProperty outside Panel.draw() (e.g. legacy .blend files)."""
    global _CUTTER_LIST_SYNC_PENDING
    if _CUTTER_LIST_SYNC_PENDING:
        return
    _CUTTER_LIST_SYNC_PENDING = True
    try:
        bpy.app.timers.register(_deferred_sync_cutter_list, first_interval=0.0)
    except Exception:
        _CUTTER_LIST_SYNC_PENDING = False


@bpy.app.handlers.persistent
def _on_cutter_list_handler(_dummy=None) -> None:
    scene = getattr(getattr(bpy, "context", None), "scene", None)
    if scene is not None:
        from ..props import sync_cutter_layer_items

        sync_cutter_layer_items(scene)


def _draw_rough_sliders(layout: bpy.types.UILayout, context: bpy.types.Context, settings, session) -> None:
    """Shared Rough Cut Edge tuning block (used inside FDT_PT_popover_rough)."""
    target_cutter, target_is_rough = apple_bite.get_active_rough_cutter(context, session)
    cr = getattr(target_cutter, "fdt_rough", None) if target_cutter is not None else None
    if cr is not None:
        status = "" if target_is_rough else " (OFF)"
        layout.label(text=f"{target_cutter.name}{status}", **icons.icon_kw("rough_edge", "MOD_DISPLACE"))
        layout.prop(cr, "inward_depth", text="Inward Depth", slider=True)
        layout.prop(cr, "jaggedness", text="Jaggedness", slider=True)
        layout.prop(cr, "noise_scale", text="Noise Scale")
        layout.prop(cr, "detail", text="Detail (1-3)")
        layout.prop(cr, "seed", text="Seed")
    else:
        layout.label(text="Default (New Cutters)", **icons.icon_kw("rough_edge", "MOD_DISPLACE"))
        layout.prop(settings, "rough_inward_ratio", text="Inward Depth", slider=True)
        layout.prop(settings, "rough_jaggedness", text="Jaggedness", slider=True)
        layout.prop(settings, "rough_scale", text="Noise Scale")
        layout.prop(settings, "rough_subdiv", text="Detail (1-3)")
        layout.prop(settings, "rough_seed", text="Seed")


# ---------------------------------------------------------------------------
# Compact Popover Panels (keep N-Panel single-screen & clutter-free)
# ---------------------------------------------------------------------------


class FDT_PT_popover_settings(bpy.types.Panel):
    """Engine, GPU Fast Drag, Viewport Dock toggle & utility launchers."""

    bl_label = "Engine & Settings"
    bl_idname = "FDT_PT_popover_settings"
    bl_space_type = "VIEW_3D"
    bl_region_type = "HEADER"
    bl_ui_units_x = 13

    def draw(self, context):
        layout = self.layout
        settings = context.scene.fdt_settings

        layout.label(text="Boolean Engine", **icons.icon_kw("settings_gear", "PREFERENCES"))
        layout.prop(settings, "boolean_solver", text="")
        if settings.boolean_solver == "RUST":
            if rust_bridge.is_available():
                layout.prop(settings, "gpu_fast_drag", text="GPU Fast Drag (60+ FPS)", icon="SHADING_RENDERED")
                if settings.gpu_fast_drag:
                    row_imp = layout.row(align=True)
                    row_imp.label(text="Imposter:")
                    row_imp.prop(settings, "imposter_drag_mode", text="")
                layout.label(text="Rust v2.3: Delta + Imposter Ready", **icons.icon_kw("apply_green", "CHECKMARK"))
            else:
                layout.label(text="Rust DLL missing — Blender Exact", icon="ERROR")

        layout.separator()
        layout.prop(settings, "show_viewport_dock", text="3D Viewport Dock")
        layout.prop(settings, "cutter_size", text="Default Box Size (m)")

        layout.separator()
        row = layout.row(align=True)
        row.operator("fdt.quick_popup", text="Quick Tune", icon="PREFERENCES")
        row.operator("fdt.open_debug_window", text="Debug", icon="SYSTEM")


class FDT_PT_popover_palette(bpy.types.Panel):
    """Painting Color Picker + 8 Quick Color Swatches for active/new cutters."""

    bl_label = "Color Palette"
    bl_idname = "FDT_PT_popover_palette"
    bl_space_type = "VIEW_3D"
    bl_region_type = "HEADER"
    bl_ui_units_x = 12

    def draw(self, context):
        layout = self.layout
        settings = context.scene.fdt_settings

        layout.label(text="Painting Color", **icons.icon_kw("zones_grid", "COLOR"))
        layout.prop(settings, "selected_cutter_color", text="")

        layout.separator()
        layout.label(text="Quick Swatches")
        grid = layout.grid_flow(row_major=True, columns=4, even_columns=True, align=True)
        for label, rgba in apple_bite.COLOR_PALETTE:
            op = grid.operator(
                "fdt.applebite_pick_palette_color",
                text=label[:6],
                **icons.get_color_dot_icon_kw(rgba),
            )
            op.color = rgba


class FDT_PT_popover_rough(bpy.types.Panel):
    """Rough Cut Edge toggle & fracture parameter sliders."""

    bl_label = "Rough Edge"
    bl_idname = "FDT_PT_popover_rough"
    bl_space_type = "VIEW_3D"
    bl_region_type = "HEADER"
    bl_ui_units_x = 13

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        settings = scene.fdt_settings
        session = load_session_readonly(scene)

        layout.prop(settings, "enable_rough", text="Rough Cut Edge (All)")
        layout.separator()
        _draw_rough_sliders(layout, context, settings, session)


class FDT_PT_popover_output(bpy.types.Panel):
    """UV Texel, Output Keep flags, Cap Fill & Object Rename."""

    bl_label = "Output & UV"
    bl_idname = "FDT_PT_popover_output"
    bl_space_type = "VIEW_3D"
    bl_region_type = "HEADER"
    bl_ui_units_x = 13

    def draw(self, context):
        layout = self.layout
        settings = context.scene.fdt_settings

        layout.label(text="Cut UV Scale", **icons.icon_kw("output_box", "UV"))
        row_uv = layout.row(align=True)
        row_uv.prop(settings, "texel_per_meter", text="Texel")
        row_uv.prop(settings, "texture_size", text="Size")

        layout.separator()
        layout.label(text="Apply Output")
        row_keep = layout.row(align=True)
        row_keep.prop(settings, "apply_keep_result", text="Main Mesh", toggle=True)
        row_keep.prop(settings, "apply_keep_pieces", text="Cut Pieces", toggle=True)

        layout.prop(settings, "apply_auto_fill_caps", text="Auto-Fill Cut Gaps", **icons.icon_kw("fill_cap", "FACESEL"))
        layout.prop(settings, "apply_clean_debris_shell", text="Clean Debris Shell", icon="MOD_SOLIDIFY")
        if bool(getattr(settings, "apply_clean_debris_shell", True)):
            row_mrg = layout.row(align=True)
            row_mrg.prop(settings, "apply_debris_merge_distance", text="Merge Dist")

        layout.separator()
        tools_row = layout.row(align=True)
        tools_row.operator("fdt.applebite_fill_cut_caps", text="Fill Cap", **icons.icon_kw("fill_cap", "FACESEL"))
        tools_row.operator("fdt.applebite_clean_debris_shell", text="Clean Debris", icon="MOD_SOLIDIFY")


# ---------------------------------------------------------------------------
# Scrollable Cutter Layers UIList & Tool Switcher
# ---------------------------------------------------------------------------


class FDT_UL_cutter_layers(bpy.types.UIList):
    """Compact scrollable Cutter Layers list with inline Zone, Rough & Mute controls."""

    bl_idname = "FDT_UL_cutter_layers"

    def draw_item(
        self,
        context,
        layout,
        data,
        item,
        icon,
        active_data,
        active_propname,
        index=0,
    ):
        if self.layout_type in {"DEFAULT", "COMPACT"}:
            row = layout.row(align=True)

            c_col = row.row(align=True)
            c_col.ui_units_x = 1.25
            op_c = c_col.operator(
                "fdt.cutter_name_color_popup",
                text="",
                emboss=False,
                **icons.get_color_dot_icon_kw(item.color),
            )
            op_c.cutter_name = item.name

            lbl_col = row.row(align=True)
            lbl_col.active = not bool(item.muted)
            lbl_col.prop(item, "name", text="", emboss=False)

            act = row.row(align=True)
            op_rough = act.operator(
                "fdt.applebite_toggle_rough",
                text="",
                depress=bool(item.rough),
                emboss=bool(item.rough),
                **(icons.icon_kw("rough_edge", "MOD_DISPLACE") if item.rough else {"icon": "MOD_DISPLACE"}),
            )
            op_rough.cutter_name = item.name

            op_mute = act.operator(
                "fdt.applebite_toggle_mute",
                text="",
                icon="HIDE_ON" if item.muted else "HIDE_OFF",
                depress=bool(item.muted),
                emboss=bool(item.muted),
            )
            op_mute.cutter_name = item.name
        elif self.layout_type == "GRID":
            layout.alignment = "CENTER"
            layout.label(text=item.name)


class FDT_OT_set_active_tool(bpy.types.Operator):
    bl_idname = "fdt.set_active_tool"
    bl_label = "Select Tool"
    bl_description = "Pick the tool whose details show on the right — e.g. Apple Bite to cut surfaces, or Rebar to add bars"
    bl_options = {"REGISTER"}

    tool: bpy.props.EnumProperty(
        name="Tool",
        items=[
            ("APPLE_BITE", "Apple Bite", "Cut & Zones"),
            ("FRACTURE", "Fracture", "Cell Fracture + Roughness + Physics"),
            ("DAMAGE", "Damage", "Game-Ready Concrete Damage"),
            ("BRICK", "Brick", "Brick Generator"),
            ("REBAR", "Rebar", "Concrete Rebars"),
            ("NAMING", "Naming", "Set Name ID / Validate Name / Merge / Type View"),
            ("CLEANUP", "Cleanup", "Cleanup tools"),
            ("BATCH", "Batch", "Batch pipeline S1-S9, Prep, Game MAT & Presets"),
        ],
        default="APPLE_BITE",
    )

    def execute(self, context):
        settings = getattr(context.scene, "fdt_settings", None)
        if settings is not None:
            settings.ui_active_tool = self.tool
        for window in context.window_manager.windows:
            for area in window.screen.areas:
                area.tag_redraw()
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Main Minimal N-Panel
# ---------------------------------------------------------------------------


def _draw_cut_history(
    layout: bpy.types.UILayout,
    context: bpy.types.Context,
    settings,
    info: dict,
    show_applied_tools: bool,
) -> None:
    scene = context.scene
    show_hist = bool(getattr(settings, "ui_show_cut_history", True))

    if show_applied_tools and info.get("session_id"):
        tree = apple_bite.get_cut_history_tree(scene, info["session_id"])
        nodes = tree.get("nodes") or []
        root_id = tree.get("root_id") or info["session_id"]

        hbox = layout.box()
        hdr = hbox.row(align=True)
        hdr.alignment = "LEFT"
        hdr.prop(
            settings,
            "ui_show_cut_history",
            text=f"Cut History · {root_id[:16]} ({len(nodes)})",
            icon="TRIA_DOWN" if show_hist else "TRIA_RIGHT",
            emboss=False,
        )
        if show_hist:
            col_tree = hbox.column(align=True)
            for node in nodes:
                is_sel = bool(node["is_selected"])
                sp = col_tree.split(factor=0.76, align=True)

                left = sp.row(align=True)
                left.alignment = "LEFT"
                left.active = is_sel or int(node.get("baked_count", 0)) > 0
                lbl = f"{node.get('tree_prefix', '')}{node.get('display_label', node['label'])}"
                op_sel = left.operator(
                    "fdt.applebite_select_pass",
                    text=lbl,
                    icon="RADIOBUT_ON" if is_sel else "NONE",
                    depress=is_sel,
                    emboss=is_sel,
                )
                op_sel.session_id = node["session_id"]

                right = sp.row(align=True)
                right.alignment = "RIGHT"
                op_edit = right.operator(
                    "fdt.applebite_reedit",
                    text="",
                    **icons.icon_kw("rename_pen", "GREASEPENCIL"),
                )
                op_edit.session_id = node["session_id"]

                op_undo = right.operator(
                    "fdt.applebite_undo_pass",
                    text="",
                    icon="LOOP_BACK",
                )
                op_undo.session_id = node["session_id"]

            hbox.separator(factor=0.35)
            foot = hbox.row(align=True)
            op_frz = foot.operator(
                "fdt.applebite_freeze_history",
                text="Freeze",
                icon="FREEZE",
            )
            op_frz.session_id = root_id

            sub_rst = foot.row(align=True)
            sub_rst.alert = True
            op_rst = sub_rst.operator(
                "fdt.applebite_reset_original",
                text="Reset",
                **icons.icon_kw("trash_red", "TRASH"),
            )
            op_rst.session_id = info["session_id"]
        return

    # Nothing cut selected: show compact browser of all cut buildings in the scene
    families = apple_bite.list_cut_families(scene)
    if not families:
        return
    hbox = layout.box()
    hdr = hbox.row(align=True)
    hdr.alignment = "LEFT"
    hdr.prop(
        settings,
        "ui_show_cut_history",
        text=f"Cut History ({len(families)})",
        icon="TRIA_DOWN" if show_hist else "TRIA_RIGHT",
        emboss=False,
    )
    if show_hist:
        col_fam = hbox.column(align=True)
        for fam in families:
            row = col_fam.row(align=True)
            op_sel = row.operator(
                "fdt.applebite_focus_family",
                text=f"{fam['root_id'][:14]} · {fam['pass_count']}p ({fam['baked_count']})",
                icon="OUTLINER_COLLECTION",
            )
            op_sel.root_session_id = fam["root_id"]

            op_frz = row.operator(
                "fdt.applebite_freeze_history",
                text="",
                icon="FREEZE",
            )
            op_frz.session_id = fam["root_id"]

            sub_rst = row.row(align=True)
            sub_rst.alert = True
            op_rst = sub_rst.operator(
                "fdt.applebite_reset_original",
                text="",
                **icons.icon_kw("trash_red", "TRASH"),
            )
            op_rst.session_id = fam["root_id"]


class FDT_PT_main_panel(bpy.types.Panel):
    bl_label = "FullDestruc"
    bl_idname = "FDT_PT_main_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "FullDestruc"

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        settings = scene.fdt_settings
        session = load_session_readonly(scene)

        # Zen UV-style left vertical tool rail with tight fixed width (zero wasted gutter)
        body = layout.row(align=False)
        rail = body.column(align=True)
        rail.ui_units_x = 1.35
        detail = body.column(align=False)

        for tool_id, custom_ico, fallback_ico in _TOOL_TABS:
            btn_row = rail.row(align=True)
            btn_row.scale_y = 1.25
            op = btn_row.operator(
                "fdt.set_active_tool",
                text="",
                depress=(settings.ui_active_tool == tool_id),
                **icons.icon_kw(custom_ico, fallback_ico),
            )
            op.tool = tool_id

        active = settings.ui_active_tool
        if active not in {tab[0] for tab in _TOOL_TABS}:
            active = "APPLE_BITE"
        if active == "APPLE_BITE":
            # Slim 2-icon header: Title + status | [❐ Window] [⚙ Engine/Settings]
            hdr = detail.row(align=True)
            if session is not None:
                valid_count = len(session.get_valid_cutters(include_muted=True))
                hdr.label(text=f"Apple Bite · {valid_count}", **icons.icon_kw("tool_apple_bite", "MOD_BOOLEAN"))
            else:
                hdr.label(text="Apple Bite", **icons.icon_kw("tool_apple_bite", "MOD_BOOLEAN"))
            hdr.operator("fdt.open_qt_window", text="", **icons.icon_kw("window_qt", "WINDOW"))
            hdr.popover(
                panel=FDT_PT_popover_settings.bl_idname,
                text="",
                **icons.icon_kw("settings_gear", "PREFERENCES"),
            )

            box_dst = detail.box()
            if session is None:
                self._draw_step1_idle(box_dst, context)
            else:
                self._draw_step2_and_step3_active(box_dst, context, settings, session)

        elif active == "REBAR":
            hdr = detail.row(align=True)
            hdr.label(text="Concrete Rebars", **icons.icon_kw("tool_rebar", "MOD_CURVE"))
            hdr.operator("fdt.open_qt_window", text="", **icons.icon_kw("window_qt", "WINDOW"))
            draw_rebar_section(detail, context, force_open=True)

        elif active == "FRACTURE":
            hdr = detail.row(align=True)
            hdr.label(text="Fracture", icon="MOD_EXPLODE")
            draw_fracture_section(detail, context)

        elif active == "DAMAGE":
            hdr = detail.row(align=True)
            hdr.label(text="Concrete Damage", **icons.icon_kw("tool_damage", "MOD_DECIM"))
            draw_damage_section(detail, context)

        elif active == "BRICK":
            hdr = detail.row(align=True)
            hdr.label(text="Brick Generator", icon="MOD_BUILD")
            draw_brick_section(detail, context)

        elif active == "NAMING":
            hdr = detail.row(align=True)
            hdr.label(text="Naming & Validate", **icons.icon_kw("rename_pen", "SORTALPHA"))
            draw_naming_section(detail, context)

        elif active == "CLEANUP":
            hdr = detail.row(align=True)
            hdr.label(text="Cleanup", **icons.icon_kw("tool_cleanup", "BRUSH_DATA"))
            draw_cleanup_section(detail, context)

        elif active == "BATCH":
            hdr = detail.row(align=True)
            hdr.label(text="Batch Pipeline", icon="EXPORT")
            draw_batch_section(detail, context)

    def _draw_step1_idle(self, layout: bpy.types.UILayout, context: bpy.types.Context) -> None:
        info = apple_bite.detect_step1_action(context)
        mode = info["mode"]

        # Concise 1-line contextual status
        if mode == "NONE":
            layout.label(text="Select a mesh to start", icon="INFO")
        elif mode == "START":
            names = ", ".join(o.name for o in info["targets"][:2])
            if len(info["targets"]) > 2:
                names += f" +{len(info['targets']) - 2}"
            layout.label(text=f"Ready · {names}", **icons.icon_kw("apply_green", "CHECKMARK"))
        elif mode == "REEDIT":
            layout.label(text=f"Paused · {info['session_id']}", **icons.icon_kw("reedit_cyan", "LOOP_BACK"))
        elif mode == "BOTH":
            layout.label(text=f"Baked · {info['session_id']}", **icons.icon_kw("reedit_cyan", "LOOP_BACK"))

        # Primary / Round-trip Actions
        if mode == "BOTH" and info["session_id"]:
            # Clearly distinguish Re-edit (cyan) vs Cut Further (amber) to prevent accidental nested cuts
            pair = layout.row(align=True)
            pair.scale_y = 1.45
            op_re = pair.operator(
                "fdt.applebite_reedit",
                text="Re-edit Cut",
                **icons.icon_kw("reedit_cyan", "LOOP_BACK"),
            )
            op_re.session_id = info["session_id"]
            pair.operator(
                "fdt.applebite_smart_start",
                text="Cut Further",
                **icons.icon_kw("start_orange", "MOD_BOOLEAN"),
            )
        else:
            row = layout.row()
            row.scale_y = 1.5
            row.enabled = mode != "NONE"
            btn_ico = (
                icons.icon_kw("reedit_cyan", "LOOP_BACK")
                if mode == "REEDIT"
                else icons.icon_kw("start_orange", "MOD_BOOLEAN")
            )
            btn_txt = "Resume Cut" if mode == "REEDIT" else ("Start Cut" if mode == "START" else "Select Mesh")
            row.operator("fdt.applebite_smart_start", text=btn_txt, **btn_ico)

        # Destructive Reset & Cut History (Selected Piece Tree or Scene Building Browser)
        settings = context.scene.fdt_settings
        show_applied_tools = mode in ("BOTH", "REEDIT") and bool(info["session_id"])

        if apple_bite.has_legacy_sessions(context.scene):
            mig_row = layout.row(align=True)
            mig_row.operator(
                "fdt.applebite_migrate_legacy",
                text="Organize Old Cuts",
                icon="FILE_REFRESH",
            )

        _draw_cut_history(layout, context, settings, info, show_applied_tools)

        # Compact Post-Cut Tools
        active_obj = context.active_object
        has_mesh = (active_obj is not None and active_obj.type == "MESH") or any(
            o.type == "MESH" for o in context.selected_objects
        )
        if show_applied_tools or has_mesh:
            draw_cut_material_row(layout, settings, text="")
            tools = layout.row(align=True)
            if show_applied_tools:
                sub_am = tools.row(align=True)
                sub_am.enabled = settings.cut_material is not None
                sub_am.operator("fdt.applebite_assign_cut_material", text="Apply Mat", icon="BRUSH_DATA")
            if has_mesh:
                fill_lbl = "Fill Cap" if context.mode != "EDIT_MESH" else "Fill Sel"
                tools.operator(
                    "fdt.applebite_fill_cut_caps",
                    text=fill_lbl,
                    **icons.icon_kw("fill_cap", "FACESEL"),
                )
                if context.mode == "OBJECT":
                    clean_row = layout.row(align=True)
                    clean_row.operator(
                        "fdt.applebite_clean_debris_shell",
                        text="Clean Debris",
                        icon="MOD_SOLIDIFY",
                    )
                    sub_md = clean_row.row(align=True)
                    sub_md.scale_x = 0.72
                    sub_md.prop(settings, "apply_debris_merge_distance", text="")

    def _draw_step2_and_step3_active(
        self,
        layout: bpy.types.UILayout,
        context: bpy.types.Context,
        settings,
        session,
    ) -> None:
        # Count ONLY valid existing cutters (handles manual X-key deletes cleanly)
        valid_all = session.get_valid_cutters(include_muted=True)
        valid_active = session.get_valid_cutters(include_muted=False)
        total_c = len(valid_all)
        active_c = len(valid_active)

        # Focused Non-destructive Edit Source Mode UI
        if getattr(session, "editing_source", False):
            src_box = layout.box()
            src_box.label(text="Editing Source Mesh", icon="EDITMODE_HLT")
            src_box.label(text="Edit original topology, then return to Cut Mode.", icon="INFO")

            row_back = layout.row()
            row_back.scale_y = 1.6
            row_back.operator(
                "fdt.applebite_toggle_edit_source",
                text="Back to Cut (Update Cuts)",
                depress=True,
                icon="LOOP_BACK",
            )

            has_output = bool(settings.apply_keep_result or settings.apply_keep_pieces)
            if has_output and active_c > 0:
                row_apply = layout.row()
                row_apply.scale_y = 1.35
                cut_word = "Cut" if active_c == 1 else "Cuts"
                row_apply.operator(
                    "fdt.applebite_apply",
                    text=f"APPLY · {active_c} {cut_word}",
                    **icons.icon_kw("apply_green", "CHECKMARK"),
                )

            row_end = layout.row(align=True)
            row_end.operator("fdt.applebite_exit", text="Pause", **icons.icon_kw("pause_slate", "PAUSE"))
            row_end.operator("fdt.applebite_cancel", text="Cancel", **icons.icon_kw("cancel_red", "LOOP_BACK"))
            return

        # 1. Clean 1-Row Name & Painting Color Strip: [Color Picker] [Selected Cutter Name] [Palette Popover]
        active_cutter = apple_bite.get_active_session_cutter(context, session)
        c_row = layout.row(align=True)
        c_sw = c_row.row(align=True)
        c_sw.ui_units_x = 1.6
        c_sw.prop(settings, "selected_cutter_color", text="")
        if active_cutter is not None:
            c_row.prop(settings, "selected_cutter_name", text="")
        else:
            name_hint = c_row.row(align=True)
            name_hint.enabled = False
            name_hint.label(text="Brush Color", icon="BRUSH_DATA")
        c_row.popover(
            panel=FDT_PT_popover_palette.bl_idname,
            text="",
            **icons.icon_kw("zones_grid", "COLOR"),
        )

        # 2. Compact 2x2 Add Cutters Grid
        add_r1 = layout.row(align=True)
        add_r1.scale_y = 1.25
        add_r1.operator("fdt.applebite_add_box", text="+ Box", **icons.icon_kw("add_box", "MESH_CUBE"))
        add_r1.operator("fdt.applebite_draw_cutter", text="Draw", **icons.icon_kw("draw_pen", "GREASEPENCIL"))

        add_r2 = layout.row(align=True)
        is_placing = bool(apple_bite_ops._interactive_active)
        add_r2.operator(
            "fdt.applebite_interactive",
            text="Stop Click" if is_placing else "Click Place",
            depress=is_placing,
            **icons.icon_kw("click_place", "CURSOR"),
        )
        add_r2.operator("fdt.applebite_add_mesh", text="+ Mesh", **icons.icon_kw("use_mesh", "MOD_SOLIDIFY"))

        # Phase A: 0 valid cutters -> keep ultra-clean & guide next step
        if total_c == 0:
            layout.separator(factor=0.6)
            layout.label(text="Add a box or draw a cut in 3D View", icon="INFO")
            row_src = layout.row(align=True)
            row_src.operator("fdt.applebite_toggle_edit_source", text="Edit Source Mesh", icon="EDITMODE_HLT")
            row_end = layout.row(align=True)
            row_end.operator("fdt.applebite_exit", text="Pause", **icons.icon_kw("pause_slate", "PAUSE"))
            row_end.operator("fdt.applebite_cancel", text="Cancel", **icons.icon_kw("cancel_red", "LOOP_BACK"))
            return

        # Phase B: >= 1 valid cutter
        layout.separator(factor=0.4)

        # 3. View Mode + Quick Grid / Rough Strip
        row_view = layout.row(align=True)
        row_view.prop(settings, "preview_display_mode", expand=True)

        row_quick = layout.row(align=True)
        row_quick.prop(
            settings,
            "show_zone_grid",
            text="Grid",
            toggle=True,
            **icons.icon_kw("zone_grid", "MESH_GRID"),
        )
        if settings.show_zone_grid:
            sub_sz = row_quick.row(align=True)
            sub_sz.scale_x = 0.65
            sub_sz.prop(settings, "zone_grid_size", text="")
        row_quick.prop(
            settings,
            "enable_rough",
            text="Rough",
            toggle=True,
            **icons.icon_kw("rough_edge", "MOD_DISPLACE"),
        )
        row_quick.popover(
            panel=FDT_PT_popover_rough.bl_idname,
            text="",
            **icons.icon_kw("settings_gear", "PREFERENCES"),
        )

        # 4. 1-Row Cut Material + Eyedropper + Output Popover
        mat_row = draw_cut_material_row(layout, settings, text="")
        mat_row.popover(
            panel=FDT_PT_popover_output.bl_idname,
            text="",
            **icons.icon_kw("output_box", "PREFERENCES"),
        )

        # 5. Collapsible Cutter Layers (Collapsed by default for 1-screen fit)
        show_layers = bool(getattr(settings, "ui_show_cutter_layers", False))
        list_box = layout.box()
        hdr = list_box.row(align=True)
        hdr.prop(
            settings,
            "ui_show_cutter_layers",
            text=f"Layers ({total_c})",
            icon="TRIA_DOWN" if show_layers else "TRIA_RIGHT",
            emboss=False,
        )
        if show_layers:
            items = getattr(settings, "cutter_layer_items", None)
            if items is not None:
                cur_sig = [
                    (it.name, it.cid, tuple(round(float(x), 3) for x in it.color), bool(it.muted), bool(it.rough))
                    for it in items
                ]
                want_sig = [
                    (c.name, c.cid, tuple(round(float(x), 3) for x in normalize_rgba(c.color)), bool(c.muted), bool(c.rough))
                    for c in session.cutters
                ]
                if cur_sig != want_sig:
                    _schedule_cutter_list_sync()

            list_row = list_box.row(align=True)
            if hasattr(list_row, "template_list"):
                list_row.template_list(
                    "FDT_UL_cutter_layers",
                    "",
                    settings,
                    "cutter_layer_items",
                    settings,
                    "cutter_layer_index",
                    rows=min(5, max(2, len(session.cutters))),
                    maxrows=8,
                )

            all_count = len(session.cutters)
            active_idx = int(getattr(settings, "cutter_layer_index", 0))
            if active_idx < 0 or active_idx >= all_count:
                active_obj = context.active_object
                active_idx = next(
                    (i for i, c in enumerate(session.cutters) if active_obj is not None and c.name == active_obj.name),
                    0,
                )
            sel_entry = session.cutters[active_idx] if 0 <= active_idx < all_count else None

            side = list_row.column(align=True)
            col_up = side.row(align=True)
            col_up.enabled = sel_entry is not None and active_idx > 0
            op_up = col_up.operator("fdt.applebite_move_cutter", text="", icon="TRIA_UP")
            if sel_entry is not None:
                op_up.cutter_name = sel_entry.name
            op_up.direction = "UP"

            col_dn = side.row(align=True)
            col_dn.enabled = sel_entry is not None and active_idx < (all_count - 1)
            op_dn = col_dn.operator("fdt.applebite_move_cutter", text="", icon="TRIA_DOWN")
            if sel_entry is not None:
                op_dn.cutter_name = sel_entry.name
            op_dn.direction = "DOWN"

            col_del = side.row(align=True)
            col_del.enabled = sel_entry is not None
            op_del = col_del.operator("fdt.applebite_delete_cutter", text="", **icons.icon_kw("trash_red", "X"))
            if sel_entry is not None:
                op_del.cutter_name = sel_entry.name

        # 6. Hero APPLY Section with Round-3 Safety Guards
        has_output = bool(settings.apply_keep_result or settings.apply_keep_pieces)
        can_apply = has_output and active_c > 0

        if not has_output:
            warn_row = layout.row()
            warn_row.alert = True
            warn_row.label(text="Output: None (enable in Output)", **icons.icon_kw("mat_alert_red", "ERROR"))
        elif active_c == 0:
            layout.label(text="All cutters muted — unmute to apply", icon="INFO")
        else:
            summary = apple_bite.get_apply_preview_summary(context.scene)
            piece_word = "Piece" if summary["piece_count"] == 1 else "Pieces"
            layout.label(
                text=f"Main {summary['main_count']} · {summary['piece_count']} {piece_word}",
                icon="OUTLINER_COLLECTION",
            )

        row_apply = layout.row()
        row_apply.scale_y = 1.7
        row_apply.enabled = can_apply
        cut_word = "Cut" if active_c == 1 else "Cuts"
        apply_label = f"APPLY · {active_c} {cut_word}" if active_c > 0 else "APPLY"
        row_apply.operator(
            "fdt.applebite_apply",
            text=apply_label,
            depress=can_apply,
            **icons.icon_kw("apply_green", "CHECKMARK"),
        )

        # 7. Subtle Footer: Edit Source | Pause | Cancel
        row_src = layout.row(align=True)
        row_src.operator("fdt.applebite_toggle_edit_source", text="Edit Source Mesh", icon="EDITMODE_HLT")
        row_end = layout.row(align=True)
        row_end.operator("fdt.applebite_exit", text="Pause", **icons.icon_kw("pause_slate", "PAUSE"))
        row_end.operator("fdt.applebite_cancel", text="Cancel", **icons.icon_kw("cancel_red", "LOOP_BACK"))


CLASSES = (
    FDT_PT_popover_settings,
    FDT_PT_popover_palette,
    FDT_PT_popover_rough,
    FDT_PT_popover_output,
    FDT_OT_set_active_tool,
    FDT_UL_cutter_layers,
    FDT_PT_main_panel,
)

_HANDLER_ATTRS = ("load_post", "undo_post", "redo_post")


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    if handlers is not None:
        for attr in _HANDLER_ATTRS:
            hlist = getattr(handlers, attr, None)
            if hlist is not None and _on_cutter_list_handler not in hlist:
                hlist.append(_on_cutter_list_handler)


def unregister():
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    if handlers is not None:
        for attr in _HANDLER_ATTRS:
            hlist = getattr(handlers, attr, None)
            if hlist is not None and _on_cutter_list_handler in hlist:
                hlist.remove(_on_cutter_list_handler)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
