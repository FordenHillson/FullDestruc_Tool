"""Scene properties for the tools ported from Red Panda (Naming / Cleanup / Batch / Type View)."""

from __future__ import annotations

import bpy
from bpy.props import (
    BoolProperty,
    BoolVectorProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)

from .core import batch_common, cleanup, naming


# ---------------------------------------------------------------------------
# Cleanup (Phase 4)
# ---------------------------------------------------------------------------


class FDT_CleanupSettings(bpy.types.PropertyGroup):
    scope: EnumProperty(name="Scope", items=cleanup.SCOPE_ITEMS, default="OBJECT")
    suffix: StringProperty(name="Suffix", description="Used with Scope = Suffix, e.g. _LOD0 or _Cut", default="")

    delete_material: PointerProperty(name="Material", type=bpy.types.Material,
                                     description="Delete every face using this material, then remove the emptied slot")
    delete_match_numbered: BoolProperty(name="Match .001", default=False,
                                        description="Treat bricks.001 / bricks.002 as the same material as bricks")

    replace_source: PointerProperty(name="Old", type=bpy.types.Material)
    replace_target: PointerProperty(name="New", type=bpy.types.Material)
    replace_match_numbered: BoolProperty(name="Match .001", default=True,
                                         description="Replace Old.001 / Old.002 as well")
    replace_merge_slots: BoolProperty(name="Merge Same Slots", default=True,
                                      description="Merge slots that end up as the same material after replacing")

    fix_fallback: PointerProperty(name="Fallback", type=bpy.types.Material,
                                  description="Faces pointing at empty/out-of-range slots use this material (empty = use the first slot)")

    unify_uv_sets: BoolProperty(name="Unify UV Sets", default=False, description="Rename UVs sequentially as UVMap0, UVMap1 …")
    remove_duplicated_materials: BoolProperty(name="Remove .001 Materials", default=False,
                                              description="Rename bricks.001 back to bricks when the original exists")
    merge_duplicate_slots: BoolProperty(name="Merge Duplicate Slots", default=False)
    remove_vertex_color: BoolProperty(name="Remove Vertex Color", default=False)
    add_weighted_normal: BoolProperty(name="Add Weighted Normal", default=False)
    remove_extra_lods: BoolProperty(name="Remove Extra LODs From Name", default=False)

    ui_texture: BoolProperty(name="Find Texture", default=True)
    ui_delete: BoolProperty(name="Delete by Material", default=False)
    ui_replace: BoolProperty(name="Replace Material", default=False)
    ui_fix: BoolProperty(name="Fix Mat Slots", default=False)
    ui_checklist: BoolProperty(name="Checklist", default=False)
    last_report: StringProperty(default="", options={"SKIP_SAVE"})


# ---------------------------------------------------------------------------
# Naming (Phase 2)
# ---------------------------------------------------------------------------


_ZONE_ITEMS_CACHE: list = []  # Blender needs Python to keep dynamic enum strings alive


def _zone_registry_items(self, context):
    from .core import zone_registry

    items = [("NONE", "—", "Do not use the Zone Registry (type manually)")]
    scene = getattr(context, "scene", None) if context else None
    try:
        items.extend(zone_registry.iter_zone_items(scene))
    except Exception:
        pass
    _ZONE_ITEMS_CACHE[:] = items
    return _ZONE_ITEMS_CACHE


def _on_zone_pick(self, context):
    """Registry token → ID / VIS fields (``ID-A_VIS-!B#A`` fills both)."""
    if self.zone_pick == "NONE":
        return
    from .core import zone_registry

    token = zone_registry.zone_token(self.zone_pick, getattr(context, "scene", None))
    id_tok, vis_tok = naming.parse_zone_token(token)
    self.id_text = id_tok
    if vis_tok:
        self.vis_text = vis_tok


class FDT_NamingSettings(bpy.types.PropertyGroup):
    # Set Name ID
    zone_pick: EnumProperty(name="Zone", items=_zone_registry_items, update=_on_zone_pick,
                            description="Pick a token from the Zone Registry (ID-A_VIS-… is split into ID and VIS automatically)")
    id_text: StringProperty(name="ID", default="", description="e.g. A, B2, Base")
    vis_text: StringProperty(name="VIS", default="", description="Condition, e.g. !A#B (letters, digits, ! ^ @ #)")
    set_lod: EnumProperty(name="LOD", items=naming.LOD_ITEMS, default="KEEP")

    # Validate Name
    scope: EnumProperty(name="Scope", items=naming.SCOPE_ITEMS, default="OBJECT")
    use_fix_socket: BoolProperty(name="Fix socket", default=True,
                                 description="Fix socket_ names from ebt_resource_reference (runs first, in every step and mode)")
    use_rename_base: BoolProperty(name="Name Base", default=False)
    base_name: StringProperty(name="Base", default="", description="Face name to use instead of the _FDST_ prefix")
    use_lod_suffix: BoolProperty(name="Suffix LOD#", default=False)
    validate_lod: EnumProperty(name="LOD", items=[(str(i), f"LOD{i}", "") for i in range(7)], default="0")
    use_delete_no_polygon: BoolProperty(name="Delete no-polygon", default=False)
    use_clean_duplicate: BoolProperty(name="Clean .###", default=False)
    use_merge: BoolProperty(name="Merge same condition", default=False)
    merge_prefix: StringProperty(name="Merge Prefix", default="merged_group")

    ui_set: BoolProperty(name="Set Name ID", default=True)
    ui_validate: BoolProperty(name="Validate Name", default=False)
    ui_merge: BoolProperty(name="Merge", default=False)
    ui_view: BoolProperty(name="Type View", default=False)
    last_report: StringProperty(default="", options={"SKIP_SAVE"})


# ---------------------------------------------------------------------------
# Type view filter
# ---------------------------------------------------------------------------


def _on_view_changed(self, context):
    if getattr(context, "view_layer", None) is None:
        return
    from .core import type_visibility

    if self.enabled:
        type_visibility.apply(context, self)
    else:
        type_visibility.restore_all(context)


class FDT_TypeViewZone(bpy.types.PropertyGroup):
    token: StringProperty()
    visible: BoolProperty(name="Visible", default=True, update=lambda s, c: _on_view_changed(c.scene.fdt_type_view, c))


class FDT_TypeViewSettings(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Type View", default=False, update=_on_view_changed,
                          description="Toggle type-based visibility filtering (LOD / Collider / Socket / Light / Zone) — never touches the source folders")
    use_lods: BoolProperty(name="LOD", default=True, update=_on_view_changed)
    lods: BoolVectorProperty(name="LODs", size=8, default=(True,) * 8, update=_on_view_changed)
    use_colliders: BoolProperty(name="Collider", default=True, update=_on_view_changed)
    collider_collision: BoolProperty(name="Collision", default=True, update=_on_view_changed)
    collider_fire: BoolProperty(name="Fire", default=True, update=_on_view_changed)
    collider_view: BoolProperty(name="View", default=True, update=_on_view_changed)
    use_other: BoolProperty(name="Other", default=True, update=_on_view_changed)
    other_socket: BoolProperty(name="Socket", default=True, update=_on_view_changed)
    other_occ: BoolProperty(name="OCC", default=True, update=_on_view_changed)
    use_light: BoolProperty(name="Light", default=True, update=_on_view_changed)
    light_bsp: BoolProperty(name="BSP", default=True, update=_on_view_changed)
    light_prt: BoolProperty(name="PRT", default=True, update=_on_view_changed)
    light_prtvol: BoolProperty(name="PRTVOL", default=True, update=_on_view_changed)
    light_boxvol: BoolProperty(name="BOXVOL", default=True, update=_on_view_changed)
    light_vl: BoolProperty(name="VL", default=True, update=_on_view_changed)
    use_zones: BoolProperty(name="Zone", default=True, update=_on_view_changed)
    zones: CollectionProperty(type=FDT_TypeViewZone)


# ---------------------------------------------------------------------------
# Batch (Phase 5)
# ---------------------------------------------------------------------------


# Settings mirror Red Panda ``RP_Batching_V2/props/batch_props.py``: same
# sub-group / attribute names, defaults and Thai descriptions, so Red Panda
# preset JSON (``"sub.attr": value``) applies unchanged. Unlike Red Panda the
# options are saved in the .blend (no ``SKIP_SAVE``). GAMEMAT / Layer Preset are
# strings (picked through a search popup) so a stored value survives list changes.


class FDT_BatchPreGameMatEntry(bpy.types.PropertyGroup):
    """One Pre-GameMat entry — one gamemat with its object names."""
    gamemat: StringProperty(name="GameMat")
    object_names: StringProperty(name="Object Names")  # comma-separated


class FDT_BatchCleanScene(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Clean Scene", default=True, description="Enable/disable the scene cleanup step")
    visible_all: BoolProperty(name="Visible All Objects", default=True,
                              description="Make every object visible before processing starts")
    remove_small: BoolProperty(name="Remove Small Objects", default=True,
                               description="Delete objects smaller than the Min Size value")
    min_size: FloatProperty(name="Min Size (m)", default=0.5, min=0.0, max=100.0,
                            description="Minimum size in meters — objects smaller than this are deleted")
    remove_empty: BoolProperty(name="Remove Empty Objects", default=True,
                               description="Delete empty objects with no data from the scene")
    remove_unused_slots: BoolProperty(name="Remove Unused Material Slots", default=True,
                                      description="Remove material slots that have no faces using them")
    purge_data: BoolProperty(name="Purge Unused Data", default=True,
                             description="Purge Mesh/Material/Texture data blocks that no object references")
    clean_uv: BoolProperty(name="Keep First N Only", default=True,
                           description="Keep only the first N UV channels (normally 2) to avoid errors during Bake")
    uv_keep_count: IntProperty(name="Keep Count", default=2, min=1, max=8,
                               description="Number of first UV channels to keep")


class FDT_BatchFixName(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Fix Name", default=True, description="Enable/disable the object renaming step")
    preset: EnumProperty(
        name="Preset",
        description="Naming scheme — DEFAULT keeps the current name, FDST uses the Fracture name structure",
        items=[
            ("DEFAULT", "Default", "Keep the object's current name + _LOD0"),
            ("FDST", "FDST", "Build names as Input+(FDST+ID+VIS)+dbr+LOD"),
        ],
    )
    input_name: StringProperty(name="Input Name", default="",
                               description="Main object name — used as the prefix of FDST-style names")


class FDT_BatchFixGeometry(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Fix Geometry", default=True, description="Enable/disable the geometry cleanup step")
    reveal_hidden: BoolProperty(name="Reveal Hidden Faces", default=True,
                                description="Reveal all hidden faces, edges and vertices before processing")
    apply_transforms: BoolProperty(name="Apply Transforms", default=True,
                                   description="Apply the object's Scale / Rotation / Location before processing")
    merge_by_distance: BoolProperty(name="Merge by Distance", default=True,
                                    description="Merge vertices that are closer than the given distance")
    merge_distance: FloatProperty(name="Merge Distance", default=0.0001, min=0.0, max=1.0, precision=5,
                                  description="Maximum distance in meters between vertices that get merged")
    delete_loose: BoolProperty(name="Delete Loose", default=True,
                               description="Delete floating vertices and edges not connected to any face")
    limited_dissolve: BoolProperty(name="Limited Dissolve", default=True,
                                   description="Merge nearly coplanar faces to reduce the polygon count")
    dissolve_angle: FloatProperty(name="Dissolve Angle", default=5.0, min=0.0, max=180.0,
                                  description="Maximum angle between faces that get dissolved together")
    triangulate: BoolProperty(name="Triangulate Faces", default=True,
                              description="Convert every face to triangles (required before export)")
    remove_vcol: BoolProperty(name="Remove Vertex Color", default=True, description="Remove vertex color data from the mesh")
    reset_vectors: BoolProperty(name="Reset Vectors", default=True,
                                description="Reset custom normal vectors so they are recalculated")
    auto_smooth: BoolProperty(name="Auto Smooth", default=True,
                              description="Enable Auto Smooth to compute normals from edge angles automatically")
    auto_smooth_angle: FloatProperty(name="Smooth Angle", default=30.0, min=0.0, max=180.0,
                                     description="Angle that splits hard edges from soft edges for Auto Smooth")
    weighted_normal: BoolProperty(name="Weighted Normal", default=True,
                                  description="Use the Weighted Normal modifier for more uniform smoothing")
    apply_modifiers: BoolProperty(name="Apply Modifiers After", default=True,
                                  description="Apply all remaining modifiers at the end of the Fix Geometry step")


class FDT_BatchGenConvex(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Generate Convex", default=True, description="Enable/disable the UCX convex collider step")
    convex_mode: EnumProperty(
        name="Convex Mode", description="How to build the convex collider",
        items=[
            ("SMART", "Normal", "Let Collider Maker analyze the shape automatically"),
            ("LOD_CONVEX", "Simplygon (SDK)", "Duplicate → Convex Hull → decimate → Convex Hull again (non-blocking)"),
        ],
        default="SMART",
    )
    use_smart_mode: BoolProperty(name="Smart Shape", default=True,
                                 description="Auto-calculate dissolve angle & merge distance per object (Smart Mode)")
    dissolve_angle: FloatProperty(name="Dissolve Angle (deg)", default=5.0, min=0.0, max=180.0,
                                  description="Dissolve angle for simplifying the collider — higher = simpler")
    collapse_ratio: FloatProperty(name="Collapse Ratio", default=0.9, min=0.0, max=1.0,
                                  description="Polygon collapse ratio of the collider — lower = simpler and smaller collider")
    use_gamemat: BoolProperty(name="Use GAMEMAT", default=True,
                              description="Assign a GAMEMAT material to the collider to define its physics properties")
    gamemat: StringProperty(name="GAMEMAT", default="", description="GAMEMAT material to assign to the collider")
    use_layer_preset: BoolProperty(name="Use Layer Preset", default=True,
                                   description="Assign a Layer Preset to the collider for layer grouping")
    layer_preset: StringProperty(name="Layer Preset", default="", description="Layer preset to assign to the collider")
    create_com: BoolProperty(name="Create COM", default=False,
                             description="Create a Center of Mass (COM) object together with the collider")


_LOD_ENGINES = [
    ("SIMPLYGON", "Simplygon (SDK)", "Simplygon 10 SDK", "SHADERFX", 0),
    ("PYMESHLAB", "PyMeshLab (UV-QEM)", "UV-aware QEM via PyMeshLab", "MESH_DATA", 1),
    ("BLENDER", "Blender Decimate (fallback)", "Built-in Decimate modifier", "MOD_DECIM", 2),
]


class FDT_BatchSimplygon(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Simplygon LOD", default=True, description="Enable/disable the Simplygon LOD generation step")
    lod_count: IntProperty(name="LOD Count", default=2, min=1, max=4,
                           description="Number of LOD levels to generate (LOD1, LOD2, ...)")
    lod_face_stop: IntProperty(name="Do Not Decimate Under", default=80, min=1, max=10000,
                               description="Minimum face count for an LOD — below this, decimation stops or copies (COPY) instead")
    engine: EnumProperty(name="Engine", items=_LOD_ENGINES, default="SIMPLYGON")
    lod1_ratio: FloatProperty(name="LOD 1", default=0.40, min=0.01, max=0.99, subtype="FACTOR",
                              description="Target face ratio for LOD 1")
    lod2_ratio: FloatProperty(name="LOD 2", default=0.20, min=0.01, max=0.99, subtype="FACTOR",
                              description="Target face ratio for LOD 2")
    lod3_ratio: FloatProperty(name="LOD 3", default=0.10, min=0.01, max=0.99, subtype="FACTOR",
                              description="Target face ratio for LOD 3")
    lod4_ratio: FloatProperty(name="LOD 4", default=0.05, min=0.01, max=0.99, subtype="FACTOR",
                              description="Target face ratio for LOD 4")
    reduction_ratio: FloatProperty(name="Reduction Ratio", default=0.4, min=0.0, max=1.0, precision=2,
                                   description="Polygon reduction per LOD — 0.4 = keep 40% of the original polygons")
    clean_material: BoolProperty(name="Clean Material Before Simplygon", default=True,
                                 description="Strip material nodes before sending to Simplygon — EBT restores them after Simplygon finishes")
    sg_max_concurrent: IntProperty(name="Max Concurrent", default=2, min=1, max=8,
                                   description="Maximum number of Simplygon processes running at once — lower this if you get crashes often")
    use_collections: BoolProperty(name="Use Collections", default=True,
                                  description="Group generated LODs into the _LODs collection (disable to leave them together)")


class FDT_BatchMeshCleanup(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Mesh Cleanup", default=True, description="Enable/disable the mesh cleanup step before export")
    del_custom_prop: BoolProperty(name="Delete Custom Props", default=True,
                                  description="Delete all custom properties from the objects")
    remove_dup_mats: BoolProperty(name="Remove Duplicate Materials", default=True,
                                  description="Remove duplicate materials, keeping only the first one")
    remove_unused_slots: BoolProperty(name="Remove Unused Material Slots", default=True,
                                      description="Remove material slots that have no faces using them")
    remove_vcol: BoolProperty(name="Remove Vertex Color", default=True, description="Remove vertex color data from the mesh")
    reset_vectors: BoolProperty(name="Reset Vectors", default=True, description="Reset custom normal vectors so they are recalculated")
    smooth_by_angle: BoolProperty(name="Smooth by Angle", default=True,
                                  description="Apply smooth shading according to the edge angle below")
    smooth_angle: FloatProperty(name="Angle", default=30.0, min=0.0, max=180.0,
                                description="Angle that splits hard edges from soft edges")
    create_collections: BoolProperty(name="Create Collections", default=True,
                                     description="Sort objects into collections per asset")


class FDT_BatchBakeMlod(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Bake MLOD", default=True, description="Enable/disable the MLOD texture bake step")
    resolution: IntProperty(name="Resolution", default=512, min=32, max=8192,
                            description="Baked texture size in pixels (e.g. 512, 1024, 2048)")
    uv_margin: FloatProperty(name="UV Margin", default=0.0, min=0.0, max=1.0, precision=2,
                             description="Padding between UV islands on the texture (0 = no padding)")
    use_custom_name: BoolProperty(name="Custom MLOD Name", default=True,
                                  description="Use a custom name for the MLOD instead of the automatic object name")
    custom_name: StringProperty(name="MLOD Name", default="", description="Custom MLOD name")
    name_suffix: StringProperty(name="Name Suffix", default="", description="Suffix appended to the MLOD name")
    use_tag_name: BoolProperty(name="Add Tag Name", default=False,
                               description="Append a tag name to the MLOD name before _mlod, e.g. BOX_01_FD_mlod")
    tag_name: StringProperty(name="Tag Name", default="",
                             description="Tag to append after the input/custom name, e.g. FD → BOX_01_FD_mlod")
    step_uv_create: BoolProperty(name="Create UV", default=True, description="Create a UV channel for the bake")
    step_uv_unwrap: BoolProperty(name="Unwrap UV", default=True, description="Unwrap UVs automatically before baking")
    step_image_setup: BoolProperty(name="Setup Image", default=True,
                                   description="Create and configure the image texture that receives the bake")
    step_bake: BoolProperty(name="Bake Texture", default=True, description="Bake the texture from LOD0 into the image")
    step_save: BoolProperty(name="Save Image", default=True, description="Save the baked image to disk")
    step_merge: BoolProperty(name="Merge Textures", default=True, description="Merge textures from multiple objects into a single atlas")
    step_remove_uv: BoolProperty(name="Remove UV Index 0&1", default=True,
                                 description="Delete UV channels 0 and 1 after the bake finishes")
    step_remove_mats: BoolProperty(name="Remove Materials (last LOD)", default=False,
                                   description="Remove materials from the final LOD after baking")
    step_create_mat: BoolProperty(name="Create Enfusion Material", default=True,
                                  description="Create an Enfusion material from the baked texture")
    step_register_mat: BoolProperty(name="Register Enfusion Material", default=True,
                                    description="Register the Enfusion material with EBT")
    step_update_blender_mat: BoolProperty(name="Update Blender Material", default=False,
                                          description="Call EBT Update Blender Material after registering to sync the node tree from Workbench")
    use_custom_bake_path: BoolProperty(name="Custom Bake Path", default=False,
                                       description="Choose your own folder for saving baked textures instead of the default folder")
    custom_bake_path: StringProperty(name="Bake Path", default="", subtype="DIR_PATH",
                                     description="Destination folder for saving baked textures")
    keep_source_bake: BoolProperty(name="Keep Source Bake Image", default=False,
                                   description="Keep the original baked image instead of deleting it after the merge")
    show_rebake: BoolProperty(name="Show Re-Bake", default=False,
                              description="Show/hide the re-bake options (legacy — use the Re-Bake panel instead)")


class FDT_BatchEbtExport(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="EBT Export", default=True, description="Enable/disable the EnfusionBlenderTools export step")
    export_path: StringProperty(name="Export Path", default="", subtype="DIR_PATH",
                                description="Destination folder for exporting files — must be set before running")
    non_compound: BoolProperty(name="Single Simple Collider Export", default=True,
                               description="Export FBX in single simple collider configuration (EBT). "
                                           "The collection must have exactly 1 collider, no parent and no COM_")
    export_scene_hierarchy: BoolProperty(name="Export Scene Hierarchy", default=True,
                                         description="Export the scene's parent/child structure as well")
    tag_simplygon: BoolProperty(name='Add Tags "simplygon"', default=False,
                                description='Add the "simplygon" tag to the meta file when this asset has been through Simplygon')
    com_autocenter: BoolProperty(name="COM Autocenter", default=False,
                                 description='Add "COMAutocenter 1" to the meta file — used for debris/destruction pieces')


class FDT_BatchMetaFile(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Meta File", default=True, description="Enable/disable the meta file generation step")
    tag_simplygon: BoolProperty(name='Add Tags "simplygon"', default=False,
                                description='Add the "simplygon" tag to the meta file to mark that this asset has been through Simplygon')


class FDT_BatchReBake(bpy.types.PropertyGroup):
    """Settings for the Re-Bake section."""
    rebake_mode: EnumProperty(
        name="Mode", description="How to re-bake",
        items=[
            ("TEXTURE", "Re-Bake Texture", "Bake again using the existing Source Bake — skips UV unwrap"),
            ("RE_MAKE", "Re-Make LOD", "Delete the last LOD + regenerate it with Simplygon, then bake everything again"),
        ],
        default="TEXTURE",
    )
    engine: EnumProperty(
        name="Engine",
        items=[
            ("SIMPLYGON", "Simplygon (SDK)", "Simplygon 10 SDK", "SHADERFX", 0),
            ("PYMESHLAB", "PyMeshLab (UV-QEM)", "UV-aware QEM via PyMeshLab", "MESH_DATA", 1),
            ("BLENDER", "Blender Decimate", "Built-in Decimate modifier", "MOD_DECIM", 2),
        ],
        default="SIMPLYGON",
    )
    last_lod_ratio: FloatProperty(name="Last LOD Ratio", default=0.05, min=0.01, max=0.99, subtype="FACTOR",
                                  description="Target face ratio for the newly regenerated last LOD")
    use_custom_texture_name: BoolProperty(name="Custom Texture Name", default=False,
                                          description="Use a custom texture name — does not overwrite the previously baked texture")
    texture_name: StringProperty(name="Texture Name", default="",
                                 description="New texture name to bake to (leave empty to reuse the name from S7)")


# FullDestruc extras — off by default, reuse the Cleanup / Naming tab code.


class FDT_BatchFixMatSlots(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Fix Mat Slots", default=False,
                          description="Fix faces pointing at empty/out-of-range material slots and remove empty slots (same as the button in the Cleanup tab)")
    fallback_material: PointerProperty(name="Fallback", type=bpy.types.Material,
                                       description="Faces pointing at empty/out-of-range slots use this material (empty = use the first slot)")


class FDT_BatchFindTexture(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Find Texture", default=False,
                          description="Find missing textures in the SVN texture folder (set in Preferences) and relink them")


class FDT_BatchCleanupChecklist(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Cleanup Checklist", default=False,
                          description="Run the items ticked in the Cleanup tab (Checklist)")


class FDT_BatchValidateName(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Validate Name", default=False,
                          description="Run Validate Name with the options ticked in the Naming tab")


def _batch_preset_items(self, context):
    from .core import batch_presets

    return batch_presets.enum_items(self, context)


def _on_batch_preset_select(self, context):
    from .core import batch_presets

    name = self.active_preset_name
    if name and not name.startswith("__"):
        batch_presets.apply_preset(self, name)


class FDT_BatchSettings(bpy.types.PropertyGroup):
    # Selection only — a dynamic enum is stored by index, so it is not saved in the .blend.
    active_preset_name: EnumProperty(
        name="Preset", options={"SKIP_SAVE"},
        description="Preset to use — all of its values are applied immediately",
        items=_batch_preset_items, update=_on_batch_preset_select,
    )
    scope: EnumProperty(name="Scope", description="Which objects to process",
                        items=batch_common.SCOPE_ITEMS, default="SCENE")
    abort_on_error: BoolProperty(name="Abort on Error", default=True,
                                 description="On = stop immediately when any step has an error / Off = skip the error and continue with the next step")

    clean_scene: PointerProperty(type=FDT_BatchCleanScene)
    fix_name: PointerProperty(type=FDT_BatchFixName)
    fix_geometry: PointerProperty(type=FDT_BatchFixGeometry)
    gen_convex: PointerProperty(type=FDT_BatchGenConvex)
    simplygon: PointerProperty(type=FDT_BatchSimplygon)
    mesh_cleanup: PointerProperty(type=FDT_BatchMeshCleanup)
    bake_mlod: PointerProperty(type=FDT_BatchBakeMlod)
    rebake: PointerProperty(type=FDT_BatchReBake)
    ebt_export: PointerProperty(type=FDT_BatchEbtExport)
    meta_file: PointerProperty(type=FDT_BatchMetaFile)
    fix_mat_slots: PointerProperty(type=FDT_BatchFixMatSlots)
    find_texture: PointerProperty(type=FDT_BatchFindTexture)
    cleanup_checklist: PointerProperty(type=FDT_BatchCleanupChecklist)
    validate_name: PointerProperty(type=FDT_BatchValidateName)

    pre_gamemat: StringProperty(name="Pre-GameMat", default="", description="GAMEMAT to assign to the selected objects")
    pre_gamemat_list: CollectionProperty(type=FDT_BatchPreGameMatEntry)

    # UI state
    show_pre_setting: BoolProperty(name="Pre-Setting", default=False, description="Show/hide Pre-Setting")
    show_advanced: BoolProperty(name="Advanced Settings", default=True,
                                description="Show/hide the advanced settings of each step")
    show_results: BoolProperty(name="Show Results", default=True)
    show_rebake: BoolProperty(name="Re-Bake MLOD", default=False)
    show_step_clean_scene: BoolProperty(default=False)
    show_step_fix_name: BoolProperty(default=False)
    show_step_fix_geometry: BoolProperty(default=False)
    show_step_gen_convex: BoolProperty(default=False)
    show_step_simplygon: BoolProperty(default=False)
    show_step_mesh_cleanup: BoolProperty(default=False)
    show_step_bake_mlod: BoolProperty(default=False)
    show_step_ebt_export: BoolProperty(default=False)
    show_step_meta_file: BoolProperty(default=False)
    show_step_fix_mat_slots: BoolProperty(default=False)
    show_step_find_texture: BoolProperty(default=False)
    show_step_cleanup_checklist: BoolProperty(default=False)
    show_step_validate_name: BoolProperty(default=False)


BATCH_CLASSES = (
    FDT_BatchPreGameMatEntry,
    FDT_BatchCleanScene,
    FDT_BatchFixName,
    FDT_BatchFixGeometry,
    FDT_BatchGenConvex,
    FDT_BatchSimplygon,
    FDT_BatchMeshCleanup,
    FDT_BatchBakeMlod,
    FDT_BatchEbtExport,
    FDT_BatchMetaFile,
    FDT_BatchReBake,
    FDT_BatchFixMatSlots,
    FDT_BatchFindTexture,
    FDT_BatchCleanupChecklist,
    FDT_BatchValidateName,
    FDT_BatchSettings,
)


# ---------------------------------------------------------------------------
# Brick Generator
# ---------------------------------------------------------------------------


def _on_brick_lods(self, context):
    from .core import brick

    brick.set_lods(self.lods)


class FDT_BrickSettings(bpy.types.PropertyGroup):
    lods: bpy.props.IntProperty(name="LODs", min=0, max=3, default=0, update=_on_brick_lods,
                                description="Set the LOD of every brick in RP_GN_Cutter / RP_Bricks (also used at Apply)")
    box_tube_target: PointerProperty(name="Target", type=bpy.types.Object,
                                     poll=lambda self, obj: obj.type == "MESH",
                                     description="Object the tube will wrap onto (Shrinkwrap)")
    box_tube_auto_fit: BoolProperty(name="Auto Fit Size", default=True,
                                    description="Calculate width/height to cover the source object automatically")
    box_tube_width: FloatProperty(name="Width", default=0.5, min=0.01, precision=3, subtype="DISTANCE")
    box_tube_height: FloatProperty(name="Height", default=0.5, min=0.01, precision=3, subtype="DISTANCE")
    box_tube_segments: bpy.props.IntProperty(name="Segments", default=12, min=2, max=1000)
    box_tube_shrinkwrap_offset: FloatProperty(name="Offset", default=0.05, precision=3, subtype="DISTANCE")
    ui_tube: BoolProperty(name="Box Tube Cover", default=False)


CLASSES = (
    FDT_BrickSettings,
    FDT_CleanupSettings,
    FDT_NamingSettings,
    FDT_TypeViewZone,
    FDT_TypeViewSettings,
) + BATCH_CLASSES


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.fdt_cleanup = PointerProperty(type=FDT_CleanupSettings)
    bpy.types.Scene.fdt_naming = PointerProperty(type=FDT_NamingSettings)
    bpy.types.Scene.fdt_type_view = PointerProperty(type=FDT_TypeViewSettings)
    bpy.types.Scene.fdt_batch = PointerProperty(type=FDT_BatchSettings)
    bpy.types.Scene.fdt_brick = PointerProperty(type=FDT_BrickSettings)


def unregister():
    for attr in ("fdt_brick", "fdt_batch", "fdt_type_view", "fdt_naming", "fdt_cleanup"):
        if hasattr(bpy.types.Scene, attr):
            delattr(bpy.types.Scene, attr)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
