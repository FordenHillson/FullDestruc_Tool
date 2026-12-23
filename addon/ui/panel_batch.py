"""Declarative N-Panel Batch tab (Prep, Game MAT, Presets, S1-S9 & Results).

Strictly side-effect-free inside ``draw()``: never writes scene data and keeps
optional filesystem inspection bounded and fast.
"""

from __future__ import annotations

import json

import bpy

from ..core import batch_export, batch_meta, batch_registry, batch_size_grade
from . import batch_size_overlay

_MAX_SIZE_ROWS = 12
_MAX_META_ROWS = 12


def _section_header(layout: bpy.types.UILayout, props, prop_name: str, title: str, icon: str = "NONE"):
    box = layout.box()
    row = box.row(align=True)
    expanded = bool(getattr(props, prop_name, False))
    row.prop(
        props,
        prop_name,
        text=title,
        icon="TRIA_DOWN" if expanded else "TRIA_RIGHT",
        emboss=False,
    )
    if icon != "NONE":
        row.label(text="", icon=icon)
    return box, expanded


def _draw_run_header(layout: bpy.types.UILayout, props) -> None:
    box = layout.box()
    box.prop(props, "scope", text="Scope")
    checks = batch_registry.preflight_checks(props)
    for check in checks:
        if not check.ok:
            alert = box.row()
            alert.alert = check.level == "ERROR"
            icon = "ERROR" if check.level == "ERROR" else "INFO"
            alert.label(text=check.message, icon=icon)

    if props.is_running:
        prog = box.column(align=True)
        total = max(1, int(props.progress_total))
        cur = int(props.progress_current)
        prog.label(text=f"{props.progress_label} ({cur}/{total})", icon="TIME")
        cancel_row = box.row()
        cancel_row.scale_y = 1.3
        cancel_row.operator("fdt.batch_cancel", text="Cancel Batch", icon="CANCEL")
    else:
        run_row = box.row()
        run_row.scale_y = 1.4
        run_row.operator("fdt.batch_run", text="Run Batch", icon="PLAY")


def _draw_prep(layout: bpy.types.UILayout, context: bpy.types.Context, props) -> None:
    box, open_ = _section_header(layout, props, "show_prep", "Prep", "CHECKMARK")
    if not open_:
        return
    prep = props.prep

    # Checklist (persisted on Scene)
    box.label(text="Checklist")
    col = box.column(align=True)
    col.prop(prep, "checklist_debris_material", text="Debris Material Checked")
    col.prop(prep, "checklist_non_manifold", text="Mesh Non-Manifold Checked")

    # Pre-game MAT override
    box.separator(factor=0.3)
    row_gm = box.row(align=True)
    row_gm.prop(prep, "pre_gamemat", text="Pre-game MAT")
    op_pick_prep = row_gm.operator("fdt.batch_gamemat_picker", text="", icon="VIEWZOOM")
    op_pick_prep.target = "PREP"
    row_gm.operator("fdt.batch_assign_pre_gamemat", text="Assign", icon="MATERIAL")

    # Size Inspector + temporary GPU overlay (never edits Object.color)
    box.separator(factor=0.3)
    row_sz = box.row(align=True)
    row_sz.prop(prep, "size_min", text="Min (m)")
    row_sz.prop(prep, "size_max", text="Max (m)")
    row_ov = box.row(align=True)
    overlay_on = bool(prep.size_overlay_enabled)
    row_ov.operator(
        "fdt.batch_toggle_size_overlay",
        text="Hide Size Overlay" if overlay_on else "Show Size Overlay",
        depress=overlay_on,
        icon="HIDE_OFF" if overlay_on else "HIDE_ON",
    )

    grades = batch_size_overlay.collect_scene_size_grades(
        context.scene,
        float(prep.size_min),
        float(prep.size_max),
    )
    summary = batch_size_grade.summarize_grades(grades)
    box.label(
        text=f"Small {summary['small']} · Ideal {summary['ideal']} · Large {summary['large']}",
        icon="INFO",
    )
    for item in grades[:_MAX_SIZE_ROWS]:
        row = box.row(align=True)
        ico = (
            "CHECKMARK"
            if item.category == batch_size_grade.CATEGORY_IDEAL
            else ("TRIA_DOWN" if item.category == batch_size_grade.CATEGORY_SMALL else "TRIA_UP")
        )
        op = row.operator(
            "fdt.batch_select_object",
            text=f"{item.object_name} ({item.size:.2f}m)",
            icon=ico,
        )
        op.object_name = item.object_name
    if len(grades) > _MAX_SIZE_ROWS:
        box.label(text=f"... +{len(grades) - _MAX_SIZE_ROWS} more objects")


def _draw_gamemat(layout: bpy.types.UILayout, props) -> None:
    box, open_ = _section_header(layout, props, "show_game_mat", "Game MAT DB", "MATERIAL")
    if not open_:
        return
    gm = props.game_mat
    box.prop(gm, "scan_folder", text="Folder")
    box.prop(gm, "auto_update", text="Auto Update")
    row = box.row(align=True)
    row.operator("fdt.batch_gamemat_scan", text="Scan / Update", icon="FILE_REFRESH")
    box.label(text=f"Entries: {gm.entry_count}")
    if gm.last_status:
        box.label(text=gm.last_status)


def _draw_presets(layout: bpy.types.UILayout, props) -> None:
    box, open_ = _section_header(layout, props, "show_presets", "Advanced Presets", "PRESET")
    if not open_:
        return
    box.prop(props, "active_preset", text="Preset")
    box.prop(props, "preset_name", text="Name")
    row = box.row(align=True)
    row.operator("fdt.batch_preset_save", text="Save", icon="FILE_TICK")
    row.operator("fdt.batch_preset_delete", text="Delete", icon="TRASH")
    if props.preset_status:
        box.label(text=props.preset_status)


def _draw_dst_components(box: bpy.types.UILayout, fix) -> None:
    row_hdr = box.row(align=True)
    row_hdr.label(text=f"DST Components ({len(fix.dst_components)})")
    row_hdr.operator("fdt.batch_dst_add_component", text="", icon="ADD")
    row_hdr.operator("fdt.batch_dst_remove_component", text="", icon="REMOVE")
    if len(fix.dst_components) == 0:
        box.label(text="Click + to add dst_01", icon="INFO")
        return
    idx = max(0, min(int(fix.dst_component_index), len(fix.dst_components) - 1))
    comp = fix.dst_components[idx]
    box.prop(fix, "dst_component_index", text="Active Index")
    box.prop(comp, "label", text="Label")
    row_assign = box.row(align=True)
    op_dst = row_assign.operator("fdt.batch_dst_assign_objects", text=f"Add DST ({len(comp.dst_objects)})")
    op_dst.role = "DST"
    op_dbr = row_assign.operator("fdt.batch_dst_assign_objects", text=f"Add DBR ({len(comp.dbr_objects)})")
    op_dbr.role = "DBR"


def _draw_meta_inspector(box: bpy.types.UILayout, context: bpy.types.Context, props) -> None:
    export_path = props.export.export_path.strip()
    if not export_path:
        box.label(text="Set Export Path to inspect .xob.meta", icon="INFO")
        return
    abs_dir = bpy.path.abspath(export_path)
    colls = batch_export.collect_export_collections(context)
    if not colls:
        box.label(text="No collections found", icon="INFO")
        return
    statuses = batch_meta.inspect_collections([c.name for c in colls[:_MAX_META_ROWS]], abs_dir)
    for item in statuses:
        row = box.row(align=True)
        if item.ok:
            row.label(text=item.collection_name, icon="CHECKMARK")
            continue
        row.label(
            text=item.collection_name,
            icon="ERROR" if not item.exists else "INFO",
        )
        if item.exists:
            for tag_key in item.missing_tags:
                op = row.operator(
                    "fdt.batch_meta_tag",
                    text="SG" if tag_key == batch_meta.TAG_SIMPLYGON else "HIER",
                )
                op.collection_name = item.collection_name
                op.tag_key = tag_key


def _draw_steps(layout: bpy.types.UILayout, context: bpy.types.Context, props) -> None:
    # S1 Validate & Backup
    box, open_ = _section_header(layout, props, "show_step_clean_scene", "S1  Validate & Backup")
    box.prop(props.clean_scene, "enabled", text="Enable")
    if open_:
        box.prop(props.clean_scene, "backup_enabled", text="Backup Copy")
        box.prop(props.clean_scene, "check_uv_channels", text="Check UV Channels")
        box.prop(props.clean_scene, "check_uv_names", text="Check UV Names")
        box.prop(props.clean_scene, "check_color_attributes", text="Check Color Attrs")

    # S2 Rename
    box, open_ = _section_header(layout, props, "show_step_rename", "S2  Rename")
    box.prop(props.fix_name, "enabled", text="Enable")
    if open_:
        box.prop(props.fix_name, "mode", text="Mode")
        if props.fix_name.mode in ("FDST", "DST"):
            box.prop(props.fix_name, "input_name", text="Input Name")
        if props.fix_name.mode == "DST":
            _draw_dst_components(box, props.fix_name)

    # S3 Fix Geometry
    box, open_ = _section_header(layout, props, "show_step_geometry", "S3  Fix Geometry")
    box.prop(props.fix_geometry, "enabled", text="Enable")
    if open_:
        box.prop(props.fix_geometry, "merge_distance", text="Merge Distance")
        box.prop(props.fix_geometry, "triangulate", text="Triangulate")
        box.prop(props.fix_geometry, "weighted_normal", text="Weighted Normal")

    # S4 Convex
    box, open_ = _section_header(layout, props, "show_step_convex", "S4  Generate Convex")
    box.prop(props.gen_convex, "enabled", text="Enable")
    if open_:
        box.prop(props.gen_convex, "convex_mode", text="Mode")
        box.prop(props.gen_convex, "use_gamemat", text="Use Game MAT")
        if props.gen_convex.use_gamemat:
            row_cvx_mat = box.row(align=True)
            row_cvx_mat.prop(props.gen_convex, "gamemat", text="Game MAT")
            op_pick_cvx = row_cvx_mat.operator("fdt.batch_gamemat_picker", text="", icon="VIEWZOOM")
            op_pick_cvx.target = "CONVEX"
        box.prop(props.gen_convex, "use_layer_preset", text="Usage Layer Preset")

    # S5 LOD
    box, open_ = _section_header(layout, props, "show_step_lod", "S5  Generate LOD")
    box.prop(props.lod, "enabled", text="Enable")
    if open_:
        box.prop(props.lod, "lod_count", text="LOD Count")
        box.prop(props.lod, "lod_face_stop", text="Face Stop")
        box.prop(props.lod, "use_collections", text="Use Collections")

    # S6 Mesh Cleanup
    box, open_ = _section_header(layout, props, "show_step_mesh_cleanup", "S6  Mesh Cleanup")
    box.prop(props.mesh_cleanup, "enabled", text="Enable")
    if open_:
        box.prop(props.mesh_cleanup, "remove_duplicate_materials", text="Remove Dup Materials")
        box.prop(props.mesh_cleanup, "remove_unused_slots", text="Remove Unused Slots")
        box.prop(props.mesh_cleanup, "weighted_normal", text="Weighted Normal")

    # S7 Bake MLOD
    box, open_ = _section_header(layout, props, "show_step_bake", "S7  Bake MLOD")
    box.prop(props.bake_mlod, "enabled", text="Enable")
    if open_:
        box.prop(props.bake_mlod, "resolution", text="Resolution")
        box.prop(props.bake_mlod, "use_custom_bake_path", text="Custom Bake Path")
        if props.bake_mlod.use_custom_bake_path:
            box.prop(props.bake_mlod, "custom_bake_path", text="Path")
        box.prop(props.bake_mlod, "step_create_material", text="Create Basic Material")

    # S8 Export
    box, open_ = _section_header(layout, props, "show_step_export", "S8  Export")
    box.prop(props.export, "enabled", text="Enable")
    if open_:
        box.prop(props.export, "export_path", text="Export Path")
        box.prop(props.export, "non_compound", text="Non-Compound")
        box.prop(props.export, "export_scene_hierarchy", text="Export Hierarchy")

    # S9 Meta Inspector
    box, open_ = _section_header(layout, props, "show_step_meta", "S9  Meta Inspector")
    box.prop(props.meta_file, "enabled", text="Enable")
    if open_:
        box.prop(props.meta_file, "auto_tag_simplygon", text="Auto Tag Simplygon")
        _draw_meta_inspector(box, context, props)


def _draw_results_fallback(layout: bpy.types.UILayout, props) -> None:
    box, open_ = _section_header(layout, props, "show_results", "Results", "INFO")
    if not open_:
        return
    if props.last_error:
        err = box.row()
        err.alert = True
        err.label(text=props.last_error, icon="ERROR")
    raw = props.report_json.strip()
    if not raw:
        box.label(text="No batch report yet")
        return
    try:
        data = json.loads(raw)
    except ValueError:
        box.label(text="Report JSON unreadable", icon="ERROR")
        return
    counts = data.get("counts", {})
    box.label(
        text=f"OK {counts.get('SUCCESS', 0)} · Warn {counts.get('WARNING', 0)} · Fail {counts.get('FAILED', 0)}"
    )
    row = box.row(align=True)
    row.operator("fdt.batch_open_results", text="Open Results", icon="WINDOW")
    row.operator("fdt.batch_clear_report", text="Clear Report", icon="TRASH")


def draw_batch(layout: bpy.types.UILayout, context: bpy.types.Context) -> None:
    """Entry point rendered inside ``FDT_PT_main_panel`` when tool == ``BATCH``."""
    props = getattr(context.scene, "fdt_batch", None)
    if props is None:
        layout.label(text="Batch settings not registered", icon="ERROR")
        return
    layout.use_property_decorate = False
    _draw_run_header(layout, props)
    _draw_prep(layout, context, props)
    _draw_gamemat(layout, props)
    _draw_presets(layout, props)
    _draw_steps(layout, context, props)
    _draw_results_fallback(layout, props)
