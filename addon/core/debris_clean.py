"""Apply-only Debris Outer-Shell Cleaner & Merge-by-Distance (Zero UI code).

Cleans two geometry issues strictly on cut Debris Pieces (never touches Live Preview
or Main Cut Mesh during Apply):
1. Hidden / internal faces caused by non-manifold shared faces or overlapping /
   interpenetrating sub-meshes that don't share vertices.
2. Visually overlapping / near-coincident vertices that failed to merge.

Uses the Rust v220 Exact Outer-Shell Extraction C-ABI (`fdt_clean_debris_shell`)
with an automatic BMesh fallback if the DLL is unavailable or < v220.
"""

from __future__ import annotations

from dataclasses import dataclass

import bmesh
import bpy
import numpy as np
from mathutils import Vector

from . import rust_bridge, zone_shield
from .geonodes import ORIG_ATTR_NAME


@dataclass
class CleanDebrisReport:
    objects_cleaned: int = 0
    faces_removed: int = 0
    verts_merged: int = 0
    used_rust: bool = False


def _fallback_bmesh_clean(
    mesh: bpy.types.Mesh,
    *,
    remove_internal_faces: bool,
    merge_distance: float,
) -> tuple[int, int]:
    """BMesh fallback when Rust v220 DLL is unavailable: merge by distance + cancel opposite-normal coplanar duplicates."""
    verts_before = len(mesh.vertices)
    polys_before = len(mesh.polygons)

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.verts.ensure_lookup_table()
        bm.faces.ensure_lookup_table()

        if merge_distance > 0.0 and len(bm.verts) > 0:
            bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=float(merge_distance))

        if remove_internal_faces and len(bm.faces) > 1:
            bm.normal_update()
            cell = 1e-4
            inv_cell = 1.0 / cell
            buckets: dict[tuple[int, int, int], list[bmesh.types.BMFace]] = {}
            to_delete: set[bmesh.types.BMFace] = set()
            for f in bm.faces:
                if not f.is_valid or f.calc_area() < 1e-9:
                    to_delete.add(f)
                    continue
                c = f.calc_center_median()
                key = (int(c.x * inv_cell), int(c.y * inv_cell), int(c.z * inv_cell))
                matched = False
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        for dz in (-1, 0, 1):
                            for other in buckets.get((key[0] + dx, key[1] + dy, key[2] + dz), ()):
                                if other in to_delete:
                                    continue
                                if (other.calc_center_median() - c).length_squared <= cell * cell:
                                    dot = f.normal.dot(other.normal)
                                    if dot < -0.99:
                                        to_delete.add(f)
                                        to_delete.add(other)
                                        matched = True
                                        break
                                    if dot > 0.99:
                                        to_delete.add(f)
                                        matched = True
                                        break
                            if matched:
                                break
                        if matched:
                            break
                    if matched:
                        break
                if not matched:
                    buckets.setdefault(key, []).append(f)

            if to_delete and len(to_delete) < len(bm.faces):
                bmesh.ops.delete(bm, geom=list(to_delete), context="FACES")

        loose_verts = [v for v in bm.verts if v.is_valid and not v.link_edges]
        if loose_verts:
            bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")

        bm.to_mesh(mesh)
    finally:
        bm.free()

    mesh.update()
    faces_removed = max(0, polys_before - len(mesh.polygons))
    verts_merged = max(0, verts_before - len(mesh.vertices))
    return faces_removed, verts_merged


def clean_debris_mesh(
    obj: bpy.types.Object,
    cut_material: bpy.types.Material | None = None,
    *,
    remove_internal_faces: bool = True,
    merge_distance: float = 0.001,
) -> tuple[int, int, bool]:
    """Clean internal faces & merge close vertices on a single debris mesh object.

    Preserves UVs, Material slots, `fdt_orig`, and `fdt_nrm` custom split normals.
    Returns `(faces_removed, verts_merged, used_rust)`.
    """
    if obj is None or obj.type != "MESH" or obj.data is None:
        return 0, 0, False
    mesh = obj.data
    if len(mesh.polygons) == 0:
        return 0, 0, False

    merge_dist = max(0.0, float(merge_distance))
    if not remove_internal_faces and merge_dist <= 0.0:
        return 0, 0, False

    if rust_bridge.supports_debris_shell_clean():
        ok, stats = rust_bridge.clean_debris_shell(
            mesh,
            obj.matrix_world,
            cut_material,
            remove_internal_faces=bool(remove_internal_faces),
            merge_distance=merge_dist,
            include_edges=True,
            apply_custom_normals=False,
        )
        if ok:
            faces_removed = max(0, int(stats.get("polys_before", 0)) - int(stats.get("polys_after", 0)))
            verts_merged = max(0, int(stats.get("verts_before", 0)) - int(stats.get("verts_after", 0)))
            return faces_removed, verts_merged, True

    faces_removed, verts_merged = _fallback_bmesh_clean(
        mesh,
        remove_internal_faces=bool(remove_internal_faces),
        merge_distance=merge_dist,
    )
    return faces_removed, verts_merged, False


def clean_selected_debris_objects(
    context: bpy.types.Context,
    *,
    remove_internal_faces: bool = True,
    merge_distance: float = 0.001,
) -> tuple[bool, str, CleanDebrisReport]:
    """1-click Clean Debris Shell for already-applied debris objects in Object Mode."""
    from . import apple_bite, cap_fill

    if context.mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except RuntimeError:
            return False, "Please switch to Object Mode before running Clean Debris Shell", CleanDebrisReport()

    selected = [
        o
        for o in (getattr(context, "selected_objects", ()) or ())
        if o is not None and o.type == "MESH" and o.data is not None and not zone_shield.is_protected_object(o)
    ]
    if not selected:
        active = getattr(context, "active_object", None)
        if active is not None and active.type == "MESH" and active.data is not None and not zone_shield.is_protected_object(active):
            selected = [active]

    if not selected:
        return False, "Please select one or more debris mesh objects to clean", CleanDebrisReport()

    cut_mat = apple_bite._get_cut_material(context.scene)
    report = CleanDebrisReport()
    seen_meshes: set[int] = set()

    for obj in selected:
        me = obj.data
        ptr = me.as_pointer()
        if ptr in seen_meshes or len(me.polygons) == 0:
            continue
        seen_meshes.add(ptr)

        # Snapshot existing corner normals into `fdt_nrm` before cleaning so shading stays intact
        if me.attributes.get(rust_bridge.PRESERVED_NRM_ATTR) is None and len(me.loops) > 0:
            cap_fill._store_existing_corner_normals_attr(me)

        sm_arr = np.empty(len(me.polygons), dtype=bool)
        me.polygons.foreach_get("use_smooth", sm_arr)
        orig_is_smooth = bool(np.any(sm_arr))

        f_rem, v_mrg, used_rust = clean_debris_mesh(
            obj,
            cut_mat,
            remove_internal_faces=remove_internal_faces,
            merge_distance=merge_distance,
        )
        apple_bite._postprocess_baked_mesh(
            obj,
            cut_mat,
            cut_planes=None,
            is_cut_main=False,
            orig_is_smooth=orig_is_smooth,
            dissolve_all_coplanar_tris=True,
        )
        apple_bite._stamp_mesh_sig(obj)

        report.objects_cleaned += 1
        report.faces_removed += f_rem
        report.verts_merged += v_mrg
        if used_rust:
            report.used_rust = True

    engine_lbl = "Rust" if report.used_rust else "BMesh"
    msg = (
        f"Cleaned {report.objects_cleaned} debris object(s) [{engine_lbl}]: "
        f"-{report.faces_removed} internal/dup face(s), -{report.verts_merged} merged vert(s)"
    )
    return True, msg, report
