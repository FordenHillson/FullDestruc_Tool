"""Rock-Cut concrete damage engine (v3.3).

Watertight Voronoi/Ridged heightfield rock cutters (full-thickness edge shear,
diagonal corner chunks, edge-attached delamination aprons, broad wall-face
spalls) subtracted from the protected backup via ``rust_bridge``. Intact cast
faces stay bit-exact; triangle budget is enforced by ``detail_level`` (cutter
grid density) and ``target_added_tris`` (final collapse decimate).
"""

from __future__ import annotations

import math
import random
from collections import defaultdict, deque

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import damage_concrete as dc
from . import rust_bridge

POLY_TIERS = {
    "LOW": {"grid_step": 0.040, "default_tris": 1500},
    "MEDIUM": {"grid_step": 0.025, "default_tris": 3500},
    "HIGH": {"grid_step": 0.018, "default_tris": 7000},
}


# ---------------------------------------------------------------------------
# Vectorized NumPy 3D Noise & Voronoi Suite
# ---------------------------------------------------------------------------

def _hash3_uint(ix: np.ndarray, iy: np.ndarray, iz: np.ndarray, seed: int) -> np.ndarray:
    h = (
        ix.astype(np.uint32) * np.uint32(73856093)
        ^ iy.astype(np.uint32) * np.uint32(19349663)
        ^ iz.astype(np.uint32) * np.uint32(83492791)
        ^ np.uint32(seed * 2654435761 & 0xFFFFFFFF)
    )
    h ^= h >> np.uint32(13)
    h *= np.uint32(1274126177)
    h ^= h >> np.uint32(16)
    return h


def _hash_float(ix: np.ndarray, iy: np.ndarray, iz: np.ndarray, seed: int) -> np.ndarray:
    return _hash3_uint(ix, iy, iz, seed).astype(np.float64) / 4294967296.0


def _smoothstep(edge0, edge1, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - edge0) / np.maximum(edge1 - edge0, 1e-8), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _value_noise_3d(pts: np.ndarray, freq: float, seed: int) -> np.ndarray:
    p = pts * freq
    i0 = np.floor(p).astype(np.int32)
    f = p - i0
    u = f * f * (3.0 - 2.0 * f)
    ux, uy, uz = u[:, 0], u[:, 1], u[:, 2]

    ix0, iy0, iz0 = i0[:, 0], i0[:, 1], i0[:, 2]
    ix1, iy1, iz1 = ix0 + 1, iy0 + 1, iz0 + 1

    c000 = _hash_float(ix0, iy0, iz0, seed)
    c100 = _hash_float(ix1, iy0, iz0, seed)
    c010 = _hash_float(ix0, iy1, iz0, seed)
    c110 = _hash_float(ix1, iy1, iz0, seed)
    c001 = _hash_float(ix0, iy0, iz1, seed)
    c101 = _hash_float(ix1, iy0, iz1, seed)
    c011 = _hash_float(ix0, iy1, iz1, seed)
    c111 = _hash_float(ix1, iy1, iz1, seed)

    x00 = c000 + ux * (c100 - c000)
    x10 = c010 + ux * (c110 - c010)
    x01 = c001 + ux * (c101 - c001)
    x11 = c011 + ux * (c111 - c011)

    y0 = x00 + uy * (x10 - x00)
    y1 = x01 + uy * (x11 - x01)
    return y0 + uz * (y1 - y0)


def _fbm_3d(pts: np.ndarray, base_freq: float, octaves: int, seed: int) -> np.ndarray:
    total = np.zeros(len(pts), dtype=np.float64)
    amp = 1.0
    norm = 0.0
    freq = base_freq
    for o in range(octaves):
        total += amp * _value_noise_3d(pts, freq, seed + o * 131)
        norm += amp
        amp *= 0.5
        freq *= 2.05
    return total / max(norm, 1e-8)


def _ridged_fbm_3d(pts: np.ndarray, base_freq: float, octaves: int, seed: int) -> np.ndarray:
    total = np.zeros(len(pts), dtype=np.float64)
    amp = 1.0
    norm = 0.0
    freq = base_freq
    for o in range(octaves):
        n = _value_noise_3d(pts, freq, seed + o * 211)
        r = 1.0 - np.abs(2.0 * n - 1.0)
        total += amp * (r * r)
        norm += amp
        amp *= 0.5
        freq *= 2.1
    return total / max(norm, 1e-8)


def _voronoi_3d(pts: np.ndarray, freq: float, seed: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """27-neighbor 3D Voronoi returning (F1, F2 - F1, cell_hash)."""
    p = pts * freq
    base = np.floor(p).astype(np.int32)
    n_pts = len(pts)

    f1_d2 = np.full(n_pts, 1e9, dtype=np.float64)
    f2_d2 = np.full(n_pts, 1e9, dtype=np.float64)
    best_hash = np.zeros(n_pts, dtype=np.float64)

    for dx in (-1, 0, 1):
        cx = base[:, 0] + dx
        for dy in (-1, 0, 1):
            cy = base[:, 1] + dy
            for dz in (-1, 0, 1):
                cz = base[:, 2] + dz
                jx = _hash_float(cx, cy, cz, seed + 11) * 0.84 + 0.08
                jy = _hash_float(cx, cy, cz, seed + 37) * 0.84 + 0.08
                jz = _hash_float(cx, cy, cz, seed + 73) * 0.84 + 0.08

                fx = cx + jx - p[:, 0]
                fy = cy + jy - p[:, 1]
                fz = cz + jz - p[:, 2]
                d2 = fx * fx + fy * fy + fz * fz

                m1 = d2 < f1_d2
                f2_d2 = np.where(m1, f1_d2, np.minimum(f2_d2, d2))
                f1_d2 = np.where(m1, d2, f1_d2)
                if np.any(m1):
                    ch = _hash_float(cx, cy, cz, seed + 199)
                    best_hash = np.where(m1, ch, best_hash)

    f1 = np.sqrt(np.maximum(f1_d2, 0.0))
    f2 = np.sqrt(np.maximum(f2_d2, 0.0))
    return f1, np.maximum(f2 - f1, 0.0), best_hash


# ---------------------------------------------------------------------------
# Watertight Heightfield Rock Cutter Builders & Batch Packer
# ---------------------------------------------------------------------------

def _is_watertight(bm: bmesh.types.BMesh) -> bool:
    return (
        len(bm.verts) >= 4
        and len(bm.faces) >= 4
        and all(len(e.link_faces) == 2 for e in bm.edges)
    )


def _island_to_tuple(bm: bmesh.types.BMesh) -> tuple[list[Vector], list[tuple[int, int, int]]] | None:
    if not _is_watertight(bm):
        return None
    bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) != 3])
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.verts.index_update()
    verts = [v.co.copy() for v in bm.verts]
    faces = [tuple(v.index for v in f.verts) for f in bm.faces if len(f.verts) == 3]
    if len(verts) < 4 or len(faces) < 4:
        return None
    return verts, faces


def _island_aabb(verts: list[Vector]) -> tuple[Vector, Vector]:
    xs = [v.x for v in verts]
    ys = [v.y for v in verts]
    zs = [v.z for v in verts]
    return Vector((min(xs), min(ys), min(zs))), Vector((max(xs), max(ys), max(zs)))


def _aabb_overlaps(a: tuple[Vector, Vector], b: tuple[Vector, Vector], pad: float = 0.005) -> bool:
    return (
        a[0].x - pad <= b[1].x and a[1].x + pad >= b[0].x
        and a[0].y - pad <= b[1].y and a[1].y + pad >= b[0].y
        and a[0].z - pad <= b[1].z and a[1].z + pad >= b[0].z
    )


def _pack_batches(islands: list[tuple[list[Vector], list[tuple[int, int, int]]]], pad: float = 0.005):
    batches: list[list[tuple[list[Vector], list[tuple[int, int, int]]]]] = []
    batch_boxes: list[list[tuple[Vector, Vector]]] = []
    for isl in islands:
        box = _island_aabb(isl[0])
        placed = False
        for bi, boxes in enumerate(batch_boxes):
            if not any(_aabb_overlaps(box, ob, pad=pad) for ob in boxes):
                batches[bi].append(isl)
                boxes.append(box)
                placed = True
                break
        if not placed:
            batches.append([isl])
            batch_boxes.append([box])
    return batches


def _build_heightfield_rock_cutter(
    origin: Vector,
    u: Vector,
    v: Vector,
    n_cut: Vector,
    len_u: float,
    len_v: float,
    nu: int,
    nv: int,
    h_fn,
    back_margin: float = 0.14,
) -> tuple[list[Vector], list[tuple[int, int, int]]] | None:
    u_n = u.normalized()
    v_n = v.normalized()
    n_n = n_cut.normalized()

    xs = np.linspace(-0.5 * len_u, 0.5 * len_u, nu + 1)
    ys = np.linspace(-0.5 * len_v, 0.5 * len_v, nv + 1)
    gx, gy = np.meshgrid(xs, ys, indexing="xy")
    uv_x = gx.ravel()
    uv_y = gy.ravel()

    base_pts = (
        np.array((origin.x, origin.y, origin.z), dtype=np.float64)[None, :]
        + uv_x[:, None] * np.array((u_n.x, u_n.y, u_n.z))[None, :]
        + uv_y[:, None] * np.array((v_n.x, v_n.y, v_n.z))[None, :]
    )
    h_vals = np.asarray(h_fn(uv_x, uv_y, base_pts), dtype=np.float64)
    back_z = float(np.max(h_vals)) + max(0.08, back_margin)
    h_vals = np.minimum(h_vals, back_z - 0.04)

    front_pts = base_pts + h_vals[:, None] * np.array((n_n.x, n_n.y, n_n.z))[None, :]
    back_pts = base_pts + back_z * np.array((n_n.x, n_n.y, n_n.z))[None, :]

    bm = bmesh.new()
    rows, cols = nv + 1, nu + 1
    f_grid, b_grid = [], []
    for j in range(rows):
        fr, br = [], []
        for i in range(cols):
            idx = j * cols + i
            fr.append(bm.verts.new(Vector(front_pts[idx])))
            br.append(bm.verts.new(Vector(back_pts[idx])))
        f_grid.append(fr)
        b_grid.append(br)

    for j in range(nv):
        for i in range(nu):
            bm.faces.new((f_grid[j][i], f_grid[j][i + 1], f_grid[j + 1][i + 1], f_grid[j + 1][i]))
            bm.faces.new((b_grid[j][i], b_grid[j + 1][i], b_grid[j + 1][i + 1], b_grid[j][i + 1]))

    for i in range(nu):
        bm.faces.new((f_grid[0][i], b_grid[0][i], b_grid[0][i + 1], f_grid[0][i + 1]))
        bm.faces.new((f_grid[nv][i + 1], b_grid[nv][i + 1], b_grid[nv][i], f_grid[nv][i]))
    for j in range(nv):
        bm.faces.new((f_grid[j + 1][0], b_grid[j + 1][0], b_grid[j][0], f_grid[j][0]))
        bm.faces.new((f_grid[j][nu], b_grid[j][nu], b_grid[j + 1][nu], f_grid[j + 1][nu]))

    res = _island_to_tuple(bm)
    bm.free()
    return res


def _make_broken_edge_slab_cutter(
    center: Vector,
    u: Vector,
    v: Vector,
    n_out: Vector,
    len_u: float,
    len_v: float,
    macro_depth: float,
    edge_flare: float,
    seed: int,
    *,
    partial: bool = False,
    grid_step: float = 0.025,
) -> tuple | None:
    nu = max(10, min(64, int(round(len_u / grid_step))))
    nv = max(6, min(28, int(round(len_v / grid_step))))

    def _h_fn(uv_x: np.ndarray, uv_y: np.ndarray, pts: np.ndarray) -> np.ndarray:
        fbm_l = _fbm_3d(pts, 2.2, 3, seed)
        _, v_edge_l, v_hash_l = _voronoi_3d(pts, 3.8, seed + 19)
        _, v_edge_m, v_hash_m = _voronoi_3d(pts, 14.0, seed + 53)
        r_hi = _ridged_fbm_3d(pts, 26.0, 2, seed + 97)

        macro = macro_depth * (0.30 + 0.70 * (0.55 * fbm_l + 0.45 * v_hash_l))
        r_amp = min(1.0, max(0.25, macro_depth / 0.085))
        rock = r_amp * ((v_hash_m - 0.5) * 0.022 + (v_edge_m - 0.32) * 0.026 + (r_hi - 0.45) * 0.011)
        v_norm = uv_y / max(len_v * 0.5, 0.05)
        spall_fingers = _smoothstep(0.30, 0.85, fbm_l * 0.65 + (1.0 - v_edge_l) * 0.35)
        tilt = edge_flare * (0.45 + 0.55 * v_norm) * (0.40 + 0.90 * spall_fingers)
        depth = macro + tilt - rock

        if partial:
            u_norm = np.abs(uv_x) / max(len_u * 0.5, 0.05)
            end_env = 1.0 - _smoothstep(0.65, 0.96, u_norm)
            return 0.04 * (1.0 - end_env) - depth * end_env
        return -depth

    return _build_heightfield_rock_cutter(center, u, v, n_out, len_u, len_v, nu, nv, _h_fn, back_margin=0.14)


def _make_broken_corner_chunk_cutter(
    corner_co: Vector,
    n_out: Vector,
    span_u: float,
    span_v: float,
    cut_depth: float,
    seed: int,
    *,
    grid_step: float = 0.025,
) -> tuple | None:
    u, v = dc._ortho_basis(n_out)
    nu = max(8, min(40, int(round(span_u / grid_step))))
    nv = max(8, min(36, int(round(span_v / grid_step))))

    def _h_fn(uv_x: np.ndarray, uv_y: np.ndarray, pts: np.ndarray) -> np.ndarray:
        fbm_l = _fbm_3d(pts, 2.8, 3, seed)
        _, v_edge_m, v_hash_m = _voronoi_3d(pts, 14.0, seed + 41)
        r_hi = _ridged_fbm_3d(pts, 26.0, 2, seed + 83)
        macro = cut_depth * (0.55 + 0.55 * fbm_l)
        r_amp = min(1.0, max(0.25, cut_depth / 0.10))
        rock = r_amp * ((v_hash_m - 0.5) * 0.022 + (v_edge_m - 0.30) * 0.026 + (r_hi - 0.45) * 0.012)
        return -(macro - rock)

    return _build_heightfield_rock_cutter(corner_co, u, v, n_out, span_u, span_v, nu, nv, _h_fn, back_margin=0.18)


def _make_edge_spall_shelf_cutter(
    center: Vector,
    face_n: Vector,
    edge_tang: Vector,
    inward_dir: Vector,
    len_along: float,
    reach_in: float,
    max_depth: float,
    seed: int,
    local_thickness: float,
    *,
    grid_step: float = 0.025,
) -> tuple | None:
    """Broad edge-attached concrete delamination shoulder clearly visible on the face."""
    clamped_depth = min(max_depth, max(0.008, local_thickness * 0.24))
    nu = max(10, min(48, int(round(len_along / grid_step))))
    nv = max(8, min(28, int(round(reach_in * 1.45 / grid_step))))

    def _h_fn(uv_x: np.ndarray, uv_y: np.ndarray, pts: np.ndarray) -> np.ndarray:
        fbm_l = _fbm_3d(pts, 3.2, 3, seed)
        _, v_edge_l, v_hash_l = _voronoi_3d(pts, 5.2, seed + 23)
        _, v_edge_m, v_hash_m = _voronoi_3d(pts, 17.5, seed + 67)
        r_hi = _ridged_fbm_3d(pts, 30.0, 2, seed + 113)

        u_norm = np.abs(uv_x) / max(len_along * 0.5, 0.05)
        end_fade = 1.0 - _smoothstep(0.82, 0.99, u_norm)

        # Shift inward coordinate so shelf extends boldly onto intact concrete face
        v_in = (uv_y + 0.42 * reach_in) / max(reach_in * 1.05, 0.05)
        reach_limit = (0.38 + 0.62 * (0.58 * fbm_l + 0.42 * v_hash_l)) * end_fade
        mask = 1.0 - _smoothstep(reach_limit - 0.14, reach_limit + 0.03, v_in)

        # Stepped two-tier rocky peel inside delamination shelf
        tier2 = _smoothstep(0.45, 0.85, v_hash_l * 0.6 + (1.0 - v_edge_l) * 0.4) * 0.35
        floor = clamped_depth * (0.55 + 0.28 * tier2 + 0.32 * (0.5 * v_hash_m + 0.5 * (1.0 - np.clip(v_edge_m, 0.0, 1.0))))
        floor = np.clip(floor + (r_hi - 0.5) * 0.007, 0.006, clamped_depth * 1.08)
        return 0.032 * (1.0 - mask) - floor * mask

    return _build_heightfield_rock_cutter(
        center, edge_tang, inward_dir, face_n, len_along, reach_in * 1.45, nu, nv, _h_fn, back_margin=0.09
    )


def _make_broad_wall_spall_cutter(
    center: Vector,
    face_n: Vector,
    u: Vector,
    v: Vector,
    radius_u: float,
    radius_v: float,
    max_depth: float,
    seed: int,
    local_thickness: float,
    *,
    grid_step: float = 0.025,
) -> tuple | None:
    """Large jagged rocky plaster delamination patch on broad wall faces (zero round dots)."""
    clamped_depth = min(max_depth, max(0.009, local_thickness * 0.24))
    len_u = radius_u * 2.6
    len_v = radius_v * 2.6
    nu = max(12, min(44, int(round(len_u / grid_step))))
    nv = max(12, min(44, int(round(len_v / grid_step))))

    rng = random.Random(seed)
    rot = rng.uniform(0.0, math.pi * 2.0)
    ca, sa = math.cos(rot), math.sin(rot)
    ax_u = u * ca + v * sa
    ax_v = -u * sa + v * ca

    def _h_fn(uv_x: np.ndarray, uv_y: np.ndarray, pts: np.ndarray) -> np.ndarray:
        fbm_w = _fbm_3d(pts, 2.8, 3, seed)
        _, v_edge_l, v_hash_l = _voronoi_3d(pts, 4.6, seed + 29)
        _, v_edge_m, v_hash_m = _voronoi_3d(pts, 16.5, seed + 61)
        r_hi = _ridged_fbm_3d(pts, 28.0, 2, seed + 109)

        # Multi-lobe irregular concrete spall boundary (tears into bays & peninsulas)
        rx = uv_x / max(radius_u, 0.05)
        ry = uv_y / max(radius_v, 0.05)
        ang = np.arctan2(ry, rx)
        lobe = 0.24 * np.cos(2.0 * ang + 0.7) + 0.18 * np.sin(3.0 * ang - 1.1)
        radial = np.sqrt(rx * rx + ry * ry) + lobe + (fbm_w - 0.5) * 0.72 + (v_hash_l - 0.5) * 0.38
        mask = 1.0 - _smoothstep(0.75, 0.94, radial)

        # Stepped inner aggregate floor (shallow outer plaster peel + deeper rough core pocket)
        inner_pocket = _smoothstep(0.22, 0.58, 1.0 - radial * 0.85)
        rock = 0.55 * v_hash_m + 0.45 * (1.0 - np.clip(v_edge_m, 0.0, 1.0))
        floor = clamped_depth * (0.48 + 0.34 * inner_pocket + 0.30 * rock)
        floor = np.clip(floor + (r_hi - 0.5) * 0.008, 0.006, clamped_depth * 1.08)
        return 0.032 * (1.0 - mask) - floor * mask

    return _build_heightfield_rock_cutter(center, ax_u, ax_v, face_n, len_u, len_v, nu, nv, _h_fn, back_margin=0.09)


# ---------------------------------------------------------------------------
# Topological Surface / Perimeter Analyzer
# ---------------------------------------------------------------------------

def _analyze_concrete_mesh(bm: bmesh.types.BMesh):
    bm.faces.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.verts.ensure_lookup_table()

    visited = set()
    regions = []
    for f in bm.faces:
        if f.index in visited or f.calc_area() < 1e-6:
            continue
        reg_faces = []
        q = deque([f])
        visited.add(f.index)
        n0 = f.normal.normalized()
        while q:
            cf = q.popleft()
            reg_faces.append(cf)
            for e in cf.edges:
                for nf in e.link_faces:
                    if nf.index in visited or nf.calc_area() < 1e-6:
                        continue
                    if nf.normal.normalized().dot(n0) > 0.985:
                        visited.add(nf.index)
                        q.append(nf)
        area = sum(rf.calc_area() for rf in reg_faces)
        avg_n = sum((rf.normal * rf.calc_area() for rf in reg_faces), Vector()).normalized()
        centroid = sum((rf.calc_center_median() * rf.calc_area() for rf in reg_faces), Vector()) / max(area, 1e-8)
        u, v = dc._ortho_basis(avg_n)
        vert_set = {rv for rf in reg_faces for rv in rf.verts}
        us = [(rv.co - centroid).dot(u) for rv in vert_set]
        vs = [(rv.co - centroid).dot(v) for rv in vert_set]
        reg_ids = {rf.index for rf in reg_faces}
        boundary_edges = [
            e for rf in reg_faces for e in rf.edges
            if not any((of.index in reg_ids and of.index != rf.index) for of in e.link_faces)
        ]
        regions.append({
            "faces": reg_faces,
            "face_indices": reg_ids,
            "area": area,
            "normal": avg_n,
            "centroid": centroid,
            "u": u,
            "v": v,
            "u_span": (min(us), max(us)),
            "v_span": (min(vs), max(vs)),
            "boundary_edges": boundary_edges,
        })

    sharp_edges = [
        e for e in bm.edges
        if (len(e.link_faces) == 2 and e.link_faces[0].normal.normalized().dot(e.link_faces[1].normal.normalized()) < 0.88)
        or len(e.link_faces) == 1
    ]
    v_to_sharp: dict[int, list[bmesh.types.BMEdge]] = defaultdict(list)
    for e in sharp_edges:
        v_to_sharp[e.verts[0].index].append(e)
        v_to_sharp[e.verts[1].index].append(e)

    corners = []
    corner_ids = set()
    for v in bm.verts:
        ses = v_to_sharp.get(v.index, [])
        if len(ses) >= 3:
            dirs = []
            for e in ses:
                d = (e.other_vert(v).co - v.co).normalized()
                if not any(abs(d.dot(ed)) > 0.985 for ed in dirs):
                    dirs.append(d)
            if len(dirs) >= 3:
                out_n = sum((f.normal.normalized() for f in v.link_faces), Vector())
                if out_n.length > 1e-6:
                    corners.append((v.co.copy(), out_n.normalized(), v.index))
                    corner_ids.add(v.index)

    used = set()
    edge_chains = []
    for e in sharp_edges:
        if e.index in used:
            continue
        used.add(e.index)
        chain_edges = [e]

        def _walk(se, fv):
            ce, cv = se, se.other_vert(fv)
            d0 = (cv.co - fv.co).normalized()
            while cv.index not in corner_ids:
                cands = [x for x in v_to_sharp[cv.index] if x.index != ce.index and x.index not in used]
                nxt = next((x for x in cands if (x.other_vert(cv).co - cv.co).normalized().dot(d0) > 0.992), None)
                if nxt is None:
                    break
                used.add(nxt.index)
                chain_edges.append(nxt)
                ce, cv = nxt, nxt.other_vert(cv)
            return cv

        va, vb = _walk(e, e.verts[1]), _walk(e, e.verts[0])
        p0, p1 = va.co.copy(), vb.co.copy()
        if (p1 - p0).length < 0.05:
            continue
        out_b = sum((f.normal.normalized() for f in e.link_faces), Vector()).normalized()
        edge_chains.append({
            "p0": p0,
            "p1": p1,
            "tangent": (p1 - p0).normalized(),
            "length": (p1 - p0).length,
            "out_b": out_b,
            "edge_indices": {ce.index for ce in chain_edges},
            "face_indices": {f.index for ce in chain_edges for f in ce.link_faces},
            "vert_indices": {v.index for ce in chain_edges for v in ce.verts},
        })

    return regions, edge_chains, corners


def _point_inside_region(bvh: BVHTree, pt: Vector, region: dict, margin: float = 0.08) -> tuple[bool, float]:
    n = region["normal"]
    loc, hit_n, _, _ = bvh.ray_cast(pt + n * 0.08, -n, 0.25)
    if loc is None or hit_n.normalized().dot(n) < 0.95 or (loc - pt).length > 0.04:
        return False, 0.0
    for be in region["boundary_edges"]:
        a, b = be.verts[0].co, be.verts[1].co
        ab = b - a
        l2 = ab.length_squared
        if l2 < 1e-10:
            continue
        t = max(0.0, min(1.0, (pt - a).dot(ab) / l2))
        if (pt - (a + ab * t)).length < margin:
            return False, 0.0
    thick = dc._measure_local_thickness(bvh, pt, -n, max_probe=2.5)
    return thick > 0.02, thick




# ---------------------------------------------------------------------------
# Parameter mapping & cutter generation (pure: no scene mutation)
# ---------------------------------------------------------------------------

def params_to_cfg(params: dict) -> dict:
    """Map UI params (metres) directly to rock-cut cutter dimensions (no inflated multipliers)."""
    p = params
    edge_on = bool(p.get("enable_edge_chip", True))
    corner_on = bool(p.get("enable_corner_break", True))
    spall_on = bool(p.get("enable_spalling", True))
    edge_depth = float(p.get("edge_depth", 0.032))
    dens = float(p.get("spall_density", 0.18))
    return {
        "side_frac": min(0.85, float(p.get("edge_coverage", 0.45))) if edge_on else 0.0,
        "edge_depth": edge_depth,
        "edge_flare": edge_depth * 0.55 * (0.45 + float(p.get("edge_roughness", 0.55))),
        "corner_prob": float(p.get("corner_chance", 0.6)) if corner_on else 0.0,
        "corner_depth": float(p.get("corner_depth", 0.06)),
        "spall_on": spall_on,
        "spall_reach": min(0.38, float(p.get("spall_radius", 0.085)) * 2.4),
        "spall_depth": float(p.get("spall_depth", 0.013)),
        "wall_spalls": 0 if (not spall_on or dens < 0.08) else (1 if dens < 0.30 else 2),
    }


def resolve_budget(orig_tris: int, params: dict) -> tuple[int, float]:
    """Return (final triangle budget, cutter grid step in metres)."""
    tier = POLY_TIERS.get(str(params.get("detail_level", "MEDIUM")).upper(), POLY_TIERS["MEDIUM"])
    added = int(params.get("target_added_tris", 0) or 0)
    budget = orig_tris + (added if added > 0 else int(tier["default_tris"]))
    scale = math.sqrt(float(tier["default_tris"]) / max(budget - orig_tris, 400))
    grid = max(0.015, min(0.052, tier["grid_step"] * scale))
    return budget, grid


def generate_rockcut_islands(
    bm_orig: bmesh.types.BMesh,
    params: dict,
    seed: int,
    grid: float,
    *,
    e_mask: list[bool] | None = None,
    f_mask: list[bool] | None = None,
    allowed_mats: set[int] | None = None,
    stamps: list[dict] | None = None,
) -> list:
    """Build watertight cutter islands (local space) for the backup mesh."""
    cfg = params_to_cfg(params)
    rng = random.Random(seed)
    bm_orig.normal_update()
    orig_bvh = BVHTree.FromBMesh(bm_orig)

    xs = [v.co.x for v in bm_orig.verts]
    ys = [v.co.y for v in bm_orig.verts]
    zs = [v.co.z for v in bm_orig.verts]
    if not xs:
        return []
    min_z = min(zs)
    mesh_center = Vector(((min(xs) + max(xs)) * 0.5, (min(ys) + max(ys)) * 0.5, (min(zs) + max(zs)) * 0.5))
    dims = sorted((max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)))
    minor_span = max(dims[0], 0.06)
    major_span = max(dims[1], 0.30)
    has_thin_sides = minor_span < (major_span * 0.50)

    target_mode = str(params.get("target_mode", "AUTO_SHARP") or "AUTO_SHARP").upper()
    has_e_mask = bool(e_mask and any(e_mask))
    has_f_mask = bool(f_mask and any(f_mask))
    tagged_edges = {i for i, fl in enumerate(e_mask or ()) if fl}
    tagged_faces = {i for i, fl in enumerate(f_mask or ()) if fl}

    cutters: list = []

    # Manual Click-to-Stamp rocky craters/spalls
    for si_st, st in enumerate(stamps or ()):
        st_pos = Vector(st["local_pos"])
        st_n = Vector(st["local_normal"]).normalized()
        st_u, st_v = dc._ortho_basis(st_n)
        st_rad = max(0.03, float(st.get("radius", 0.10)))
        st_dep = max(0.008, float(st.get("depth", 0.03)))
        loc_t = dc._measure_local_thickness(orig_bvh, st_pos, -st_n, max_probe=2.5)
        st_isl = _make_broad_wall_spall_cutter(
            st_pos, st_n, st_u, st_v, st_rad, st_rad * 0.85, st_dep,
            seed + 2000 + int(st.get("seed", 0)) + si_st * 31,
            local_thickness=max(loc_t, st_dep * 3.0),
            grid_step=max(0.014, min(grid, st_rad * 0.28)),
        )
        if st_isl:
            cutters.append(st_isl)

    if target_mode == "STAMPS_ONLY":
        return cutters

    regions, edge_chains, corners = _analyze_concrete_mesh(bm_orig)

    # When concrete & non-concrete share the same closed solid, restrict cutters to allowed_mats faces/edges
    if allowed_mats is not None:
        bm_orig.faces.ensure_lookup_table()
        allowed_fids = {f.index for f in bm_orig.faces if f.material_index in allowed_mats}
        bm_orig.verts.ensure_lookup_table()
        allowed_vids = {
            v.index for v in bm_orig.verts
            if v.link_faces and all(f.index in allowed_fids for f in v.link_faces)
        }
        regions = [r for r in regions if r["face_indices"].issubset(allowed_fids)]
        edge_chains = [ec for ec in edge_chains if ec["face_indices"].issubset(allowed_fids)]
        corners = [c for c in corners if c[2] in allowed_vids]

    # Apply Selected Mask filtering when target_mode == TAGGED_ONLY
    edge_only_mask = False
    if target_mode == "TAGGED_ONLY" and (has_e_mask or has_f_mask):
        tagged_verts = set()
        if has_e_mask:
            bm_orig.edges.ensure_lookup_table()
            for ei in tagged_edges:
                if ei < len(bm_orig.edges):
                    tagged_verts.update(v.index for v in bm_orig.edges[ei].verts)
        if has_f_mask:
            bm_orig.faces.ensure_lookup_table()
            for fi in tagged_faces:
                if fi < len(bm_orig.faces):
                    tagged_verts.update(v.index for v in bm_orig.faces[fi].verts)

        edge_chains = [
            ec for ec in edge_chains
            if (ec["edge_indices"] & tagged_edges) or (ec["face_indices"] & tagged_faces)
        ]
        corners = [c for c in corners if c[2] in tagged_verts]
        if has_f_mask:
            regions = [r for r in regions if r["face_indices"] & tagged_faces]
        else:
            edge_only_mask = True

    regions_sorted = sorted(regions, key=lambda r: r["area"], reverse=True)
    major_n = regions_sorted[0]["normal"] if regions_sorted else Vector((0.0, 0.0, 1.0))

    def _is_floor(r):
        return r["normal"].z < -0.82 and r["centroid"].z < min_z + 0.05

    if cfg["side_frac"] > 0.0 and has_thin_sides and not edge_only_mask:
        thin_sides = [r for r in regions if abs(r["normal"].dot(major_n)) < 0.35 and r["area"] >= 0.04 and not _is_floor(r)]
        # Prefer largest perimeter walls and cap count so irregular multi-facet debris isn't over-chewed
        thin_sides.sort(key=lambda r: r["area"], reverse=True)
        thin_sides = thin_sides[:6]
        rng.shuffle(thin_sides)
        n_break = max(1, min(4, len(thin_sides), int(round(len(thin_sides) * cfg["side_frac"])))) if thin_sides else 0
        max_area = regions_sorted[0]["area"] if regions_sorted else 0.0
        spall_targets = [r for r in regions_sorted if r["area"] >= max_area * 0.65 and not _is_floor(r)] if cfg["spall_on"] else []

        for si, sr in enumerate(thin_sides[:n_break]):
            sn = sr["normal"]
            v_ax = (major_n - sn * major_n.dot(sn)).normalized()
            u_ax = sn.cross(v_ax).normalized()
            pts = [rv.co for rf in sr["faces"] for rv in rf.verts]
            us_p = [(p - sr["centroid"]).dot(u_ax) for p in pts]
            vs_p = [(p - sr["centroid"]).dot(v_ax) for p in pts]
            u_len = max(us_p) - min(us_p)
            v_len = max(vs_p) - min(vs_p)
            if u_len < max(0.16, major_span * 0.16):
                continue

            is_partial = si > 0 and rng.random() < 0.55
            sub_len = u_len * rng.uniform(0.52, 0.80) if is_partial else u_len * 1.12
            c_pt = sr["centroid"] + u_ax * (rng.uniform(-0.18, 0.18) * u_len if is_partial else 0.0)
            n_t = (sn + v_ax * rng.uniform(-0.20, 0.30)).normalized()
            v_t = (v_ax - sn * v_ax.dot(n_t)).normalized()
            u_t = n_t.cross(v_t).normalized()
            cut_depth = min(cfg["edge_depth"] * rng.uniform(0.80, 1.20), major_span * 0.12)

            isl = _make_broken_edge_slab_cutter(
                c_pt, u_t, v_t, n_t, len_u=sub_len, len_v=max(v_len * 1.40, minor_span * 1.40),
                macro_depth=cut_depth, edge_flare=min(cfg["edge_flare"] * rng.uniform(0.75, 1.20), cut_depth * 0.85),
                seed=seed + si * 71, partial=is_partial, grid_step=grid,
            )
            if isl:
                cutters.append(isl)

            for ti, top_reg in enumerate(spall_targets):
                if rng.random() > 0.85:
                    continue
                t_n = top_reg["normal"]
                inward = (-sn).normalized()
                face_pt = c_pt + t_n * ((top_reg["centroid"] - c_pt).dot(t_n))
                reach = min(cfg["spall_reach"] * rng.uniform(0.85, 1.20), major_span * 0.24)
                probe = face_pt + inward * (cut_depth * 0.85 + reach * 0.35)
                loc_t = dc._measure_local_thickness(orig_bvh, probe, -t_n, max_probe=2.5)
                if loc_t > 0.02:
                    sh = _make_edge_spall_shelf_cutter(
                        probe, t_n, u_t, inward,
                        len_along=(sub_len * 0.88 if is_partial else u_len * 1.02),
                        reach_in=reach, max_depth=cfg["spall_depth"] * rng.uniform(0.85, 1.15),
                        seed=seed + 900 + si * 37 + ti * 131, local_thickness=loc_t, grid_step=grid,
                    )
                    if sh:
                        cutters.append(sh)
    elif cfg["side_frac"] > 0.0 and edge_chains:
        edge_chains.sort(key=lambda ec: ec["length"], reverse=True)
        cand_edges = edge_chains if edge_only_mask else edge_chains[:10]
        rng.shuffle(cand_edges)
        n_break = len(cand_edges) if edge_only_mask else max(2, min(6, int(round(len(cand_edges) * cfg["side_frac"]))))
        for ei, ec in enumerate(cand_edges[:n_break]):
            seg_len = ec["length"]
            if seg_len < 0.14:
                continue
            is_partial = (not edge_only_mask) and rng.random() < 0.65
            sub_len = seg_len * rng.uniform(0.45, 0.78) if is_partial else seg_len * 0.90
            mid = (ec["p0"] + ec["p1"]) * 0.5 + ec["tangent"] * (rng.uniform(-0.12, 0.12) * seg_len if is_partial else 0.0)
            n_out = ec["out_b"]
            cut_depth = min(cfg["edge_depth"] * rng.uniform(0.85, 1.20), major_span * 0.12, minor_span * 0.35)
            isl = _make_broken_edge_slab_cutter(
                mid, ec["tangent"], n_out.cross(ec["tangent"]).normalized(), n_out,
                len_u=sub_len, len_v=min(0.22, major_span * 0.25),
                macro_depth=cut_depth,
                edge_flare=min(cfg["edge_flare"] * 0.65, cut_depth * 0.75),
                seed=seed + ei * 67, partial=is_partial, grid_step=grid,
            )
            if isl:
                cutters.append(isl)

    if cfg["corner_prob"] > 0.0 and corners:
        # Filter to true convex outward corners, spatially spaced & capped at <= 4
        convex_corners = [
            c for c in corners
            if not (c[0].z < min_z + 0.05 and c[1].z < -0.2)
            and (c[0] - mesh_center).dot(c[1]) > 0.02
        ]
        rng.shuffle(convex_corners)
        placed_corners: list[Vector] = []
        max_corners = 4
        for ci, (co, out_n, _vid) in enumerate(convex_corners):
            if len(placed_corners) >= max_corners:
                break
            if rng.random() > cfg["corner_prob"]:
                continue
            c_depth = min(cfg["corner_depth"] * rng.uniform(0.80, 1.20), major_span * 0.18, max(0.04, minor_span * 0.65))
            if any((co - pc).length < max(0.22, c_depth * 2.5) for pc in placed_corners):
                continue
            placed_corners.append(co)
            n_bias = (out_n - major_n * (out_n.dot(major_n) * 0.65)).normalized()
            span = max(c_depth * 2.4, minor_span * 1.35)
            isl = _make_broken_corner_chunk_cutter(co, n_bias, span, span, c_depth, seed + 500 + ci * 43, grid_step=grid)
            if isl:
                cutters.append(isl)

    if cfg["wall_spalls"] > 0 and not edge_only_mask:
        for fi, reg in enumerate([r for r in regions_sorted if r["area"] >= 0.45 and not _is_floor(r)][:2]):
            u, v, n = reg["u"], reg["v"], reg["normal"]
            u_min, u_max = reg["u_span"]
            v_min, v_max = reg["v_span"]
            u_len, v_len = u_max - u_min, v_max - v_min
            quads = [(-1, 1), (1, -1)] if rng.random() < 0.5 else [(1, 1), (-1, -1)]
            placed = []
            for sp_i in range(cfg["wall_spalls"]):
                ru = rng.uniform(0.22, 0.36) * min(1.0, u_len * 0.36)
                rv = ru * rng.uniform(0.60, 0.90)
                margin = max(ru, rv) * 0.80 + 0.08
                if u_len < margin * 2.05 or v_len < margin * 2.05:
                    continue
                qu, qv = quads[sp_i % 2]
                u_mid, v_mid = (u_min + u_max) * 0.5, (v_min + v_max) * 0.5
                for attempt in range(16):
                    if attempt < 10:
                        a0, a1 = (u_mid, u_max - margin) if qu > 0 else (u_min + margin, u_mid)
                        b0, b1 = (v_mid, v_max - margin) if qv > 0 else (v_min + margin, v_mid)
                        cu, cv = rng.uniform(min(a0, a1), max(a0, a1)), rng.uniform(min(b0, b1), max(b0, b1))
                    else:
                        cu, cv = rng.uniform(u_min + margin, u_max - margin), rng.uniform(v_min + margin, v_max - margin)
                    cand = reg["centroid"] + u * cu + v * cv
                    if any((cand - pc[0]).length < (max(ru, rv) + pc[1]) * 1.15 for pc in placed):
                        continue
                    ok, thick = _point_inside_region(orig_bvh, cand, reg, margin=margin * 0.65)
                    if ok:
                        placed.append((cand, max(ru, rv)))
                        isl = _make_broad_wall_spall_cutter(
                            cand, n, u, v, ru, rv, cfg["spall_depth"] * rng.uniform(0.90, 1.18),
                            seed + 1200 + fi * 79 + sp_i * 23, local_thickness=thick, grid_step=grid,
                        )
                        if isl:
                            cutters.append(isl)
                        break

    return cutters


# ---------------------------------------------------------------------------
# Scene-side evaluation
# ---------------------------------------------------------------------------

def _keep_largest_component(bm: bmesh.types.BMesh) -> None:
    bm.faces.ensure_lookup_table()
    seen: set[int] = set()
    comps: list[list] = []
    for f in bm.faces:
        if f.index in seen:
            continue
        cl, q = [], deque([f])
        seen.add(f.index)
        while q:
            cf = q.popleft()
            cl.append(cf)
            for e in cf.edges:
                for nf in e.link_faces:
                    if nf.index not in seen:
                        seen.add(nf.index)
                        q.append(nf)
        comps.append(cl)
    if len(comps) > 1:
        comps.sort(key=len, reverse=True)
        bmesh.ops.delete(bm, geom=[f for cl in comps[1:] for f in cl], context="FACES")
        loose = [v for v in bm.verts if not v.link_faces]
        if loose:
            bmesh.ops.delete(bm, geom=loose, context="VERTS")


def _decimate_to_budget(context, obj: bpy.types.Object, budget: int) -> None:
    tris = sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons)
    if tris <= budget:
        return
    mod = obj.modifiers.new(name="__FDT_RockcutBudget", type="DECIMATE")
    mod.decimate_type = "COLLAPSE"
    mod.use_collapse_triangulate = True
    mod.ratio = max(0.08, float(budget) / max(tris, 1))
    dg = context.evaluated_depsgraph_get()
    dg.update()
    new_mesh = bpy.data.meshes.new_from_object(obj.evaluated_get(dg))
    obj.modifiers.remove(mod)
    old = obj.data
    obj.data = new_mesh
    if old.users == 0:
        name = old.name
        bpy.data.meshes.remove(old)
        new_mesh.name = name


def _clamp_to_original_envelope(mesh: bpy.types.Mesh, orig_mesh: bpy.types.Mesh) -> None:
    """Snap vertices that drifted outside the original surface (decimation drift) back onto it."""
    bm_o = bmesh.new()
    bm_o.from_mesh(orig_mesh)
    bvh = BVHTree.FromBMesh(bm_o)
    bm_o.free()
    moved = False
    for v in mesh.vertices:
        loc, nrm, _, _ = bvh.find_nearest(v.co)
        if loc is not None and (v.co - loc).dot(nrm) > 1e-5:
            v.co = loc
            moved = True
    if moved:
        mesh.update()


def _finalize_shading(mesh: bpy.types.Mesh, inner_idx: int, split_deg: float = 42.0) -> None:
    for poly in mesh.polygons:
        poly.use_smooth = poly.material_index == inner_idx
    bm = bmesh.new()
    bm.from_mesh(mesh)
    lim = math.radians(split_deg)
    for e in bm.edges:
        # Mark (not split) sharp rock creases: keeps the mesh a single connected solid
        if len(e.link_faces) == 2 and e.calc_face_angle(0.0) > lim:
            e.smooth = False
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()


def apply_rockcut_damage(
    context,
    target_obj: bpy.types.Object,
    orig_obj: bpy.types.Object,
    params: dict,
    seed: int,
    inner_mat: bpy.types.Material | None,
    *,
    target_mat: bpy.types.Material | None = None,
    stamps: list[dict] | None = None,
) -> bool:
    """Evaluate rock-cut damage of ``orig_obj`` (backup) into ``target_obj``. Returns success."""
    orig_mesh = orig_obj.data
    orig_tris = sum(max(0, len(p.vertices) - 2) for p in orig_mesh.polygons)
    budget, grid = resolve_budget(orig_tris, params)

    e_mask, f_mask = dc._read_mask_flags(orig_mesh)
    allowed_mats = dc._matching_material_indices(orig_mesh, target_mat)

    # Split out non-matching material faces ONLY when the concrete subset is itself a closed watertight solid
    # (e.g. concrete wall + separate metal frame). If mixed materials share the same solid shell (e.g. a slab
    # with plaster on its underside), keep the whole solid watertight for rust_bridge and filter by allowed_mats.
    protected_mesh: bpy.types.Mesh | None = None
    work_orig_mesh: bpy.types.Mesh = orig_mesh
    owns_work_orig = False
    filter_mats_in_gen: set[int] | None = None
    if allowed_mats is not None:
        if not allowed_mats:
            clean = orig_mesh.copy()
            old = target_obj.data
            target_obj.data = clean
            if old is not None and old.users == 0:
                name = old.name
                bpy.data.meshes.remove(old)
                clean.name = name
            return True
        has_protected = any(p.material_index not in allowed_mats for p in orig_mesh.polygons)
        if has_protected:
            bm_c = bmesh.new()
            bm_c.from_mesh(orig_mesh)
            drop_c = [f for f in bm_c.faces if f.material_index not in allowed_mats]
            if drop_c:
                bmesh.ops.delete(bm_c, geom=drop_c, context="FACES")
                loose_c = [v for v in bm_c.verts if not v.link_faces]
                if loose_c:
                    bmesh.ops.delete(bm_c, geom=loose_c, context="VERTS")
            if _is_watertight(bm_c):
                work_orig_mesh = bpy.data.meshes.new("__fdt_rc_concrete_only")
                for m in orig_mesh.materials:
                    work_orig_mesh.materials.append(m)
                bm_c.to_mesh(work_orig_mesh)
                bm_c.free()
                owns_work_orig = True
                e_mask, f_mask = None, None

                bm_p = bmesh.new()
                bm_p.from_mesh(orig_mesh)
                drop_p = [f for f in bm_p.faces if f.material_index in allowed_mats]
                if drop_p:
                    bmesh.ops.delete(bm_p, geom=drop_p, context="FACES")
                    loose_p = [v for v in bm_p.verts if not v.link_faces]
                    if loose_p:
                        bmesh.ops.delete(bm_p, geom=loose_p, context="VERTS")
                protected_mesh = bpy.data.meshes.new("__fdt_rc_protected")
                for m in orig_mesh.materials:
                    protected_mesh.materials.append(m)
                bm_p.to_mesh(protected_mesh)
                bm_p.free()
            else:
                # Open shell if split -> keep whole watertight solid, filter cutters to allowed_mats
                bm_c.free()
                filter_mats_in_gen = allowed_mats

    bm_orig = bmesh.new()
    bm_orig.from_mesh(work_orig_mesh)
    islands = generate_rockcut_islands(
        bm_orig, params, seed, grid,
        e_mask=e_mask, f_mask=f_mask, allowed_mats=filter_mats_in_gen, stamps=stamps,
    )
    bm_orig.free()
    if not islands:
        if owns_work_orig and work_orig_mesh.users == 0:
            bpy.data.meshes.remove(work_orig_mesh)
        if protected_mesh is not None and protected_mesh.users == 0:
            bpy.data.meshes.remove(protected_mesh)
        return False

    if inner_mat is None:
        inner_mat = ensure_pbr_concrete_materials()[1]

    scene_coll = context.scene.collection
    mw = target_obj.matrix_world.copy()
    temp_meshes: list[bpy.types.Mesh] = []
    temp_objs: list[bpy.types.Object] = []
    try:
        src_mesh = work_orig_mesh.copy()
        if inner_mat.name not in [m.name for m in src_mesh.materials if m is not None]:
            src_mesh.materials.append(inner_mat)
        src_obj = bpy.data.objects.new("__fdt_rockcut_src", src_mesh)
        src_obj.matrix_world = mw
        scene_coll.objects.link(src_obj)
        temp_meshes.append(src_mesh)
        temp_objs.append(src_obj)

        cutter_objs = []
        for bi, batch in enumerate(_pack_batches(islands, pad=0.005)):
            bm_c = bmesh.new()
            for verts, faces in batch:
                bvs = [bm_c.verts.new(v) for v in verts]
                for fi in faces:
                    try:
                        bm_c.faces.new([bvs[i] for i in fi])
                    except ValueError:
                        pass
            bmesh.ops.recalc_face_normals(bm_c, faces=list(bm_c.faces))
            cm = bpy.data.meshes.new(f"__fdt_rockcut_cut_{bi}")
            bm_c.to_mesh(cm)
            bm_c.free()
            co = bpy.data.objects.new(cm.name, cm)
            co.matrix_world = mw
            scene_coll.objects.link(co)
            temp_meshes.append(cm)
            temp_objs.append(co)
            cutter_objs.append(co)

        sid = f"fdt_rockcut_{target_obj.name}_{seed}"
        rust_bridge.evaluate_target_with_cutters(
            session_id=sid, target_obj=src_obj, cutter_objs=cutter_objs,
            depsgraph=context.evaluated_depsgraph_get(), cut_material=inner_mat, uv_scale=0.5,
            res_obj=target_obj, piece_objs=[], is_live=False, force_write=True,
            include_edges=False, apply_custom_normals=False,
        )
        rust_bridge.destroy_session(sid)
    finally:
        for o in temp_objs:
            bpy.data.objects.remove(o, do_unlink=True)
        for m in temp_meshes:
            if m.users == 0:
                bpy.data.meshes.remove(m)

    mesh = target_obj.data
    if len(mesh.polygons) == 0:
        if owns_work_orig and work_orig_mesh.users == 0:
            bpy.data.meshes.remove(work_orig_mesh)
        if protected_mesh is not None and protected_mesh.users == 0:
            bpy.data.meshes.remove(protected_mesh)
        return False
    bm = bmesh.new()
    bm.from_mesh(mesh)
    _keep_largest_component(bm)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.to_mesh(mesh)
    bm.free()

    _decimate_to_budget(context, target_obj, budget)
    mesh = target_obj.data
    _clamp_to_original_envelope(mesh, work_orig_mesh)
    inner_idx = next((i for i, m in enumerate(mesh.materials) if m == inner_mat), -1)
    _finalize_shading(mesh, inner_idx)

    # Merge back protected non-concrete geometry bit-exact untouched (remapping material slots)
    if protected_mesh is not None:
        mat_remap: dict[int, int] = {}
        existing_mats = list(mesh.materials)
        for p_idx, p_mat in enumerate(protected_mesh.materials):
            if p_mat in existing_mats:
                mat_remap[p_idx] = existing_mats.index(p_mat)
            else:
                mat_remap[p_idx] = len(existing_mats)
                mesh.materials.append(p_mat)
                existing_mats.append(p_mat)
        bm_p2 = bmesh.new()
        bm_p2.from_mesh(protected_mesh)
        orig_layer = bm_p2.faces.layers.float.get("fdt_orig") or bm_p2.faces.layers.float.new("fdt_orig")
        for f in bm_p2.faces:
            f.material_index = mat_remap.get(f.material_index, f.material_index)
            f[orig_layer] = 1.0
        bm_p2.to_mesh(protected_mesh)
        bm_p2.free()

        bm_merge = bmesh.new()
        bm_merge.from_mesh(mesh)
        bm_merge.from_mesh(protected_mesh)
        bm_merge.to_mesh(mesh)
        bm_merge.free()
        mesh.update()
        if protected_mesh.users == 0:
            bpy.data.meshes.remove(protected_mesh)
    if owns_work_orig and work_orig_mesh.users == 0:
        bpy.data.meshes.remove(work_orig_mesh)
    return True


# ---------------------------------------------------------------------------
# Procedural PBR concrete materials (fallback when no Inner Mat is set)
# ---------------------------------------------------------------------------

OUTER_MAT_NAME = "FDT_Concrete_Outer"
INNER_MAT_NAME = "FDT_Concrete_Inner"


def ensure_pbr_concrete_materials() -> tuple[bpy.types.Material, bpy.types.Material]:
    """Return (outer, inner) procedural concrete materials, creating them once."""
    outer = bpy.data.materials.get(OUTER_MAT_NAME)
    inner = bpy.data.materials.get(INNER_MAT_NAME)
    if outer is None or inner is None:
        new_out, new_in = _create_concrete_materials()
        if outer is None:
            new_out.name = OUTER_MAT_NAME
            outer = new_out
        else:
            bpy.data.materials.remove(new_out)
        if inner is None:
            new_in.name = INNER_MAT_NAME
            inner = new_in
        else:
            bpy.data.materials.remove(new_in)
    return outer, inner



def _mix_rgba_sockets(mix_node):
    rgba_ins = [s for s in mix_node.inputs if s.type == "RGBA"]
    rgba_outs = [s for s in mix_node.outputs if s.type == "RGBA"]
    return mix_node.inputs[0], rgba_ins[0], rgba_ins[1], rgba_outs[0]


def _create_concrete_materials():
    m_out = bpy.data.materials.new("Outer_Concrete")
    m_out.use_nodes = True
    nt = m_out.node_tree
    nt.nodes.clear()

    out_n = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out_n.inputs["Surface"])

    tc = nt.nodes.new("ShaderNodeTexCoord")

    n_macro = nt.nodes.new("ShaderNodeTexNoise")
    n_macro.inputs["Scale"].default_value = 3.5
    n_macro.inputs["Detail"].default_value = 8.0
    n_macro.inputs["Roughness"].default_value = 0.65
    nt.links.new(tc.outputs["Object"], n_macro.inputs["Vector"])

    n_pores = nt.nodes.new("ShaderNodeTexVoronoi")
    n_pores.inputs["Scale"].default_value = 72.0
    nt.links.new(tc.outputs["Object"], n_pores.inputs["Vector"])

    ramp_base = nt.nodes.new("ShaderNodeValToRGB")
    ramp_base.color_ramp.elements[0].position = 0.25
    ramp_base.color_ramp.elements[0].color = (0.39, 0.38, 0.35, 1.0)
    ramp_base.color_ramp.elements[1].position = 0.78
    ramp_base.color_ramp.elements[1].color = (0.52, 0.51, 0.47, 1.0)
    nt.links.new(n_macro.outputs["Fac"], ramp_base.inputs["Fac"])

    ao_skin = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao_skin.samples = 8
    ao_skin.inputs["Distance"].default_value = 0.14
    nt.links.new(ramp_base.outputs["Color"], ao_skin.inputs["Color"])

    ramp_ao = nt.nodes.new("ShaderNodeValToRGB")
    ramp_ao.color_ramp.elements[0].position = 0.25
    ramp_ao.color_ramp.elements[0].color = (0.50, 0.48, 0.44, 1.0)
    ramp_ao.color_ramp.elements[1].position = 0.90
    ramp_ao.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
    nt.links.new(ao_skin.outputs["AO"], ramp_ao.inputs["Fac"])

    mix_ao = nt.nodes.new("ShaderNodeMix")
    mix_ao.data_type = "RGBA"
    mix_ao.blend_type = "MULTIPLY"
    f1, a1, b1, o1 = _mix_rgba_sockets(mix_ao)
    f1.default_value = 1.0
    nt.links.new(ramp_base.outputs["Color"], a1)
    nt.links.new(ramp_ao.outputs["Color"], b1)

    bump_skin = nt.nodes.new("ShaderNodeBump")
    bump_skin.inputs["Strength"].default_value = 0.14
    bump_skin.inputs["Distance"].default_value = 0.004
    nt.links.new(n_macro.outputs["Fac"], bump_skin.inputs["Height"])

    bump_pores = nt.nodes.new("ShaderNodeBump")
    bump_pores.inputs["Strength"].default_value = 0.16
    bump_pores.inputs["Distance"].default_value = 0.002
    nt.links.new(n_pores.outputs["Distance"], bump_pores.inputs["Height"])
    nt.links.new(bump_skin.outputs["Normal"], bump_pores.inputs["Normal"])

    nt.links.new(o1, bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.84
    nt.links.new(bump_pores.outputs["Normal"], bsdf.inputs["Normal"])

    # --- Inner_Concrete (Higher Contrast Crushed Cement + Gravel Aggregate) ---
    m_in = bpy.data.materials.new("Inner_Concrete")
    m_in.use_nodes = True
    nt2 = m_in.node_tree
    nt2.nodes.clear()

    out2 = nt2.nodes.new("ShaderNodeOutputMaterial")
    bsdf2 = nt2.nodes.new("ShaderNodeBsdfPrincipled")
    nt2.links.new(bsdf2.outputs["BSDF"], out2.inputs["Surface"])

    tc2 = nt2.nodes.new("ShaderNodeTexCoord")

    v_cracks = nt2.nodes.new("ShaderNodeTexVoronoi")
    v_cracks.feature = "DISTANCE_TO_EDGE"
    v_cracks.inputs["Scale"].default_value = 22.0
    nt2.links.new(tc2.outputs["Object"], v_cracks.inputs["Vector"])

    v_stones = nt2.nodes.new("ShaderNodeTexVoronoi")
    v_stones.feature = "F1"
    v_stones.inputs["Scale"].default_value = 48.0
    nt2.links.new(tc2.outputs["Object"], v_stones.inputs["Vector"])

    n_grit = nt2.nodes.new("ShaderNodeTexNoise")
    n_grit.inputs["Scale"].default_value = 54.0
    n_grit.inputs["Detail"].default_value = 12.0
    n_grit.inputs["Roughness"].default_value = 0.78
    nt2.links.new(tc2.outputs["Object"], n_grit.inputs["Vector"])

    ramp_mortar = nt2.nodes.new("ShaderNodeValToRGB")
    ramp_mortar.color_ramp.elements[0].position = 0.22
    ramp_mortar.color_ramp.elements[0].color = (0.10, 0.095, 0.088, 1.0)
    el_m = ramp_mortar.color_ramp.elements.new(0.55)
    el_m.color = (0.21, 0.195, 0.175, 1.0)
    ramp_mortar.color_ramp.elements[2].position = 0.84
    ramp_mortar.color_ramp.elements[2].color = (0.34, 0.305, 0.255, 1.0)
    nt2.links.new(n_grit.outputs["Fac"], ramp_mortar.inputs["Fac"])

    ramp_pebbles = nt2.nodes.new("ShaderNodeValToRGB")
    ramp_pebbles.color_ramp.elements[0].position = 0.15
    ramp_pebbles.color_ramp.elements[0].color = (0.42, 0.39, 0.34, 1.0)
    ramp_pebbles.color_ramp.elements[1].position = 0.55
    ramp_pebbles.color_ramp.elements[1].color = (0.15, 0.14, 0.13, 1.0)
    nt2.links.new(v_stones.outputs["Distance"], ramp_pebbles.inputs["Fac"])

    mix_col = nt2.nodes.new("ShaderNodeMix")
    mix_col.data_type = "RGBA"
    fc, ac, bc, oc = _mix_rgba_sockets(mix_col)
    fc.default_value = 0.38
    nt2.links.new(ramp_mortar.outputs["Color"], ac)
    nt2.links.new(ramp_pebbles.outputs["Color"], bc)

    ao2 = nt2.nodes.new("ShaderNodeAmbientOcclusion")
    ao2.samples = 8
    ao2.inputs["Distance"].default_value = 0.10
    nt2.links.new(oc, ao2.inputs["Color"])

    ramp_ao2 = nt2.nodes.new("ShaderNodeValToRGB")
    ramp_ao2.color_ramp.elements[0].position = 0.22
    ramp_ao2.color_ramp.elements[0].color = (0.18, 0.17, 0.155, 1.0)
    ramp_ao2.color_ramp.elements[1].position = 0.88
    ramp_ao2.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
    nt2.links.new(ao2.outputs["AO"], ramp_ao2.inputs["Fac"])

    mix_cav = nt2.nodes.new("ShaderNodeMix")
    mix_cav.data_type = "RGBA"
    mix_cav.blend_type = "MULTIPLY"
    f2, a2, b2, o2 = _mix_rgba_sockets(mix_cav)
    f2.default_value = 1.0
    nt2.links.new(oc, a2)
    nt2.links.new(ramp_ao2.outputs["Color"], b2)

    ramp_b = nt2.nodes.new("ShaderNodeValToRGB")
    ramp_b.color_ramp.elements[0].position = 0.04
    ramp_b.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
    ramp_b.color_ramp.elements[1].position = 0.45
    ramp_b.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
    nt2.links.new(v_cracks.outputs["Distance"], ramp_b.inputs["Fac"])

    bump_coarse = nt2.nodes.new("ShaderNodeBump")
    bump_coarse.inputs["Strength"].default_value = 0.85
    bump_coarse.inputs["Distance"].default_value = 0.015
    nt2.links.new(ramp_b.outputs["Color"], bump_coarse.inputs["Height"])

    bump_fine = nt2.nodes.new("ShaderNodeBump")
    bump_fine.inputs["Strength"].default_value = 0.55
    bump_fine.inputs["Distance"].default_value = 0.004
    nt2.links.new(n_grit.outputs["Fac"], bump_fine.inputs["Height"])
    nt2.links.new(bump_coarse.outputs["Normal"], bump_fine.inputs["Normal"])

    nt2.links.new(o2, bsdf2.inputs["Base Color"])
    bsdf2.inputs["Roughness"].default_value = 0.94
    nt2.links.new(bump_fine.outputs["Normal"], bsdf2.inputs["Normal"])

    return m_out, m_in

