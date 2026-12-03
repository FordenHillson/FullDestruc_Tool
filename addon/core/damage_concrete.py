"""Direct Noise-Driven Concrete Fracture Engine (v2.0 — pure BMesh + mathutils).

Replaces scattered round-blob booleans with direct, localized mesh fracture:
1. Target Material Filtering — protects non-concrete parts (metal frames, wood) in
   multi-material building chunks.
2. Continuous 3D Voronoi Crackle + Terraced FBM Noise Field — drives organic intact
   vs broken edge rhythms and chiseled angular concrete facets.
3. Direct Corner & Edge Bevel Fracture — bevels eligible sharp concrete edges/corners
   and shapes rim + ridge vertices using noise + BVH wall-thickness clamping with
   exact affine outer UV interpolation (zero outer texture stretch).
4. Surface Concrete Peel Patches & Edge-Rooted Crack Strips — thin irregular
   Voronoi-contoured relief patches clipped strictly inside host concrete faces
   (never overhanging window openings) with zero boolean cuts.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import tessellate_polygon

from . import cleanup
from . import damage_state as ds
from .geonodes import ORIG_ATTR_NAME, UV_ATTR_NAME

# Detail-level polygon budgets & segment controls (tuned for Game-Ready concrete)
DETAIL_CONFIG: dict[str, dict[str, float | int]] = {
    "LOW": {
        "seg_len": 0.14,
        "bevel_segs": 1,
        "max_subdiv_edges": 90,
        "max_peels": 4,
        "peel_ring": 7,
        "crack_min_seg": 0.12,
        "max_cracks": 3,
    },
    "MEDIUM": {
        "seg_len": 0.08,
        "bevel_segs": 2,
        "max_subdiv_edges": 180,
        "max_peels": 8,
        "peel_ring": 9,
        "crack_min_seg": 0.08,
        "max_cracks": 5,
    },
    "HIGH": {
        "seg_len": 0.045,
        "bevel_segs": 2,
        "max_subdiv_edges": 320,
        "max_peels": 14,
        "peel_ring": 12,
        "crack_min_seg": 0.045,
        "max_cracks": 8,
    },
}


# ---------------------------------------------------------------------------
# Deterministic 3D Voronoi Crackle & Stepped Concrete Noise
# ---------------------------------------------------------------------------


def _hash3(ix: int, iy: int, iz: int, seed: int) -> float:
    n = (ix * 374761393 + iy * 668265263 + iz * 2147483647 + seed * 1597334677) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    n = n ^ (n >> 16)
    return (n & 0xFFFFFF) / float(0x1000000)


def _hash3_vec(ix: int, iy: int, iz: int, seed: int) -> tuple[float, float, float]:
    return (
        _hash3(ix, iy, iz, seed),
        _hash3(ix, iy, iz, seed + 1013),
        _hash3(ix, iy, iz, seed + 2029),
    )


def _smoothstep(t: float) -> float:
    return t * t * (3.0 - 2.0 * t)


def _value_noise_3d(x: float, y: float, z: float, seed: int) -> float:
    ix = math.floor(x)
    iy = math.floor(y)
    iz = math.floor(z)
    fx = _smoothstep(x - ix)
    fy = _smoothstep(y - iy)
    fz = _smoothstep(z - iz)

    c000 = _hash3(ix, iy, iz, seed)
    c100 = _hash3(ix + 1, iy, iz, seed)
    c010 = _hash3(ix, iy + 1, iz, seed)
    c110 = _hash3(ix + 1, iy + 1, iz, seed)
    c001 = _hash3(ix, iy, iz + 1, seed)
    c101 = _hash3(ix + 1, iy, iz + 1, seed)
    c011 = _hash3(ix, iy + 1, iz + 1, seed)
    c111 = _hash3(ix + 1, iy + 1, iz + 1, seed)

    x00 = c000 + (c100 - c000) * fx
    x10 = c010 + (c110 - c010) * fx
    x01 = c001 + (c101 - c001) * fx
    x11 = c011 + (c111 - c011) * fx

    y0 = x00 + (x10 - x00) * fy
    y1 = x01 + (x11 - x01) * fy
    return y0 + (y1 - y0) * fz


def concrete_cleavage_noise(p: Vector, freq: float, seed: int) -> float:
    """2-octave 3D noise shaped into 3-step terraced concrete cleavage in [0, 1]."""
    u1 = _value_noise_3d(p.x * freq, p.y * freq, p.z * freq, seed)
    u2 = _value_noise_3d(p.x * freq * 2.13 + 7.1, p.y * freq * 2.13 - 3.7, p.z * freq * 2.13 + 11.3, seed + 97)
    u = max(0.0, min(1.0, 0.72 * u1 + 0.28 * u2))
    return 0.40 * u + 0.60 * (round(u * 3.0) / 3.0)


def voronoi_3d(p: Vector, freq: float, seed: int) -> tuple[float, float, float]:
    """Return `(f1, f2, f2 - f1)` 3D cellular Voronoi distances at `p * freq`."""
    px = p.x * freq
    py = p.y * freq
    pz = p.z * freq
    ix = math.floor(px)
    iy = math.floor(py)
    iz = math.floor(pz)

    f1_sq = 1e9
    f2_sq = 1e9
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                cx = ix + dx
                cy = iy + dy
                cz = iz + dz
                ox, oy, oz = _hash3_vec(cx, cy, cz, seed)
                vx = (cx + ox) - px
                vy = (cy + oy) - py
                vz = (cz + oz) - pz
                d_sq = vx * vx + vy * vy + vz * vz
                if d_sq < f1_sq:
                    f2_sq = f1_sq
                    f1_sq = d_sq
                elif d_sq < f2_sq:
                    f2_sq = d_sq

    f1 = math.sqrt(f1_sq)
    f2 = math.sqrt(f2_sq)
    return f1, f2, max(0.0, f2 - f1)


def concrete_fracture_field(world_p: Vector, freq: float, seed: int) -> float:
    """Chiseled concrete fracture intensity in [0, 1] combining Voronoi crackle & terraced FBM."""
    _f1, _f2, edge_dist = voronoi_3d(world_p, freq * 0.85, seed + 511)
    crackle = 1.0 - min(1.0, edge_dist * 1.9)
    terrace = concrete_cleavage_noise(world_p, freq * 1.15, seed + 131)
    return max(0.0, min(1.0, 0.45 * crackle + 0.55 * terrace))


def edge_damage_mask(world_p: Vector, freq: float, coverage: float, seed: int) -> float:
    """Continuous burst mask in [0, 1]: 0.0 on intact stretches, >0 on damaged spans."""
    cov = max(0.0, min(1.0, float(coverage)))
    if cov <= 1e-4:
        return 0.0
    if cov >= 0.99:
        return 1.0
    n1 = _value_noise_3d(world_p.x * freq, world_p.y * freq, world_p.z * freq, seed + 37)
    n2 = _value_noise_3d(world_p.x * freq * 2.3 + 5.2, world_p.y * freq * 2.3 - 1.9, world_p.z * freq * 2.3 + 3.4, seed + 173)
    val = 0.70 * n1 + 0.30 * n2
    thresh = 1.0 - cov
    if val <= thresh:
        return 0.0
    return min(1.0, (val - thresh) / max(0.22, 1.0 - thresh))


# ---------------------------------------------------------------------------
# Geometry & Material Helpers
# ---------------------------------------------------------------------------


def _ortho_basis(axis: Vector) -> tuple[Vector, Vector]:
    up = Vector((0.0, 0.0, 1.0)) if abs(axis.z) < 0.9 else Vector((1.0, 0.0, 0.0))
    u = axis.cross(up)
    if u.length_squared < 1e-10:
        u = axis.cross(Vector((0.0, 1.0, 0.0)))
    u.normalize()
    v = axis.cross(u).normalized()
    return u, v


def _build_bvh(bm: bmesh.BMesh) -> BVHTree:
    return BVHTree.FromBMesh(bm)


def _measure_local_thickness(
    bvh: BVHTree,
    origin: Vector,
    inward_dir: Vector,
    max_probe: float = 2.0,
) -> float:
    """Measure local solid wall thickness along `inward_dir` to prevent punch-through."""
    if inward_dir.length_squared < 1e-10:
        return max_probe
    d = inward_dir.normalized()
    offset = 0.004
    for _ in range(3):
        hit_loc, _hit_n, _face_idx, hit_dist = bvh.ray_cast(origin + d * offset, d, max_probe)
        if hit_loc is None:
            return max_probe
        total = offset + float(hit_dist)
        if total >= 0.012:
            return total
        offset = total + 0.004
    return max_probe


def _matching_material_indices(
    mesh: bpy.types.Mesh,
    target_mat: bpy.types.Material | None,
) -> set[int] | None:
    """Return allowed material slot indices, or `None` when no target filter is set."""
    if target_mat is None:
        return None
    allowed = {
        idx
        for idx, mat in enumerate(mesh.materials)
        if mat is not None and cleanup.materials_match(mat, target_mat, match_numbered=True)
    }
    return allowed


def _read_mask_flags(src_mesh: bpy.types.Mesh) -> tuple[list[bool], list[bool]]:
    n_e = len(src_mesh.edges)
    n_f = len(src_mesh.polygons)
    e_flags = [False] * n_e
    f_flags = [False] * n_f

    e_attr = src_mesh.attributes.get(ds.EDGE_MASK_ATTR)
    if e_attr is not None and len(e_attr.data) == n_e:
        buf = [0] * n_e
        if buf:
            e_attr.data.foreach_get("value", buf)
        e_flags = [v > 0 for v in buf]

    f_attr = src_mesh.attributes.get(ds.FACE_MASK_ATTR)
    if f_attr is not None and len(f_attr.data) == n_f:
        buf = [0] * n_f
        if buf:
            f_attr.data.foreach_get("value", buf)
        f_flags = [v > 0 for v in buf]

    return e_flags, f_flags


def _project_box_uv_face(face: bmesh.types.BMFace, uv_layer, matrix_world: Matrix, uv_scale: float) -> None:
    n_world = matrix_world.to_3x3() @ face.normal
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


# ---------------------------------------------------------------------------
# Affine Outer UV Preservation (keeps outer textures pixel-locked on rim slide)
# ---------------------------------------------------------------------------


@dataclass
class _FaceUVProjector:
    origin: Vector
    u_axis: Vector
    v_axis: Vector
    uv0: tuple[float, float]
    du_u: float
    dv_u: float
    du_v: float
    dv_v: float

    def eval_uv(self, co: Vector) -> tuple[float, float]:
        rel = co - self.origin
        x = rel.dot(self.u_axis)
        y = rel.dot(self.v_axis)
        return (
            self.uv0[0] + self.du_u * x + self.du_v * y,
            self.uv0[1] + self.dv_u * x + self.dv_v * y,
        )


def _build_face_uv_projector(face: bmesh.types.BMFace, uv_layer) -> _FaceUVProjector | None:
    if len(face.loops) < 3 or uv_layer is None:
        return None
    loops = list(face.loops)
    p0 = loops[0].vert.co.copy()
    uv0 = tuple(loops[0][uv_layer].uv)
    n = face.normal.normalized() if face.normal.length_squared > 1e-10 else Vector((0.0, 0.0, 1.0))

    # Pick first non-collinear pair of edges from p0
    for i in range(1, len(loops) - 1):
        e1 = loops[i].vert.co - p0
        e2 = loops[i + 1].vert.co - p0
        if e1.cross(e2).length_squared > 1e-10:
            u_axis = e1.normalized()
            v_axis = n.cross(u_axis).normalized()
            x1, y1 = e1.dot(u_axis), e1.dot(v_axis)
            x2, y2 = e2.dot(u_axis), e2.dot(v_axis)
            det = x1 * y2 - x2 * y1
            if abs(det) < 1e-10:
                continue
            uv1 = tuple(loops[i][uv_layer].uv)
            uv2 = tuple(loops[i + 1][uv_layer].uv)
            du1, dv1 = uv1[0] - uv0[0], uv1[1] - uv0[1]
            du2, dv2 = uv2[0] - uv0[0], uv2[1] - uv0[1]
            inv = 1.0 / det
            du_u = (du1 * y2 - du2 * y1) * inv
            du_v = (-du1 * x2 + du2 * x1) * inv
            dv_u = (dv1 * y2 - dv2 * y1) * inv
            dv_v = (-dv1 * x2 + dv2 * x1) * inv
            return _FaceUVProjector(p0, u_axis, v_axis, (uv0[0], uv0[1]), du_u, dv_u, du_v, dv_v)
    return None


def _reproject_vert_outer_uvs(vert: bmesh.types.BMVert, fid_layer, projectors: dict[int, _FaceUVProjector], uv_layer) -> None:
    if uv_layer is None:
        return
    for lp in vert.link_loops:
        fid = lp.face[fid_layer]
        proj = projectors.get(fid)
        if proj is not None:
            lp[uv_layer].uv = proj.eval_uv(vert.co)


# ---------------------------------------------------------------------------
# 2D Polygon Clipping (strictly contains Peel Patches & Crack Strips in faces)
# ---------------------------------------------------------------------------


def _clip_poly_convex_2d(
    subject: list[tuple[float, float]],
    clip: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Sutherland-Hodgman 2D polygon clip against a convex CCW/CW polygon."""
    if len(subject) < 3 or len(clip) < 3:
        return []

    # Determine winding of clip polygon
    area2 = 0.0
    for i in range(len(clip)):
        x1, y1 = clip[i]
        x2, y2 = clip[(i + 1) % len(clip)]
        area2 += x1 * y2 - x2 * y1
    sign = 1.0 if area2 >= 0.0 else -1.0

    output = list(subject)
    for i in range(len(clip)):
        ax, ay = clip[i]
        bx, by = clip[(i + 1) % len(clip)]
        ex, ey = bx - ax, by - ay

        def _inside(px: float, py: float) -> bool:
            return sign * (ex * (py - ay) - ey * (px - ax)) >= -1e-7

        def _intersect(p1: tuple[float, float], p2: tuple[float, float]) -> tuple[float, float]:
            dx, dy = p2[0] - p1[0], p2[1] - p1[1]
            denom = ex * dy - ey * dx
            if abs(denom) < 1e-12:
                return p1
            u = ((ax - p1[0]) * ey - (ay - p1[1]) * ex) / (-denom)
            u = max(0.0, min(1.0, u))
            return (p1[0] + u * dx, p1[1] + u * dy)

        inp = output
        output = []
        if not inp:
            break
        s = inp[-1]
        for e_pt in inp:
            if _inside(e_pt[0], e_pt[1]):
                if not _inside(s[0], s[1]):
                    output.append(_intersect(s, e_pt))
                output.append(e_pt)
            elif _inside(s[0], s[1]):
                output.append(_intersect(s, e_pt))
            s = e_pt

    return output


def _poly_area_2d(pts: list[tuple[float, float]]) -> float:
    if len(pts) < 3:
        return 0.0
    a = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        a += x1 * y2 - x2 * y1
    return abs(a) * 0.5


def _clip_subject_to_face_2d(
    subject_2d: list[tuple[float, float]],
    face_2d: list[tuple[float, float]],
) -> list[list[tuple[float, float]]]:
    """Clip `subject_2d` strictly inside `face_2d` (supports concave window-cutout n-gons)."""
    if len(face_2d) < 3 or len(subject_2d) < 3:
        return []
    if len(face_2d) == 3:
        res = _clip_poly_convex_2d(subject_2d, face_2d)
        return [res] if _poly_area_2d(res) > 1e-6 else []

    tris = tessellate_polygon([face_2d])
    pieces: list[list[tuple[float, float]]] = []
    for i0, i1, i2 in tris:
        tri_clip = [face_2d[i0], face_2d[i1], face_2d[i2]]
        res = _clip_poly_convex_2d(subject_2d, tri_clip)
        if _poly_area_2d(res) > 1e-6:
            pieces.append(res)
    return pieces


# ---------------------------------------------------------------------------
# Direct Noise-Driven Concrete Fracture Pipeline
# ---------------------------------------------------------------------------


def _slide_rim_vert_on_outer_face(
    vert: bmesh.types.BMVert,
    orig_layer,
    fid_layer,
    projectors: dict[int, _FaceUVProjector],
    uv_layer,
    slide_vec: Vector,
    max_frac: float = 0.38,
) -> None:
    """Slide a rim vertex along its outer concrete plane while locking outer UVs."""
    outer_faces = [f for f in vert.link_faces if f[orig_layer] >= 0.5]
    if not outer_faces:
        return
    # Project slide onto intersection of outer planes (usually 1 outer face on a bevel rim)
    avg_n = Vector((0.0, 0.0, 0.0))
    for f in outer_faces:
        avg_n += f.normal
    if avg_n.length_squared < 1e-8:
        return
    avg_n.normalize()
    tangent_slide = slide_vec - avg_n * slide_vec.dot(avg_n)
    if tangent_slide.length_squared < 1e-10:
        return

    min_adj = min((e.calc_length() for e in vert.link_edges if e.calc_length() > 1e-5), default=0.05)
    max_d = min_adj * max_frac
    if tangent_slide.length > max_d:
        tangent_slide = tangent_slide.normalized() * max_d

    vert.co += tangent_slide
    _reproject_vert_outer_uvs(vert, fid_layer, projectors, uv_layer)


def _stamp_boost_at(
    local_pt: Vector,
    chip_stamps: list[dict],
) -> float:
    best = 0.0
    for st in chip_stamps:
        rad = max(0.02, float(st.get("radius", 0.1)))
        d = (local_pt - st["local_pos"]).length
        if d < rad * 1.4:
            w = 1.0 - (d / (rad * 1.4))
            if w > best:
                best = w
    return best


def _build_peel_patch_in_bm(
    bm: bmesh.BMesh,
    center: Vector,
    face_normal: Vector,
    face_2d_inset: list[tuple[float, float]],
    origin_3d: Vector,
    u_axis: Vector,
    v_axis: Vector,
    radius: float,
    depth: float,
    ring_n: int,
    matrix_world: Matrix,
    inner_mat_idx: int,
    orig_layer,
    uv_layer,
    uv_scale: float,
    rng: random.Random,
    seed: int,
) -> int:
    """Create a thin irregular Voronoi-contoured concrete peel patch clipped inside `face_2d_inset`."""
    if radius < 0.01 or len(face_2d_inset) < 3:
        return 0
    c_rel = center - origin_3d
    cu, cv = c_rel.dot(u_axis), c_rel.dot(v_axis)

    ang_off = rng.uniform(0.0, math.tau)
    ax = rng.uniform(0.65, 1.45)
    ay = rng.uniform(0.55, 1.35)
    lobe_f = rng.choice((2, 3))
    lobe_p = rng.uniform(0.0, math.tau)

    subj_2d: list[tuple[float, float]] = []
    for i in range(ring_n):
        a = ang_off + (math.tau * i) / float(ring_n)
        dx, dy = math.cos(a) * ax, math.sin(a) * ay
        probe_3d = matrix_world @ (origin_3d + u_axis * (cu + dx * radius) + v_axis * (cv + dy * radius))
        n_val = concrete_fracture_field(probe_3d, 2.8 / max(radius, 0.03), seed)
        lobe = 0.82 + 0.24 * math.sin(a * lobe_f + lobe_p)
        r = radius * lobe * (0.58 + 0.58 * n_val)
        subj_2d.append((cu + dx * r, cv + dy * r))

    clipped_polys = _clip_subject_to_face_2d(subj_2d, face_2d_inset)
    if not clipped_polys:
        return 0

    # Thin exposed concrete relief skirt (+0.7 mm edge -> +2.5..5.5 mm stepped aggregate crest)
    skirt_h = 0.0007
    relief_h = min(0.006, max(0.002, depth * 0.28))
    added = 0

    for poly_2d in clipped_polys:
        if len(poly_2d) < 3:
            continue
        # Deduplicate tiny consecutive 2D edges
        clean_2d: list[tuple[float, float]] = []
        for pt in poly_2d:
            if not clean_2d or (pt[0] - clean_2d[-1][0]) ** 2 + (pt[1] - clean_2d[-1][1]) ** 2 > 1e-6:
                clean_2d.append(pt)
        if len(clean_2d) < 3:
            continue

        pc_u = sum(p[0] for p in clean_2d) / len(clean_2d)
        pc_v = sum(p[1] for p in clean_2d) / len(clean_2d)

        outer_vs: list[bmesh.types.BMVert] = []
        inner_vs: list[bmesh.types.BMVert] = []
        for pu, pv in clean_2d:
            p_base = origin_3d + u_axis * pu + v_axis * pv
            outer_vs.append(bm.verts.new(p_base + face_normal * skirt_h))

            iu = pc_u + (pu - pc_u) * 0.55
            iv = pc_v + (pv - pc_v) * 0.55
            p_in = origin_3d + u_axis * iu + v_axis * iv
            nv = concrete_fracture_field(matrix_world @ p_in, 4.0 / max(radius, 0.03), seed + 19)
            inner_vs.append(bm.verts.new(p_in + face_normal * (skirt_h + relief_h * (0.4 + 0.6 * nv))))

        p_ctr = origin_3d + u_axis * pc_u + v_axis * pc_v
        v_ctr = bm.verts.new(p_ctr + face_normal * (skirt_h + relief_h * 0.85))

        new_faces: list[bmesh.types.BMFace] = []
        n_ring = len(outer_vs)
        for i in range(n_ring):
            j = (i + 1) % n_ring
            try:
                f_rim = bm.faces.new((outer_vs[i], outer_vs[j], inner_vs[j], inner_vs[i]))
                new_faces.append(f_rim)
            except ValueError:
                pass
            try:
                f_cap = bm.faces.new((v_ctr, inner_vs[i], inner_vs[j]))
                new_faces.append(f_cap)
            except ValueError:
                pass

        for nf in new_faces:
            nf[orig_layer] = 0.0
            if inner_mat_idx >= 0:
                nf.material_index = inner_mat_idx
            nf.normal_update()
            if nf.normal.dot(face_normal) < 0.0:
                nf.normal_flip()
            _project_box_uv_face(nf, uv_layer, matrix_world, uv_scale)
            added += 1

    return added


def _build_crack_strip_in_bm(
    bm: bmesh.BMesh,
    pts_2d: list[tuple[float, float]],
    width: float,
    depth: float,
    face_normal: Vector,
    face_2d_inset: list[tuple[float, float]],
    origin_3d: Vector,
    u_axis: Vector,
    v_axis: Vector,
    matrix_world: Matrix,
    inner_mat_idx: int,
    orig_layer,
    uv_layer,
    uv_scale: float,
) -> int:
    """Create a flush tapered crack groove strip clipped strictly inside `face_2d_inset`."""
    if len(pts_2d) < 2 or len(face_2d_inset) < 3:
        return 0
    left_pts: list[tuple[float, float]] = []
    right_pts: list[tuple[float, float]] = []
    n_pts = len(pts_2d)

    for i, (px, py) in enumerate(pts_2d):
        if i == 0:
            tx, ty = pts_2d[1][0] - px, pts_2d[1][1] - py
        elif i == n_pts - 1:
            tx, ty = px - pts_2d[-2][0], py - pts_2d[-2][1]
        else:
            tx, ty = pts_2d[i + 1][0] - pts_2d[i - 1][0], pts_2d[i + 1][1] - pts_2d[i - 1][1]
        t_len = math.hypot(tx, ty)
        if t_len < 1e-8:
            continue
        tx /= t_len
        ty /= t_len
        nx, ny = -ty, tx
        s = i / float(max(1, n_pts - 1))
        hw = max(0.0015, width * 0.5 * max(0.18, (1.0 - s) ** 0.75))
        left_pts.append((px + nx * hw, py + ny * hw))
        right_pts.append((px - nx * hw, py - ny * hw))

    if len(left_pts) < 2:
        return 0
    strip_poly = left_pts + list(reversed(right_pts))
    clipped = _clip_subject_to_face_2d(strip_poly, face_2d_inset)
    if not clipped:
        return 0

    added = 0
    lift = max(0.0008, min(0.0025, depth * 0.15))
    for poly_2d in clipped:
        if len(poly_2d) < 3:
            continue
        bverts = [bm.verts.new(origin_3d + u_axis * pu + v_axis * pv + face_normal * lift) for pu, pv in poly_2d]
        try:
            nf = bm.faces.new(bverts)
        except ValueError:
            continue
        nf[orig_layer] = 0.0
        if inner_mat_idx >= 0:
            nf.material_index = inner_mat_idx
        nf.normal_update()
        if nf.normal.dot(face_normal) < 0.0:
            nf.normal_flip()
        _project_box_uv_face(nf, uv_layer, matrix_world, uv_scale)
        added += 1
    return added


def apply_direct_concrete_damage(
    orig_mesh: bpy.types.Mesh,
    matrix_world: Matrix,
    params: dict,
    seed: int,
    *,
    inner_mat_idx: int,
    target_mat: bpy.types.Material | None = None,
    materials: list[bpy.types.Material | None] | None = None,
    stamps: list[dict] | None = None,
) -> bpy.types.Mesh:
    """Apply v2.0 Direct Noise-Driven Edge Fracture + Surface Concrete Peel onto a copy of `orig_mesh`."""
    detail_key = str(params.get("detail_level", "MEDIUM") or "MEDIUM").upper()
    cfg = DETAIL_CONFIG.get(detail_key, DETAIL_CONFIG["MEDIUM"])

    target_mode = str(params.get("target_mode", "AUTO_SHARP") or "AUTO_SHARP")
    sharp_rad = math.radians(float(params.get("sharp_angle_deg", 45.0)))
    uv_scale = float(params.get("texel_per_meter", 512.0)) / max(float(params.get("texture_size", 1024.0)), 1.0)

    allowed_mats = _matching_material_indices(orig_mesh, target_mat)
    e_mask, f_mask = _read_mask_flags(orig_mesh)
    has_e_mask = any(e_mask)
    has_f_mask = any(f_mask)

    stamp_list = list(stamps or [])
    chip_stamps = [s for s in stamp_list if s.get("type") == "CHIP"]
    peel_stamps = [s for s in stamp_list if s.get("type") == "CRATER"]
    crack_stamps = [s for s in stamp_list if s.get("type") == "CRACK"]

    bm = bmesh.new()
    try:
        bm.from_mesh(orig_mesh)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        bm.normal_update()

        bvh = _build_bvh(bm)

        orig_layer = bm.faces.layers.float.get(ORIG_ATTR_NAME) or bm.faces.layers.float.new(ORIG_ATTR_NAME)
        fid_layer = bm.faces.layers.int.new("_fdt_orig_fid")
        uv_layer = bm.loops.layers.uv.get(UV_ATTR_NAME) or bm.loops.layers.uv.active
        if uv_layer is None:
            uv_layer = bm.loops.layers.uv.new(UV_ATTR_NAME)

        # Snapshot original face IDs & affine outer UV projectors before any beveling
        projectors: dict[int, _FaceUVProjector] = {}
        orig_face_info: list[tuple[int, Vector, Vector, list[tuple[float, float]], Vector, Vector]] = []
        for idx, f in enumerate(bm.faces):
            f[orig_layer] = 1.0
            fid = idx + 1
            f[fid_layer] = fid
            proj = _build_face_uv_projector(f, uv_layer)
            if proj is not None:
                projectors[fid] = proj

        def _face_is_concrete(f: bmesh.types.BMFace) -> bool:
            if f.normal.length_squared < 1e-8:
                return False
            if allowed_mats is not None and f.material_index not in allowed_mats:
                return False
            if target_mode == "TAGGED_ONLY" and (has_f_mask or has_e_mask):
                f_ok = f.index < len(f_mask) and f_mask[f.index]
                e_ok = any((e.index < len(e_mask) and e_mask[e.index]) for e in f.edges)
                return f_ok or e_ok
            return True

        def _edge_is_eligible(e: bmesh.types.BMEdge) -> bool:
            if len(e.link_faces) != 2:
                return False
            f0, f1 = e.link_faces[0], e.link_faces[1]
            if f0[orig_layer] < 0.5 or f1[orig_layer] < 0.5:
                return False
            if allowed_mats is not None:
                if f0.material_index not in allowed_mats or f1.material_index not in allowed_mats:
                    return False
            if target_mode == "TAGGED_ONLY":
                e_ok = e.index < len(e_mask) and e_mask[e.index]
                f_ok = any((f.index < len(f_mask) and f_mask[f.index]) for f in (f0, f1))
                if not (e_ok or f_ok):
                    return False
            if f0.normal.length_squared < 1e-8 or f1.normal.length_squared < 1e-8:
                return False
            ang = f0.normal.angle(f1.normal, 0.0)
            if target_mode == "TAGGED_ONLY" and has_e_mask and e.index < len(e_mask) and e_mask[e.index]:
                return ang >= math.radians(12.0)
            return ang >= sharp_rad and e.is_convex

        # Snapshot eligible face polygons BEFORE bevels so Peel & Crack clipping stays clean
        for f in bm.faces:
            if _face_is_concrete(f) and f.calc_area() > 0.005 and len(f.verts) >= 3:
                n = f.normal.normalized()
                fc = f.calc_center_median()
                u_ax, v_ax = _ortho_basis(n)
                inset_2d: list[tuple[float, float]] = []
                for v in f.verts:
                    p_in = v.co.lerp(fc, 0.03) - fc
                    inset_2d.append((p_in.dot(u_ax), p_in.dot(v_ax)))
                orig_face_info.append((f.index, fc, n, inset_2d, u_ax, v_ax))

        # -------------------------------------------------------------------
        # PASS A: Direct Corner Breaks (bmesh.ops.bevel on convex corners)
        # -------------------------------------------------------------------
        corner_enabled = bool(params.get("enable_corner_break", True)) and target_mode != "STAMPS_ONLY"
        if corner_enabled or chip_stamps:
            c_depth = float(params.get("corner_depth", 0.06))
            c_chance = float(params.get("corner_chance", 0.6))
            rough = float(params.get("edge_roughness", 0.55))

            elig_edges = {e.index for e in bm.edges if _edge_is_eligible(e)}
            corner_specs: list[tuple[bmesh.types.BMVert, float, Vector]] = []
            for vert in bm.verts:
                # Must touch ONLY concrete faces when target_material is set
                if allowed_mats is not None and any(f.material_index not in allowed_mats for f in vert.link_faces):
                    continue
                sharp_links = [e for e in vert.link_edges if e.index in elig_edges]
                if len(sharp_links) < 3:
                    continue
                boost = _stamp_boost_at(vert.co, chip_stamps)
                if not corner_enabled and boost <= 0.15:
                    continue
                vrng = random.Random(f"v2corner:{seed}:{vert.index}")
                if boost <= 0.15 and vrng.random() > c_chance:
                    continue
                n_sum = Vector((0.0, 0.0, 0.0))
                for f in vert.link_faces:
                    n_sum += f.normal
                if n_sum.length_squared < 1e-8:
                    continue
                out_n = n_sum.normalized()
                min_edge = min(e.calc_length() for e in sharp_links)
                thickness = _measure_local_thickness(bvh, vert.co, -out_n)
                eff_off = min(c_depth * vrng.uniform(0.75, 1.25), min_edge * 0.34, thickness * 0.32)
                if eff_off >= 0.005:
                    corner_specs.append((vert, eff_off, out_n))

            for vert, eff_off, out_n in corner_specs:
                if not vert.is_valid:
                    continue
                bev_kw = dict(
                    geom=[vert],
                    offset=eff_off,
                    offset_type="OFFSET",
                    segments=int(cfg["bevel_segs"]),
                    profile=0.5,
                    affect="VERTICES",
                    clamp_overlap=True,
                )
                if inner_mat_idx >= 0:
                    bev_kw["material"] = inner_mat_idx
                res = bmesh.ops.bevel(bm, **bev_kw)
                new_faces = res.get("faces", [])
                for nf in new_faces:
                    nf[orig_layer] = 0.0
                    nf[fid_layer] = 0
                new_verts = res.get("verts", [])
                for nv in new_verts:
                    if not nv.is_valid:
                        continue
                    is_rim = any(f[orig_layer] >= 0.5 for f in nv.link_faces)
                    wp = matrix_world @ nv.co
                    f_val = concrete_fracture_field(wp, 3.0 / max(eff_off, 0.02), seed + 7)
                    if is_rim:
                        slide = Vector(
                            (
                                (f_val - 0.5) * eff_off * 0.35,
                                (_value_noise_3d(wp.y * 12.0, wp.z * 12.0, wp.x * 12.0, seed + 13) - 0.5) * eff_off * 0.35,
                                (_value_noise_3d(wp.z * 12.0, wp.x * 12.0, wp.y * 12.0, seed + 29) - 0.5) * eff_off * 0.35,
                            )
                        )
                        _slide_rim_vert_on_outer_face(nv, orig_layer, fid_layer, projectors, uv_layer, slide)
                    else:
                        push = eff_off * (0.15 + 0.55 * f_val * (0.4 + 0.6 * rough))
                        thickness = _measure_local_thickness(bvh, nv.co, -out_n)
                        nv.co -= out_n * min(push, thickness * 0.28)

        # -------------------------------------------------------------------
        # PASS B: Continuous Noise-Driven Edge Fracture (subdivide + bevel)
        # -------------------------------------------------------------------
        edge_enabled = bool(params.get("enable_edge_chip", True)) and target_mode != "STAMPS_ONLY"
        if edge_enabled or chip_stamps:
            bm.verts.ensure_lookup_table()
            bm.edges.ensure_lookup_table()
            bm.faces.ensure_lookup_table()

            e_depth = float(params.get("edge_depth", 0.032))
            e_len = float(params.get("edge_length", 0.18))
            e_cov = float(params.get("edge_coverage", 0.45))
            e_rough = float(params.get("edge_roughness", 0.55))
            seg_len = float(cfg["seg_len"])
            max_sub_edges = int(cfg["max_subdiv_edges"])

            orig_edges = [e for e in bm.edges if _edge_is_eligible(e)]
            # Subdivide long sharp concrete edges so noise can sculpt jagged continuous breaks
            to_subdiv: dict[int, list[bmesh.types.BMEdge]] = {}
            total_sub_budget = max_sub_edges
            for e in sorted(orig_edges, key=lambda ed: ed.calc_length(), reverse=True):
                if total_sub_budget <= 0:
                    break
                el = e.calc_length()
                if el <= seg_len * 1.35:
                    continue
                cuts = min(14, max(1, int(el / seg_len) - 1))
                cuts = min(cuts, total_sub_budget)
                if cuts >= 1:
                    to_subdiv.setdefault(cuts, []).append(e)
                    total_sub_budget -= cuts

            for cuts, ed_list in to_subdiv.items():
                valid_eds = [ed for ed in ed_list if ed.is_valid]
                if valid_eds:
                    bmesh.ops.subdivide_edges(bm, edges=valid_eds, cuts=cuts, use_grid_fill=False)

            bm.verts.ensure_lookup_table()
            bm.edges.ensure_lookup_table()
            bm.faces.ensure_lookup_table()
            bm.normal_update()

            # Select active sub-edges where continuous 3D noise burst mask > 0 (or near CHIP stamp)
            burst_freq = 1.15 / max(e_len, 0.04)
            active_edges: list[bmesh.types.BMEdge] = []
            edge_bisectors: list[tuple[Vector, Vector, float]] = []

            for e in bm.edges:
                if not _edge_is_eligible(e):
                    continue
                mid = (e.verts[0].co + e.verts[1].co) * 0.5
                w_mid = matrix_world @ mid
                w_noise = edge_damage_mask(w_mid, burst_freq, e_cov, seed) if edge_enabled else 0.0
                w_stamp = _stamp_boost_at(mid, chip_stamps)
                w = max(w_noise, w_stamp)
                if w > 0.08:
                    b = (e.link_faces[0].normal + e.link_faces[1].normal)
                    if b.length_squared > 1e-8:
                        active_edges.append(e)
                        edge_bisectors.append((mid, b.normalized(), w))

            if active_edges:
                # Cap bevel base offset against local thickness samples so walls never punch through
                sample_thicks = [
                    _measure_local_thickness(bvh, mid, -bis)
                    for mid, bis, _w in edge_bisectors[:24]
                ]
                min_thick = min(sample_thicks) if sample_thicks else 1.0
                base_offset = max(0.003, min(e_depth, min_thick * 0.30))

                bev_kw = dict(
                    geom=active_edges,
                    offset=base_offset,
                    offset_type="OFFSET",
                    segments=int(cfg["bevel_segs"]),
                    profile=0.5,
                    affect="EDGES",
                    clamp_overlap=True,
                    loop_slide=False,
                )
                if inner_mat_idx >= 0:
                    bev_kw["material"] = inner_mat_idx

                res_e = bmesh.ops.bevel(bm, **bev_kw)
                for nf in res_e.get("faces", []):
                    nf[orig_layer] = 0.0
                    nf[fid_layer] = 0

                # Shape bevel vertices with Voronoi Crackle + stepped concrete cleavage
                detail_freq = 2.8 / max(e_depth, 0.015)
                for bv in res_e.get("verts", []):
                    if not bv.is_valid:
                        continue
                    # Skip vertices touching protected non-concrete faces
                    if allowed_mats is not None and any(
                        f[orig_layer] >= 0.5 and f.material_index not in allowed_mats
                        for f in bv.link_faces
                    ):
                        continue

                    wp = matrix_world @ bv.co
                    w_local = max(
                        edge_damage_mask(wp, burst_freq, e_cov, seed) if edge_enabled else 0.0,
                        _stamp_boost_at(bv.co, chip_stamps),
                    )
                    f_val = concrete_fracture_field(wp, detail_freq, seed + 211)
                    is_rim = any(f[orig_layer] >= 0.5 for f in bv.link_faces)

                    if is_rim:
                        # Irregular jagged silhouette along outer face planes (with exact outer UV lock!)
                        amp = base_offset * (0.25 + 0.85 * e_rough) * max(0.25, w_local)
                        slide = Vector(
                            (
                                (f_val - 0.5) * amp,
                                (_value_noise_3d(wp.y * 14.0, wp.z * 14.0, wp.x * 14.0, seed + 43) - 0.5) * amp,
                                (_value_noise_3d(wp.z * 14.0, wp.x * 14.0, wp.y * 14.0, seed + 71) - 0.5) * amp,
                            )
                        )
                        _slide_rim_vert_on_outer_face(bv, orig_layer, fid_layer, projectors, uv_layer, slide)
                    else:
                        # Push interior fracture ridge inward along average damaged-face normal
                        n_sum = Vector((0.0, 0.0, 0.0))
                        for f in bv.link_faces:
                            if f[orig_layer] < 0.5:
                                n_sum += f.normal
                        if n_sum.length_squared > 1e-8:
                            inward = -n_sum.normalized()
                            thick = _measure_local_thickness(bvh, bv.co, inward)
                            push = base_offset * (0.15 + 0.90 * f_val * (0.35 + 0.65 * e_rough)) * max(0.3, w_local)
                            bv.co += inward * min(push, thick * 0.28)

        # -------------------------------------------------------------------
        # PASS C: Surface Concrete Peel Patches (Voronoi-contoured, clipped to face)
        # -------------------------------------------------------------------
        peel_enabled = bool(params.get("enable_spalling", False)) and target_mode != "STAMPS_ONLY"
        if (peel_enabled or peel_stamps) and orig_face_info:
            peel_rad = float(params.get("spall_radius", 0.085))
            peel_dep = float(params.get("spall_depth", 0.013))
            peel_den = float(params.get("spall_density", 0.18))
            max_peels = int(cfg["max_peels"])
            peel_ring = int(cfg["peel_ring"])

            if peel_enabled and peel_den > 0.0:
                rng = random.Random(f"peel:{seed}")
                # Prioritize largest concrete faces
                sorted_faces = sorted(orig_face_info, key=lambda it: _poly_area_2d(it[3]), reverse=True)
                total_peels = 0
                for f_idx, fc, fn, inset_2d, u_ax, v_ax in sorted_faces:
                    if total_peels >= max_peels:
                        break
                    f_area = _poly_area_2d(inset_2d)
                    if f_area < (peel_rad * 1.4) ** 2:
                        continue
                    n_on_face = min(
                        max(1, int(round(f_area * peel_den * 1.4))),
                        max(1, max_peels - total_peels),
                    )
                    for pi in range(n_on_face):
                        if total_peels >= max_peels:
                            break
                        # Bias toward outer concrete boundary edges (avoid uniform center polka-dots)
                        v_pick = inset_2d[rng.randrange(len(inset_2d))]
                        pu = v_pick[0] * rng.uniform(0.45, 0.85)
                        pv = v_pick[1] * rng.uniform(0.45, 0.85)
                        pt_3d = fc + u_ax * pu + v_ax * pv
                        eff_r = peel_rad * rng.uniform(0.75, 1.45)
                        if _build_peel_patch_in_bm(
                            bm, pt_3d, fn, inset_2d, fc, u_ax, v_ax,
                            eff_r, peel_dep, peel_ring, matrix_world,
                            inner_mat_idx, orig_layer, uv_layer, uv_scale,
                            rng, seed + f_idx * 41 + pi,
                        ) > 0:
                            total_peels += 1

            # Explicit CRATER / Peel Stamps
            for si, st in enumerate(peel_stamps):
                st_pos = st["local_pos"]
                st_n = st["local_normal"]
                best_face = min(
                    (it for it in orig_face_info if it[2].dot(st_n) > 0.45),
                    key=lambda it: (st_pos - it[1]).length_squared,
                    default=None,
                )
                if best_face is None:
                    continue
                _fidx, fc, fn, inset_2d, u_ax, v_ax = best_face
                srng = random.Random(f"stamp_peel:{st.get('seed', si)}")
                _build_peel_patch_in_bm(
                    bm, st_pos, fn, inset_2d, fc, u_ax, v_ax,
                    float(st.get("radius", 0.11)), float(st.get("depth", 0.04)),
                    peel_ring, matrix_world, inner_mat_idx, orig_layer, uv_layer, uv_scale,
                    srng, int(st.get("seed", si)) + 303,
                )

        # -------------------------------------------------------------------
        # PASS D: Edge-Rooted Concrete Crack Strips
        # -------------------------------------------------------------------
        crack_enabled = bool(params.get("enable_cracks", False)) and target_mode != "STAMPS_ONLY"
        if (crack_enabled or crack_stamps) and orig_face_info:
            c_count = min(int(params.get("crack_count", 3)), int(cfg["max_cracks"]))
            c_len = float(params.get("crack_length", 0.30))
            c_w = float(params.get("crack_width", 0.009))
            c_d = float(params.get("crack_depth", 0.010))
            min_seg = float(cfg["crack_min_seg"])

            if crack_enabled and c_count > 0:
                crng = random.Random(f"crackv2:{seed}")
                sorted_faces = sorted(orig_face_info, key=lambda it: _poly_area_2d(it[3]), reverse=True)
                for ci in range(c_count):
                    _fidx, fc, fn, inset_2d, u_ax, v_ax = sorted_faces[ci % len(sorted_faces)]
                    if _poly_area_2d(inset_2d) < (c_len * 0.25) ** 2:
                        continue
                    edge_i = crng.randrange(len(inset_2d))
                    p_a = inset_2d[edge_i]
                    p_b = inset_2d[(edge_i + 1) % len(inset_2d)]
                    t_e = crng.uniform(0.2, 0.8)
                    sx = p_a[0] + (p_b[0] - p_a[0]) * t_e
                    sy = p_a[1] + (p_b[1] - p_a[1]) * t_e
                    # Propagate inward toward face center (0, 0)
                    in_len = max(1e-5, math.hypot(-sx, -sy))
                    ang = math.atan2(-sy, -sx) + crng.uniform(-0.35, 0.35)
                    n_segs = max(3, min(7, int(c_len / min_seg)))
                    step = min(c_len, in_len * 1.1) / float(n_segs)
                    pts_2d = [(sx, sy)]
                    cx, cy = sx, sy
                    for _ in range(n_segs):
                        ang += crng.uniform(-0.45, 0.45)
                        cx += math.cos(ang) * step
                        cy += math.sin(ang) * step
                        pts_2d.append((cx, cy))
                    _build_crack_strip_in_bm(
                        bm, pts_2d, c_w, c_d, fn, inset_2d, fc, u_ax, v_ax,
                        matrix_world, inner_mat_idx, orig_layer, uv_layer, uv_scale,
                    )

            for si, st in enumerate(crack_stamps):
                st_pos = st["local_pos"]
                st_n = st["local_normal"]
                best_face = min(
                    (it for it in orig_face_info if it[2].dot(st_n) > 0.45),
                    key=lambda it: (st_pos - it[1]).length_squared,
                    default=None,
                )
                if best_face is None:
                    continue
                _fidx, fc, fn, inset_2d, u_ax, v_ax = best_face
                rel = st_pos - fc
                su, sv = rel.dot(u_ax), rel.dot(v_ax)
                lx = st.get("local_x", u_ax)
                ang = math.atan2(lx.dot(v_ax), lx.dot(u_ax))
                rad = float(st.get("radius", 0.11))
                n_segs = 5
                step = (rad * 2.0) / float(n_segs)
                srng = random.Random(f"stamp_crack:{st.get('seed', si)}")
                pts_2d = []
                for k in range(n_segs + 1):
                    d_along = -rad + step * k
                    wobble = srng.uniform(-rad * 0.14, rad * 0.14) if 0 < k < n_segs else 0.0
                    pts_2d.append((
                        su + math.cos(ang) * d_along - math.sin(ang) * wobble,
                        sv + math.sin(ang) * d_along + math.cos(ang) * wobble,
                    ))
                _build_crack_strip_in_bm(
                    bm, pts_2d, max(0.006, rad * 0.14), float(st.get("depth", 0.04)),
                    fn, inset_2d, fc, u_ax, v_ax, matrix_world,
                    inner_mat_idx, orig_layer, uv_layer, uv_scale,
                )

        # -------------------------------------------------------------------
        # Finalize live mesh UVs (`UVMap0` on damaged faces) & sharp rims
        # -------------------------------------------------------------------
        bm.normal_update()
        for f in bm.faces:
            if f[orig_layer] < 0.5:
                if inner_mat_idx >= 0:
                    f.material_index = inner_mat_idx
                _project_box_uv_face(f, uv_layer, matrix_world, uv_scale)

        for e in bm.edges:
            if len(e.link_faces) == 2:
                a_orig = e.link_faces[0][orig_layer] >= 0.5
                b_orig = e.link_faces[1][orig_layer] >= 0.5
                if a_orig != b_orig:
                    e.smooth = False

        # Clean up internal temporary fid layer so output mesh stays pristine
        bm.faces.layers.int.remove(fid_layer)

        out_mesh = bpy.data.meshes.new("_FDT_DmgEval")
        # Populate material slots BEFORE bm.to_mesh() so Blender never clamps material_index to 0!
        mat_list = materials if materials is not None else [orig_mesh.materials[i] for i in range(len(orig_mesh.materials))]
        for m in mat_list:
            out_mesh.materials.append(m)
        bm.to_mesh(out_mesh)
        out_mesh.update()
        return out_mesh
    finally:
        bm.free()


# ---------------------------------------------------------------------------
# Interactive Stamp Wireframe Handle Mesh Builders (viewport gizmos)
# ---------------------------------------------------------------------------


def build_stamp_bmesh(
    stamp_type: str,
    radius: float,
    depth: float,
    detail: str = "MEDIUM",
    seed: int = 0,
) -> bmesh.BMesh:
    """Build a lightweight wireframe handle mesh for interactive Stamp objects."""
    stype = str(stamp_type or "CRATER").upper()
    rng = random.Random(f"stamp_handle:{stype}:{seed}")
    rad = max(0.008, float(radius))
    dep = max(0.003, float(depth))

    bm = bmesh.new()
    if stype == "CRACK":
        n_segs = 5
        pts = [Vector((-rad + (2.0 * rad * i) / n_segs, rng.uniform(-rad * 0.14, rad * 0.14), 0.0)) for i in range(n_segs + 1)]
        hw = max(0.005, rad * 0.14)
        for i in range(n_segs):
            v0 = bm.verts.new(pts[i] + Vector((0.0, hw, 0.002)))
            v1 = bm.verts.new(pts[i] + Vector((0.0, -hw, 0.002)))
            v2 = bm.verts.new(pts[i + 1] + Vector((0.0, -hw, 0.002)))
            v3 = bm.verts.new(pts[i + 1] + Vector((0.0, hw, 0.002)))
            bm.faces.new((v0, v1, v2, v3))
    elif stype == "CHIP":
        bmesh.ops.create_cube(bm, size=1.0)
        for v in bm.verts:
            v.co.x *= rad * 1.6
            v.co.y *= rad * 0.7
            v.co.z *= dep * 1.1
    else:  # CRATER / Peel
        ring = 8
        outer = [bm.verts.new(Vector((math.cos(math.tau * i / ring) * rad, math.sin(math.tau * i / ring) * rad, 0.003))) for i in range(ring)]
        bot = [bm.verts.new(Vector((math.cos(math.tau * i / ring) * rad * 0.65, math.sin(math.tau * i / ring) * rad * 0.65, -min(dep, 0.015)))) for i in range(ring)]
        for i in range(ring):
            j = (i + 1) % ring
            bm.faces.new((outer[i], outer[j], bot[j], bot[i]))
        bm.faces.new(bot)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    return bm


def build_stamp_mesh(
    name: str,
    stamp_type: str,
    radius: float,
    depth: float,
    detail: str = "MEDIUM",
    seed: int = 0,
) -> bpy.types.Mesh:
    mesh = bpy.data.meshes.new(name)
    bm = build_stamp_bmesh(stamp_type, radius, depth, detail=detail, seed=seed)
    try:
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    return mesh
