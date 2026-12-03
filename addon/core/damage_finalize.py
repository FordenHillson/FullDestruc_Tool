"""Game-Ready Finalize pass for the Concrete Damage Tool.

Executed on Bake after boolean evaluation (`is_live=False`, so `fdt_orig` is stamped):
1. Welds micro-vertices strictly within the damaged zone (+ tiny rim weld) so boolean
   slivers vanish without shifting untouched outer wall corners or outer UV seams.
2. Runs interior planar simplification (`dissolve_limit`) inside damaged faces only,
   merging redundant coplanar facets while preserving crisp concrete silhouettes.
3. Triangulates all damaged faces & boolean-created n-gons (untouched outer quads stay
   intact) and removes zero-area degenerate faces.
4. Projects world-space tri-planar `UVMap0` at target texel density onto damaged faces
   ONLY, assigns `inner_material`, and deduplicates material slots.
5. Marks `sharp_edge` along fracture rims (`original <-> damaged`) and crisp inner
   cleavage ridges (> 35 deg), then bakes `WEIGHTED_NORMAL` (`weight=100, keep_sharp=True`)
   into clean custom split normals with zero leftover modifiers.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import bmesh
import bpy
import numpy as np

from . import cleanup
from .damage_state import count_mesh_tris
from .geonodes import ORIG_ATTR_NAME, UV_ATTR_NAME
from .rust_bridge import PRESERVED_NRM_ATTR

DETAIL_FINALIZE: dict[str, tuple[float, float]] = {
    "LOW": (0.006, 18.0),
    "MEDIUM": (0.0035, 12.0),
    "HIGH": (0.0015, 5.0),
}


@dataclass
class FinalizeStats:
    tris_before: int = 0
    tris_after: int = 0
    ngons_remaining: int = 0
    sharp_edges_marked: int = 0
    damaged_faces: int = 0
    original_faces: int = 0


def _clear_custom_normals(mesh: bpy.types.Mesh) -> None:
    attr = mesh.attributes.get("custom_normal")
    if attr is not None:
        try:
            mesh.attributes.remove(attr)
        except Exception:
            pass


def _project_box_uv_face(face: bmesh.types.BMFace, uv_layer, matrix_world, uv_scale: float) -> None:
    """World-space tri-planar box UV projection for one damaged face."""
    n_world = (matrix_world.to_3x3() @ face.normal)
    ax, ay, az = abs(n_world.x), abs(n_world.y), abs(n_world.z)
    for loop in face.loops:
        pw = matrix_world @ loop.vert.co
        if az >= ax and az >= ay:
            u, v = pw.x * uv_scale, pw.y * uv_scale
        elif ax >= ay:
            u, v = pw.y * uv_scale, pw.z * uv_scale
        else:
            u, v = pw.x * uv_scale, pw.z * uv_scale
        loop[uv_layer].uv = (u, v)


def _infer_damaged_flags(bm: bmesh.BMesh, orig_layer, inner_mat_idx: int) -> dict[int, bool]:
    """Return mapping `face_index -> is_damaged` using `fdt_orig` or inner material fallback."""
    bm.faces.ensure_lookup_table()
    if orig_layer is not None:
        return {f.index: (f[orig_layer] < 0.5) for f in bm.faces}
    if inner_mat_idx >= 0:
        return {f.index: (f.material_index == inner_mat_idx) for f in bm.faces}
    return {f.index: False for f in bm.faces}


def _bake_weighted_normals(context, obj: bpy.types.Object) -> None:
    """Evaluate temporary WEIGHTED_NORMAL (`weight=100, keep_sharp=True`) into split normals."""
    mesh = obj.data
    if mesh is None or len(mesh.loops) == 0:
        return
    temp_mods = [m for m in obj.modifiers if m.type == "WEIGHTED_NORMAL" and m.name == "_FDT_DmgWN"]
    for m in temp_mods:
        obj.modifiers.remove(m)

    wn = obj.modifiers.new(name="_FDT_DmgWN", type="WEIGHTED_NORMAL")
    wn.weight = 100
    wn.keep_sharp = True
    try:
        depsgraph = context.evaluated_depsgraph_get()
        depsgraph.update()
        eval_obj = obj.evaluated_get(depsgraph)
        eval_mesh = eval_obj.data
        nl = len(eval_mesh.loops)
        if nl == len(mesh.loops) and nl > 0:
            nrm_arr = np.empty(nl * 3, dtype=np.float32)
            eval_mesh.corner_normals.foreach_get("vector", nrm_arr)
            nrm_3 = nrm_arr.reshape(-1, 3)
            lens = np.linalg.norm(nrm_3, axis=1)
            bad = lens < 1e-5
            if np.any(bad):
                nrm_3[bad] = (0.0, 0.0, 1.0)
            mesh.polygons.foreach_set("use_smooth", np.ones(len(mesh.polygons), dtype=bool))
            mesh.normals_split_custom_set(nrm_3)
    except Exception:
        pass
    finally:
        if wn.name in obj.modifiers:
            obj.modifiers.remove(wn)


def finalize_game_ready(
    context,
    obj: bpy.types.Object,
    *,
    inner_material: bpy.types.Material | None = None,
    texel_per_meter: float = 512.0,
    texture_size: float = 1024.0,
    detail_level: str = "MEDIUM",
    apply_weighted_normal: bool = True,
) -> FinalizeStats:
    """Run the Game-Ready cleanup, UV, material, and shading bake pass on `obj`."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        return FinalizeStats()

    mesh: bpy.types.Mesh = obj.data
    tris_before = count_mesh_tris(mesh)
    merge_dist, planar_deg = DETAIL_FINALIZE.get(str(detail_level or "MEDIUM").upper(), DETAIL_FINALIZE["MEDIUM"])
    uv_scale = float(texel_per_meter) / max(float(texture_size), 1.0)

    # Clear custom normals from preview so Weighted Normal starts from fresh geometry normals
    _clear_custom_normals(mesh)

    # Ensure inner material slot exists if provided
    inner_mat_idx = -1
    if inner_material is not None:
        mats = [mesh.materials[i] for i in range(len(mesh.materials))]
        if inner_material in mats:
            inner_mat_idx = mats.index(inner_material)
        else:
            mesh.materials.append(inner_material)
            inner_mat_idx = len(mesh.materials) - 1

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()

        orig_layer = bm.faces.layers.float.get(ORIG_ATTR_NAME)
        if orig_layer is None:
            orig_layer = bm.faces.layers.float.new(ORIG_ATTR_NAME)
            for f in bm.faces:
                is_dmg = (inner_mat_idx >= 0 and f.material_index == inner_mat_idx)
                f[orig_layer] = 0.0 if is_dmg else 1.0

        # 1. Damaged-zone-only micro-vertex weld (preserves outer corners & outer UV seams)
        interior_dmg_verts = [
            v
            for v in bm.verts
            if v.link_faces and all(f[orig_layer] < 0.5 for f in v.link_faces)
        ]
        if interior_dmg_verts:
            bmesh.ops.remove_doubles(bm, verts=interior_dmg_verts, dist=merge_dist)

        bm.verts.ensure_lookup_table()
        rim_verts = [
            v
            for v in bm.verts
            if v.link_faces
            and any(f[orig_layer] < 0.5 for f in v.link_faces)
            and any(f[orig_layer] >= 0.5 for f in v.link_faces)
        ]
        if rim_verts:
            bmesh.ops.remove_doubles(bm, verts=rim_verts, dist=0.0005)

        # 2. Interior planar dissolve (strictly inside damaged faces)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()

        interior_dmg_edges = [
            e
            for e in bm.edges
            if len(e.link_faces) == 2 and all(f[orig_layer] < 0.5 for f in e.link_faces)
        ]
        interior_dmg_verts = [
            v
            for v in bm.verts
            if v.link_faces and all(f[orig_layer] < 0.5 for f in v.link_faces)
        ]
        if interior_dmg_edges:
            bmesh.ops.dissolve_limit(
                bm,
                angle_limit=math.radians(planar_deg),
                use_dissolve_boundaries=False,
                verts=interior_dmg_verts,
                edges=interior_dmg_edges,
                delimit={"MATERIAL", "SEAM"},
            )

        # 3. Remove degenerate zero-area faces + triangulate damaged faces & any n-gons
        bm.faces.ensure_lookup_table()
        degen = [f for f in bm.faces if f.calc_area() < 1e-7]
        if degen:
            bmesh.ops.delete(bm, geom=degen, context="FACES")

        bm.faces.ensure_lookup_table()
        to_tri = [f for f in bm.faces if f[orig_layer] < 0.5 or len(f.verts) > 4]
        if to_tri:
            bmesh.ops.triangulate(bm, faces=to_tri, quad_method="SHORT_EDGE", ngon_method="BEAUTY")

        # Clean loose edges / verts
        loose_edges = [e for e in bm.edges if not e.link_faces]
        if loose_edges:
            bmesh.ops.delete(bm, geom=loose_edges, context="EDGES")
        loose_verts = [v for v in bm.verts if not v.link_faces]
        if loose_verts:
            bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")

        bm.normal_update()

        # 4. Inner Material & UVMap0 box projection on damaged faces ONLY
        uv_layer = bm.loops.layers.uv.get(UV_ATTR_NAME) or bm.loops.layers.uv.active
        if uv_layer is None:
            uv_layer = bm.loops.layers.uv.new(UV_ATTR_NAME)

        mw = obj.matrix_world
        dmg_count = 0
        orig_count = 0
        ngons_left = 0

        for f in bm.faces:
            if len(f.verts) > 4:
                ngons_left += 1
            if f[orig_layer] < 0.5:
                dmg_count += 1
                if inner_mat_idx >= 0:
                    f.material_index = inner_mat_idx
                _project_box_uv_face(f, uv_layer, mw, uv_scale)
            else:
                orig_count += 1
            f.smooth = True

        # 5. Mark sharp fracture rims & crisp concrete cleavage ridges (> 35 deg)
        ridge_rad = math.radians(35.0)
        outer_sharp_rad = math.radians(45.0)
        sharp_marked = 0
        for e in bm.edges:
            if len(e.link_faces) != 2:
                e.smooth = False
                sharp_marked += 1
                continue
            a_orig = e.link_faces[0][orig_layer] >= 0.5
            b_orig = e.link_faces[1][orig_layer] >= 0.5
            if a_orig != b_orig:
                # Fracture rim between original concrete & damaged face
                e.smooth = False
                sharp_marked += 1
            elif (not a_orig) and (not b_orig):
                if e.calc_face_angle(0.0) > ridge_rad:
                    e.smooth = False
                    sharp_marked += 1
                else:
                    e.smooth = True
            else:
                # Preserve sharpness on crisp architectural edges of the original mesh
                if not e.smooth or e.calc_face_angle(0.0) > outer_sharp_rad:
                    e.smooth = False
                    sharp_marked += 1

        bm.to_mesh(mesh)
    finally:
        bm.free()

    # Drop preserved preview normals attr & merge duplicate material slots
    nrm_attr = mesh.attributes.get(PRESERVED_NRM_ATTR)
    if nrm_attr is not None:
        try:
            mesh.attributes.remove(nrm_attr)
        except Exception:
            pass

    cleanup.merge_duplicate_slots(mesh)
    mesh.update()

    # 6. Weighted Normals baked directly to custom split normals (zero leftover modifiers)
    if apply_weighted_normal:
        _bake_weighted_normals(context, obj)

    tris_after = count_mesh_tris(mesh)
    return FinalizeStats(
        tris_before=tris_before,
        tris_after=tris_after,
        ngons_remaining=ngons_left,
        sharp_edges_marked=sharp_marked,
        damaged_faces=dmg_count,
        original_faces=orig_count,
    )
