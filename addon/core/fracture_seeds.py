"""Fracture Voronoi seed placement + built-in Voronoi cell builder.

Ported from Red Panda ``RP_Fracture/fracture_seed_utils.py`` (Classic BVH grid and
Occupancy Grid seeds, unchanged behaviour). ``build_voronoi_cells`` is FullDestruc's
own fallback used when Blender's *Cell Fracture* extension is not installed: it
clips the (expanded) bounding box of the target by the bisector planes of every
neighbouring seed and returns one convex point cloud per seed.

All seed coordinates are in the **object's local space** (same as Red Panda).
"""

from __future__ import annotations

import math
import random

import bmesh
from mathutils import Vector, geometry
from mathutils.bvhtree import BVHTree


# ---------------------------------------------------------------------------
# Shared helpers (Red Panda fracture_seed_utils)
# ---------------------------------------------------------------------------


def _bbox_dims(obj):
    box = [v[:] for v in obj.bound_box]
    mn = [min(v[i] for v in box) for i in range(3)]
    mx = [max(v[i] for v in box) for i in range(3)]
    dims_size = [max(mx[i] - mn[i], 1e-6) for i in range(3)]
    return mn, mx, dims_size


def _raycast_is_inside(bvh, px, py, pz, epsilon=1e-5):
    dirs = (Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1)))
    votes = 0
    for d in dirs:
        hits = 0
        loc = Vector((px, py, pz))
        shift = d * epsilon
        for _ in range(64):
            res = bvh.ray_cast(loc, d)
            if res[0] is None:
                break
            hits += 1
            loc = res[0] + shift
        if hits % 2 == 1:
            votes += 1
    return votes >= 2


def _bvh_from_object(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bvh = BVHTree.FromBMesh(bm)
    bm.free()
    return bvh


def _grid_to_world(ix, iy, iz, mn, dims_size, grid_res):
    return (
        mn[0] + (ix + 0.5) * dims_size[0] / grid_res,
        mn[1] + (iy + 0.5) * dims_size[1] / grid_res,
        mn[2] + (iz + 0.5) * dims_size[2] / grid_res,
    )


def _dilate_voxels(occupied, radius, grid_res):
    if radius <= 0:
        return set(occupied)
    dilated = set(occupied)
    r2 = radius * radius
    for ix, iy, iz in occupied:
        for dx in range(-radius, radius + 1):
            for dy in range(-radius, radius + 1):
                for dz in range(-radius, radius + 1):
                    if dx * dx + dy * dy + dz * dz > r2:
                        continue
                    nx, ny, nz = ix + dx, iy + dy, iz + dz
                    if 0 <= nx < grid_res and 0 <= ny < grid_res and 0 <= nz < grid_res:
                        dilated.add((nx, ny, nz))
    return dilated


def _fallback_face_centers(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    pts = []
    for f in bm.faces:
        c = f.calc_center_median()
        pts.append((c.x, c.y, c.z))
    bm.free()
    return pts


def _pick_seeds(seed_pts, piece_count, fracture_layers, jitter, rng=None):
    if not seed_pts:
        return []
    if rng is None:
        rng = random.Random(random.randint(0, 99999) + fracture_layers * 137)

    # Sample without replacement to prevent tight clusters in the same voxel
    if piece_count <= len(seed_pts):
        chosen = rng.sample(seed_pts, piece_count)
    else:
        chosen = rng.choices(seed_pts, k=piece_count)

    seeds = []
    for pt in chosen:
        seeds.append((
            pt[0] + rng.uniform(-jitter[0], jitter[0]),
            pt[1] + rng.uniform(-jitter[1], jitter[1]),
            pt[2] + rng.uniform(-jitter[2], jitter[2]),
        ))
    return seeds


def _scan_inside_voxels(obj, piece_count, bvh=None):
    mn, _mx, dims_size = _bbox_dims(obj)
    if bvh is None:
        bvh = _bvh_from_object(obj)
    grid_res = min(16, max(5, int(round((piece_count * 5) ** (1 / 3)))))
    inside = set()
    for ix in range(grid_res):
        for iy in range(grid_res):
            for iz in range(grid_res):
                gx, gy, gz = _grid_to_world(ix, iy, iz, mn, dims_size, grid_res)
                if _raycast_is_inside(bvh, gx, gy, gz):
                    inside.add((ix, iy, iz))
    return inside, mn, dims_size, grid_res


# ---------------------------------------------------------------------------
# Public seed builders
# ---------------------------------------------------------------------------


def build_classic_bvh_seeds(obj, piece_count, fracture_layers, rng=None):
    """Classic layers>1 behaviour: seeds only inside mesh volume (full bbox grid, no dilation)."""
    inside, mn, dims_size, grid_res = _scan_inside_voxels(obj, piece_count)
    seed_pts = [_grid_to_world(ix, iy, iz, mn, dims_size, grid_res) for ix, iy, iz in inside]

    if not seed_pts:
        seed_pts = _fallback_face_centers(obj)
    if not seed_pts:
        mn_b, mx_b, _ = _bbox_dims(obj)
        seed_pts = [tuple((mn_b[i] + mx_b[i]) * 0.5 for i in range(3))]

    jitter = [dims_size[i] / grid_res * 0.35 for i in range(3)]
    return _pick_seeds(seed_pts, piece_count, fracture_layers, jitter, rng)


def build_occupancy_fracture_seeds(obj, piece_count, fracture_layers, cell_margin=0.0, rng=None):
    """Occupancy grid inside mesh + morphological dilation (case envelope).

    Seeds stay in the mesh footprint instead of empty bbox corners.
    """
    inside, mn, dims_size, grid_res = _scan_inside_voxels(obj, piece_count)

    if not inside:
        seed_pts = _fallback_face_centers(obj)
        if not seed_pts:
            mn_b, mx_b, _ = _bbox_dims(obj)
            seed_pts = [tuple((mn_b[i] + mx_b[i]) * 0.5 for i in range(3))]
        return _pick_seeds(seed_pts, piece_count, fracture_layers, [0.0, 0.0, 0.0], rng)

    avg_voxel = sum(dims_size) / (3.0 * grid_res)
    if cell_margin < 0:
        dilate_radius = max(1, int(round(-cell_margin / avg_voxel)))
    else:
        dilate_radius = 1

    case_voxels = _dilate_voxels(inside, dilate_radius, grid_res)
    seed_pts = [_grid_to_world(ix, iy, iz, mn, dims_size, grid_res) for ix, iy, iz in case_voxels]

    tight_ix = [c[0] for c in case_voxels]
    tight_iy = [c[1] for c in case_voxels]
    tight_iz = [c[2] for c in case_voxels]
    tight_dims = [
        max(max(tight_ix) - min(tight_ix) + 1, 1) * dims_size[0] / grid_res,
        max(max(tight_iy) - min(tight_iy) + 1, 1) * dims_size[1] / grid_res,
        max(max(tight_iz) - min(tight_iz) + 1, 1) * dims_size[2] / grid_res,
    ]
    jitter = [tight_dims[i] / max(grid_res, 1) * 0.35 for i in range(3)]
    return _pick_seeds(seed_pts, piece_count, fracture_layers, jitter, rng)


def build_fracture_seeds(obj, settings, rng=None):
    """Seeds (local space) for the active Seed Domain — used by the built-in fallback.

    Cell Fracture's ``PARTICLE_OWN`` source (Classic, Layers = 1) needs an evaluated
    particle system; the built-in path uses the BVH-volume seeds for that case.
    """
    pieces = max(1, int(settings.pieces))
    layers = max(1, int(settings.fracture_layers))
    if getattr(settings, "fracture_seed_mode", "CLASSIC") == "OCCUPANCY":
        return build_occupancy_fracture_seeds(obj, pieces, layers, cell_margin=settings.cell_margin, rng=rng)
    return build_classic_bvh_seeds(obj, pieces, layers, rng=rng)


# ---------------------------------------------------------------------------
# Built-in Voronoi cells (Cell Fracture fallback)
# ---------------------------------------------------------------------------


def build_voronoi_cells(bound_points, seeds, margin=0.0, bounds_margin=0.05):
    """Return ``[(seed, [cell vertex, ...]), ...]`` — one convex point cloud per seed.

    ``bound_points`` and ``seeds`` share one coordinate space. Each cell starts as the
    padded bounding box of ``bound_points`` and is clipped by the bisector plane to
    every other seed (nearest first, early-out once seeds are beyond twice the
    current cell radius). ``margin`` shrinks every bisector plane (Cell Gap).
    """
    pts = [Vector(p) for p in bound_points]
    seeds_v = []
    seen = set()
    for s in seeds:
        key = tuple(round(c, 5) for c in s)
        if key not in seen:
            seen.add(key)
            seeds_v.append(Vector(s))
    if not pts or not seeds_v:
        return []

    xmin = min(p.x for p in pts) - bounds_margin
    xmax = max(p.x for p in pts) + bounds_margin
    ymin = min(p.y for p in pts) - bounds_margin
    ymax = max(p.y for p in pts) + bounds_margin
    zmin = min(p.z for p in pts) - bounds_margin
    zmax = max(p.z for p in pts) + bounds_margin
    box_planes = (
        Vector((1.0, 0.0, 0.0, -xmax)),
        Vector((-1.0, 0.0, 0.0, xmin)),
        Vector((0.0, 1.0, 0.0, -ymax)),
        Vector((0.0, -1.0, 0.0, ymin)),
        Vector((0.0, 0.0, 1.0, -zmax)),
        Vector((0.0, 0.0, -1.0, zmin)),
    )

    cells = []
    for seed in seeds_v:
        # Planes relative to the seed (so the returned verts are seed-local, like Cell Fracture)
        planes = []
        for bp in box_planes:
            p = bp.copy()
            p[3] += p.xyz.dot(seed)
            planes.append(p)
        others = sorted((o for o in seeds_v if o is not seed), key=lambda o: (o - seed).length_squared)
        verts, _idx = geometry.points_in_planes(planes)
        radius = max((v.length for v in verts), default=0.0) * 2.0
        for other in others:
            normal = other - seed
            nlen = normal.length
            if nlen < 1e-9:
                continue
            if nlen > radius:
                break
            plane = normal.normalized().to_4d()
            plane[3] = -nlen / 2.0 + margin
            planes.append(plane)
            verts, plane_idx = geometry.points_in_planes(planes)
            if not verts:
                break
            if len(plane_idx) != len(planes):
                planes = [planes[k] for k in plane_idx]
            radius = max(v.length for v in verts) * 2.0
        if len(verts) >= 4:
            cells.append((seed.copy(), [v.copy() for v in verts]))
    return cells


def cell_volume_estimate(cell_points) -> float:
    """Bounding-box volume of a cell point cloud (used by tests / debris checks)."""
    if not cell_points:
        return 0.0
    dims = [max(p[i] for p in cell_points) - min(p[i] for p in cell_points) for i in range(3)]
    return math.prod(max(d, 0.0) for d in dims)
