"""N-Panel detail view for the Fracture rail tab (ported from Red Panda ``Fracture_Panel.py``).

Pure draw helpers — no Panel class. Same sections as Red Panda's fracture panel
(Fracture: counts / seed domain / inner material / Step 1 + Advanced / Step 2 +
options; Physics: rigid body, playback, clean, cascade). The Apple Bite mode is not
drawn here: FullDestruc's own Apple Bite tab replaces it.
"""

from __future__ import annotations

import bpy

from ..core import fracture


def _material_row(layout, settings, prop: str, placeholder: str):
    row = layout.row(align=True)
    if getattr(settings, prop) is None:
        row.alert = True
    try:
        row.prop(settings, prop, text="", placeholder=placeholder)
    except TypeError:
        row.prop(settings, prop, text="")
    return row


def draw_advanced_settings(layout, settings, mode: str = "EXPLODE") -> None:
    col = layout.column(align=True)
    col.prop(settings, "use_chipped_edge", text="Enable Damage", icon="MOD_BOOLEAN")
    if settings.use_chipped_edge:
        row = col.row(align=True)
        row.prop(settings, "damage_preset", text="Preset")
        row.operator("fdt.fracture_preset_load", text="", icon="IMPORT")
        row.operator("fdt.fracture_preset_save", text="", icon="FILE_TICK")
        row.operator("fdt.fracture_preset_delete", text="", icon="TRASH")
        col.separator()
    col.prop(settings, "noise_scale")
    col.prop(settings, "noise_amplitude")
    col.prop(settings, "swell_amount")
    col.prop(settings, "voxel_amount")
    col.prop(settings, "merge_distance")
    col.prop(settings, "cutter_scale")
    col.prop(settings, "target_scale")
    col.prop(settings, "global_scale")
    col.separator()
    col.operator("fdt.fracture_reset_advanced", text="Reset to Default", icon="LOOP_BACK").mode = mode


def draw_apply_options(layout, settings) -> None:
    split = layout.split(factor=0.45, align=False)
    col_solver = split.column(align=True)
    col_solver.label(text="Boolean Solver")
    col_solver.prop(settings, "solver", text="")

    col_uv = split.column(align=True)
    row_uv = col_uv.row(align=True)
    row_uv.prop(settings, "uv_unwrap_step2", text="UV Unwrap")
    if settings.uv_unwrap_step2:
        row_uv.prop(settings, "target_tpm", text="px/m")
        col_uv.prop(settings, "uv_unwrap_method", text="")

    layout.separator()
    layout.prop(settings, "separate_loose")
    if settings.separate_loose:
        row = layout.row(align=True)
        row.prop(settings, "remove_debris", text="Remove Tiny Debris")
        if settings.remove_debris:
            row.prop(settings, "debris_threshold", text="")


def _draw_fracture_mode(layout, context, settings) -> None:
    box = layout.box()
    col = box.column(align=True)
    row = col.row(align=True)
    row.prop(settings, "pieces")
    row.prop(settings, "fracture_layers")
    col.prop(settings, "fracture_seed_mode", text="Seed Domain")
    if settings.fracture_seed_mode == "OCCUPANCY":
        col.label(text="Cell Gap (neg) expands occupancy case", icon="INFO")
    col.prop(settings, "cell_margin")
    row = col.row(align=True)
    row.prop(settings, "fracture_method", text="Method")
    if settings.fracture_method != "BUILTIN" and not fracture.cell_fracture_available():
        hint = col.row()
        hint.enabled = False
        hint.label(text="Cell Fracture not enabled (auto-enable / Built-in)", icon="INFO")
    _material_row(col, settings, "inner_material", "Inner Material")

    step_col = col.column(align=True)

    box1 = step_col.box()
    row1 = box1.row(align=True)
    row1.scale_y = 1.5
    row1.operator("fdt.fracture_generate", text="Step 1: Generate Cutters", icon="NODETREE")
    row1.prop(settings, "use_advanced_edge", text="", icon="PREFERENCES", toggle=True)
    if settings.use_advanced_edge:
        draw_advanced_settings(box1, settings, "EXPLODE")

    box2 = step_col.box()
    row2 = box2.row(align=True)
    row2.scale_y = 1.5
    row2.operator("fdt.fracture_apply", text="Step 2: Apply Cutters & UVs", icon="CHECKMARK")
    row2.prop(settings, "apply_target", text="",
              icon="OUTLINER_COLLECTION" if settings.apply_target else "RESTRICT_SELECT_OFF", toggle=True)
    row2.prop(settings, "show_options", text="", icon="PREFERENCES", toggle=True)
    if settings.show_options:
        draw_apply_options(box2.column(align=True), settings)

    row3 = step_col.row(align=True)
    row3.alert = True
    row3.operator("fdt.fracture_cancel", text="Cancel Fracture", icon="CANCEL")


def _draw_physics_mode(layout, context, settings) -> None:
    box = layout.box()
    col = box.column(align=True)
    row = col.row(align=True)
    row.operator("fdt.fracture_add_rigid_body", text="Add Rigid Body", icon="RIGID_BODY")
    row.operator("fdt.fracture_add_collision", text="Add Collision", icon="MOD_PHYSICS")

    row = col.row(align=True)
    row.operator("fdt.fracture_play_animation", text="", icon="REW").action = "START"
    row.operator("fdt.fracture_play_animation", text="", icon="PLAY").action = "PLAY"
    row.operator("fdt.fracture_play_animation", text="", icon="FF").action = "END"

    col.operator("fdt.fracture_clean_rigid_body", text="Clean Selected").scope = "SELECTED"
    col.operator("fdt.fracture_clean_rigid_body", text="Clean All Scene").scope = "SCENE"

    box2 = layout.box()
    col2 = box2.column(align=True)
    col2.prop(settings, "phys_cascade", icon="PLAY_REVERSE")
    if settings.phys_cascade:
        col2.prop(settings, "phys_cascade_axis")
        col2.prop(settings, "phys_start_frame")
        col2.prop(settings, "phys_duration")
        col2.prop(settings, "phys_cascade_percent")


def draw_fracture(layout: bpy.types.UILayout, context: bpy.types.Context, force_open: bool = True) -> None:
    """Fracture tab body. ``force_open=False`` adds Red Panda's collapsible header (``show_panel``)."""
    settings = getattr(context.scene, "fdt_fracture", None)
    if settings is None:
        layout.label(text="Fracture settings not registered", icon="ERROR")
        return

    if not force_open:
        row = layout.row(align=True)
        row.label(text="Fracture", icon="MOD_PHYSICS")
        row.prop(settings, "show_panel", text="", emboss=False,
                 icon="TRIA_DOWN" if settings.show_panel else "TRIA_RIGHT")
        if not settings.show_panel:
            return

    panel_box = layout.box()
    panel_box.row(align=True).prop(settings, "ui_mode", expand=True)
    if settings.ui_mode == "PHYSICS":
        _draw_physics_mode(panel_box, context, settings)
    else:
        _draw_fracture_mode(panel_box, context, settings)
