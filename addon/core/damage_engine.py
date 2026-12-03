"""Evaluation engine for the Concrete Damage Tool (v2.0 Direct Noise Fracture).

Evaluates direct noise-driven edge/corner fracture, Voronoi concrete surface peels,
and edge-rooted crack strips onto a copy of the protected original backup mesh
(`orig_obj`), preserving outer UVs, outer materials, and non-concrete geometry.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import bpy
from mathutils import Vector

from . import damage_concrete as dc
from . import damage_state as ds


@dataclass
class DamageEvalResult:
    ok: bool = False
    orig_tris: int = 0
    cur_tris: int = 0
    cutter_batches: int = 0
    stamp_count: int = 0
    solver_used: str = "DIRECT"
    elapsed_ms: float = 0.0
    message: str = ""


def resolve_inner_material(scene, dmg_settings=None, params: dict | None = None) -> bpy.types.Material | None:
    """Resolve inner concrete material from Damage settings -> entry params -> Apple Bite cut_material."""
    if dmg_settings is not None:
        mat = getattr(dmg_settings, "inner_material", None)
        if mat is not None:
            return mat
    if params:
        mat_name = str(params.get("inner_material", "") or "")
        if mat_name:
            mat = bpy.data.materials.get(mat_name)
            if mat is not None:
                return mat
    fdt_settings = getattr(scene, "fdt_settings", None)
    if fdt_settings is not None:
        return getattr(fdt_settings, "cut_material", None)
    return None


def resolve_target_material(scene, dmg_settings=None, params: dict | None = None) -> bpy.types.Material | None:
    """Resolve optional concrete Target Material filter (None = affect all materials)."""
    if dmg_settings is not None:
        mat = getattr(dmg_settings, "target_material", None)
        if mat is not None:
            return mat
    if params:
        mat_name = str(params.get("target_material", "") or "")
        if mat_name:
            return bpy.data.materials.get(mat_name)
    return None


def _collect_local_stamps(target_obj: bpy.types.Object, did: str) -> list[dict]:
    """Transform viewport Stamp objects into `target_obj` local coordinates."""
    inv_mw = target_obj.matrix_world.inverted_safe()
    inv_rot = inv_mw.to_3x3()
    stamps_out: list[dict] = []
    for st_obj in ds.list_stamps_for_did(did):
        st_mw = st_obj.matrix_world
        local_pos = inv_mw @ st_mw.translation
        world_z = (st_mw.to_3x3() @ Vector((0.0, 0.0, 1.0)))
        world_x = (st_mw.to_3x3() @ Vector((1.0, 0.0, 0.0)))
        local_normal = (inv_rot @ world_z)
        if local_normal.length_squared < 1e-8:
            local_normal = Vector((0.0, 0.0, 1.0))
        else:
            local_normal.normalize()
        local_x = (inv_rot @ world_x)
        if local_x.length_squared < 1e-8:
            local_x = Vector((1.0, 0.0, 0.0))
        else:
            local_x.normalize()

        # Estimate radius & depth from mesh bounding box * object scale
        bb = [Vector(c) for c in getattr(st_obj, "bound_box", ())]
        if bb:
            xs = [abs(p.x) * st_obj.scale.x for p in bb]
            ys = [abs(p.y) * st_obj.scale.y for p in bb]
            zs = [abs(p.z) * st_obj.scale.z for p in bb]
            rad = max(0.015, max(max(xs), max(ys)))
            dep = max(0.005, max(zs))
        else:
            rad = 0.10
            dep = 0.03

        stamps_out.append(
            {
                "type": str(st_obj.get(ds.STAMP_TYPE_PROP, "CRATER") or "CRATER").upper(),
                "local_pos": local_pos,
                "local_normal": local_normal,
                "local_x": local_x,
                "radius": rad,
                "depth": dep,
                "seed": int(st_obj.get(ds.STAMP_SEED_PROP, 0)),
            }
        )
    return stamps_out


def evaluate_damage_entry(
    context,
    scene,
    entry: dict,
    dmg_settings=None,
    *,
    is_live: bool = True,
) -> DamageEvalResult:
    """Evaluate Direct Noise-Driven Concrete Fracture onto `entry`'s target mesh."""
    t0 = time.perf_counter()
    did = str(entry.get("did") or "")
    target_obj = ds.find_target_by_did(did)
    orig_obj = ds.find_backup_by_did(did)
    if target_obj is None or orig_obj is None:
        return DamageEvalResult(ok=False, message="Missing target or backup object")

    params = ds.normalize_params(entry.get("params"))
    orig_mesh: bpy.types.Mesh = orig_obj.data
    orig_tris = ds.count_mesh_tris(orig_mesh)
    entry["orig_tris"] = orig_tris

    orig_obj.parent = None
    orig_obj.matrix_world = target_obj.matrix_world.copy()
    orig_obj.matrix_basis = target_obj.matrix_world.copy()

    eff_seed = int(params.get("seed", 0)) + int(entry.get("seed_offset", 0))
    inner_mat = resolve_inner_material(scene, dmg_settings, params)
    target_mat = resolve_target_material(scene, dmg_settings, params)
    local_stamps = _collect_local_stamps(target_obj, did)

    desired_mats: list[bpy.types.Material | None] = [orig_mesh.materials[i] for i in range(len(orig_mesh.materials))]
    inner_mat_idx = -1
    if inner_mat is not None:
        if inner_mat in desired_mats:
            inner_mat_idx = desired_mats.index(inner_mat)
        else:
            inner_mat_idx = len(desired_mats)
            desired_mats.append(inner_mat)

    use_rockcut = params.get("solver") == "ROCKCUT"
    if use_rockcut:
        from . import damage_rockcut as drc

        try:
            ok = drc.apply_rockcut_damage(
                context,
                target_obj,
                orig_obj,
                params,
                eff_seed,
                inner_mat,
                target_mat=target_mat,
                stamps=local_stamps,
            )
        except Exception as exc:  # fall back to Direct Noise on any boolean failure
            print(f"[FDT] Rock-Cut failed ({exc}); falling back to Direct Noise")
            ok = False
        if ok:
            cur_tris = ds.count_mesh_tris(target_obj.data)
            entry["cur_tris"] = cur_tris
            return DamageEvalResult(
                ok=True,
                orig_tris=orig_tris,
                cur_tris=cur_tris,
                stamp_count=len(local_stamps),
                solver_used="ROCKCUT",
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )

    out_mesh = dc.apply_direct_concrete_damage(
        orig_mesh,
        target_obj.matrix_world,
        params,
        eff_seed,
        inner_mat_idx=inner_mat_idx,
        target_mat=target_mat,
        materials=desired_mats,
        stamps=local_stamps,
    )

    if len(out_mesh.polygons) == 0:
        bpy.data.meshes.remove(out_mesh)
        ds.restore_backup_to_object(target_obj, orig_obj)
        cur_tris = ds.count_mesh_tris(target_obj.data)
        entry["cur_tris"] = cur_tris
        return DamageEvalResult(
            ok=False,
            orig_tris=orig_tris,
            cur_tris=cur_tris,
            stamp_count=len(local_stamps),
            solver_used="DIRECT",
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            message="Empty result mesh; restored backup",
        )

    old_mesh = target_obj.data
    old_name = old_mesh.name if old_mesh is not None else target_obj.name
    target_obj.data = out_mesh
    if old_mesh is not None and old_mesh.users == 0:
        try:
            bpy.data.meshes.remove(old_mesh)
        except Exception:
            pass
    if old_name not in bpy.data.meshes:
        out_mesh.name = old_name

    cur_tris = ds.count_mesh_tris(target_obj.data)
    entry["cur_tris"] = cur_tris
    return DamageEvalResult(
        ok=True,
        orig_tris=orig_tris,
        cur_tris=cur_tris,
        cutter_batches=0,
        stamp_count=len(local_stamps),
        solver_used="DIRECT",
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
    )


def release_damage_rust_session(did: str) -> None:
    """No-op compatibility stub (Direct Noise Fracture uses no persistent Rust session)."""
    return None
