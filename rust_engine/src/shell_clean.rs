//! Apply-only Exact Outer-Shell Extraction & 27-Neighbor Vertex Welding for Debris Pieces.
//!
//! Resolves two common issues on game-asset debris chunks without touching Live Preview FPS:
//! 1. **Hidden / Internal Faces** from non-manifold shared faces or overlapping/interpenetrating
//!    sub-meshes that don't share vertices: splits only intersecting triangles (preserving exact
//!    barycentric UVs, Material IDs, `is_cut_face`, and Custom Split Normals; untouched outer
//!    Quads/N-gons remain intact), cancels opposite-normal coplanar touching pairs, and discards
//!    faces whose outward `+normal` side lies strictly inside solid geometry (`WN > 0.55`).
//!    Hollow rooms and single-sided open sheets (`WN <= 0.55`) are preserved.
//! 2. **Unmerged Near-Coincident Vertices**: runs exact 27-neighbor spatial-hash welding at
//!    user-configured `merge_distance` (default `0.001 m = 1 mm`).

use crate::mesh::{CachedMeshGeo, HybridMesh, TriRef};
use crate::predicates::{tri_tri_intersect, TriTriHit};
use crate::retriangulate::split_triangle;
use glam::DVec3;
use rayon::prelude::*;
use smallvec::SmallVec;
use std::collections::{HashMap, HashSet};

const PAIR_EPS: f64 = 1e-6;
const COPLANAR_CENTROID_EPS: f64 = 1e-4;
/// Dual-side Fast Winding Number thresholds:
/// A face is strictly internal/buried iff BOTH its outward `+normal` side is inside solid
/// (`wn_pos > 0.35`, catching even single shared partitions where self-jump gives `1.0 - 0.5 = 0.50`)
/// AND its inward `-normal` side is inside solid (`wn_neg > 0.75`).
/// Exterior faces over overlapping solids have `wn_pos ≈ 0.0, wn_neg ≈ 2.0` -> strictly KEPT!
const POS_SOLID_WN_THRESHOLD: f64 = 0.35;
const NEG_SOLID_WN_THRESHOLD: f64 = 0.75;

#[inline]
fn count_shared_verts(a: [u32; 3], b: [u32; 3]) -> usize {
    let mut cnt = 0;
    for &va in &a {
        if va == b[0] || va == b[1] || va == b[2] {
            cnt += 1;
        }
    }
    cnt
}

#[inline]
fn tri_centroid_normal_scale(pts: &[[f64; 3]; 3]) -> ([f64; 3], [f64; 3], f64) {
    let p0 = DVec3::from_array(pts[0]);
    let p1 = DVec3::from_array(pts[1]);
    let p2 = DVec3::from_array(pts[2]);
    let c = ((p0 + p1 + p2) / 3.0).to_array();
    let e0 = (p1 - p0).length();
    let e1 = (p2 - p1).length();
    let e2 = (p0 - p2).length();
    let min_e = e0.min(e1).min(e2);
    let n = (p1 - p0).cross(p2 - p0).normalize_or_zero().to_array();
    (c, n, min_e)
}

#[inline]
fn poly_min_edge_len(mesh: &HybridMesh, poly_idx: usize) -> f64 {
    let vs = mesh.poly_verts(poly_idx);
    let n = vs.len();
    if n < 2 {
        return 0.0;
    }
    let mut min_e = f64::INFINITY;
    for i in 0..n {
        let p0 = DVec3::from_array(mesh.positions[vs[i] as usize]);
        let p1 = DVec3::from_array(mesh.positions[vs[(i + 1) % n] as usize]);
        let d = (p1 - p0).length();
        if d < min_e {
            min_e = d;
        }
    }
    if min_e.is_finite() {
        min_e
    } else {
        0.0
    }
}

/// Candidate polygon/sub-triangle before outer-shell filtering.
struct CandidateFace {
    pts: SmallVec<[[f64; 3]; 4]>,
    uvs: Vec<SmallVec<[[f32; 2]; 4]>>,
    nrms: SmallVec<[[f32; 3]; 4]>,
    mat_id: i32,
    is_cut: bool,
    centroid: [f64; 3],
    normal: [f64; 3],
    min_edge: f64,
}

/// Clean a single debris chunk:
/// - Optionally resolves self-intersections and strips buried/shared internal faces
///   while preserving UVs, Material IDs, `is_cut_face`, and Custom Split Normals.
/// - Welds vertices within `merge_distance` using exact 27-neighbor spatial hashing.
pub fn clean_debris_shell(
    input: &HybridMesh,
    remove_internal_faces: bool,
    merge_distance: f64,
) -> HybridMesh {
    let num_uv_layers = input.num_uv_layers();
    if input.is_empty() {
        return HybridMesh::new(num_uv_layers);
    }

    let mut work = input.clone();
    work.ensure_loop_normals();

    // 1. Pre-weld vertices within `merge_distance` BEFORE self-intersection & outer-shell
    //    filtering so visually touching sub-meshes (e.g. 0.5 mm gap < 1 mm merge_distance)
    //    snap together first and their newly shared internal interface gets removed cleanly!
    if merge_distance > 0.0 {
        work.weld_vertices_exact(merge_distance);
        if work.is_empty() {
            return work;
        }
    }

    if !remove_internal_faces {
        return work;
    }

    // 2. Build Dipole BVH for both self-intersection broadphase and Fast Winding Number queries
    let base_geo = CachedMeshGeo::from_mesh(work);
    let mesh = &base_geo.mesh;
    let tris = &base_geo.tris;
    let bvh = &base_geo.bvh;

    if tris.is_empty() {
        return mesh.clone();
    }

    // 3. Self-intersection broadphase: find all overlapping triangle pairs (ti < tj)
    let mut raw_pairs: Vec<(u32, u32)> = Vec::new();
    bvh.query_bvh_pairs(bvh, PAIR_EPS, &mut raw_pairs);

    let hits: Vec<(u32, u32, TriTriHit)> = raw_pairs
        .par_iter()
        .filter_map(|&(ti, tj)| {
            if ti >= tj {
                return None;
            }
            let ta: TriRef = tris[ti as usize];
            let tb: TriRef = tris[tj as usize];
            if ta.poly_idx == tb.poly_idx {
                return None;
            }
            // Adjacent triangles sharing an edge cannot cross transversely; coplanar duplicates
            // are handled directly in Stage 5 below.
            if count_shared_verts(ta.v, tb.v) >= 2 {
                return None;
            }
            let a_pts = [
                mesh.positions[ta.v[0] as usize],
                mesh.positions[ta.v[1] as usize],
                mesh.positions[ta.v[2] as usize],
            ];
            let b_pts = [
                mesh.positions[tb.v[0] as usize],
                mesh.positions[tb.v[1] as usize],
                mesh.positions[tb.v[2] as usize],
            ];
            match tri_tri_intersect(a_pts, b_pts) {
                TriTriHit::None => None,
                other => Some((ti, tj, other)),
            }
        })
        .collect();

    // Group intersection segments per triangle
    let mut segs_per_tri: HashMap<u32, Vec<[[f64; 3]; 2]>> = HashMap::new();
    let mut touched_polys: HashSet<u32> = HashSet::new();

    for (ti, tj, hit) in hits {
        let poly_a = tris[ti as usize].poly_idx;
        let poly_b = tris[tj as usize].poly_idx;
        match hit {
            TriTriHit::Segment(seg) => {
                touched_polys.insert(poly_a);
                touched_polys.insert(poly_b);
                segs_per_tri.entry(ti).or_default().push(seg);
                segs_per_tri.entry(tj).or_default().push(seg);
            }
            TriTriHit::Coplanar {
                segs_on_a,
                segs_on_b,
            } => {
                if !segs_on_a.is_empty() {
                    touched_polys.insert(poly_a);
                    segs_per_tri.entry(ti).or_default().extend(segs_on_a);
                }
                if !segs_on_b.is_empty() {
                    touched_polys.insert(poly_b);
                    segs_per_tri.entry(tj).or_default().extend(segs_on_b);
                }
            }
            TriTriHit::None => {}
        }
    }

    // 4. Assemble candidate faces:
    //    - Untouched polygons remain exact original Quads/N-gons
    //    - Touched polygons are split via CDT (`split_triangle`) with exact UV & normal interpolation
    let mut candidates: Vec<CandidateFace> = Vec::with_capacity(mesh.num_polys() + segs_per_tri.len() * 2);

    for poly_idx in 0..mesh.num_polys() {
        if touched_polys.contains(&(poly_idx as u32)) {
            continue;
        }
        let range = mesh.poly_loop_range(poly_idx);
        if range.len() < 3 {
            continue;
        }
        let mut pts: SmallVec<[[f64; 3]; 4]> = SmallVec::with_capacity(range.len());
        let mut nrms: SmallVec<[[f32; 3]; 4]> = SmallVec::with_capacity(range.len());
        for li in range.clone() {
            pts.push(mesh.positions[mesh.loop_verts[li] as usize]);
            nrms.push(mesh.loop_normals[li]);
        }
        let mut uvs: Vec<SmallVec<[[f32; 2]; 4]>> = Vec::with_capacity(num_uv_layers);
        for layer in &mesh.uv_layers {
            uvs.push(SmallVec::from_slice(&layer[range.clone()]));
        }
        candidates.push(CandidateFace {
            pts,
            uvs,
            nrms,
            mat_id: mesh.mat_ids[poly_idx],
            is_cut: mesh.is_cut_face[poly_idx],
            centroid: mesh.poly_interior_point(poly_idx),
            normal: mesh.poly_normal(poly_idx),
            min_edge: poly_min_edge_len(mesh, poly_idx),
        });
    }

    if !touched_polys.is_empty() {
        let mut touched_sorted: Vec<u32> = touched_polys.into_iter().collect();
        touched_sorted.sort_unstable();
        let mut touched_tri_indices: Vec<usize> = Vec::with_capacity(touched_sorted.len() * 2);
        for &pi in &touched_sorted {
            let ts = base_geo.poly_tri_starts[pi as usize] as usize;
            let te = base_geo.poly_tri_starts[pi as usize + 1] as usize;
            for ti in ts..te {
                touched_tri_indices.push(ti);
            }
        }

        let split_faces: Vec<CandidateFace> = touched_tri_indices
            .par_iter()
            .flat_map(|&ti| {
                let t = tris[ti];
                let poly_idx = t.poly_idx as usize;
                let mat_id = mesh.mat_ids[poly_idx];
                let is_cut = mesh.is_cut_face[poly_idx];
                let tri_pts = [
                    mesh.positions[t.v[0] as usize],
                    mesh.positions[t.v[1] as usize],
                    mesh.positions[t.v[2] as usize],
                ];
                let mut tri_uvs = Vec::with_capacity(num_uv_layers);
                for layer in &mesh.uv_layers {
                    tri_uvs.push([
                        layer[t.l[0] as usize],
                        layer[t.l[1] as usize],
                        layer[t.l[2] as usize],
                    ]);
                }
                let tri_nrms = [
                    mesh.loop_normals[t.l[0] as usize],
                    mesh.loop_normals[t.l[1] as usize],
                    mesh.loop_normals[t.l[2] as usize],
                ];
                let segs = segs_per_tri
                    .get(&(ti as u32))
                    .map(|v| v.as_slice())
                    .unwrap_or(&[]);
                let sub_tris = split_triangle(tri_pts, &tri_uvs, tri_nrms, segs);
                let mut out = Vec::with_capacity(sub_tris.len());
                for st in sub_tris {
                    let (centroid, normal, min_edge) = tri_centroid_normal_scale(&st.pts);
                    let uvs_sv: Vec<SmallVec<[[f32; 2]; 4]>> =
                        st.uvs.iter().map(|u| SmallVec::from_slice(u)).collect();
                    out.push(CandidateFace {
                        pts: SmallVec::from_slice(&st.pts),
                        uvs: uvs_sv,
                        nrms: SmallVec::from_slice(&st.nrms),
                        mat_id,
                        is_cut,
                        centroid,
                        normal,
                        min_edge,
                    });
                }
                out
            })
            .collect();

        candidates.extend(split_faces);
    }

    // 5. Coplanar Duplicate & Opposite-Normal Touching Interface Cancellation
    let nc = candidates.len();
    let mut alive = vec![true; nc];
    {
        let inv_cell = 1.0 / COPLANAR_CENTROID_EPS;
        let eps_sq = COPLANAR_CENTROID_EPS * COPLANAR_CENTROID_EPS;
        let mut cell_map: HashMap<(i64, i64, i64), SmallVec<[usize; 4]>> =
            HashMap::with_capacity(nc);

        for i in 0..nc {
            if !alive[i] {
                continue;
            }
            let c = candidates[i].centroid;
            let ni = DVec3::from_array(candidates[i].normal);
            let gx = (c[0] * inv_cell).floor() as i64;
            let gy = (c[1] * inv_cell).floor() as i64;
            let gz = (c[2] * inv_cell).floor() as i64;

            let mut killed_self = false;
            'search: for dx in -1..=1 {
                for dy in -1..=1 {
                    for dz in -1..=1 {
                        if let Some(bucket) = cell_map.get(&(gx + dx, gy + dy, gz + dz)) {
                            for &j in bucket {
                                if !alive[j] {
                                    continue;
                                }
                                let cj = candidates[j].centroid;
                                let d0 = c[0] - cj[0];
                                let d1 = c[1] - cj[1];
                                let d2 = c[2] - cj[2];
                                if d0 * d0 + d1 * d1 + d2 * d2 > eps_sq {
                                    continue;
                                }
                                let nj = DVec3::from_array(candidates[j].normal);
                                let dot = ni.dot(nj);
                                if dot < -0.99 {
                                    // Opposite-facing coplanar touching faces -> cancel BOTH!
                                    alive[j] = false;
                                    alive[i] = false;
                                    killed_self = true;
                                    break 'search;
                                } else if dot > 0.99 {
                                    // Identical coplanar duplicate -> keep original face over cut cap
                                    if candidates[j].is_cut && !candidates[i].is_cut {
                                        alive[j] = false;
                                    } else {
                                        alive[i] = false;
                                        killed_self = true;
                                        break 'search;
                                    }
                                }
                            }
                        }
                    }
                }
            }
            if !killed_self {
                cell_map.entry((gx, gy, gz)).or_default().push(i);
            }
        }
    }

    // 6. Dual-Side Fast Winding Number Outer-Shell Filter (parallel)
    //    Discard iff BOTH `+normal` side (`wn_pos > 0.35`) AND `-normal` side (`wn_neg > 0.75`)
    //    are strictly inside solid geometry:
    //    - Exterior shell (1 solid):                wn_pos ≈ 0.0, wn_neg ≈ 1.0 -> KEPT
    //    - Exterior shell over 2 overlapping solids: wn_pos ≈ 0.0, wn_neg ≈ 2.0 -> KEPT
    //    - Hollow room inner wall:                  wn_pos ≈ 0.0, wn_neg ≈ 1.0 -> KEPT
    //    - Open single-sided sheet:                 wn_pos <= 0.0               -> KEPT
    //    - Single shared internal partition face:   wn_pos ≈ 0.5, wn_neg ≈ 1.5 -> DISCARDED
    //    - Buried overlapping sub-mesh face:        wn_pos ≈ 1.0, wn_neg ≈ 2.0 -> DISCARDED
    let keep_flags: Vec<bool> = (0..nc)
        .into_par_iter()
        .map(|i| {
            if !alive[i] {
                return false;
            }
            let f = &candidates[i];
            let n = DVec3::from_array(f.normal);
            if n.length_squared() < 0.25 {
                return false;
            }
            let c = DVec3::from_array(f.centroid);
            let eps_probe = (f.min_edge * 0.05).clamp(1e-5, 2e-3);

            let p1_pos = (c + n * eps_probe).to_array();
            let wn1_pos = bvh.fast_winding_number(p1_pos, &mesh.positions, tris);
            if wn1_pos <= POS_SOLID_WN_THRESHOLD {
                return true;
            }
            let p1_neg = (c - n * eps_probe).to_array();
            let wn1_neg = bvh.fast_winding_number(p1_neg, &mesh.positions, tris);
            if wn1_neg <= NEG_SOLID_WN_THRESHOLD {
                return true;
            }

            let eps2 = eps_probe * 0.25;
            let p2_pos = (c + n * eps2).to_array();
            let wn2_pos = bvh.fast_winding_number(p2_pos, &mesh.positions, tris);
            if wn2_pos <= POS_SOLID_WN_THRESHOLD {
                return true;
            }
            let p2_neg = (c - n * eps2).to_array();
            let wn2_neg = bvh.fast_winding_number(p2_neg, &mesh.positions, tris);
            wn2_neg <= NEG_SOLID_WN_THRESHOLD
        })
        .collect();

    // 7. Rebuild HybridMesh from kept outer-shell faces
    let mut result = HybridMesh::new(num_uv_layers);
    for (i, f) in candidates.into_iter().enumerate() {
        if !keep_flags[i] {
            continue;
        }
        result.push_poly_with_positions_and_normals(&f.pts, &f.uvs, &f.nrms, f.mat_id, f.is_cut);
    }

    // 8. Final exact 27-neighbor vertex weld at user-configured merge_distance
    let final_eps = if merge_distance > 0.0 {
        merge_distance
    } else {
        1e-6
    };
    result.weld_vertices_exact(final_eps);
    result
}

#[cfg(test)]
mod tests {
    use super::*;

    fn push_box(
        mesh: &mut HybridMesh,
        center: [f64; 3],
        half: [f64; 3],
        mat_id: i32,
        flip_inward: bool,
    ) {
        let [cx, cy, cz] = center;
        let [hx, hy, hz] = half;
        let v = [
            [cx - hx, cy - hy, cz - hz],
            [cx + hx, cy - hy, cz - hz],
            [cx + hx, cy + hy, cz - hz],
            [cx - hx, cy + hy, cz - hz],
            [cx - hx, cy - hy, cz + hz],
            [cx + hx, cy - hy, cz + hz],
            [cx + hx, cy + hy, cz + hz],
            [cx - hx, cy + hy, cz + hz],
        ];
        let faces: [[usize; 4]; 6] = [
            [4, 5, 6, 7], // +Z
            [0, 3, 2, 1], // -Z
            [0, 1, 5, 4], // -Y
            [2, 3, 7, 6], // +Y
            [3, 0, 4, 7], // -X
            [1, 2, 6, 5], // +X
        ];
        let uv: SmallVec<[[f32; 2]; 4]> =
            SmallVec::from_slice(&[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]);
        for f in faces {
            let pts = if flip_inward {
                [v[f[0]], v[f[3]], v[f[2]], v[f[1]]]
            } else {
                [v[f[0]], v[f[1]], v[f[2]], v[f[3]]]
            };
            mesh.push_poly_with_positions(&pts, &[uv.clone()], mat_id, false);
        }
    }

    #[test]
    fn test_overlapping_cubes_removes_buried_internal_faces() {
        // Two overlapping boxes that do NOT share any vertices:
        // Box A: [-1..1]^3, Box B: [0..2] x [-0.5..0.5] x [-0.5..0.5]
        let mut m = HybridMesh::new(1);
        push_box(&mut m, [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], 0, false);
        push_box(&mut m, [1.0, 0.0, 0.0], [1.0, 0.5, 0.5], 1, false);
        m.weld_vertices_exact(1e-6);

        let cleaned = clean_debris_shell(&m, true, 0.001);
        assert!(!cleaned.is_empty());

        // No polygon centroid should lie strictly inside Box A's interior (x < 0.99, |y| < 0.99, |z| < 0.99)
        // or strictly inside Box B's interior (0.01 < x < 1.99, |y| < 0.49, |z| < 0.49)
        for pi in 0..cleaned.num_polys() {
            let c = cleaned.poly_centroid(pi);
            let inside_a = c[0].abs() < 0.98 && c[1].abs() < 0.98 && c[2].abs() < 0.98;
            let inside_b =
                c[0] > 0.02 && c[0] < 1.98 && c[1].abs() < 0.48 && c[2].abs() < 0.48;
            assert!(
                !inside_a && !inside_b,
                "Internal buried face leaked at centroid {:?}",
                c
            );
        }

        // Both original materials (0 and 1) must still exist on the outer shell!
        assert!(cleaned.mat_ids.contains(&0), "Box A outer material lost");
        assert!(cleaned.mat_ids.contains(&1), "Box B outer material lost");
    }

    #[test]
    fn test_touching_cubes_shared_face_removed() {
        // Two cubes touching at x = 0: [-1..0] and [0..1]
        let mut m = HybridMesh::new(1);
        push_box(&mut m, [-0.5, 0.0, 0.0], [0.5, 0.5, 0.5], 0, false);
        push_box(&mut m, [0.5, 0.0, 0.0], [0.5, 0.5, 0.5], 0, false);

        let cleaned = clean_debris_shell(&m, true, 0.001);
        // No face should remain on the internal shared plane x == 0
        for pi in 0..cleaned.num_polys() {
            let c = cleaned.poly_centroid(pi);
            let n = cleaned.poly_normal(pi);
            let is_x_plane = c[0].abs() < 1e-3 && n[0].abs() > 0.9;
            assert!(
                !is_x_plane,
                "Shared internal face at x=0 was not removed (centroid={:?})",
                c
            );
        }
        assert_eq!(cleaned.num_polys(), 10, "Two touching cubes should leave 10 outer faces");
    }

    #[test]
    fn test_hollow_room_inner_walls_preserved() {
        // Outer shell [-2..2]^3 + inner hollow room [-1..1]^3 (inward normals)
        let mut m = HybridMesh::new(1);
        push_box(&mut m, [0.0, 0.0, 0.0], [2.0, 2.0, 2.0], 0, false);
        push_box(&mut m, [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], 1, true);
        m.weld_vertices_exact(1e-6);

        let cleaned = clean_debris_shell(&m, true, 0.001);
        let outer_cnt = cleaned.mat_ids.iter().filter(|&&id| id == 0).count();
        let inner_cnt = cleaned.mat_ids.iter().filter(|&&id| id == 1).count();
        assert_eq!(outer_cnt, 6, "All 6 outer faces must remain");
        assert_eq!(inner_cnt, 6, "All 6 hollow room inner walls must be preserved");
    }

    #[test]
    fn test_27_neighbor_weld_across_grid_boundary() {
        // Two triangles sharing an edge whose vertices straddle the 0.001 grid boundary
        // (0.0009999 vs 0.0010001 -> distance 2e-7) AND another pair 0.0007m apart (< 0.001m)
        let mut m = HybridMesh::new(1);
        let uv: SmallVec<[[f32; 2]; 4]> =
            SmallVec::from_slice(&[[0.0, 0.0], [1.0, 0.0], [0.5, 1.0]]);
        m.push_poly_with_positions(
            &[
                [0.0009999, 0.0, 0.0],
                [1.0, 0.0, 0.0],
                [0.5, 1.0, 0.0],
            ],
            &[uv.clone()],
            0,
            false,
        );
        m.push_poly_with_positions(
            &[
                [0.0010001, 0.0, 0.0],
                [0.5, 1.0, 0.0007],
                [-1.0, 0.0, 0.0],
            ],
            &[uv],
            0,
            false,
        );

        let cleaned = clean_debris_shell(&m, false, 0.001);
        // 6 raw verts -> 2 merged pairs -> exactly 4 unique verts!
        assert_eq!(
            cleaned.positions.len(),
            4,
            "Expected 4 merged vertices, got {}",
            cleaned.positions.len()
        );
    }
}
