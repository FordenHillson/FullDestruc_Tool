"""S5 Generate LOD: internal LOD generation without the engine UV-QEM step."""

from __future__ import annotations

import bpy

from . import batch_geometry, batch_naming, zone_shield
from .batch_common import (
    STATUS_FAILED,
    STATUS_SKIPPED,
    STATUS_SUCCESS,
    StepResult,
    is_alive,
)

S05_LABEL = "S5  Generate LOD"
LOD_SMOOTH_ANGLE = 30.0
INTERNAL_ENGINES = ("LOD_TOOL", "BLENDER")


def collect_lod0(context, state) -> list:
    """Surviving objects (and same-base scene LOD0s) ending in ``_LOD0``."""
    survivors = state.surviving()
    survivor_ptrs = {obj.as_pointer() for obj in survivors}
    bases = {batch_naming.get_base_name(obj.name) for obj in survivors}
    candidates = list(survivors) + [
        obj for obj in context.scene.objects if obj.type == "MESH"
    ]
    out = []
    seen: set[int] = set()
    for obj in candidates:
        pointer = obj.as_pointer()
        if pointer in seen:
            continue
        if pointer not in survivor_ptrs:
            if not bases or batch_naming.get_base_name(obj.name) not in bases:
                continue
        if zone_shield.is_protected_object(obj):
            continue
        seen.add(pointer)
        if obj.type != "MESH":
            continue
        if batch_naming.is_collider_name(obj.name):
            continue
        if batch_naming.get_lod_index(obj.name) == 0:
            out.append(obj)
    return out


def lod_plan(src_faces: int, ratios: list[float], face_stop: int) -> tuple[str, list[float]]:
    """Face budget: copy under the stop, otherwise trim/adjust ratios."""
    faces = max(0, int(src_faces))
    stop = max(1, int(face_stop))
    clean = [float(ratio) for ratio in ratios]
    if not clean:
        raise ValueError("LOD generation needs at least one ratio")
    if faces < stop:
        return "COPY", [1.0]
    effective = list(clean)
    for index, ratio in enumerate(effective):
        if max(1, int(faces * ratio)) < stop:
            effective = effective[: index + 1]
            break
    if max(1, int(faces * effective[-1])) >= stop:
        effective[-1] = (stop - 1) / float(faces)
    return "DECIMATE", effective


def _link_lod(context, new_obj, base: str, use_collections: bool) -> None:
    if use_collections:
        collection = batch_geometry.get_or_create_collection(context.scene, f"{base}_LODs")
        collection.objects.link(new_obj)
    else:
        context.scene.collection.objects.link(new_obj)


def generate_lods(context, p, obj) -> tuple[int, str]:
    """Create ``<base>_LOD1..n`` for one LOD0 object; returns (created, engine)."""
    base = batch_naming.lod_strip(obj.name)
    ratios = [
        p.lod1_ratio,
        p.lod2_ratio,
        p.lod3_ratio,
        p.lod4_ratio,
    ][: max(1, int(p.lod_count))]
    mode, effective = lod_plan(
        len(obj.data.polygons),
        ratios,
        int(p.lod_face_stop),
    )
    engine = "Decimate"
    meshes = []
    if mode == "COPY":
        meshes = [obj.data.copy()]
        engine = "COPY"
    else:
        if p.engine not in INTERNAL_ENGINES:
            raise ValueError(f"Unsupported LOD engine: {p.engine}")
        for ratio in effective:
            meshes.append(
                batch_geometry.decimate_collapse_mesh(
                    context,
                    obj,
                    ratio,
                    triangulate_first=True,
                )
            )

    mesh_names: list[str] = []
    for level, mesh in enumerate(meshes, start=1):
        mesh.name = f"{base}_LOD{level}"
        mesh_names.append(mesh.name)

    created_names: list[str] = []
    try:
        for level, mesh in enumerate(meshes, start=1):
            new_obj = bpy.data.objects.new(mesh_names[level - 1], mesh)
            created_names.append(new_obj.name)
            new_obj.matrix_world = obj.matrix_world.copy()
            _link_lod(context, new_obj, base, bool(p.use_collections))
            if len(mesh.polygons):
                batch_geometry.smooth_by_angle(new_obj, LOD_SMOOTH_ANGLE)
    except Exception:
        for name in created_names:
            created_obj = bpy.data.objects.get(name)
            if created_obj is not None:
                bpy.data.objects.remove(created_obj, do_unlink=True)
        for name in mesh_names:
            mesh = bpy.data.meshes.get(name)
            if mesh is not None and mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        raise
    return len(created_names), engine


def step_generate_lod(context, props, state) -> StepResult:
    p = props.lod
    result = StepResult("s05", S05_LABEL)
    lod0 = collect_lod0(context, state)
    if not lod0:
        hint = ", ".join(obj.name for obj in state.surviving()[:8]) or "none"
        result.step_error = (
            "No object ending in _LOD0 found — skipping LOD generation "
            f"(checked: {hint}); enable S2 Rename first"
        )
        return result
    state.begin_step("s05", S05_LABEL, len(lod0))
    batch_geometry.ensure_object_mode(context)
    for obj in lod0:
        obj_name = obj.name
        try:
            if not is_alive(obj):
                result.add(obj_name, STATUS_SKIPPED, "Object removed")
                continue
            base = batch_naming.lod_strip(obj.name)
            if f"{base}_LOD1" in bpy.data.objects:
                result.add(obj.name, STATUS_SKIPPED, "LOD1 already exists")
                continue
            created, engine = generate_lods(context, p, obj)
            result.add(obj.name, STATUS_SUCCESS, f"{created} LODs ({engine})")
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
