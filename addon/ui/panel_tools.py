"""N-Panel detail views for the Naming / Cleanup / Brick rail tabs.

Pure draw helpers called from ``panel_n.FDT_PT_main_panel``; buttons call the
operators from ``ops/tools_ops.py`` / ``ops/brick_ops.py``.
"""

from __future__ import annotations

import bpy

from ..core import cleanup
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


# Memoized target counts for the hint labels. The N-Panel redraws on every scene
# change, so these must never pay for a full scope walk per draw. Results are
# keyed on a cheap invalidation signature; display-only — operators always
# re-resolve real targets fresh.
_SCOPE_COUNT_CACHE: dict[tuple, tuple] = {}
_SCOPE_COUNT_CACHE_MAX = 8


def _scope_count(context: bpy.types.Context, scope: str, resolver, suffix: str = "") -> int:
    scene = context.scene
    key = (scene.as_pointer(), resolver.__name__, str(scope or "").upper(), suffix or "")
    scope_id = str(scope or "").upper()
    if scope_id in ("SELECTED", "OBJECT"):
        sel = getattr(context, "selected_objects", None) or ()
        n_sel = len(sel)
        sig: tuple = (n_sel,
                      sel[0].as_pointer() if n_sel else 0,
                      sel[n_sel - 1].as_pointer() if n_sel else 0)
        if scope_id == "OBJECT":
            act = getattr(context, "active_object", None)
            sig += (act.as_pointer() if act is not None else 0,)
    else:
        sig = (len(bpy.data.objects),)
    hit = _SCOPE_COUNT_CACHE.get(key)
    if hit is not None and hit[0] == sig:
        return hit[1]
    if suffix:
        n = len(resolver(context, scope, suffix=suffix))
    else:
        n = len(resolver(context, scope))
    if len(_SCOPE_COUNT_CACHE) >= _SCOPE_COUNT_CACHE_MAX:
        _SCOPE_COUNT_CACHE.clear()
    _SCOPE_COUNT_CACHE[key] = (sig, n)
    return n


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
    n = _scope_count(context, opts.scope, cleanup.resolve_scope_objects, suffix=opts.suffix)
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
