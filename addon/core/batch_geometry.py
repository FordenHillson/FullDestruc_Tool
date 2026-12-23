"""Mesh and context helpers shared by the Batch pipeline steps."""

from __future__ import annotations

import math

import bmesh
import bpy

WEIGHTED_NORMAL_MODIFIER = "WeightedNormal"


def ensure_object_mode(context) -> None:
    """Switch the active object back to Object Mode when safe."""
    if getattr(context, "mode", "OBJECT") == "OBJECT":
        return
    view_layer = getattr(context, "view_layer", None)
    active = getattr(getattr(view_layer, "objects", None), "active", None)
    if active is None:
        raise RuntimeError("Cannot switch to Object Mode without an active object")
    with context.temp_override(active_object=active, object=active):
        result = bpy.ops.object.mode_set(mode="OBJECT")
    if "FINISHED" not in result:
        raise RuntimeError(f"Could not switch to Object Mode: {sorted(result)}")


def _operate_on_objects(context, objects, op_name: str, **kwargs) -> list:
    """Select ``objects`` temporarily and run one Object operator on them."""
    view_layer = context.view_layer
    previous_active = view_layer.objects.active
    previous_selected = [obj for obj in view_layer.objects if obj.select_get()]
    hidden_viewport = []
    hidden_rows = []
    usable = []
    try:
        for obj in view_layer.objects:
            if obj.select_get():
                obj.select_set(False)
        for obj in objects:
            if view_layer.objects.get(obj.name) is None:
                continue
            if obj.hide_viewport:
                hidden_viewport.append(obj)
                obj.hide_viewport = False
            try:
                if obj.hide_get():
                    hidden_rows.append(obj)
                    obj.hide_set(False)
                obj.select_set(True)
            except RuntimeError as exc:
                print(f"[FDT Batch] Could not select {obj.name} for {op_name}: {exc}")
                continue
            usable.append(obj)
        if not usable:
            raise RuntimeError(f"No selectable objects for object.{op_name}")
        view_layer.objects.active = usable[0]
        operator = getattr(bpy.ops.object, op_name)
        with context.temp_override(
            active_object=usable[0],
            object=usable[0],
            selected_objects=usable,
            selected_editable_objects=usable,
        ):
            result = operator(**kwargs)
        if "FINISHED" not in result:
            raise RuntimeError(f"object.{op_name} returned {sorted(result)}")
        return usable
    finally:
        for obj in view_layer.objects:
            if obj.select_get():
                obj.select_set(False)
        for obj in hidden_rows:
            if view_layer.objects.get(obj.name) is not None:
                obj.hide_set(True)
        for obj in hidden_viewport:
            if bpy.data.objects.get(obj.name) is not None:
                obj.hide_viewport = True
        for obj in previous_selected:
            if view_layer.objects.get(obj.name) is not None:
                try:
                    obj.select_set(True)
                except RuntimeError as exc:
                    print(f"[FDT Batch] Could not restore selection for {obj.name}: {exc}")
        if previous_active is not None and view_layer.objects.get(previous_active.name) is not None:
            view_layer.objects.active = previous_active
        else:
            view_layer.objects.active = None


def apply_transforms(context, objects) -> list:
    """Apply location / rotation / scale to every usable object."""
    return _operate_on_objects(context, objects, "transform_apply", location=True, rotation=True, scale=True)


def origin_to_bounds_center(context, objects) -> list:
    """Move each object origin to the center of its own bounding box."""
    return _operate_on_objects(context, objects, "origin_set", type="ORIGIN_GEOMETRY", center="BOUNDS")


def remove_unused_material_slots(obj) -> int:
    """Drop material slots no face references; face indices are remapped."""
    mesh = obj.data
    materials = list(mesh.materials)
    if not materials:
        return 0
    polygon_count = len(mesh.polygons)
    indices = [0] * polygon_count
    if polygon_count:
        mesh.polygons.foreach_get("material_index", indices)
    used = sorted({index for index in indices if 0 <= index < len(materials)})
    if len(used) == len(materials):
        return 0
    remap = {old: new for new, old in enumerate(used)}
    mesh.materials.clear()
    for index in used:
        mesh.materials.append(materials[index])
    if polygon_count:
        mesh.polygons.foreach_set("material_index", [remap.get(index, 0) for index in indices])
    mesh.update()
    return len(materials) - len(used)


def clean_mesh_data(obj, *, merge_distance: float | None, triangulate: bool) -> None:
    """Merge nearby vertices and/or triangulate faces in one bmesh pass."""
    if merge_distance is None and not triangulate:
        return
    mesh = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        if merge_distance is not None:
            bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=float(merge_distance))
        if triangulate:
            faces = bm.faces[:]
            if faces:
                bmesh.ops.triangulate(bm, faces=faces, quad_method="BEAUTY", ngon_method="BEAUTY")
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()


def clear_custom_normals(context, obj) -> bool:
    """Remove custom split normals (Blender 5.x stores them as an attribute)."""
    mesh = obj.data
    if not getattr(mesh, "has_custom_normals", False):
        return False
    attribute = mesh.attributes.get("custom_normal") if hasattr(mesh, "attributes") else None
    if attribute is not None:
        mesh.attributes.remove(attribute)
        mesh.update()
        return True
    view_layer = context.view_layer
    previous_active = view_layer.objects.active
    try:
        view_layer.objects.active = obj
        with context.temp_override(active_object=obj, object=obj):
            result = bpy.ops.mesh.customdata_custom_splitnormals_clear()
    finally:
        view_layer.objects.active = previous_active
    if "FINISHED" not in result:
        raise RuntimeError(f"Clearing custom normals failed: {sorted(result)}")
    return True


def smooth_by_angle(obj, angle_deg: float) -> None:
    """Shade faces smooth and mark edges sharper than ``angle_deg`` as sharp."""
    mesh = obj.data
    cos_threshold = math.cos(math.radians(max(0.01, float(angle_deg))))
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.normal_update()
        for face in bm.faces:
            face.smooth = True
        for edge in bm.edges:
            if len(edge.link_faces) == 2:
                normal_a = edge.link_faces[0].normal
                normal_b = edge.link_faces[1].normal
                edge.smooth = normal_a.dot(normal_b) >= cos_threshold
            else:
                edge.smooth = True
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()


def add_weighted_normal(obj):
    """Add a Weighted Normal modifier and return it."""
    if any(modifier.type == "WEIGHTED_NORMAL" for modifier in obj.modifiers):
        return None
    modifier = obj.modifiers.new(name=WEIGHTED_NORMAL_MODIFIER, type="WEIGHTED_NORMAL")
    modifier.weight = 100
    modifier.keep_sharp = True
    return modifier


def flat_shade(obj) -> None:
    """Mark every face flat so a fresh collider keeps faceted normals."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        return
    mesh = obj.data
    count = len(mesh.polygons)
    if count:
        mesh.polygons.foreach_set("use_smooth", [False] * count)
    mesh.update()


def get_or_create_collection(scene, name: str):
    collection = bpy.data.collections.get(name)
    if collection is None:
        collection = bpy.data.collections.new(name)
        scene.collection.children.link(collection)
    return collection


def unique_object_name(name: str) -> str:
    if name not in bpy.data.objects:
        return name
    index = 1
    while f"{name}_{index:02d}" in bpy.data.objects:
        index += 1
    return f"{name}_{index:02d}"


def decimate_collapse_mesh(
    context,
    obj,
    ratio: float,
    *,
    triangulate_first: bool = False,
):
    """Return an evaluated mesh copy decimated by COLLAPSE at ``ratio``."""
    triangulate_modifier = None
    decimate_modifier = None
    try:
        if triangulate_first:
            triangulate_modifier = obj.modifiers.new("_fdt_lod_tri", "TRIANGULATE")
            triangulate_modifier.quad_method = "BEAUTY"
            triangulate_modifier.ngon_method = "BEAUTY"
        decimate_modifier = obj.modifiers.new("_fdt_lod_dec", "DECIMATE")
        decimate_modifier.decimate_type = "COLLAPSE"
        decimate_modifier.ratio = max(0.001, min(float(ratio), 1.0))
        obj.update_tag()
        depsgraph = context.evaluated_depsgraph_get()
        evaluated = obj.evaluated_get(depsgraph)
        return bpy.data.meshes.new_from_object(
            evaluated,
            preserve_all_data_layers=True,
            depsgraph=depsgraph,
        )
    finally:
        if decimate_modifier is not None:
            obj.modifiers.remove(decimate_modifier)
        if triangulate_modifier is not None:
            obj.modifiers.remove(triangulate_modifier)


def apply_all_modifiers(context, obj) -> int:
    """Bake the whole modifier stack into the mesh without operators."""
    if obj.type != "MESH" or not obj.modifiers:
        return 0
    count = len(obj.modifiers)
    obj.update_tag()
    depsgraph = context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    new_mesh = bpy.data.meshes.new_from_object(
        evaluated,
        preserve_all_data_layers=True,
        depsgraph=depsgraph,
    )
    old_mesh = obj.data
    old_name = old_mesh.name
    obj.modifiers.clear()
    obj.data = new_mesh
    if old_mesh.users == 0:
        bpy.data.meshes.remove(old_mesh)
    new_mesh.name = old_name
    return count
