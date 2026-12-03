"""Scene settings for the Fracture tool (ported from Red Panda ``RP_FractureSettingsNode``).

Every fracture setting of Red Panda comes across with the same identifier and default
(so damage-preset JSON files stay interchangeable). Not ported: the ``ab_*`` Apple Bite
settings and ``RP_AppleBiteItem`` (FullDestruc has its own Apple Bite).

Differences from Red Panda:
* no ``SKIP_SAVE`` — settings are kept in the .blend;
* ``ui_mode`` only has ``FRACTURE`` / ``PHYSICS`` (default ``FRACTURE``);
* new ``fracture_method`` (Auto / Cell Fracture / Built-in) because Cell Fracture is an
  optional extension on Blender 5.2.

Registered as ``bpy.types.Scene.fdt_fracture``.
"""

from __future__ import annotations

import bpy
from bpy.props import (
    BoolProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)

from .core import fracture, fracture_geonodes

_DAMAGE_PRESET_ITEMS_CACHE: list = []  # Blender needs Python to keep dynamic enum strings alive


def invalidate_damage_preset_items() -> None:
    _DAMAGE_PRESET_ITEMS_CACHE.clear()


def _damage_preset_items(self, context):
    names = fracture.list_damage_presets()
    if names:
        items = [(fracture.PRESET_NONE, "— Select —", "Preset to load")]
        items.extend((n, n, f"Load damage preset: {n}") for n in names)
    else:
        items = [(fracture.PRESET_NONE, "(Empty)", "No presets yet — press Save to create one")]
    _DAMAGE_PRESET_ITEMS_CACHE[:] = items
    return _DAMAGE_PRESET_ITEMS_CACHE


def _update_damage_preset(self, context):
    name = getattr(self, "damage_preset", fracture.PRESET_NONE)
    if name != fracture.PRESET_NONE:
        fracture.load_damage_preset_from_name(self, name)


def _update_geonodes(self, context):
    fracture_geonodes.sync_roughness_groups(self)


def _update_shell_offset(self, context):
    fracture.update_shell_offset(self)


def _update_material(self, context):
    fracture.update_inner_material(self)
    fracture_geonodes.sync_roughness_groups(self)


def _update_solver(self, context):
    fracture.update_solver(self)


def _update_manual_points(self, context):
    fracture.update_manual_points(self, context)


class FDT_FractureSettings(bpy.types.PropertyGroup):
    # --- Cells -------------------------------------------------------------
    point_mode: EnumProperty(
        name="Cell Mode",
        description="How the cut points are distributed",
        items=[("AUTO", "Auto (Random)", "Random points automatically")],
        default="AUTO",
    )
    custom_cell_collection: PointerProperty(
        name="Cell Collection",
        description="Collection with objects to use as fracture cells (reserved — unused, same as Red Panda)",
        type=bpy.types.Collection,
    )
    fracture_method: EnumProperty(
        name="Method",
        description="Cell generator: Cell Fracture (extension) or FullDestruc's built-in Voronoi",
        items=fracture.METHOD_ITEMS,
        default="AUTO",
    )
    cell_margin: FloatProperty(
        name="Cell Gap",
        description="Gap between cells (positive = shrink inward, negative = expand outward)",
        default=0.0, min=-0.1, max=0.3, step=1, precision=3,
    )
    fracture_seed_mode: EnumProperty(
        name="Seed Domain",
        description="How the Voronoi cut point positions are determined",
        items=[
            ("CLASSIC", "Classic", "Particle volume (Layers=1) or BVH grid (Layers>1)"),
            ("OCCUPANCY", "Occupancy Grid", "Voxel occupancy + dilate — good for L/T shapes"),
        ],
        default="CLASSIC",
    )
    shell_offset: FloatProperty(
        name="Shell Offset",
        description="Expand the shell after the original Boolean (adjusts in realtime)",
        default=0.01, min=0.0, max=10.0, soft_max=10.0, precision=4,
        update=_update_shell_offset,
    )
    pieces: IntProperty(name="Pieces", description="Number of pieces you want", default=10, min=1, max=100)
    fracture_layers: IntProperty(name="Layers", description="Number of cut layers — more layers cut finer",
                                 default=1, min=1, soft_max=10)

    # --- Damage presets ----------------------------------------------------
    damage_preset_name: StringProperty(name="Preset Name", default="")
    damage_preset: EnumProperty(name="Damage Preset", items=_damage_preset_items, update=_update_damage_preset)

    # --- Manual points (RP visualiser compatibility) -----------------------
    manual_point_size: FloatProperty(name="Point Size", description="Size of the points shown in the viewport",
                                     default=0.05, min=0.01, max=100.0, update=_update_manual_points)
    manual_point_color: FloatVectorProperty(name="Point Color", description="Color of the points shown", subtype="COLOR",
                                            size=4, default=(1.0, 0.2, 0.2, 1.0), min=0.0, max=1.0,
                                            update=_update_manual_points)

    # --- Step 2 options ----------------------------------------------------
    solver: EnumProperty(
        name="Boolean Solver",
        description="How the Boolean is computed (Fast = Float in Blender 5.2)",
        items=[("FAST", "Fast", "Fast but may produce errors"), ("EXACT", "Exact", "Accurate but slower")],
        default="EXACT", update=_update_solver,
    )
    separate_loose: BoolProperty(name="Separate Loose Parts", description="Separate parts that are not connected", default=True)
    remove_debris: BoolProperty(name="Remove Tiny Debris", description="Delete small unwanted debris pieces", default=True)
    debris_threshold: FloatProperty(name="Debris Threshold (m)", description="Minimum size in meters — pieces smaller than this are deleted",
                                    default=0.015, min=0.0, soft_max=0.5)
    inner_material: PointerProperty(name="Inner Material", description="Material for the inner surfaces created by the cut",
                                    type=bpy.types.Material, update=_update_material)
    uv_unwrap_step2: BoolProperty(name="UV Unwrap", description="Unwrap UVs on the cut faces in Step 2", default=True)
    uv_unwrap_method: EnumProperty(
        name="Unwrap Method",
        description="Which faces to unwrap UVs for",
        items=[("CUT_FACES", "Cut Faces Only", "Unwrap only the cut faces from the Boolean"),
               ("MATERIAL", "By Inner Material", "Unwrap every face using the inner material")],
        default="CUT_FACES",
    )
    target_tpm: FloatProperty(name="Target Texel (px/m)", description="Target texel density per meter used to scale the UVs",
                              default=512.0, min=1.0)

    # --- Damage / roughness (live) -----------------------------------------
    swell_amount: FloatProperty(name="Swell", description="Swell/shrink the surface — positive = bulge out, negative = shrink in",
                                default=0.0, min=-5.0, soft_max=5.0, update=_update_geonodes)
    noise_scale: FloatProperty(name="Noise", description="Noise pattern size — lower is coarser",
                               default=1.0, min=0.01, max=1.0, update=_update_geonodes)
    noise_amplitude: FloatProperty(name="Distortion", description="Strength of the distortion — higher is more jagged",
                                   default=1.0, min=0.0, soft_max=10.0, update=_update_geonodes)
    voxel_amount: IntProperty(name="Voxel Amount",
                              description="Voxel resolution of the 2nd Mesh to Volume — lower is coarser, higher is finer",
                              default=30, min=1, soft_max=64, update=_update_geonodes)
    merge_distance: FloatProperty(name="Merge Distance", description="Merge by Distance after Triangulate (NoBool GeoNode)",
                                  default=0.3, min=0.0, soft_max=1.0, precision=5, update=_update_geonodes)
    cutter_scale: FloatProperty(
        name="Cutter Scale",
        description="Scale each Voronoi cutter larger than the real model (keeps the outer surface smooth)",
        default=1.05, min=1.0, soft_max=1.3, update=_update_geonodes,
    )
    target_scale: FloatProperty(name="Scale Front Only", description="Scale only the front (thinnest) side — negative = expand outward",
                                default=0.0, min=-1.0, max=1.0, update=_update_geonodes)
    global_scale: FloatProperty(name="Scale Global", description="Scale all sides together",
                                default=1.0, min=0.01, soft_max=5.0, update=_update_geonodes)
    use_advanced_edge: BoolProperty(name="Advanced Settings", description="Show advanced settings",
                                    default=False, update=_update_geonodes)
    use_chipped_edge: BoolProperty(name="Enable Chipped Damage", description="Enable the chipped edge effect",
                                   default=True, update=_update_geonodes)
    show_options: BoolProperty(name="Options", default=False)
    apply_target: BoolProperty(
        name="Apply All",
        description="Choose whether to apply to everything or only the selection (on = all, off = selected only)",
        default=True,
    )

    # --- Physics -----------------------------------------------------------
    phys_cascade: BoolProperty(name="Animated Cascade", description="Enable the piece-by-piece break animation", default=False)
    phys_cascade_axis: EnumProperty(
        name="Direction",
        description="Direction the break starts from",
        items=[("+Z", "+Z", "Bottom to top"), ("-Z", "-Z", "Top to bottom"), ("+Y", "+Y", "Back to front"),
               ("-Y", "-Y", "Front to back"), ("+X", "+X", "Left to right"), ("-X", "-X", "Right to left")],
        default="-Z",
    )
    phys_start_frame: IntProperty(name="Start Frame", description="Animation start frame", default=1, min=1)
    phys_duration: IntProperty(name="Duration", description="Animation duration in frames", default=30, min=1)
    phys_cascade_percent: FloatProperty(name="Effect %", description="Percentage of pieces affected",
                                        default=100.0, min=0.0, max=100.0, subtype="PERCENTAGE")

    # --- UI ----------------------------------------------------------------
    ui_mode: EnumProperty(
        name="Mode",
        description="Switch working mode",
        items=[("FRACTURE", "Fracture", "Piece cutting mode"), ("PHYSICS", "Physics", "Physics setup mode")],
        default="FRACTURE",
    )
    show_panel: BoolProperty(name="Show Panel", default=False)


CLASSES = (FDT_FractureSettings,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.fdt_fracture = PointerProperty(type=FDT_FractureSettings)


def unregister():
    if hasattr(bpy.types.Scene, "fdt_fracture"):
        del bpy.types.Scene.fdt_fracture
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
