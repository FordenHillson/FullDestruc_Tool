"""Scene properties for the Batch pipeline (registered as ``Scene.fdt_batch``).

All step options live on one root PropertyGroup. Project-specific values such
as Input Name and output paths stay on the scene; user presets store only the
advanced step settings through :mod:`addon.core.batch_presets`.
"""

from __future__ import annotations

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)

from .core import batch_gamemat, batch_presets
from .core.batch_common import SCOPE_ITEMS

PRESET_LOADING = False


def _preset_enum_items(self, context):
    return batch_presets.enum_items(self, context)


def _on_preset_selected(self, context):
    global PRESET_LOADING
    if PRESET_LOADING:
        return
    name = str(getattr(self, "active_preset", "") or "")
    if not name or name == batch_presets.NONE_ID:
        return
    PRESET_LOADING = True
    try:
        _ok, message = batch_presets.apply_preset(self, name)
        self.preset_status = message
        if not _ok:
            print(f"[FDT Batch] {message}")
    finally:
        PRESET_LOADING = False


# ---------------------------------------------------------------------------
# Naming helpers
# ---------------------------------------------------------------------------


class FDT_BatchObjectItem(bpy.types.PropertyGroup):
    object_name: StringProperty(name="Object Name", default="", maxlen=128)


class FDT_BatchDSTComponent(bpy.types.PropertyGroup):
    label: StringProperty(name="Component", default="", maxlen=64)
    dst_objects: CollectionProperty(type=FDT_BatchObjectItem)
    dbr_objects: CollectionProperty(type=FDT_BatchObjectItem)
    dst_index: IntProperty(name="Active DST Entry", default=0, min=0, options={"SKIP_SAVE"})
    dbr_index: IntProperty(name="Active DBR Entry", default=0, min=0, options={"SKIP_SAVE"})


# ---------------------------------------------------------------------------
# Step settings
# ---------------------------------------------------------------------------


class FDT_BatchPrepSettings(bpy.types.PropertyGroup):
    size_min: FloatProperty(
        name="Min Size (m)",
        description="Objects smaller than this size are flagged as too small",
        default=0.05,
        min=0.0,
        max=100.0,
        precision=4,
    )
    size_max: FloatProperty(
        name="Max Size (m)",
        description="Objects larger than this size are flagged as too large",
        default=2.0,
        min=0.0,
        max=100.0,
        precision=4,
    )
    size_overlay_enabled: BoolProperty(
        name="Size Color Overlay",
        description="Temporarily color objects in the viewport by size while the inspector is open",
        default=False,
    )
    checklist_debris_material: BoolProperty(
        name="Checked Debris Material",
        description="Manual check: debris materials are correct",
        default=False,
    )
    checklist_non_manifold: BoolProperty(
        name="Checked Mesh Integrity",
        description="Manual check: mesh has no non-manifold or self-intersecting faces",
        default=False,
    )
    pre_gamemat: StringProperty(
        name="Pre-Game MAT",
        description="Game material key (<name>_<GUID>) assigned to selected objects during preparation",
        default="",
    )


class FDT_BatchCleanSceneSettings(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Clean Scene", default=True)
    backup_enabled: BoolProperty(
        name="Backup Before Batch",
        description="Save a timestamped copy of the .blend before the batch modifies it",
        default=True,
    )
    backup_folder: StringProperty(
        name="Backup Folder",
        description="Leave empty to save backups next to the current .blend file",
        subtype="DIR_PATH",
        default="",
    )
    check_uv_channels: BoolProperty(name="Check UV Channels", default=True)
    max_uv_channels: IntProperty(
        name="Max UV Channels",
        description="Warn when an object has more UV channels than this",
        default=2,
        min=1,
        max=8,
    )
    check_uv_names: BoolProperty(name="Check UV Names", default=True)
    uv_name_0: StringProperty(name="UV Channel 1 Name", default="UVMap0", maxlen=64)
    uv_name_1: StringProperty(name="UV Channel 2 Name", default="UVMap1", maxlen=64)
    check_color_attributes: BoolProperty(
        name="Check Color Attributes",
        description="Report original vertex colors and store color attribute names",
        default=True,
    )


class FDT_BatchRenameSettings(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Rename", default=True)
    mode: EnumProperty(
        name="Mode",
        description="Naming scheme applied by S2 Rename",
        items=(
            ("DEFAULT", "Default", "Keep the current object name and add the LOD suffix"),
            ("FDST", "FDST", "Build names from Input Name using the FDST naming rule"),
            ("DST", "DST", "Build names from Input Name with dst / dbr component lists"),
        ),
        default="FDST",
    )
    input_name: StringProperty(
        name="Input Name",
        description="Main object name used as the prefix of FDST / DST names",
        default="",
        maxlen=128,
    )
    dst_components: CollectionProperty(type=FDT_BatchDSTComponent)
    dst_component_index: IntProperty(name="Active Component", default=0, min=0)


class FDT_BatchGeometrySettings(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Fix Geometry", default=True)
    clear_unused_materials: BoolProperty(name="Clear Unused Materials", default=True)
    apply_transforms: BoolProperty(name="Apply Transforms", default=True)
    origin_to_center: BoolProperty(name="Origin to Center", default=True)
    merge_by_distance: BoolProperty(name="Merge by Distance", default=True)
    merge_distance: FloatProperty(
        name="Merge Distance",
        default=0.001,
        min=0.0,
        max=1.0,
        precision=6,
    )
    triangulate: BoolProperty(name="Triangulate Faces", default=True)
    reset_custom_normals: BoolProperty(name="Reset Custom Normals", default=True)
    smooth_by_angle: BoolProperty(name="Smooth by Angle", default=True)
    smooth_angle: FloatProperty(
        name="Smooth Angle",
        default=30.0,
        min=0.0,
        max=180.0,
    )
    weighted_normal: BoolProperty(name="Weighted Normal", default=True)
    apply_modifiers: BoolProperty(name="Apply All Modifiers", default=True)


class FDT_BatchConvexSettings(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Generate Convex", default=True)
    convex_mode: EnumProperty(
        name="Convex Mode",
        description="How the internal convex collider builder creates the hull",
        items=(
            ("SMART", "Normal", "Analyze the shape automatically and build the hull"),
            ("LOD_CONVEX", "LOD Convex", "Simplify first, build a hull, then refine"),
        ),
        default="SMART",
    )
    use_smart_mode: BoolProperty(name="Smart Shape", default=True)
    dissolve_angle: FloatProperty(
        name="Dissolve Angle (deg)",
        default=5.0,
        min=0.0,
        max=180.0,
    )
    collapse_ratio: FloatProperty(
        name="Collapse Ratio",
        default=0.9,
        min=0.0,
        max=1.0,
    )
    use_gamemat: BoolProperty(name="Use Game MAT", default=True)
    gamemat: StringProperty(
        name="Game MAT",
        description="Game material key (<name>_<GUID>) assigned to the collider",
        default="",
    )
    use_layer_preset: BoolProperty(name="Use Layer Preset", default=True)
    layer_preset: StringProperty(name="Layer Preset", default="")
    create_com: BoolProperty(name="Create COM", default=False)


class FDT_BatchLodSettings(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Generate LOD", default=True)
    lod_count: IntProperty(
        name="LOD Count",
        description="Number of LOD levels to generate (LOD1, LOD2, ...)",
        default=2,
        min=1,
        max=4,
    )
    lod_face_stop: IntProperty(
        name="Do Not Decimate Under",
        description="Stop decimating below this face count",
        default=80,
        min=1,
        max=10000,
    )
    engine: EnumProperty(
        name="Engine",
        description="LOD generation backend",
        items=(
            ("LOD_TOOL", "LOD Tool", "Internal LOD builder using the built-in Decimate modifier", "SHADERFX", 0),
            ("BLENDER", "Blender Decimate", "Built-in Decimate modifier", "MOD_DECIM", 1),
        ),
        default="LOD_TOOL",
    )
    lod1_ratio: FloatProperty(name="LOD 1", default=0.40, min=0.01, max=0.99, subtype="FACTOR")
    lod2_ratio: FloatProperty(name="LOD 2", default=0.20, min=0.01, max=0.99, subtype="FACTOR")
    lod3_ratio: FloatProperty(name="LOD 3", default=0.10, min=0.01, max=0.99, subtype="FACTOR")
    lod4_ratio: FloatProperty(name="LOD 4", default=0.05, min=0.01, max=0.99, subtype="FACTOR")
    reduction_ratio: FloatProperty(
        name="Reduction Ratio",
        default=0.4,
        min=0.0,
        max=1.0,
        precision=2,
    )
    clean_material: BoolProperty(name="Clean Material Before LOD", default=True)
    max_concurrent: IntProperty(
        name="Max Concurrent",
        description="Maximum number of LOD jobs running at once",
        default=2,
        min=1,
        max=8,
    )
    use_collections: BoolProperty(name="Use Collections", default=True)


class FDT_BatchMeshCleanupSettings(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Mesh Cleanup", default=True)
    remove_duplicate_materials: BoolProperty(name="Remove Duplicate Materials", default=True)
    remove_unused_slots: BoolProperty(name="Remove Unused Material Slots", default=True)
    smooth_by_angle: BoolProperty(name="Smooth by Angle", default=True)
    smooth_angle: FloatProperty(
        name="Smooth Angle",
        default=30.0,
        min=0.0,
        max=180.0,
    )
    weighted_normal: BoolProperty(name="Weighted Normal", default=True)


class FDT_BatchBakeSettings(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Bake MLOD", default=True)
    resolution: IntProperty(
        name="Resolution",
        default=512,
        min=32,
        max=8192,
    )
    uv_margin: FloatProperty(
        name="UV Margin",
        default=0.0,
        min=0.0,
        max=1.0,
        precision=2,
    )
    uv_channel_name: StringProperty(
        name="Bake UV Name",
        default="MLOD_UV",
        maxlen=64,
    )
    uv_channel_index: IntProperty(
        name="Bake UV Channel",
        description="1-based UV channel used for the bake unwrap (removed from objects afterwards)",
        default=3,
        min=1,
        max=8,
    )
    use_custom_name: BoolProperty(name="Custom MLOD Name", default=True)
    custom_name: StringProperty(name="MLOD Name", default="")
    name_suffix: StringProperty(name="Name Suffix", default="")
    use_tag_name: BoolProperty(name="Add Tag Name", default=False)
    tag_name: StringProperty(name="Tag Name", default="")
    step_uv_create: BoolProperty(name="Create UV", default=True)
    step_uv_unwrap: BoolProperty(name="Unwrap UV", default=True)
    step_image_setup: BoolProperty(name="Setup Image", default=True)
    step_bake: BoolProperty(name="Bake Texture", default=True)
    step_save: BoolProperty(name="Save Image", default=True)
    step_merge: BoolProperty(name="Merge Textures", default=True)
    step_remove_uv3: BoolProperty(
        name="Remove Bake UV Channel",
        description="Remove the bake UV channel from every object except Source Bake",
        default=True,
    )
    step_remove_materials: BoolProperty(name="Remove Materials (Last LOD)", default=False)
    step_create_material: BoolProperty(
        name="Create Basic Material",
        description="Create a Principled BSDF material and plug the merged BCR texture into it",
        default=True,
    )
    use_custom_bake_path: BoolProperty(name="Custom Bake Path", default=False)
    custom_bake_path: StringProperty(name="Bake Path", default="", subtype="DIR_PATH")
    keep_source_bake: BoolProperty(name="Keep Source Bake Image", default=False)


class FDT_BatchReBakeSettings(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Re-Bake MLOD", default=False)
    last_lod_ratio: FloatProperty(
        name="Last LOD Ratio",
        default=0.05,
        min=0.01,
        max=0.99,
        subtype="FACTOR",
    )
    use_custom_texture_name: BoolProperty(name="Custom Texture Name", default=False)
    texture_name: StringProperty(
        name="Texture Name",
        description="New texture name to bake to; leave empty to reuse the S7 name",
        default="",
    )


class FDT_BatchExportSettings(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Export", default=True)
    export_path: StringProperty(name="Export Path", default="", subtype="DIR_PATH")
    non_compound: BoolProperty(name="Single Simple Collider Export", default=True)
    export_scene_hierarchy: BoolProperty(name="Export Scene Hierarchy", default=True)
    com_autocenter: BoolProperty(name="COM Autocenter", default=False)


class FDT_BatchMetaSettings(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Meta Inspector", default=True)
    auto_tag_simplygon: BoolProperty(
        name="Auto Tag When LOD Ran",
        description="Add the Simplygon tag to matching meta files when LOD generation ran",
        default=True,
    )


class FDT_BatchGameMatSettings(bpy.types.PropertyGroup):
    scan_folder: StringProperty(
        name="Game Material Folder",
        description="Folder scanned recursively for *.gamemat.meta files",
        subtype="DIR_PATH",
        default="",
    )
    auto_update: EnumProperty(
        name="Auto Update",
        description="How often the game material database rescans automatically",
        items=batch_gamemat.AUTO_UPDATE_ITEMS,
        default="OFF",
    )
    last_scan_time: FloatProperty(name="Last Scan Time", default=0.0, min=0.0)
    entry_count: IntProperty(name="Game Material Count", default=0, min=0)
    last_status: StringProperty(name="Last Scan Status", default="")


# ---------------------------------------------------------------------------
# Root group
# ---------------------------------------------------------------------------


class FDT_BatchSettings(bpy.types.PropertyGroup):
    scope: EnumProperty(
        name="Scope",
        description="Which objects the batch processes",
        items=SCOPE_ITEMS,
        default="SCENE",
    )
    abort_on_error: BoolProperty(
        name="Abort on Error",
        description="Stop the pipeline after a step fails",
        default=True,
    )

    prep: PointerProperty(type=FDT_BatchPrepSettings)
    clean_scene: PointerProperty(type=FDT_BatchCleanSceneSettings)
    fix_name: PointerProperty(type=FDT_BatchRenameSettings)
    fix_geometry: PointerProperty(type=FDT_BatchGeometrySettings)
    gen_convex: PointerProperty(type=FDT_BatchConvexSettings)
    lod: PointerProperty(type=FDT_BatchLodSettings)
    mesh_cleanup: PointerProperty(type=FDT_BatchMeshCleanupSettings)
    bake_mlod: PointerProperty(type=FDT_BatchBakeSettings)
    rebake: PointerProperty(type=FDT_BatchReBakeSettings)
    export: PointerProperty(type=FDT_BatchExportSettings)
    meta_file: PointerProperty(type=FDT_BatchMetaSettings)
    game_mat: PointerProperty(type=FDT_BatchGameMatSettings)

    # User presets (advanced settings only)
    active_preset: EnumProperty(
        name="Preset",
        description="Apply a saved advanced-settings preset",
        items=_preset_enum_items,
        update=_on_preset_selected,
    )
    preset_name: StringProperty(name="Preset Name", default="", maxlen=80)
    preset_description: StringProperty(name="Description", default="", maxlen=200)
    preset_status: StringProperty(name="Preset Status", default="")

    # UI section state
    show_prep: BoolProperty(name="Preparation", default=True)
    show_presets: BoolProperty(name="Presets", default=False)
    show_game_mat: BoolProperty(name="Game MAT", default=False)
    show_advanced: BoolProperty(name="Advanced Settings", default=False)
    show_results: BoolProperty(name="Results", default=True)
    show_step_clean_scene: BoolProperty(default=False)
    show_step_rename: BoolProperty(default=False)
    show_step_geometry: BoolProperty(default=False)
    show_step_convex: BoolProperty(default=False)
    show_step_lod: BoolProperty(default=False)
    show_step_mesh_cleanup: BoolProperty(default=False)
    show_step_bake: BoolProperty(default=False)
    show_step_export: BoolProperty(default=False)
    show_step_meta: BoolProperty(default=False)

    # Runtime progress (never saved in the .blend)
    is_running: BoolProperty(name="Running", default=False, options={"SKIP_SAVE"})
    progress_step: StringProperty(name="Current Step", default="", options={"SKIP_SAVE"})
    progress_label: StringProperty(name="Progress Label", default="", options={"SKIP_SAVE"})
    progress_current: IntProperty(name="Progress Current", default=0, min=0, options={"SKIP_SAVE"})
    progress_total: IntProperty(name="Progress Total", default=0, min=0, options={"SKIP_SAVE"})
    last_error: StringProperty(name="Last Error", default="", options={"SKIP_SAVE"})

    # Last report JSON (persisted with the scene)
    report_json: StringProperty(name="Last Report", default="")


CLASSES = (
    FDT_BatchObjectItem,
    FDT_BatchDSTComponent,
    FDT_BatchPrepSettings,
    FDT_BatchCleanSceneSettings,
    FDT_BatchRenameSettings,
    FDT_BatchGeometrySettings,
    FDT_BatchConvexSettings,
    FDT_BatchLodSettings,
    FDT_BatchMeshCleanupSettings,
    FDT_BatchBakeSettings,
    FDT_BatchReBakeSettings,
    FDT_BatchExportSettings,
    FDT_BatchMetaSettings,
    FDT_BatchGameMatSettings,
    FDT_BatchSettings,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.fdt_batch = PointerProperty(type=FDT_BatchSettings)


def unregister():
    if hasattr(bpy.types.Scene, "fdt_batch"):
        del bpy.types.Scene.fdt_batch
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
