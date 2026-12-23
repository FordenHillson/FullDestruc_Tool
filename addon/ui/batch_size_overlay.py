"""Temporary GPU viewport bounding-box overlay for the Batch Size Inspector.

Draws graded wireframe bounding boxes via Blender 5.2 ``gpu`` module without
modifying ``Object.color`` (preserves the Apple Bite color invariant).
"""

from __future__ import annotations

import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from ..core import batch_size_grade, zone_shield

_HANDLE = None
_BOX_EDGES = (
    (0, 1), (1, 2), (2, 3), (3, 0),
    (4, 5), (5, 6), (6, 7), (7, 4),
    (0, 4), (1, 5), (2, 6), (3, 7),
)


def object_max_dimension(obj) -> float:
    """Return the largest world-space bounding-box dimension of ``obj``."""
    dims = obj.dimensions
    return float(max(dims[0], dims[1], dims[2]))


def collect_scene_size_grades(scene, size_min: float, size_max: float) -> list[batch_size_grade.SizeGrade]:
    """Compute sorted size grades for non-protected mesh objects in ``scene``."""
    items: list[tuple[str, float]] = []
    for obj in scene.objects:
        if obj.type != "MESH" or zone_shield.is_protected_object(obj):
            continue
        items.append((obj.name, object_max_dimension(obj)))
    return batch_size_grade.build_size_report(items, size_min, size_max)


def _draw_callback() -> None:
    context = bpy.context
    scene = getattr(context, "scene", None)
    if scene is None:
        return
    props = getattr(scene, "fdt_batch", None)
    if props is None or not props.prep.size_overlay_enabled:
        return

    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    gpu.state.blend_set("ALPHA")
    gpu.state.line_width_set(2.0)
    try:
        grades = collect_scene_size_grades(scene, props.prep.size_min, props.prep.size_max)
        for grade in grades:
            obj = bpy.data.objects.get(grade.object_name)
            if obj is None or obj.type != "MESH" or obj.hide_get():
                continue
            corners = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
            coords = []
            for i, j in _BOX_EDGES:
                coords.append(corners[i])
                coords.append(corners[j])
            batch = batch_for_shader(shader, "LINES", {"pos": coords})
            shader.bind()
            shader.uniform_float("color", grade.color_rgba)
            batch.draw(shader)
    finally:
        gpu.state.line_width_set(1.0)
        gpu.state.blend_set("NONE")


def is_overlay_enabled() -> bool:
    return _HANDLE is not None


def enable_overlay() -> None:
    global _HANDLE
    if _HANDLE is not None:
        return
    _HANDLE = bpy.types.SpaceView3D.draw_handler_add(_draw_callback, (), "WINDOW", "POST_VIEW")


def disable_overlay() -> None:
    global _HANDLE
    if _HANDLE is None:
        return
    bpy.types.SpaceView3D.draw_handler_remove(_HANDLE, "WINDOW")
    _HANDLE = None


def register() -> None:
    # Overlay starts disabled; toggled explicitly by the user in Prep UI.
    disable_overlay()


def unregister() -> None:
    disable_overlay()
