"""N-Panel detail views for the Naming / Cleanup / Batch rail tabs.

Pure draw helpers called from ``panel_n.FDT_PT_main_panel``; all buttons call
operators from ``ops/tools_ops.py``.
"""

from __future__ import annotations

import bpy

from ..core import batch, batch_integrations, cleanup
from . import icons


def _section(layout, owner, prop: str, title: str, icon: str):
    """Collapsible header row; returns a box when open, else ``None``."""
    row = layout.row(align=True)
    is_open = bool(getattr(owner, prop))
    row.prop(owner, prop, text=title, icon="TRIA_DOWN" if is_open else "TRIA_RIGHT", emboss=False)
    row.label(text="", icon=icon)
    if not is_open:
        return None
    return layout.box()


def _report(layout, text: str) -> None:
    if text:
        layout.label(text=text, icon="INFO")


def _scope_row(layout, owner) -> None:
    row = layout.row(align=True)
    row.prop(owner, "scope", expand=True)


# ---------------------------------------------------------------------------
# Naming
# ---------------------------------------------------------------------------


def draw_naming(layout: bpy.types.UILayout, context: bpy.types.Context) -> None:
    scene = context.scene
    opts = getattr(scene, "fdt_naming", None)
    view = getattr(scene, "fdt_type_view", None)
    if opts is None or view is None:
        layout.label(text="Naming settings not registered", icon="ERROR")
        return

    box = _section(layout, opts, "ui_set", "Set Name ID", "SORTALPHA")
    if box is not None:
        col = box.column(align=True)
        col.prop(opts, "zone_pick", text="Registry")
        row = col.row(align=True)
        row.prop(opts, "id_text", text="ID")
        row.prop(opts, "vis_text", text="VIS")
        col.prop(opts, "set_lod", text="LOD")
        row = box.row(align=True)
        row.scale_y = 1.2
        row.operator("fdt.set_name_id", text="Set", icon="CHECKMARK").action = "SET"
        row.operator("fdt.set_name_id", text="ID").action = "ID_ONLY"
        row.operator("fdt.set_name_id", text="VIS").action = "VIS_ONLY"
        row.operator("fdt.set_name_id", text="LOD").action = "LOD_ONLY"
        row.operator("fdt.set_name_id", text="", icon="X").action = "CLEAR_VIS"
        obj = context.active_object
        if obj is not None:
            hint = box.row()
            hint.enabled = False
            hint.label(text=f"{obj.name}  ({len(obj.name)}/63)")

    box = _section(layout, opts, "ui_validate", "Validate Name", "CHECKMARK")
    if box is not None:
        _scope_row(box, opts)
        col = box.column(align=True)
        col.prop(opts, "use_fix_socket")
        row = col.row(align=True)
        row.prop(opts, "use_rename_base")
        sub = row.row(align=True)
        sub.enabled = opts.use_rename_base
        sub.prop(opts, "base_name", text="")
        row = col.row(align=True)
        row.prop(opts, "use_lod_suffix")
        sub = row.row(align=True)
        sub.enabled = opts.use_lod_suffix
        sub.prop(opts, "validate_lod", text="")
        col.prop(opts, "use_delete_no_polygon")
        col.prop(opts, "use_clean_duplicate")
        col.prop(opts, "use_merge")
        run = box.row()
        run.scale_y = 1.3
        run.operator("fdt.validate_name", text="Validate Name", **icons.icon_kw("apply_green", "CHECKMARK"))

    box = _section(layout, opts, "ui_merge", "Merge Same Condition", "AUTOMERGE_ON")
    if box is not None:
        _scope_row(box, opts)
        box.prop(opts, "merge_prefix", text="Prefix")
        box.operator("fdt.merge_same_condition", text="Apply Merge", icon="AUTOMERGE_ON")

    box = _section(layout, opts, "ui_view", "Type View", "HIDE_OFF")
    if box is not None:
        draw_type_view(box, view)

    _report(layout, opts.last_report)


def draw_type_view(layout, view) -> None:
    head = layout.row(align=True)
    head.prop(view, "enabled", text="Filter ON" if view.enabled else "Filter OFF", toggle=True,
              icon="HIDE_OFF" if view.enabled else "HIDE_ON")
    head.operator("fdt.type_view_refresh", text="", icon="FILE_REFRESH")
    body = layout.column(align=True)
    body.enabled = view.enabled

    row = body.row(align=True)
    row.prop(view, "use_lods", text="LOD", toggle=True)
    sub = row.row(align=True)
    sub.enabled = view.use_lods
    for i in range(8):
        sub.prop(view, "lods", index=i, text=str(i), toggle=True)

    row = body.row(align=True)
    row.prop(view, "use_colliders", text="Collider", toggle=True)
    sub = row.row(align=True)
    sub.enabled = view.use_colliders
    sub.prop(view, "collider_collision", toggle=True)
    sub.prop(view, "collider_fire", toggle=True)
    sub.prop(view, "collider_view", toggle=True)

    row = body.row(align=True)
    row.prop(view, "use_other", text="Other", toggle=True)
    sub = row.row(align=True)
    sub.enabled = view.use_other
    sub.prop(view, "other_socket", toggle=True)
    sub.prop(view, "other_occ", toggle=True)

    row = body.row(align=True)
    row.prop(view, "use_light", text="Light", toggle=True)
    sub = row.row(align=True)
    sub.enabled = view.use_light
    for attr in ("light_bsp", "light_prt", "light_prtvol", "light_boxvol", "light_vl"):
        sub.prop(view, attr, toggle=True)

    row = body.row(align=True)
    row.prop(view, "use_zones", text="Zone", toggle=True)
    if not view.zones:
        row.label(text="Press ⟳ to scan ID tokens")
    else:
        grid = body.grid_flow(columns=4, align=True)
        grid.enabled = view.use_zones
        for item in view.zones:
            cell = grid.row(align=True)
            cell.prop(item, "visible", text=item.token, toggle=True)
            cell.operator("fdt.type_view_zone_solo", text="", icon="SOLO_ON").token = item.token


# ---------------------------------------------------------------------------
# Cleanup
# ---------------------------------------------------------------------------


def draw_cleanup(layout: bpy.types.UILayout, context: bpy.types.Context) -> None:
    opts = getattr(context.scene, "fdt_cleanup", None)
    if opts is None:
        layout.label(text="Cleanup settings not registered", icon="ERROR")
        return

    _scope_row(layout, opts)
    if opts.scope == "SUFFIX":
        layout.prop(opts, "suffix", text="Suffix")
    n = len(cleanup.resolve_scope_objects(context, opts.scope, suffix=opts.suffix))
    hint = layout.row()
    hint.enabled = False
    hint.label(text=f"{n} mesh(es) in scope")

    box = _section(layout, opts, "ui_texture", "Find Texture", "TEXTURE")
    if box is not None:
        addon = context.preferences.addons.get(__package__.rsplit(".", 1)[0])
        prefs = getattr(addon, "preferences", None) if addon else None
        if prefs is not None:
            box.prop(prefs, "svn_texture_path", text="SVN")
        row = box.row(align=True)
        row.operator("fdt.find_texture", text="Relink Missing", icon="FILE_REFRESH")
        row.operator("fdt.find_texture", text="", icon="FILE_REFRESH").rebuild_index = True

    box = _section(layout, opts, "ui_delete", "Delete by Material", "TRASH")
    if box is not None:
        box.prop(opts, "delete_material", text="Mat")
        box.prop(opts, "delete_match_numbered")
        box.operator("fdt.delete_faces_by_material", text="Delete Faces & Slot", **icons.icon_kw("trash_red", "X"))

    box = _section(layout, opts, "ui_replace", "Replace Material", "NODE_MATERIAL")
    if box is not None:
        box.prop(opts, "replace_source", text="Old")
        box.prop(opts, "replace_target", text="New")
        row = box.row(align=True)
        row.prop(opts, "replace_match_numbered", toggle=True)
        row.prop(opts, "replace_merge_slots", toggle=True)
        box.operator("fdt.replace_material", text="Replace", icon="FILE_REFRESH")

    box = _section(layout, opts, "ui_fix", "Fix Mat Slots", "MATERIAL")
    if box is not None:
        box.prop(opts, "fix_fallback", text="Fallback")
        box.operator("fdt.fix_material_slots", text="Fix Broken Slots", **icons.icon_kw("mat_alert_red", "MATERIAL"))

    box = _section(layout, opts, "ui_checklist", "Cleanup Checklist", "BRUSH_DATA")
    if box is not None:
        col = box.column(align=True)
        for attr in ("unify_uv_sets", "remove_duplicated_materials", "merge_duplicate_slots",
                     "remove_vertex_color", "add_weighted_normal", "remove_extra_lods"):
            col.prop(opts, attr)
        box.operator("fdt.cleanup_checklist", text="Run Cleanup", **icons.icon_kw("tool_cleanup", "BRUSH_DATA"))

    _report(layout, opts.last_report)


# ---------------------------------------------------------------------------
# Batch
# ---------------------------------------------------------------------------


_STATUS_ICON = {"SUCCESS": "CHECKMARK", "SKIPPED": "REMOVE", "WARNING": "INFO", "FAILED": "ERROR"}


def _step_header(col, opts, sub, show_attr: str, label: str) -> None:
    """[Expand] [Enable toggle] — collapsing and enabling are independent."""
    row = col.row(align=True)
    is_open = bool(getattr(opts, show_attr))
    row.prop(opts, show_attr, text="", icon="TRIA_DOWN" if is_open else "TRIA_RIGHT", emboss=True)
    row.prop(sub, "enabled", text=label, toggle=True)


def _enum_search_button(layout, target: str, current: str, placeholder: str) -> None:
    text = current if current else placeholder
    op = layout.operator("fdt.batch_enum_search", text=text, icon="VIEWZOOM")
    op.target = target


def _draw_essential_inputs(layout, opts) -> None:
    """The few fields the user must fill in, shown per enabled step."""
    box = layout.box()
    box.label(text="Essential Inputs", icon="SETTINGS")
    col = box.column(align=True)
    has_any = False

    def _row(label: str, alert: bool = False):
        s = col.split(factor=0.35, align=True)
        s.label(text=label)
        r = s.row(align=True)
        r.alert = alert
        return r

    if opts.fix_name.enabled:
        _row("Name Preset").prop(opts.fix_name, "preset", text="")
        if opts.fix_name.preset == "FDST":
            _row("Input Name", alert=not opts.fix_name.input_name.strip()).prop(
                opts.fix_name, "input_name", text="")
        has_any = True

    if opts.gen_convex.enabled:
        if opts.gen_convex.use_gamemat:
            _enum_search_button(_row("GAMEMAT"), "CONVEX_GAMEMAT",
                                opts.gen_convex.gamemat, "Search GameMat...")
            has_any = True
        if opts.gen_convex.use_layer_preset:
            _enum_search_button(_row("Layer Preset"), "CONVEX_LAYER",
                                opts.gen_convex.layer_preset, "Search Layer Preset...")
            has_any = True

    if opts.simplygon.enabled:
        _row("LOD Count").prop(opts.simplygon, "lod_count", text="")
        has_any = True

    if opts.bake_mlod.enabled:
        if opts.bake_mlod.use_custom_name:
            _row("MLOD Name").prop(opts.bake_mlod, "custom_name", text="")
            has_any = True
        if opts.bake_mlod.use_custom_bake_path:
            _row("Bake Folder", alert=not opts.bake_mlod.custom_bake_path.strip()).prop(
                opts.bake_mlod, "custom_bake_path", text="")
            has_any = True

    if opts.ebt_export.enabled:
        _row("Export Folder", alert=not opts.ebt_export.export_path.strip()).prop(
            opts.ebt_export, "export_path", text="")
        has_any = True

    if not has_any:
        col.label(text="No inputs required", icon="INFO")


def _draw_pre_gamemat(layout, opts) -> None:
    box = layout.box()
    box.label(text="Pre-GameMat", icon="MATERIAL")
    row = box.row(align=True)
    _enum_search_button(row, "PRE_GAMEMAT", opts.pre_gamemat, "Search GameMat...")
    row.operator("fdt.batch_pre_gamemat_apply", text="Set", icon="CHECKMARK")
    if opts.pre_gamemat_list:
        box.separator(factor=0.3)
        for entry in opts.pre_gamemat_list:
            names = [n.strip() for n in entry.object_names.split(",") if n.strip()]
            row_e = box.row(align=True)
            row_e.label(text=f"{entry.gamemat}  [{len(names)}]", icon="MATERIAL")
            op_sel = row_e.operator("fdt.batch_pre_gamemat_select", text="", icon="RESTRICT_SELECT_OFF")
            op_sel.gamemat = entry.gamemat
            op_clr = row_e.operator("fdt.batch_pre_gamemat_clear", text="", icon="X")
            op_clr.gamemat = entry.gamemat


def _draw_preflight_strip(layout, context, opts) -> bool:
    """Draw the pre-flight checks; return True when a blocking error is present."""
    results = batch_integrations.run_all(context, opts)
    blocked = batch_integrations.has_blocking_errors(results)
    box = layout.box()
    head = box.row(align=True)
    head.label(text="Pre-flight", icon="FILTER")
    head.operator("fdt.batch_preflight", text="Refresh", icon="FILE_REFRESH")
    for res in results.values():
        row = box.row(align=True)
        if res["passed"]:
            row.label(text=res["label"], icon="CHECKMARK")
        else:
            icon = "ERROR" if res["level"] == "ERROR" else "INFO"
            row.alert = res["level"] == "ERROR"
            row.label(text=res["label"], icon=icon)
            if res["message"]:
                msg = box.row()
                msg.enabled = False
                msg.label(text=res["message"])
    return blocked


def _draw_batch_advanced(layout, context, opts) -> None:
    col = layout.column(align=True)

    # S1 Clean Scene
    _step_header(col, opts, opts.clean_scene, "show_step_clean_scene", "S1  Clean Scene")
    if opts.show_step_clean_scene:
        c = col.box().column(align=True)
        c.scale_y = 0.85
        c.prop(opts.clean_scene, "visible_all")
        c.prop(opts.clean_scene, "remove_small")
        if opts.clean_scene.remove_small:
            c.prop(opts.clean_scene, "min_size", text="Min (m)")
        c.prop(opts.clean_scene, "remove_empty")
        c.prop(opts.clean_scene, "remove_unused_slots")
        c.prop(opts.clean_scene, "purge_data")
        row_uv = c.row(align=True)
        row_uv.prop(opts.clean_scene, "clean_uv", text="Keep First N Only")
        if opts.clean_scene.clean_uv:
            row_uv.prop(opts.clean_scene, "uv_keep_count", text="N")

    # S2 Fix Name
    _step_header(col, opts, opts.fix_name, "show_step_fix_name", "S2  Fix Name")
    if opts.show_step_fix_name:
        c = col.box().column(align=True)
        c.scale_y = 0.85
        c.prop(opts.fix_name, "preset")
        c.prop(opts.fix_name, "input_name")

    # S3 Fix Geometry
    _step_header(col, opts, opts.fix_geometry, "show_step_fix_geometry", "S3  Fix Geometry")
    if opts.show_step_fix_geometry:
        c = col.box().column(align=True)
        c.scale_y = 0.85
        c.prop(opts.fix_geometry, "reveal_hidden")
        c.prop(opts.fix_geometry, "apply_transforms")
        row_mbd = c.row(align=True)
        row_mbd.prop(opts.fix_geometry, "merge_by_distance")
        if opts.fix_geometry.merge_by_distance:
            row_mbd.prop(opts.fix_geometry, "merge_distance", text="Dist")
        c.prop(opts.fix_geometry, "delete_loose")
        row_ld = c.row(align=True)
        row_ld.prop(opts.fix_geometry, "limited_dissolve")
        if opts.fix_geometry.limited_dissolve:
            row_ld.prop(opts.fix_geometry, "dissolve_angle", text="Angle")
        c.prop(opts.fix_geometry, "triangulate")
        c.prop(opts.fix_geometry, "remove_vcol")
        c.prop(opts.fix_geometry, "reset_vectors")
        row_as = c.row(align=True)
        row_as.prop(opts.fix_geometry, "auto_smooth")
        if opts.fix_geometry.auto_smooth:
            row_as.prop(opts.fix_geometry, "auto_smooth_angle", text="Angle")
        c.prop(opts.fix_geometry, "weighted_normal")
        c.prop(opts.fix_geometry, "apply_modifiers")

    # Fix Mat Slots (FullDestruc extra)
    _step_header(col, opts, opts.fix_mat_slots, "show_step_fix_mat_slots", "Fix Mat Slots")
    if opts.show_step_fix_mat_slots:
        c = col.box().column(align=True)
        c.scale_y = 0.85
        c.prop(opts.fix_mat_slots, "fallback_material", text="Fallback")

    # Find Texture (FullDestruc extra)
    _step_header(col, opts, opts.find_texture, "show_step_find_texture", "Find Texture")
    if opts.show_step_find_texture:
        fbox = col.box()
        addon = context.preferences.addons.get(__package__.rsplit(".", 1)[0])
        prefs = getattr(addon, "preferences", None) if addon else None
        if prefs is not None:
            fbox.prop(prefs, "svn_texture_path", text="SVN")
        hint = fbox.row()
        hint.enabled = False
        hint.label(text="Missing textures are searched in the SVN Texture Folder (Preferences)")

    # Cleanup Checklist (FullDestruc extra)
    _step_header(col, opts, opts.cleanup_checklist, "show_step_cleanup_checklist", "Cleanup Checklist")
    if opts.show_step_cleanup_checklist:
        hint = col.box().row()
        hint.enabled = False
        hint.label(text="Runs the checklist items ticked in the Cleanup tab")

    # Validate Name (FullDestruc extra)
    _step_header(col, opts, opts.validate_name, "show_step_validate_name", "Validate Name")
    if opts.show_step_validate_name:
        hint = col.box().row()
        hint.enabled = False
        hint.label(text="Runs Validate Name with the options ticked in the Naming tab")

    # S4 Generate Convex
    _step_header(col, opts, opts.gen_convex, "show_step_gen_convex", "S4  Generate Convex")
    if opts.show_step_gen_convex:
        c = col.box().column(align=True)
        c.scale_y = 0.85
        s = c.split(factor=0.35, align=True)
        s.label(text="Method")
        s.prop(opts.gen_convex, "convex_mode", text="")
        c.separator()
        if opts.gen_convex.convex_mode == "SMART":
            c.prop(opts.gen_convex, "use_smart_mode")
            sub = c.column(align=True)
            sub.enabled = not opts.gen_convex.use_smart_mode
            sub.prop(opts.gen_convex, "dissolve_angle")
            sub.prop(opts.gen_convex, "collapse_ratio")
            c.separator()
        row_gm = c.row(align=True)
        row_gm.prop(opts.gen_convex, "use_gamemat")
        sub_gm = row_gm.row()
        sub_gm.enabled = opts.gen_convex.use_gamemat
        _enum_search_button(sub_gm, "CONVEX_GAMEMAT",
                            opts.gen_convex.gamemat, "Search GameMat...")
        row_lp = c.row(align=True)
        row_lp.prop(opts.gen_convex, "use_layer_preset")
        sub_lp = row_lp.row()
        sub_lp.enabled = opts.gen_convex.use_layer_preset
        _enum_search_button(sub_lp, "CONVEX_LAYER",
                            opts.gen_convex.layer_preset, "Search Layer Preset...")
        c.prop(opts.gen_convex, "create_com")

    # S5 Generate LOD
    _step_header(col, opts, opts.simplygon, "show_step_simplygon", "S5  Generate LOD")
    if opts.show_step_simplygon:
        c = col.box().column(align=True)
        c.scale_y = 0.85
        c.prop(opts.simplygon, "engine")
        c.prop(opts.simplygon, "lod_count")
        c.prop(opts.simplygon, "lod_face_stop")
        c.separator()
        for i in range(1, opts.simplygon.lod_count + 1):
            c.prop(opts.simplygon, f"lod{i}_ratio")
        c.prop(opts.simplygon, "reduction_ratio")
        if opts.simplygon.engine != "BLENDER":
            c.separator()
            c.prop(opts.simplygon, "sg_max_concurrent")
        c.prop(opts.simplygon, "clean_material")
        c.prop(opts.simplygon, "use_collections")

    # S6 Mesh Cleanup
    _step_header(col, opts, opts.mesh_cleanup, "show_step_mesh_cleanup", "S6  Mesh Cleanup")
    if opts.show_step_mesh_cleanup:
        c = col.box().column(align=True)
        c.scale_y = 0.85
        c.prop(opts.mesh_cleanup, "del_custom_prop")
        c.prop(opts.mesh_cleanup, "remove_dup_mats")
        c.prop(opts.mesh_cleanup, "remove_unused_slots")
        c.prop(opts.mesh_cleanup, "remove_vcol")
        c.prop(opts.mesh_cleanup, "reset_vectors")
        row_sa = c.row(align=True)
        row_sa.prop(opts.mesh_cleanup, "smooth_by_angle")
        if opts.mesh_cleanup.smooth_by_angle:
            row_sa.prop(opts.mesh_cleanup, "smooth_angle", text="Angle")
        c.prop(opts.mesh_cleanup, "create_collections")

    # S7 Bake MLOD
    _step_header(col, opts, opts.bake_mlod, "show_step_bake_mlod", "S7  Bake MLOD")
    if opts.show_step_bake_mlod:
        c = col.box().column(align=True)
        c.scale_y = 0.85
        c.prop(opts.bake_mlod, "resolution")
        c.prop(opts.bake_mlod, "uv_margin")
        c.prop(opts.bake_mlod, "use_custom_name")
        if opts.bake_mlod.use_custom_name:
            c.prop(opts.bake_mlod, "custom_name")
        c.prop(opts.bake_mlod, "name_suffix", text="Name Suffix")
        row_tag = c.row(align=True)
        row_tag.prop(opts.bake_mlod, "use_tag_name")
        if opts.bake_mlod.use_tag_name:
            row_tag.prop(opts.bake_mlod, "tag_name", text="")
        c.separator()
        for attr in ("step_uv_create", "step_uv_unwrap", "step_image_setup", "step_bake",
                     "step_save", "step_merge", "step_remove_uv", "step_remove_mats",
                     "step_create_mat", "step_register_mat"):
            c.prop(opts.bake_mlod, attr)
        if opts.bake_mlod.step_register_mat:
            c.prop(opts.bake_mlod, "step_update_blender_mat")
        row_cbp = c.row(align=True)
        row_cbp.prop(opts.bake_mlod, "use_custom_bake_path")
        if opts.bake_mlod.use_custom_bake_path:
            c.prop(opts.bake_mlod, "custom_bake_path", text="Bake Path")
        c.separator()
        c.prop(opts.bake_mlod, "keep_source_bake")

    # S8 EBT Export
    _step_header(col, opts, opts.ebt_export, "show_step_ebt_export", "S8  EBT Export")
    if opts.show_step_ebt_export:
        c = col.box().column(align=True)
        c.scale_y = 0.85
        c.prop(opts.ebt_export, "export_path")
        c.prop(opts.ebt_export, "non_compound")
        c.prop(opts.ebt_export, "export_scene_hierarchy")
        c.prop(opts.ebt_export, "com_autocenter")
        c.separator()
        # tag_simplygon: auto-enabled (locked) when S5 is enabled
        tag_row = c.row(align=True)
        if opts.simplygon.enabled:
            tag_row.enabled = False
            tag_row.label(text='Add Tags "simplygon"', icon="CHECKMARK")
            tag_row.label(text="[Auto]")
        else:
            tag_row.prop(opts.ebt_export, "tag_simplygon")

    # S10 Meta File
    _step_header(col, opts, opts.meta_file, "show_step_meta_file", "S10  Meta File")
    if opts.show_step_meta_file:
        c = col.box().column(align=True)
        c.scale_y = 0.85
        c.prop(opts.meta_file, "tag_simplygon")


def draw_batch(layout: bpy.types.UILayout, context: bpy.types.Context) -> None:
    opts = getattr(context.scene, "fdt_batch", None)
    if opts is None:
        layout.label(text="Batch settings not registered", icon="ERROR")
        return

    # ── Preset row ──────────────────────────────────────────────────
    row = layout.row(align=True)
    row.prop(opts, "active_preset_name", text="")
    row.operator("fdt.batch_preset_save", text="", icon="ADD")
    upd = row.row(align=True)
    upd.enabled = not opts.active_preset_name.startswith("__")
    upd.operator("fdt.batch_preset_update", text="", icon="GREASEPENCIL")
    row.operator("fdt.batch_preset_delete", text="", icon="REMOVE")

    preset_selected = not opts.active_preset_name.startswith("__")

    # ── Essential inputs / Pre-GameMat / pre-flight (need a preset) ─
    if preset_selected:
        _draw_essential_inputs(layout, opts)
        if opts.gen_convex.enabled:
            _draw_pre_gamemat(layout, opts)
        pf_blocked = _draw_preflight_strip(layout, context, opts)
    else:
        hint = layout.row()
        hint.enabled = False
        hint.label(text="Select a preset to unlock Essential Inputs, Pre-flight and Run", icon="INFO")
        pf_blocked = False

    # ── Abort on Error + Scope ──────────────────────────────────────
    layout.prop(opts, "abort_on_error")
    _scope_row(layout, opts)
    n = len(batch.resolve_targets(context, opts.scope))
    hint = layout.row()
    hint.enabled = False
    hint.label(text=f"{n} object(s) in scope")

    # ── RUN BATCH (hero) ────────────────────────────────────────────
    run = layout.row()
    run.scale_y = 1.6
    run.enabled = preset_selected and not pf_blocked
    run.operator("fdt.batch_run", text="RUN BATCH", **icons.icon_kw("start_orange", "PLAY"))

    # ── Advanced Settings (all steps) ───────────────────────────────
    adv_row = layout.row()
    adv_row.prop(opts, "show_advanced", text="Advanced Settings",
                 icon="TRIA_DOWN" if opts.show_advanced else "TRIA_RIGHT", emboss=False)
    if opts.show_advanced:
        _draw_batch_advanced(layout, context, opts)

    # ── Re-Bake MLOD ────────────────────────────────────────────────
    box = _section(layout, opts, "show_rebake", "Re-Bake MLOD", "RENDER_STILL")
    if box is not None:
        rb = box.column(align=True)
        rb.scale_y = 0.9
        rb.prop(opts.rebake, "rebake_mode", expand=True)
        if opts.rebake.rebake_mode == "RE_MAKE":
            rb.prop(opts.rebake, "engine")
            rb.prop(opts.rebake, "last_lod_ratio", text="Last LOD Ratio")
        rb.prop(opts.rebake, "use_custom_texture_name")
        if opts.rebake.use_custom_texture_name:
            rb.prop(opts.rebake, "texture_name", text="Name")
        row = box.row()
        row.scale_y = 1.2
        row.operator("fdt.batch_rebake", text="Re-Bake", **icons.icon_kw("rebuild_amber", "RENDER_STILL"))

    # ── Results ─────────────────────────────────────────────────────
    box = _section(layout, opts, "show_results", "Results", "CHECKMARK")
    if box is not None:
        data = batch.load_report(context.scene)
        if data:
            head = box.row(align=True)
            head.label(text=f"Last run · {data.get('objects', 0)} obj · {data.get('total_ms', 0):.0f} ms",
                       icon="TEXT")
            head.operator("fdt.batch_copy_errors", text="", icon="COPY")
            head.operator("fdt.batch_clear_report", text="", icon="X")
            counts = data.get("counts") or {}
            if counts:
                c = box.row()
                c.enabled = False
                c.label(text=(f"Passed {counts.get('SUCCESS', 0)} · Warnings {counts.get('WARNING', 0)}"
                              f" · Failed {counts.get('FAILED', 0)} · Skipped {counts.get('SKIPPED', 0)}"))
            if data.get("blocked"):
                box.label(text=data["blocked"], icon="ERROR")
            if data.get("cancelled"):
                box.label(text="Cancelled — partial results", icon="INFO")
            if data.get("quality_gate_blocked"):
                row = box.row()
                row.scale_y = 1.2
                row.alert = True
                row.operator("fdt.batch_export_anyway", text="Export Anyway", icon="EXPORT")
            for step in data.get("steps", []):
                if step.get("status") == "SKIPPED":
                    continue
                row = box.row(align=True)
                row.label(text=f"{step.get('label')}  ({step.get('ms', 0):.0f} ms)",
                          icon=_STATUS_ICON.get(step.get("status"), "DOT"))
                if step.get("message"):
                    msg = box.row()
                    msg.enabled = False
                    msg.label(text=step["message"])
                for obj in step.get("objects", []):
                    if obj.get("status") == "SUCCESS" or not obj.get("message"):
                        continue
                    orow = box.row(align=True)
                    orow.label(text=f"{obj.get('name')}: {obj.get('message')}",
                               icon=_STATUS_ICON.get(obj.get("status"), "DOT"))
                    op = orow.operator("fdt.batch_select_objects", text="", icon="RESTRICT_SELECT_OFF")
                    op.names = obj.get("name", "")
        else:
            hint = box.row()
            hint.enabled = False
            hint.label(text="No run yet", icon="INFO")


# ---------------------------------------------------------------------------
# Brick Generator
# ---------------------------------------------------------------------------


def draw_brick(layout: bpy.types.UILayout, context: bpy.types.Context) -> None:
    opts = getattr(context.scene, "fdt_brick", None)
    if opts is None:
        layout.label(text="Brick settings not registered", icon="ERROR")
        return
    col = layout.column(align=True)
    col.scale_y = 1.15
    col.operator("fdt.brick_create", text="Create Brick", icon="MOD_BUILD")
    col.operator("fdt.brick_draw_path", text="Draw Brick Path", icon="GREASEPENCIL")
    col.operator("fdt.brick_from_faces", text="Add by Selected Faces", icon="FACESEL")
    col.operator("fdt.brick_add_to_selected", text="Add to Selected Objects", icon="OBJECT_DATA")
    col.operator("fdt.brick_repair", text="Append New Node / Repair", icon="FILE_REFRESH")
    row = layout.row(align=True)
    row.prop(opts, "lods", text="LOD")
    row.operator("fdt.brick_apply_lods", text="Apply", **icons.icon_kw("apply_green", "CHECKMARK"))

    box = _section(layout, opts, "ui_tube", "Box Tube Cover", "MOD_SHRINKWRAP")
    if box is not None:
        box.prop(opts, "box_tube_target")
        box.prop(opts, "box_tube_auto_fit")
        row = box.row(align=True)
        row.enabled = not opts.box_tube_auto_fit
        row.prop(opts, "box_tube_width")
        row.prop(opts, "box_tube_height")
        row = box.row(align=True)
        row.prop(opts, "box_tube_segments")
        row.prop(opts, "box_tube_shrinkwrap_offset")
        box.operator("fdt.brick_box_tube", text="Generate Box Tube Cover", icon="MOD_SHRINKWRAP")
