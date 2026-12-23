"""S4 Generate Convex: internal convex collider builder with Game MAT and usage layer."""

from __future__ import annotations

import math
import re

import bmesh
import bpy
from mathutils import Matrix, Vector

from . import batch_gamemat, batch_geometry, batch_naming, zone_shield
from .batch_common import (
    PRE_GAMEMAT_PROP,
    STATUS_FAILED,
    STATUS_SKIPPED,
    STATUS_SUCCESS,
    STATUS_WARNING,
    StepResult,
    is_alive,
)

S04_LABEL = "S4  Generate Convex"


# ---------------------------------------------------------------------------
# Convex hull geometry
# ---------------------------------------------------------------------------


def _ucx_exists(base: str) -> bool:
    if f"UCX_{base}" in bpy.data.objects:
        return True
    pattern = re.compile(rf"^UCX_[^_]+_{re.escape(base)}$")
    return any(pattern.match(obj.name) for obj in bpy.data.objects)


def _eval_points(context, obj) -> list[Vector]:
    """Evaluated vertex coordinates with rotation and scale baked in."""
    rotation_scale = obj.matrix_world.to_3x3()
    depsgraph = context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    if mesh is None:
        raise RuntimeError(f"Could not evaluate mesh for '{obj.name}'")
    try:
        return [rotation_scale @ vertex.co for vertex in mesh.vertices]
    finally:
        evaluated.to_mesh_clear()


def _hull(points) -> bmesh.types.BMesh:
    bm = bmesh.new()
    try:
        for co in points:
            bm.verts.new(co)
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-6)
        if len(bm.verts) < 4:
            raise RuntimeError("Not enough points to build a convex hull")
        result = bmesh.ops.convex_hull(bm, input=bm.verts[:], use_existing_faces=False)
        kill = {
            geom
            for geom in list(result["geom_interior"]) + list(result["geom_unused"])
            if isinstance(geom, bmesh.types.BMVert)
        }
        if kill:
            bmesh.ops.delete(bm, geom=list(kill), context="VERTS")
        if not bm.faces:
            raise RuntimeError("Convex hull produced no faces")
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
        return bm
    except Exception:
        bm.free()
        raise


def _bm_points(bm) -> list[Vector]:
    return [vertex.co.copy() for vertex in bm.verts]


def _bm_dims(bm) -> Vector:
    if not bm.verts:
        return Vector((0.0, 0.0, 0.0))
    low = Vector((min(vertex.co[i] for vertex in bm.verts) for i in range(3)))
    high = Vector((max(vertex.co[i] for vertex in bm.verts) for i in range(3)))
    return high - low


def _collapse(context, bm, ratio: float) -> list[Vector]:
    """Collapse-decimate the hull through a temporary object."""
    temp_mesh = bpy.data.meshes.new("__fdt_convex_tmp")
    bm.to_mesh(temp_mesh)
    temp_object = bpy.data.objects.new("__fdt_convex_tmp", temp_mesh)
    context.scene.collection.objects.link(temp_object)
    out_mesh = None
    try:
        out_mesh = batch_geometry.decimate_collapse_mesh(context, temp_object, ratio)
        return [vertex.co.copy() for vertex in out_mesh.vertices]
    finally:
        if temp_object.name in bpy.data.objects:
            bpy.data.objects.remove(temp_object, do_unlink=True)
        if out_mesh is not None and out_mesh.name in bpy.data.meshes and out_mesh.users == 0:
            bpy.data.meshes.remove(out_mesh)
        if temp_mesh.name in bpy.data.meshes and temp_mesh.users == 0:
            bpy.data.meshes.remove(temp_mesh)


def build_convex_points(
    context,
    obj,
    *,
    smart: bool,
    angle_deg: float,
    ratio: float,
) -> list[Vector]:
    """Build hull points for the Normal mode (optional smart shape analysis)."""
    bm = _hull(_eval_points(context, obj))
    try:
        dims = _bm_dims(bm)
        max_dim = max(dims) if max(dims) > 0 else 0.01
        min_dim = min([value for value in dims if value > 0.0001], default=0.01)
        thickness = min_dim / max_dim
        if smart:
            if thickness < 0.05:
                angle_deg = 1.0
            elif thickness < 0.15:
                angle_deg = 5.0
            elif thickness < 0.4:
                angle_deg = 15.0
            else:
                angle_deg = 30.0
        angle = math.radians(angle_deg)
        bmesh.ops.dissolve_limit(
            bm,
            angle_limit=angle,
            use_dissolve_boundaries=False,
            verts=bm.verts[:],
            edges=bm.edges[:],
        )
        if smart:
            diagonal = dims.length
            merge = diagonal * 0.05
            merge = min(merge, min_dim * (0.1 if thickness < 0.1 else 0.25))
            merge = max(0.0005, min(merge, 1.0))
            bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=merge)
            target = 24.0 if thickness < 0.1 else 12.0
            count = len(bm.verts)
            skip = thickness < 0.06 and count < 48
            if count > target and not skip:
                ratio = max(0.1, min(1.0, target / float(count)))
            else:
                ratio = 1.0
        points = _bm_points(bm)
        if ratio < 1.0 and bm.faces:
            bmesh.ops.triangulate(bm, faces=bm.faces[:])
            points = _collapse(context, bm, ratio) or points
    finally:
        bm.free()
    hull = _hull(points)
    try:
        bmesh.ops.dissolve_limit(
            hull,
            angle_limit=math.radians(angle_deg),
            use_dissolve_boundaries=False,
            verts=hull.verts[:],
            edges=hull.edges[:],
        )
        return _bm_points(hull)
    finally:
        hull.free()


def build_lod_convex_points(context, obj) -> list[Vector]:
    """LOD Convex mode: hull, collapse to at least 10 triangles, then hull again."""
    bm = _hull(_eval_points(context, obj))
    try:
        triangles = sum(len(face.verts) - 2 for face in bm.faces)
        ratio = min(1.0, max(0.1, 10 / triangles)) if triangles > 0 else 1.0
        points = _bm_points(bm)
        if ratio < 1.0:
            bmesh.ops.triangulate(bm, faces=bm.faces[:])
            points = _collapse(context, bm, ratio) or points
    finally:
        bm.free()
    hull = _hull(points)
    try:
        return _bm_points(hull)
    finally:
        hull.free()


def create_ucx_object(context, source, points, name: str):
    hull = _hull(points)
    mesh = bpy.data.meshes.new(name)
    try:
        hull.to_mesh(mesh)
    finally:
        hull.free()
    collider = bpy.data.objects.new(name, mesh)
    collider.matrix_world = Matrix.Translation(source.matrix_world.to_translation())
    collections = [
        collection
        for collection in source.users_collection
        if not zone_shield.is_protected_collection(collection)
    ]
    for collection in collections or [context.scene.collection]:
        collection.objects.link(collider)
    batch_geometry.flat_shade(collider)
    return collider


# ---------------------------------------------------------------------------
# Usage layer preset (self-contained)
# ---------------------------------------------------------------------------


def acronym_from_value(value: str) -> str:
    normalized = str(value or "").replace("NoNavmesh", "Nonavmesh")
    letters = "".join(char for char in normalized if char.isupper())
    return letters or normalized[:3].upper()


def rename_with_usage_code(obj, code: str, all_codes: list[str]) -> str:
    """Insert ``code`` after the first underscore, replacing a known old code."""
    name = obj.name
    if "_" in name:
        head, tail = name.split("_", 1)
        for old in all_codes:
            if old and tail.startswith(old + "_"):
                tail = tail[len(old) + 1:]
                break
        new_name = f"{head}_{code}_{tail}" if tail else f"{head}_{code}"
    else:
        new_name = f"{name}_{code}"
    final = new_name
    index = 1
    while final in bpy.data.objects and bpy.data.objects.get(final) is not obj:
        index += 1
        final = f"{new_name}.{index:03d}"
    obj.name = final
    return final


def apply_layer_preset(obj, preset_name: str, known_names: list[str] | None = None) -> str:
    """Set the ``usage`` property and encode its acronym into the object name."""
    clean = str(preset_name or "").strip()
    if not clean:
        return obj.name
    names = list(known_names or [])
    previous = str(obj.get("usage") or "")
    if previous:
        names.append(previous)
    names.append(clean)
    codes = sorted(
        {acronym_from_value(name) for name in names if acronym_from_value(name)},
        key=len,
        reverse=True,
    )
    obj["usage"] = clean
    return rename_with_usage_code(obj, acronym_from_value(clean), codes)


# ---------------------------------------------------------------------------
# Step S4
# ---------------------------------------------------------------------------


def _add_com(collider, base: str):
    corners = [collider.matrix_world @ Vector(corner) for corner in collider.bound_box]
    center = sum(corners, Vector()) / 8.0
    empty = bpy.data.objects.new(batch_geometry.unique_object_name(f"COM_{base}"), None)
    empty.empty_display_type = "PLAIN_AXES"
    empty.location = center
    for collection in collider.users_collection:
        collection.objects.link(empty)
    return empty


def _finish_collider(p, source, collider, base: str, issues: list[str]) -> None:
    if p.use_gamemat:
        key = str(source.get(PRE_GAMEMAT_PROP, "") or p.gamemat or "").strip()
        if not key:
            issues.append("No Game MAT selected")
        else:
            entry = batch_gamemat.find_entry(key)
            if entry is None:
                issues.append(f"Game MAT '{key}' not found in database")
            else:
                batch_gamemat.assign_game_material(collider, entry, replace_all=True)
    if p.use_layer_preset and str(p.layer_preset or "").strip():
        apply_layer_preset(collider, p.layer_preset)
    if p.create_com:
        _add_com(collider, base)


def step_gen_convex(context, props, state) -> StepResult:
    p = props.gen_convex
    result = StepResult("s04", S04_LABEL)
    objects = [
        obj
        for obj in state.surviving()
        if obj.type == "MESH" and not batch_naming.is_collider_name(obj.name)
    ]
    state.begin_step("s04", S04_LABEL, len(objects))
    if not objects:
        return result
    batch_geometry.ensure_object_mode(context)
    for obj in objects:
        obj_name = obj.name
        try:
            if not is_alive(obj):
                result.add(obj_name, STATUS_SKIPPED, "Object removed")
                continue
            base = batch_naming.get_base_name(obj.name)
            if _ucx_exists(base):
                result.add(obj.name, STATUS_SKIPPED, "Collider already exists")
                continue
            if p.convex_mode == "LOD_CONVEX":
                points = build_lod_convex_points(context, obj)
                label = "LOD Convex"
            else:
                points = build_convex_points(
                    context,
                    obj,
                    smart=bool(p.use_smart_mode),
                    angle_deg=float(p.dissolve_angle),
                    ratio=float(p.collapse_ratio),
                )
                label = "Convex"
            collider = create_ucx_object(
                context,
                obj,
                points,
                batch_geometry.unique_object_name(f"UCX_{base}"),
            )
            issues: list[str] = []
            _finish_collider(p, obj, collider, base, issues)
            message = f"{label} → {collider.name}"
            if issues:
                message = " · ".join([message] + issues)
            result.add(
                obj.name,
                STATUS_WARNING if issues else STATUS_SUCCESS,
                message,
            )
        except Exception as exc:
            result.add(
                obj_name,
                STATUS_FAILED,
                f"{type(exc).__name__}: {exc}",
                can_continue=False,
            )
        finally:
            state.advance(obj_name)
    return result
