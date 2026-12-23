"""S6 Mesh Cleanup: duplicate materials, unused slots, smoothing and weighted normals."""

from __future__ import annotations

import re

import bpy

from . import batch_geometry, batch_naming, cleanup, zone_shield
from .batch_common import (
    STATUS_FAILED,
    STATUS_SKIPPED,
    STATUS_SUCCESS,
    StepResult,
    is_alive,
)

S06_LABEL = "S6  Mesh Cleanup"


def find_related_objects(base_name: str, all_objects) -> list:
    """Return every non-protected object belonging to the same asset base."""
    exact = [f"{prefix}{base_name}" for prefix in batch_naming.COLLIDER_PREFIXES]
    patterns = [
        re.compile(rf"^{re.escape(prefix)}[^_]+_{re.escape(base_name)}($|[._])")
        for prefix in batch_naming.COLLIDER_PREFIXES
    ]
    related = []
    for obj in all_objects:
        if zone_shield.is_protected_object(obj):
            continue
        name = obj.name
        if batch_naming.get_base_name(name) == base_name:
            related.append(obj)
            continue
        if any(
            name == candidate
            or name.startswith(f"{candidate}_")
            or name.startswith(f"{candidate}.")
            for candidate in exact
        ):
            related.append(obj)
            continue
        if any(pattern.match(name) for pattern in patterns):
            related.append(obj)
    return related


def _collect_targets(seeds: list) -> list:
    all_objects = list(bpy.data.objects)
    groups: dict[str, list] = {}
    for seed in seeds:
        if not is_alive(seed):
            continue
        base = batch_naming.get_base_name(seed.name)
        if base not in groups:
            groups[base] = [
                obj
                for obj in find_related_objects(base, all_objects)
                if obj.type == "MESH"
            ]
    targets = []
    seen: set[int] = set()
    for meshes in groups.values():
        for obj in sorted(meshes, key=lambda item: item.name):
            if not is_alive(obj):
                continue
            pointer = obj.as_pointer()
            if pointer in seen:
                continue
            seen.add(pointer)
            targets.append(obj)
    return targets


def _cleanup_object(context, p, obj) -> str:
    mesh = obj.data
    notes: list[str] = []
    if p.remove_duplicate_materials:
        fixed = cleanup.fix_duplicated_materials([obj])
        if fixed:
            mesh.update()
            notes.append(f"duplicate materials fixed: {fixed}")
        merged = cleanup.merge_duplicate_slots(mesh)
        if merged:
            notes.append(f"duplicate slots merged: {merged}")
    if p.remove_unused_slots:
        removed = batch_geometry.remove_unused_material_slots(obj)
        if removed:
            notes.append(f"unused slots removed: {removed}")
    if p.smooth_by_angle and len(mesh.polygons):
        batch_geometry.smooth_by_angle(obj, p.smooth_angle)
        notes.append(f"smooth {float(p.smooth_angle):g}°")
    if p.weighted_normal:
        batch_geometry.add_weighted_normal(obj)
        applied = batch_geometry.apply_all_modifiers(context, obj)
        if applied:
            notes.append("weighted normal")
    return " · ".join(notes) if notes else "Clean"


def step_mesh_cleanup(context, props, state) -> StepResult:
    p = props.mesh_cleanup
    result = StepResult("s06", S06_LABEL)
    targets = _collect_targets(state.surviving())
    state.begin_step("s06", S06_LABEL, len(targets))
    if not targets:
        return result
    batch_geometry.ensure_object_mode(context)
    for obj in targets:
        obj_name = obj.name
        try:
            if not is_alive(obj):
                result.add(obj_name, STATUS_SKIPPED, "Object removed")
                continue
            message = _cleanup_object(context, p, obj)
            result.add(obj_name, STATUS_SUCCESS, message)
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
