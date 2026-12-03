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
from collections import deque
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
    shards_removed: int = 0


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


def _remove_tiny_loose_islands(
    bm: bmesh.BMesh,
    min_area_ratio: float = 0.015,
    min_abs_area: float = 0.002,
) -> int:
    """Delete tiny detached floating concrete micro-shards produced by boolean intersections."""
    bm.faces.ensure_lookup_table()
    if len(bm.faces) <= 4:
        return 0

    visited: set[int] = set()
    components: list[tuple[float, list[bmesh.types.BMFace]]] = []

    for seed in bm.faces:
        if seed.index in visited:
            continue
        comp: list[bmesh.types.BMFace] = []
        area_sum = 0.0
        q: deque[bmesh.types.BMFace] = deque([seed])
        visited.add(seed.index)
        while q:
            f = q.popleft()
            comp.append(f)
            area_sum += f.calc_area()
            for v in f.verts:
                for nf in v.link_faces:
                    if nf.index not in visited:
                        visited.add(nf.index)
                        q.append(nf)
        components.append((area_sum, comp))

    if len(components) <= 1:
        return 0

    max_area = max(a for a, _ in components)
    keep_thresh = max(min_abs_area, max_area * min_area_ratio)
    doomed_faces: list[bmesh.types.BMFace] = []
    removed_islands = 0
    for area_sum, comp in components:
        if area_sum < keep_thresh:
            doomed_faces.extend(comp)
            removed_islands += 1

    if doomed_faces:
        bmesh.ops.delete(bm, geom=doomed_faces, context="FACES")
        loose_edges = [e for e in bm.edges if not e.link_faces]
        if loose_edges:
            bmesh.ops.delete(bm, geom=loose_edges, context="EDGES")
        loose_verts = [v for v in bm.verts if not v.link_faces]
        if loose_verts:
            bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")
    return removed_islands


def _decimate_damaged_interior(
    context,
    obj: bpy.types.Object,
    *,
    simplify_strength: float,
    target_added_tris: int,
) -> None:
    """Collapse triangles strictly inside the damaged interior (`fdt_orig < 0.5`), locking outer & rim verts."""
    mesh = obj.data
    if mesh is None or len(mesh.polygons) == 0:
        return

    orig_attr = mesh.attributes.get(ORIG_ATTR_NAME)
    if orig_attr is None or len(orig_attr.data) != len(mesh.polygons):
        return

    n_polys = len(mesh.polygons)
    orig_vals = np.empty(n_polys, dtype=np.float32)
    orig_attr.data.foreach_get("value", orig_vals)
    loop_totals = np.empty(n_polys, dtype=np.int32)
    mesh.polygons.foreach_get("loop_total", loop_totals)

    dmg_mask = orig_vals < 0.5
    if not np.any(dmg_mask):
        return

    dmg_tris = int(np.sum(np.maximum(1, loop_totals[dmg_mask] - 2)))
    if dmg_tris < 24:
        return

    r_simp = 1.0 - max(0.0, min(0.90, float(simplify_strength))) * 0.72
    r_budget = (float(target_added_tris) / float(dmg_tris)) if (target_added_tris > 0 and dmg_tris > target_added_tris) else 1.0
    ratio = max(0.12, min(r_simp, r_budget))
    if ratio >= 0.96:
        return

    # Only vertices whose ALL linked faces are damaged are placed in the Decimate vertex group.
    # Outer wall vertices and fracture rim vertices stay 100% locked!
    nv = len(mesh.vertices)
    vert_has_orig = np.zeros(nv, dtype=bool)
    vert_has_dmg = np.zeros(nv, dtype=bool)
    for poly, is_dmg in zip(mesh.polygons, dmg_mask):
        target_arr = vert_has_dmg if is_dmg else vert_has_orig
        for vi in poly.vertices:
            target_arr[vi] = True

    interior_indices = [int(i) for i in range(nv) if vert_has_dmg[i] and not vert_has_orig[i]]
    if len(interior_indices) < 6:
        return

    vg_name = "_FDT_DmgDec"
    if vg_name in obj.vertex_groups:
        obj.vertex_groups.remove(obj.vertex_groups[vg_name])
    vg = obj.vertex_groups.new(name=vg_name)
    vg.add(interior_indices, 1.0, "REPLACE")

    dm = obj.modifiers.new(name="_FDT_DmgDecMod", type="DECIMATE")
    dm.decimate_type = "COLLAPSE"
    dm.ratio = float(ratio)
    dm.vertex_group = vg.name
    dm.vertex_group_factor = 1.0
    dm.use_collapse_triangulate = False

    try:
        depsgraph = context.evaluated_depsgraph_get()
        depsgraph.update()
        eval_obj = obj.evaluated_get(depsgraph)
        eval_mesh = bpy.data.meshes.new_from_object(
            eval_obj,
            preserve_all_data_layers=True,
            depsgraph=depsgraph,
        )
        if len(eval_mesh.polygons) > 0 and ORIG_ATTR_NAME in eval_mesh.attributes:
            old_mesh = obj.data
            old_name = old_mesh.name
            obj.data = eval_mesh
            if old_mesh.users == 0:
                try:
                    bpy.data.meshes.remove(old_mesh)
                except Exception:
                    pass
            if old_name not in bpy.data.meshes:
                eval_mesh.name = old_name
        else:
            bpy.data.meshes.remove(eval_mesh)
    except Exception:
        pass
    finally:
        mod_ref = obj.modifiers.get("_FDT_DmgDecMod")
        if mod_ref is not None:
            try:
                obj.modifiers.remove(mod_ref)
            except Exception:
                pass
        vg_ref = obj.vertex_groups.get(vg_name)
        if vg_ref is not None:
            try:
                obj.vertex_groups.remove(vg_ref)
            except Exception:
                pass


def finalize_game_ready(
    context,
    obj: bpy.types.Object,
    *,
    inner_material: bpy.types.Material | None = None,
    texel_per_meter: float = 512.0,
    texture_size: float = 1024.0,
    detail_level: str = "MEDIUM",
    apply_weighted_normal: bool = True,
    simplify_strength: float = 0.45,
    target_added_tris: int = 1500,
) -> FinalizeStats:
    """Run the Game-Ready cleanup, shard removal, decimation, UV, material, and shading bake pass."""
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

    # --- Pass 1: Micro-weld, interior planar dissolve, and detached micro-shard removal ---
    shards_removed = 0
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

        shards_removed = _remove_tiny_loose_islands(bm)
        bm.to_mesh(mesh)
    finally:
        bm.free()

    mesh.update()

    # --- Pass 2: Damaged-Zone Collapse Decimate (enforces Game-Ready tri budget) ---
    _decimate_damaged_interior(
        context,
        obj,
        simplify_strength=simplify_strength,
        target_added_tris=target_added_tris,
    )
    mesh = obj.data

    # --- Pass 3: Triangulate, UVMap0, Inner Material & Sharp Fracture Rims ---
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()

        orig_layer = bm.faces.layers.float.get(ORIG_ATTR_NAME)
        if orig_layer is None:
            orig_layer = bm.faces.layers.float.new(ORIG_ATTR_NAME)
            for f in bm.faces:
                is_dmg = (inner_mat_idx >= 0 and f.material_index == inner_mat_idx)
                f[orig_layer] = 0.0 if is_dmg else 1.0

        degen = [f for f in bm.faces if f.calc_area() < 1e-7]
        if degen:
            bmesh.ops.delete(bm, geom=degen, context="FACES")

        bm.faces.ensure_lookup_table()
        to_tri = [f for f in bm.faces if f[orig_layer] < 0.5 or len(f.verts) > 4]
        if to_tri:
            bmesh.ops.triangulate(bm, faces=to_tri, quad_method="SHORT_EDGE", ngon_method="BEAUTY")

        loose_edges = [e for e in bm.edges if not e.link_faces]
        if loose_edges:
            bmesh.ops.delete(bm, geom=loose_edges, context="EDGES")
        loose_verts = [v for v in bm.verts if not v.link_faces]
        if loose_verts:
            bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")

        bm.normal_update()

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
                e.smooth = False
                sharp_marked += 1
            elif (not a_orig) and (not b_orig):
                if e.calc_face_angle(0.0) > ridge_rad:
                    e.smooth = False
                    sharp_marked += 1
                else:
                    e.smooth = True
            else:
                if not e.smooth or e.calc_face_angle(0.0) > outer_sharp_rad:
                    e.smooth = False
                    sharp_marked += 1

        bm.to_mesh(mesh)
    finally:
        bm.free()

    nrm_attr = mesh.attributes.get(PRESERVED_NRM_ATTR)
    if nrm_attr is not None:
        try:
            mesh.attributes.remove(nrm_attr)
        except Exception:
            pass

    cleanup.merge_duplicate_slots(mesh)
    mesh.update()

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
        shards_removed=shards_removed,
    )
