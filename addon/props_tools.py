"""Scene properties for the tools ported from Red Panda (Naming / Cleanup / Type View / Brick)."""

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

from .core import cleanup, naming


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


class FDT_NamingSettings(bpy.types.PropertyGroup):
    # Set Name ID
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
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.fdt_cleanup = PointerProperty(type=FDT_CleanupSettings)
    bpy.types.Scene.fdt_naming = PointerProperty(type=FDT_NamingSettings)
    bpy.types.Scene.fdt_type_view = PointerProperty(type=FDT_TypeViewSettings)
    bpy.types.Scene.fdt_brick = PointerProperty(type=FDT_BrickSettings)


def unregister():
    for attr in ("fdt_brick", "fdt_type_view", "fdt_naming", "fdt_cleanup"):
        if hasattr(bpy.types.Scene, attr):
            delattr(bpy.types.Scene, attr)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
