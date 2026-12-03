"""Procedural watertight concrete fracture cutter generator (pure BMesh + mathutils).

Generates localized, stepped concrete cleavage cutters strictly where damage occurs:
1. Corner Breaks — cleaved angular polyhedra at convex corners (>= 3 sharp edges).
2. Edge Chipping — non-overlapping tapered prisms carved along sharp edges.
3. Surface Spalling — shallow ragged concrete pits on face interiors.
4. Crack Grooves — bounded branching V-profile fracture grooves.
5. Interactive Stamps — CRATER, CHIP, and CRACK watertight meshes.

Every generated island is closed, manifold, outward-oriented, and packed via greedy
AABB graph coloring so no two overlapping islands ever enter the same boolean batch.
Zero UI or operator calls.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

import bmesh
import bpy
from mathutils import Matrix, Vector

from . import damage_state as ds

# Detail-level polygon budgets & segment controls
DETAIL_CONFIG: dict[str, dict[str, float | int]] = {
    "LOW": {
        "chip_segs": 2,
        "chip_ring": 5,
        "corner_subdiv": 1,
        "spall_ring": 6,
        "crack_min_seg": 0.12,
        "max_cracks": 6,
        "max_chips": 75,
        "max_spalls": 30,
    },
    "MEDIUM": {
        "chip_segs": 3,
        "chip_ring": 6,
        "corner_subdiv": 1,
        "spall_ring": 8,
        "crack_min_seg": 0.08,
        "max_cracks": 12,
        "max_chips": 120,
        "max_spalls": 55,
    },
    "HIGH": {
        "chip_segs": 5,
        "chip_ring": 8,
        "corner_subdiv": 2,
        "spall_ring": 11,
        "crack_min_seg": 0.045,
        "max_cracks": 20,
        "max_chips": 200,
        "max_spalls": 90,
    },
}


@dataclass
class CutterIsland:
    """One closed, outward-oriented cutter island in target local space."""

    verts: list[Vector]
    faces: list[tuple[int, ...]]
    aabb_min: Vector
    aabb_max: Vector


# ---------------------------------------------------------------------------
# Deterministic Stepped Concrete Cleavage Noise
# ---------------------------------------------------------------------------


def _hash3(ix: int, iy: int, iz: int, seed: int) -> float:
    n = (ix * 374761393 + iy * 668265263 + iz * 2147483647 + seed * 1597334677) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    n = n ^ (n >> 16)
    return (n & 0xFFFFFF) / float(0x1000000)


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
    # 3-step concrete terrace/cleavage function: bold angular ledges + fine grit
    return 0.40 * u + 0.60 * (round(u * 3.0) / 3.0)


def _compute_aabb(verts: list[Vector]) -> tuple[Vector, Vector]:
    if not verts:
        return Vector((0.0, 0.0, 0.0)), Vector((0.0, 0.0, 0.0))
    mn = Vector((verts[0].x, verts[0].y, verts[0].z))
    mx = Vector((verts[0].x, verts[0].y, verts[0].z))
    for v in verts[1:]:
        if v.x < mn.x:
            mn.x = v.x
        if v.y < mn.y:
            mn.y = v.y
        if v.z < mn.z:
            mn.z = v.z
        if v.x > mx.x:
            mx.x = v.x
        if v.y > mx.y:
            mx.y = v.y
        if v.z > mx.z:
            mx.z = v.z
    return mn, mx


def _make_island_from_bmesh(bm: bmesh.BMesh) -> CutterIsland | None:
    if len(bm.verts) < 4 or len(bm.faces) < 4:
        return None
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.verts.index_update()
    verts = [v.co.copy() for v in bm.verts]
    faces = [tuple(v.index for v in f.verts) for f in bm.faces]
    mn, mx = _compute_aabb(verts)
    return CutterIsland(verts=verts, faces=faces, aabb_min=mn, aabb_max=mx)


# ---------------------------------------------------------------------------
# Eligibility / Mask Extraction
# ---------------------------------------------------------------------------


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


def _ortho_basis(axis: Vector) -> tuple[Vector, Vector]:
    """Return two unit vectors `(u, v)` forming a right-handed basis with unit `axis`."""
    up = Vector((0.0, 0.0, 1.0)) if abs(axis.z) < 0.9 else Vector((1.0, 0.0, 0.0))
    u = axis.cross(up)
    if u.length_squared < 1e-10:
        u = axis.cross(Vector((0.0, 1.0, 0.0)))
    u.normalize()
    v = axis.cross(u).normalized()
    return u, v


def _collect_eligible_geometry(
    src_mesh: bpy.types.Mesh,
    params: dict,
) -> tuple[bmesh.BMesh, list[bmesh.types.BMEdge], list[bmesh.types.BMFace]]:
    bm = bmesh.new()
    bm.from_mesh(src_mesh)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()

    e_mask, f_mask = _read_mask_flags(src_mesh)
    target_mode = params.get("target_mode", "AUTO_SHARP")
    sharp_rad = math.radians(float(params.get("sharp_angle_deg", 45.0)))
    has_e_mask = any(e_mask)
    has_f_mask = any(f_mask)

    eligible_edges: list[bmesh.types.BMEdge] = []
    for e in bm.edges:
        if len(e.link_faces) != 2:
            continue
        if target_mode == "TAGGED_ONLY":
            e_ok = e.index < len(e_mask) and e_mask[e.index]
            f_ok = any((f.index < len(f_mask) and f_mask[f.index]) for f in e.link_faces)
            if not (e_ok or f_ok):
                continue
        f0, f1 = e.link_faces[0], e.link_faces[1]
        if f0.normal.length_squared < 1e-8 or f1.normal.length_squared < 1e-8:
            continue
        ang = f0.normal.angle(f1.normal, 0.0)
        if target_mode == "TAGGED_ONLY" and has_e_mask and e.index < len(e_mask) and e_mask[e.index]:
            # Explicit user-selected edges chip even at softer angles, provided they aren't nearly flat
            if ang >= math.radians(12.0):
                eligible_edges.append(e)
            continue
        if ang >= sharp_rad and e.is_convex:
            eligible_edges.append(e)

    eligible_faces: list[bmesh.types.BMFace] = []
    for f in bm.faces:
        if f.normal.length_squared < 1e-8:
            continue
        if target_mode == "TAGGED_ONLY" and (has_f_mask or has_e_mask):
            f_ok = f.index < len(f_mask) and f_mask[f.index]
            e_ok = any((e.index < len(e_mask) and e_mask[e.index]) for e in f.edges)
            if not (f_ok or e_ok):
                continue
        eligible_faces.append(f)

    return bm, eligible_edges, eligible_faces


# ---------------------------------------------------------------------------
# 1. Corner Breaks
# ---------------------------------------------------------------------------


def _build_corner_island(
    co: Vector,
    out_normal: Vector,
    depth: float,
    subdiv: int,
    roughness: float,
    rng: random.Random,
    seed: int,
) -> CutterIsland | None:
    bm = bmesh.new()
    try:
        rad = depth * rng.uniform(0.95, 1.45)
        bmesh.ops.create_icosphere(bm, subdivisions=max(1, subdiv), radius=rad)

        u, v = _ortho_basis(out_normal)
        # Random tilt for primary concrete cleavage plane
        tilt_u = rng.uniform(-0.35, 0.35)
        tilt_v = rng.uniform(-0.35, 0.35)
        cleave_n = (out_normal + u * tilt_u + v * tilt_v).normalized()

        # Offset slightly outward along out_normal so outer corner is cleanly enveloped
        center = co + out_normal * (depth * 0.38)
        freq = 2.6 / max(rad, 0.02)

        for vert in bm.verts:
            p = vert.co.copy()
            # Flatten along cleavage plane for realistic angular break
            proj = p.dot(cleave_n)
            if proj < 0.0:
                p -= cleave_n * (proj * 0.42)
            # Anisotropic stretch
            su = p.dot(u) * rng.uniform(0.95, 1.15)
            sv = p.dot(v) * rng.uniform(0.95, 1.15)
            sn = p.dot(out_normal)
            p = u * su + v * sv + out_normal * sn

            n_val = concrete_cleavage_noise(p + co, freq, seed)
            disp = (n_val - 0.5) * 2.0 * rad * (0.28 + 0.38 * roughness)
            if p.length_squared > 1e-10:
                p += p.normalized() * disp
            vert.co = center + p

        return _make_island_from_bmesh(bm)
    finally:
        bm.free()


def generate_corner_cutters(
    src_mesh: bpy.types.Mesh,
    params: dict,
    seed: int,
) -> tuple[list[CutterIsland], dict[int, float]]:
    """Build cleaved polyhedral cutters at convex corners (>= 3 eligible sharp edges)."""
    if not params.get("enable_corner_break", True):
        return [], {}
    chance = float(params.get("corner_chance", 0.7))
    depth = float(params.get("corner_depth", 0.065))
    if chance <= 0.0 or depth <= 0.0:
        return [], {}

    detail = DETAIL_CONFIG.get(params.get("detail_level", "MEDIUM"), DETAIL_CONFIG["MEDIUM"])
    subdiv = int(detail["corner_subdiv"])
    roughness = float(params.get("edge_roughness", 0.55))

    bm, eligible_edges, _eligible_faces = _collect_eligible_geometry(src_mesh, params)
    try:
        edge_set = {e.index for e in eligible_edges}
        islands: list[CutterIsland] = []
        exclusions: dict[int, float] = {}

        for vert in bm.verts:
            sharp_links = [e for e in vert.link_edges if e.index in edge_set]
            if len(sharp_links) < 3:
                continue
            vrng = random.Random(f"corner:{seed}:{vert.index}")
            if vrng.random() > chance:
                continue

            # Outward normal = average normal of adjacent faces
            n_sum = Vector((0.0, 0.0, 0.0))
            for f in vert.link_faces:
                n_sum += f.normal
            if n_sum.length_squared < 1e-8:
                continue
            out_n = n_sum.normalized()

            # Clamp depth against shortest connected edge so small blocks aren't obliterated
            min_edge = min(e.calc_length() for e in sharp_links)
            eff_depth = min(depth, min_edge * 0.42)
            if eff_depth < 0.003:
                continue

            isl = _build_corner_island(vert.co, out_n, eff_depth, subdiv, roughness, vrng, seed + vert.index * 31)
            if isl is not None:
                islands.append(isl)
                exclusions[vert.index] = eff_depth * 1.45

        return islands, exclusions
    finally:
        bm.free()


# ---------------------------------------------------------------------------
# 2. Edge Chipping
# ---------------------------------------------------------------------------


def _build_edge_chip_island(
    p0: Vector,
    p1: Vector,
    out_b: Vector,
    tangent: Vector,
    depth: float,
    overhang: float,
    width_lat: float,
    roughness: float,
    segs: int,
    ring_n: int,
    rng: random.Random,
    seed: int,
) -> CutterIsland | None:
    """Construct a closed tapered angular prism with stepped concrete inner face."""
    length = (p1 - p0).length
    if length < 0.004 or depth < 0.0015:
        return None

    lat = tangent.cross(out_b)
    if lat.length_squared < 1e-10:
        return None
    lat.normalize()

    bm = bmesh.new()
    try:
        rings: list[list[bmesh.types.BMVert]] = []
        freq = 3.0 / max(depth, 0.015)

        # Build ring_n profile points per slice along s in [0, 1]
        # Half of ring sits outside (+out_b), half carves inward (-out_b)
        for si in range(segs + 1):
            s = si / float(segs)
            base_pos = p0.lerp(p1, s)
            # Smooth feather at ends (never zero radius inside end slice; end caps seal cleanly)
            taper = math.sin(math.pi * (0.10 + 0.80 * s)) ** 0.7
            cur_depth = depth * taper
            cur_lat = width_lat * taper
            cur_over = overhang * (0.45 + 0.55 * taper)

            ring_verts: list[bmesh.types.BMVert] = []
            for ri in range(ring_n):
                ang = (2.0 * math.pi * ri) / float(ring_n)
                ca = math.cos(ang)
                sa = math.sin(ang)
                #ca > 0 -> outward (+out_b); ca < 0 -> inward (-out_b) into concrete
                radial_b = cur_over * ca if ca >= 0.0 else cur_depth * ca
                radial_u = cur_lat * sa

                pt = base_pos + out_b * radial_b + lat * radial_u
                # Stepped concrete cleavage displacement biased on the inward-carving face
                n_val = concrete_cleavage_noise(pt, freq, seed)
                inward_weight = 1.0 if ca < 0.0 else 0.25
                jitter = (n_val - 0.5) * 2.0 * cur_depth * (0.25 + 0.45 * roughness) * inward_weight
                pt -= out_b * (jitter * 0.65)
                pt += lat * (jitter * 0.45 * rng.uniform(-1.0, 1.0))
                ring_verts.append(bm.verts.new(pt))
            rings.append(ring_verts)

        # Side quads between consecutive rings
        for si in range(segs):
            r_a = rings[si]
            r_b = rings[si + 1]
            for ri in range(ring_n):
                rn = (ri + 1) % ring_n
                bm.faces.new((r_a[ri], r_a[rn], r_b[rn], r_b[ri]))

        # Tapered start & end dome caps so end profiles are sharp rather than flat walls
        end_tip_0 = p0 - tangent * (depth * 0.15) + out_b * (overhang * 0.35)
        end_tip_1 = p1 + tangent * (depth * 0.15) + out_b * (overhang * 0.35)
        v_cap0 = bm.verts.new(end_tip_0)
        v_cap1 = bm.verts.new(end_tip_1)
        for ri in range(ring_n):
            rn = (ri + 1) % ring_n
            bm.faces.new((v_cap0, rings[0][rn], rings[0][ri]))
            bm.faces.new((v_cap1, rings[-1][ri], rings[-1][rn]))

        return _make_island_from_bmesh(bm)
    finally:
        bm.free()


def generate_edge_chip_cutters(
    src_mesh: bpy.types.Mesh,
    params: dict,
    seed: int,
    corner_exclusions: dict[int, float] | None = None,
) -> list[CutterIsland]:
    """Generate non-overlapping angular concrete chip cutters along eligible sharp edges."""
    if not params.get("enable_edge_chip", True):
        return []
    coverage = float(params.get("edge_coverage", 0.5))
    depth = float(params.get("edge_depth", 0.035))
    chip_len = float(params.get("edge_length", 0.14))
    roughness = float(params.get("edge_roughness", 0.55))
    if coverage <= 0.0 or depth <= 0.0:
        return []

    detail = DETAIL_CONFIG.get(params.get("detail_level", "MEDIUM"), DETAIL_CONFIG["MEDIUM"])
    segs = int(detail["chip_segs"])
    ring_n = int(detail["chip_ring"])
    max_chips = int(detail["max_chips"])
    exclusions = corner_exclusions or {}

    bm, eligible_edges, _ = _collect_eligible_geometry(src_mesh, params)
    try:
        islands: list[CutterIsland] = []
        # Deterministic ordering by edge index
        for edge in eligible_edges:
            if len(islands) >= max_chips:
                break
            e_len = edge.calc_length()
            v0, v1 = edge.verts[0], edge.verts[1]
            t_start = min(exclusions.get(v0.index, 0.0), e_len * 0.35)
            t_end = max(t_start, e_len - min(exclusions.get(v1.index, 0.0), e_len * 0.35))
            usable = t_end - t_start
            min_len = max(0.015, min(chip_len * 0.35, usable * 0.5))
            if usable < min_len:
                continue

            f0, f1 = edge.link_faces[0], edge.link_faces[1]
            out_b = f0.normal + f1.normal
            if out_b.length_squared < 1e-8:
                continue
            out_b.normalize()
            tangent = (v1.co - v0.co).normalized()

            erng = random.Random(f"edge:{seed}:{edge.index}")
            gap_min = max(0.008, depth * 0.35)
            cursor = t_start + erng.uniform(0.0, min(usable * 0.2, chip_len * 0.5))

            while cursor < t_end - min_len and len(islands) < max_chips:
                seg_len = min(t_end - cursor, chip_len * erng.uniform(0.55, 1.45))
                if seg_len < min_len:
                    break
                if erng.random() <= coverage:
                    p0 = v0.co + tangent * cursor
                    p1 = v0.co + tangent * (cursor + seg_len)
                    eff_depth = min(depth * erng.uniform(0.65, 1.35), usable * 0.35)
                    overhang = max(0.003, eff_depth * 0.32)
                    width_lat = eff_depth * erng.uniform(1.0, 1.45)
                    isl = _build_edge_chip_island(
                        p0, p1, out_b, tangent,
                        eff_depth, overhang, width_lat, roughness,
                        segs, ring_n, erng, seed + edge.index * 53 + len(islands),
                    )
                    if isl is not None:
                        islands.append(isl)
                # Advance past chip + guaranteed gap so chips along an edge never overlap
                skip = gap_min + chip_len * (1.0 - coverage) * erng.uniform(0.2, 1.1)
                cursor += seg_len + skip

        return islands
    finally:
        bm.free()


# ---------------------------------------------------------------------------
# 3. Surface Spalling / Impact Craters
# ---------------------------------------------------------------------------


def _build_spall_island(
    center: Vector,
    normal: Vector,
    radius: float,
    depth: float,
    ring_n: int,
    roughness: float,
    rng: random.Random,
    seed: int,
) -> CutterIsland | None:
    """Build a closed shallow ragged concrete spalling crater cutter."""
    if radius < 0.005 or depth < 0.0015:
        return None
    u, v = _ortho_basis(normal)
    bm = bmesh.new()
    try:
        overhang = max(0.003, depth * 0.35)
        freq = 3.2 / max(radius, 0.02)

        outer_ring: list[bmesh.types.BMVert] = []
        inner_ring: list[bmesh.types.BMVert] = []
        # Asymmetric rotation & stretch
        ang_off = rng.uniform(0.0, math.tau)
        ax = rng.uniform(0.75, 1.30)
        ay = rng.uniform(0.75, 1.30)

        for ri in range(ring_n):
            a = ang_off + (math.tau * ri) / float(ring_n)
            ca, sa = math.cos(a) * ax, math.sin(a) * ay
            radial_dir = u * ca + v * sa

            p_out = center + radial_dir * radius + normal * overhang
            n_out = concrete_cleavage_noise(p_out, freq, seed)
            r_mod = 0.72 + 0.55 * n_out * (0.4 + 0.6 * roughness)
            outer_pt = center + radial_dir * (radius * r_mod) + normal * overhang
            outer_ring.append(bm.verts.new(outer_pt))

            inner_pt = center + radial_dir * (radius * r_mod * 0.52) - normal * (depth * (0.65 + 0.35 * n_out))
            inner_ring.append(bm.verts.new(inner_pt))

        v_top = bm.verts.new(center + normal * (overhang * 1.25))
        v_bot = bm.verts.new(center - normal * (depth * rng.uniform(0.95, 1.20)))

        for ri in range(ring_n):
            rn = (ri + 1) % ring_n
            bm.faces.new((v_top, outer_ring[ri], outer_ring[rn]))
            bm.faces.new((outer_ring[ri], inner_ring[ri], inner_ring[rn], outer_ring[rn]))
            bm.faces.new((v_bot, inner_ring[rn], inner_ring[ri]))

        return _make_island_from_bmesh(bm)
    finally:
        bm.free()


def generate_spall_cutters(
    src_mesh: bpy.types.Mesh,
    params: dict,
    seed: int,
) -> list[CutterIsland]:
    """Scatter shallow concrete spalling craters on eligible faces."""
    if not params.get("enable_spalling", False):
        return []
    density = float(params.get("spall_density", 0.25))
    radius = float(params.get("spall_radius", 0.085))
    depth = float(params.get("spall_depth", 0.022))
    roughness = float(params.get("edge_roughness", 0.55))
    if density <= 0.0 or radius <= 0.0 or depth <= 0.0:
        return []

    detail = DETAIL_CONFIG.get(params.get("detail_level", "MEDIUM"), DETAIL_CONFIG["MEDIUM"])
    ring_n = int(detail["spall_ring"])
    max_spalls = int(detail["max_spalls"])

    bm, _edges, eligible_faces = _collect_eligible_geometry(src_mesh, params)
    try:
        islands: list[CutterIsland] = []
        min_area = (radius * 1.1) ** 2
        placed_centers: list[Vector] = []

        for face in eligible_faces:
            if len(islands) >= max_spalls:
                break
            area = face.calc_area()
            if area < min_area or len(face.verts) < 3:
                continue

            frng = random.Random(f"spall:{seed}:{face.index}")
            expected = (area / max(radius * radius * 6.0, 1e-4)) * density
            count = int(expected) + (1 if frng.random() < (expected - int(expected)) else 0)
            count = min(count, max(1, int(max_spalls * 0.35)))

            f_center = face.calc_center_median()
            verts = [v.co for v in face.verts]

            for ci in range(count):
                if len(islands) >= max_spalls:
                    break
                # Sample inside convex combination of face vertices (biased slightly inside)
                weights = [frng.random() + 0.15 for _ in verts]
                w_sum = sum(weights)
                pt = Vector((0.0, 0.0, 0.0))
                for v_co, w in zip(verts, weights):
                    pt += v_co * (w / w_sum)
                # Pull 20% toward centroid to stay clear of edge borders
                pt = pt.lerp(f_center, 0.25)

                eff_rad = radius * frng.uniform(0.65, 1.35)
                # Keep spalls separated on the same face
                if any((pt - prev).length < eff_rad * 1.55 for prev in placed_centers):
                    continue

                eff_depth = depth * frng.uniform(0.7, 1.25)
                isl = _build_spall_island(
                    pt, face.normal, eff_rad, eff_depth, ring_n, roughness, frng, seed + face.index * 41 + ci
                )
                if isl is not None:
                    islands.append(isl)
                    placed_centers.append(pt)

        return islands
    finally:
        bm.free()


# ---------------------------------------------------------------------------
# 4. Surface Crack Grooves (bounded V-profile)
# ---------------------------------------------------------------------------


def _build_crack_ribbon_island(
    pts: list[Vector],
    normal: Vector,
    width: float,
    depth: float,
) -> CutterIsland | None:
    """Sweep a watertight closed V-wedge along polyline `pts` on `normal`."""
    if len(pts) < 2:
        return None
    bm = bmesh.new()
    try:
        overhang = max(0.0025, depth * 0.3)
        slices: list[tuple[bmesh.types.BMVert, bmesh.types.BMVert, bmesh.types.BMVert]] = []
        n_pts = len(pts)

        for i, p in enumerate(pts):
            if i == 0:
                t = pts[1] - pts[0]
            elif i == n_pts - 1:
                t = pts[-1] - pts[-2]
            else:
                t = pts[i + 1] - pts[i - 1]
            if t.length_squared < 1e-10:
                continue
            t.normalize()
            lat = normal.cross(t)
            if lat.length_squared < 1e-10:
                continue
            lat.normalize()

            s = i / float(max(1, n_pts - 1))
            taper = math.sin(math.pi * (0.08 + 0.84 * s)) ** 0.6
            hw = max(0.001, width * 0.5 * taper)
            d = max(0.0015, depth * taper)

            v_left = bm.verts.new(p + lat * hw + normal * overhang)
            v_right = bm.verts.new(p - lat * hw + normal * overhang)
            v_bot = bm.verts.new(p - normal * d)
            slices.append((v_left, v_right, v_bot))

        if len(slices) < 2:
            return None

        for i in range(len(slices) - 1):
            l0, r0, b0 = slices[i]
            l1, r1, b1 = slices[i + 1]
            bm.faces.new((l0, r0, r1, l1))  # top
            bm.faces.new((l0, l1, b1, b0))  # left bevel
            bm.faces.new((r0, b0, b1, r1))  # right bevel

        # End triangles
        bm.faces.new((slices[0][0], slices[0][2], slices[0][1]))
        bm.faces.new((slices[-1][0], slices[-1][1], slices[-1][2]))

        return _make_island_from_bmesh(bm)
    finally:
        bm.free()


def generate_crack_cutters(
    src_mesh: bpy.types.Mesh,
    params: dict,
    seed: int,
) -> list[CutterIsland]:
    """Generate bounded jagged V-profile crack grooves across eligible concrete faces."""
    if not params.get("enable_cracks", False):
        return []
    req_count = int(params.get("crack_count", 4))
    crack_len = float(params.get("crack_length", 0.32))
    crack_w = float(params.get("crack_width", 0.010))
    crack_d = float(params.get("crack_depth", 0.012))
    if req_count <= 0 or crack_len <= 0.0:
        return []

    detail = DETAIL_CONFIG.get(params.get("detail_level", "MEDIUM"), DETAIL_CONFIG["MEDIUM"])
    min_seg = float(detail["crack_min_seg"])
    max_cracks = int(detail["max_cracks"])
    count = min(req_count, max_cracks)

    bm, _edges, eligible_faces = _collect_eligible_geometry(src_mesh, params)
    try:
        candidates = [f for f in eligible_faces if f.calc_area() >= (crack_len * 0.25) ** 2 and len(f.verts) >= 3]
        if not candidates:
            return []

        rng = random.Random(f"cracks:{seed}")
        # Sort by area descending with slight randomness so large walls get cracks first
        candidates.sort(key=lambda f: f.calc_area() * rng.uniform(0.5, 1.5), reverse=True)

        islands: list[CutterIsland] = []
        for ci in range(count):
            face = candidates[ci % len(candidates)]
            n = face.normal.normalized()
            f_center = face.calc_center_median()
            # Project face verts to 2D margin bounds to clamp crack inside face
            verts = [v.co for v in face.verts]
            max_r = max((v - f_center).length for v in verts)
            safe_r = max(0.02, max_r * 0.65)

            # Start near an edge or interior
            start_v = verts[rng.randrange(len(verts))]
            p_cur = start_v.lerp(f_center, rng.uniform(0.15, 0.75))
            u, v = _ortho_basis(n)
            dir_ang = rng.uniform(0.0, math.tau)
            dir_vec = (u * math.cos(dir_ang) + v * math.sin(dir_ang)).normalized()

            eff_len = min(crack_len * rng.uniform(0.6, 1.2), safe_r * 1.6)
            n_segs = max(3, min(10, int(eff_len / min_seg)))
            step_len = eff_len / float(n_segs)

            pts = [p_cur]
            for _ in range(n_segs):
                # Jagged angular kink
                turn = rng.uniform(-0.65, 0.65)
                c, s = math.cos(turn), math.sin(turn)
                du = dir_vec.dot(u)
                dv = dir_vec.dot(v)
                dir_vec = (u * (du * c - dv * s) + v * (du * s + dv * c)).normalized()
                nxt = p_cur + dir_vec * step_len
                # Keep inside safe radius around face center
                if (nxt - f_center).length > safe_r:
                    nxt = f_center + (nxt - f_center).normalized() * safe_r
                if (nxt - p_cur).length < 0.005:
                    break
                pts.append(nxt)
                p_cur = nxt

            isl = _build_crack_ribbon_island(pts, n, crack_w, crack_d)
            if isl is not None:
                islands.append(isl)

        return islands
    finally:
        bm.free()


# ---------------------------------------------------------------------------
# 5. Interactive Stamp Mesh Builders (CRATER / CHIP / CRACK)
# ---------------------------------------------------------------------------


def build_stamp_bmesh(
    stamp_type: str,
    radius: float,
    depth: float,
    detail: str = "MEDIUM",
    seed: int = 0,
) -> bmesh.BMesh:
    """Build a watertight local-space stamp cutter (+Z = outward normal, -Z = concrete interior)."""
    stype = str(stamp_type or "CRATER").upper()
    cfg = DETAIL_CONFIG.get(detail, DETAIL_CONFIG["MEDIUM"])
    rng = random.Random(f"stamp:{stype}:{seed}")
    rad = max(0.008, float(radius))
    dep = max(0.003, float(depth))

    if stype == "CHIP":
        p0 = Vector((-rad, 0.0, 0.0))
        p1 = Vector((rad, 0.0, 0.0))
        isl = _build_edge_chip_island(
            p0,
            p1,
            Vector((0.0, 0.0, 1.0)),
            Vector((1.0, 0.0, 0.0)),
            dep,
            max(0.004, dep * 0.4),
            rad * 0.65,
            0.65,
            int(cfg["chip_segs"]),
            int(cfg["chip_ring"]),
            rng,
            seed + 17,
        )
    elif stype == "CRACK":
        n_segs = max(4, min(10, int((rad * 2.2) / float(cfg["crack_min_seg"]))))
        pts: list[Vector] = []
        x0 = -rad * 1.1
        dx = (rad * 2.2) / float(n_segs)
        y_off = 0.0
        for i in range(n_segs + 1):
            pts.append(Vector((x0 + dx * i, y_off, 0.0)))
            y_off = rng.uniform(-rad * 0.14, rad * 0.14)
        isl = _build_crack_ribbon_island(pts, Vector((0.0, 0.0, 1.0)), max(0.006, rad * 0.16), dep)
    else:  # CRATER
        isl = _build_spall_island(
            Vector((0.0, 0.0, 0.0)),
            Vector((0.0, 0.0, 1.0)),
            rad,
            dep,
            int(cfg["spall_ring"]),
            0.65,
            rng,
            seed + 31,
        )

    bm = bmesh.new()
    if isl is not None:
        bverts = [bm.verts.new(v) for v in isl.verts]
        for face_idx in isl.faces:
            try:
                bm.faces.new([bverts[i] for i in face_idx])
            except ValueError:
                pass
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    else:
        bmesh.ops.create_icosphere(bm, subdivisions=1, radius=rad)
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


# ---------------------------------------------------------------------------
# 6. Non-Overlapping Batch Packing (Greedy AABB Graph Coloring)
# ---------------------------------------------------------------------------


def _aabb_overlaps(a_min: Vector, a_max: Vector, b_min: Vector, b_max: Vector, pad: float) -> bool:
    return (
        a_min.x - pad <= b_max.x and a_max.x + pad >= b_min.x
        and a_min.y - pad <= b_max.y and a_max.y + pad >= b_min.y
        and a_min.z - pad <= b_max.z and a_max.z + pad >= b_min.z
    )


def pack_islands_non_overlapping(islands: list[CutterIsland], pad: float = 0.002) -> list[bmesh.BMesh]:
    """Group islands into disjoint batches so no overlapping islands share a boolean mesh."""
    if not islands:
        return []

    batches: list[list[CutterIsland]] = []
    for isl in islands:
        placed = False
        for batch in batches:
            if not any(_aabb_overlaps(isl.aabb_min, isl.aabb_max, other.aabb_min, other.aabb_max, pad) for other in batch):
                batch.append(isl)
                placed = True
                break
        if not placed:
            batches.append([isl])

    out: list[bmesh.BMesh] = []
    for batch in batches:
        bm = bmesh.new()
        for isl in batch:
            bverts = [bm.verts.new(v) for v in isl.verts]
            for face_idx in isl.faces:
                try:
                    bm.faces.new([bverts[i] for i in face_idx])
                except ValueError:
                    pass
        if len(bm.faces) > 0:
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
            out.append(bm)
        else:
            bm.free()
    return out


def build_procedural_cutter_batches(
    src_mesh: bpy.types.Mesh,
    params: dict,
    seed: int,
) -> list[bmesh.BMesh]:
    """Generate all enabled procedural concrete cutters and pack them into disjoint BMesh batches."""
    if params.get("target_mode") == "STAMPS_ONLY":
        return []

    corners, exclusions = generate_corner_cutters(src_mesh, params, seed)
    edges = generate_edge_chip_cutters(src_mesh, params, seed, exclusions)
    spalls = generate_spall_cutters(src_mesh, params, seed)
    cracks = generate_crack_cutters(src_mesh, params, seed)

    all_islands = corners + edges + spalls + cracks
    return pack_islands_non_overlapping(all_islands)
