"""N-Panel detail view for the Concrete Damage Tool tab."""

from __future__ import annotations

import bpy

from ..core import damage_engine as de
from ..core import damage_state as ds
from ..ops import damage_ops
from . import icons


def _section_header(box, dmg, toggle_prop: str, enable_prop: str, title: str) -> bool:
    is_open = bool(getattr(dmg, toggle_prop, False))
    row = box.row(align=True)
    row.prop(
        dmg,
        toggle_prop,
        text="",
        icon="TRIA_DOWN" if is_open else "TRIA_RIGHT",
        emboss=False,
    )
    row.prop(dmg, enable_prop, text=title)
    return is_open


def _collect_selection_summary(context, registry: dict[str, dict]) -> dict:
    """Summarize active, baked-with-backup, and undamaged selected concrete meshes."""
    selected_meshes = damage_ops._eligible_selection_meshes(context)
    live_entries: list[dict] = []
    baked_entries: list[dict] = []
    idle_meshes: list[bpy.types.Object] = []

    for obj in selected_meshes:
        did = ds.get_object_did(obj)
        entry = registry.get(did) if did else None
        if entry is None:
            idle_meshes.append(obj)
        elif entry.get("baked", False):
            baked_entries.append(entry)
        else:
            live_entries.append(entry)

    # Also expose any live entries in the scene if nothing is explicitly selected
    all_live = [e for e in registry.values() if not e.get("baked", False)]
    return {
        "selected_meshes": selected_meshes,
        "live_entries": live_entries,
        "baked_entries": baked_entries,
        "idle_meshes": idle_meshes,
        "all_live": all_live,
    }


def draw_damage(layout: bpy.types.UILayout, context: bpy.types.Context) -> None:
    """Draw the Concrete Damage Tool detail panel inside the right-hand N-Panel column."""
    scene = context.scene
    dmg = getattr(scene, "fdt_damage", None)
    if dmg is None:
        layout.label(text="Damage settings not registered", icon="ERROR")
        return

    registry = ds.load_registry(scene)
    info = _collect_selection_summary(context, registry)
    active_entries = info["live_entries"] or info["all_live"]

    # 1. Context Status + Live Tri Budget + Primary Entry
    is_baked_view = bool(info["baked_entries"]) and not bool(info["live_entries"])
    status_box = layout.box()
    if info["live_entries"]:
        orig_tris = sum(int(e.get("orig_tris", 0)) for e in info["live_entries"])
        cur_tris = sum(int(e.get("cur_tris", 0)) for e in info["live_entries"])
        delta = cur_tris - orig_tris
        sign = "+" if delta >= 0 else ""
        stamp_cnt = sum(len(ds.list_stamps_for_did(e["did"])) for e in info["live_entries"])
        status_box.label(
            text=f"Live ({len(info['live_entries'])}) · Tris {orig_tris} -> {cur_tris} ({sign}{delta})",
            **icons.icon_kw("tool_damage", "MOD_DECIM"),
        )
        if stamp_cnt > 0:
            status_box.label(text=f"Stamps active: {stamp_cnt}", **icons.icon_kw("click_place", "PIVOT_CURSOR"))
    elif is_baked_view:
        orig_tris = sum(int(e.get("orig_tris", 0)) for e in info["baked_entries"])
        cur_tris = sum(int(e.get("cur_tris", 0)) for e in info["baked_entries"])
        delta = cur_tris - orig_tris
        sign = "+" if delta >= 0 else ""
        high_budget = cur_tris > 3500
        hdr_row = status_box.row(align=True)
        if high_budget:
            hdr_row.alert = True
        hdr_row.label(
            text=f"Baked · {orig_tris} -> {cur_tris} ({sign}{delta})",
            **(icons.icon_kw("stale_warn", "ERROR") if high_budget else icons.icon_kw("apply_green", "CHECKMARK")),
        )
        pair = status_box.row(align=True)
        pair.scale_y = 1.35
        pair.operator("fdt.damage_reedit", text="Re-edit", **icons.icon_kw("reedit_cyan", "GREASEPENCIL"))
        pair.operator("fdt.damage_revert", text="Revert", **icons.icon_kw("cancel_red", "LOOP_BACK"))
        status_box.label(text="Click Re-edit to adjust settings", icon="INFO")
    elif info["all_live"]:
        orig_tris = sum(int(e.get("orig_tris", 0)) for e in info["all_live"])
        cur_tris = sum(int(e.get("cur_tris", 0)) for e in info["all_live"])
        delta = cur_tris - orig_tris
        sign = "+" if delta >= 0 else ""
        status_box.label(
            text=f"Scene Live ({len(info['all_live'])}) · Tris {orig_tris} -> {cur_tris} ({sign}{delta})",
            **icons.icon_kw("tool_damage", "MOD_DECIM"),
        )
    else:
        n_sel = len(info["idle_meshes"])
        status_box.label(
            text=f"Ready · {n_sel} mesh(es) selected" if n_sel else "Select concrete mesh(es)",
            icon="INFO",
        )

    if info["idle_meshes"]:
        add_row = status_box.row(align=True)
        add_row.scale_y = 1.45
        add_row.operator(
            "fdt.damage_add",
            text=f"Add Concrete Damage ({len(info['idle_meshes'])})",
            **icons.icon_kw("start_orange", "MOD_DECIM"),
        )

    tuning_col = layout.column(align=False)
    tuning_col.enabled = not is_baked_view

    # 2. Concrete Presets, Detail Level & Seed
    preset_box = tuning_col.box()
    p_row = preset_box.row(align=True)
    for key, label in (("LIGHT", "Light"), ("MEDIUM", "Medium"), ("HEAVY", "Heavy")):
        op = p_row.operator(
            "fdt.damage_apply_preset",
            text=label,
            depress=(dmg.preset == key),
        )
        op.preset = key

    d_row = preset_box.row(align=True)
    d_row.label(text="Detail")
    d_row.prop(dmg, "detail_level", expand=True)

    s_row = preset_box.row(align=True)
    s_row.prop(dmg, "seed", text="Seed")
    s_row.operator("fdt.damage_randomize_seed", text="", icon="FILE_REFRESH")

    # 3. Targeting Mode, Concrete Target Material & Click-to-Stamp
    tgt_box = tuning_col.box()
    tgt_mat_row = tgt_box.row(align=True)
    tgt_mat_row.prop(dmg, "target_material", text="Target Mat")
    t_pick = tgt_mat_row.operator(
        "fdt.pick_surface_material",
        text="",
        **icons.icon_kw("eyedropper", "EYEDROPPER"),
    )
    t_pick.target = "DAMAGE_TARGET"

    tgt_box.prop(dmg, "target_mode", text="Target")
    if dmg.target_mode == "AUTO_SHARP":
        tgt_box.prop(dmg, "sharp_angle_deg", text="Sharp Angle")
    elif dmg.target_mode == "TAGGED_ONLY":
        mask_row = tgt_box.row(align=True)
        mask_row.operator("fdt.damage_tag_selection", text="Use Sel Edges/Faces", icon="EDGESEL")
        mask_row.operator("fdt.damage_clear_mask", text="", **icons.icon_kw("trash_red", "TRASH"))
    if dmg.target_mode == "AUTO_SHARP" and (info["idle_meshes"] or info["live_entries"]):
        tgt_box.operator("fdt.damage_tag_selection", text="Mask From Selection", icon="FACESEL")

    stamp_row = tgt_box.row(align=True)
    stamp_row.scale_y = 1.25
    stamp_row.operator(
        "fdt.damage_stamp_modal",
        text="Click-to-Stamp",
        **icons.icon_kw("click_place", "PIVOT_CURSOR"),
    )
    has_stamps = any(len(ds.list_stamps_for_did(e["did"])) > 0 for e in active_entries)
    if has_stamps:
        stamp_row.operator("fdt.damage_clear_stamps", text="", **icons.icon_kw("trash_red", "TRASH"))

    tgt_box.prop(dmg, "stamp_type", text="Stamp")
    st_sub = tgt_box.row(align=True)
    st_sub.prop(dmg, "stamp_radius_mm", text="R (mm)")
    st_sub.prop(dmg, "stamp_depth_mm", text="D (mm)")

    # 4. Concrete Damage Modules (4 collapsible sections)
    edge_box = tuning_col.box()
    if _section_header(edge_box, dmg, "ui_show_edge", "enable_edge_chip", "Edge Chipping"):
        col = edge_box.column(align=True)
        col.enabled = dmg.enable_edge_chip
        col.prop(dmg, "edge_depth_mm")
        col.prop(dmg, "edge_length_mm")
        col.prop(dmg, "edge_coverage", slider=True)
        col.prop(dmg, "edge_roughness", slider=True)

    corner_box = tuning_col.box()
    if _section_header(corner_box, dmg, "ui_show_corner", "enable_corner_break", "Corner Breaks"):
        col = corner_box.column(align=True)
        col.enabled = dmg.enable_corner_break
        col.prop(dmg, "corner_depth_mm")
        col.prop(dmg, "corner_chance", slider=True)

    spall_box = tuning_col.box()
    if _section_header(spall_box, dmg, "ui_show_spall", "enable_spalling", "Surface Peel"):
        col = spall_box.column(align=True)
        col.enabled = dmg.enable_spalling
        col.prop(dmg, "spall_density", slider=True)
        col.prop(dmg, "spall_radius_mm")
        col.prop(dmg, "spall_depth_mm")

    crack_box = tuning_col.box()
    if _section_header(crack_box, dmg, "ui_show_crack", "enable_cracks", "Crack Grooves"):
        col = crack_box.column(align=True)
        col.enabled = dmg.enable_cracks
        col.prop(dmg, "crack_count")
        col.prop(dmg, "crack_length_mm")
        col.prop(dmg, "crack_width_mm")
        col.prop(dmg, "crack_depth_mm")

    # 5. Inner Concrete Material & Game-Ready Output Options
    mat_box = tuning_col.box()
    mat_row = mat_box.row(align=True)
    resolved_mat = de.resolve_inner_material(scene, dmg)
    if resolved_mat is None:
        mat_row.alert = True
    mat_row.prop(dmg, "inner_material", text="Inner Mat")
    pick_op = mat_row.operator(
        "fdt.pick_surface_material",
        text="",
        **icons.icon_kw("eyedropper", "EYEDROPPER"),
    )
    pick_op.target = "DAMAGE"

    out_hdr = mat_box.row(align=True)
    out_hdr.prop(
        dmg,
        "ui_show_output",
        text="Game-Ready Output",
        icon="TRIA_DOWN" if dmg.ui_show_output else "TRIA_RIGHT",
        emboss=False,
    )
    if dmg.ui_show_output:
        ocol = mat_box.column(align=True)
        budget_row = ocol.row(align=True)
        budget_row.prop(dmg, "target_added_tris", text="Max +Tris")
        budget_row.prop(dmg, "simplify_strength", text="Simplify", slider=True)
        uv_row = ocol.row(align=True)
        uv_row.prop(dmg, "texel_per_meter", text="Texel")
        uv_row.prop(dmg, "texture_size", text="Size")
        ocol.prop(dmg, "apply_weighted_normal", text="Weighted Normals")
        ocol.prop(dmg, "keep_original_backup", text="Keep Original Backup")
        ocol.prop(dmg, "solver", text="Solver")

    # 6. Hero Bake / Revert Footer
    if active_entries:
        act_row = layout.row(align=True)
        act_row.scale_y = 1.55
        act_row.operator(
            "fdt.damage_bake",
            text="BAKE GAME-READY",
            depress=True,
            **icons.icon_kw("apply_green", "CHECKMARK"),
        )
        foot_row = layout.row(align=True)
        foot_row.operator("fdt.damage_rebuild", text="Refresh", icon="FILE_REFRESH")
        foot_row.operator("fdt.damage_revert", text="Revert", **icons.icon_kw("cancel_red", "LOOP_BACK"))
