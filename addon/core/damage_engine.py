"""Boolean evaluation engine for the Concrete Damage Tool.

Evaluates localized concrete cutters (procedural batches + interactive user stamps)
against the protected original backup mesh (`orig_obj`) and writes the live or
finalizable result into `target_obj`.

Primary path: FullDestruc Rust Boolean Engine (`rust_bridge.evaluate_target_with_cutters`),
which preserves original outer UVs, outer materials, and outer split normals while
stamping `fdt_orig = 1.0` on untouched faces and `0.0` + world-space `UVMap0` on
damaged faces.
Fallback path: Blender `MANIFOLD` / `EXACT` / `FLOAT` Boolean modifiers + `FDT_GN_MarkOrig`
and `FDT_GN_CutFaceUV`.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import bpy

from . import damage_concrete as dc
from . import damage_state as ds
from . import fracture_geonodes, geonodes, rust_bridge


@dataclass
class DamageEvalResult:
    ok: bool = False
    orig_tris: int = 0
    cur_tris: int = 0
    cutter_batches: int = 0
    stamp_count: int = 0
    solver_used: str = "NONE"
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


def _blender_boolean_eval(
    context,
    scene,
    orig_obj: bpy.types.Object,
    target_obj: bpy.types.Object,
    cutter_objs: list[bpy.types.Object],
    inner_mat: bpy.types.Material | None,
    uv_scale: float,
    solver: str,
) -> bool:
    """Evaluate sequential Blender Boolean Difference modifiers onto `target_obj`."""
    work_mesh = orig_obj.data.copy()
    work_obj = bpy.data.objects.new(f"_FDT_DmgWork_{orig_obj.name}", work_mesh)
    work_obj.matrix_world = target_obj.matrix_world.copy()
    scene.collection.objects.link(work_obj)

    temp_linked: list[bpy.types.Object] = []
    try:
        # Ensure all procedural cutters are linked to scene so Blender Boolean modifier sees them
        for c_obj in cutter_objs:
            if c_obj.name not in scene.collection.objects and not c_obj.users_collection:
                scene.collection.objects.link(c_obj)
                temp_linked.append(c_obj)

        # Mark original faces fdt_orig = 1.0 before booleans
        gn_mark = geonodes.ensure_mark_orig_group()
        m_orig = work_obj.modifiers.new(name="FDT_DmgMarkOrig", type="NODES")
        m_orig.node_group = gn_mark

        # Sequential Difference modifiers (non-overlapping batches + stamps)
        for idx, c_obj in enumerate(cutter_objs):
            mod = work_obj.modifiers.new(name=f"FDT_DmgBool_{idx:02d}", type="BOOLEAN")
            mod.operation = "DIFFERENCE"
            fracture_geonodes.apply_solver(mod, solver)
            mod.object = c_obj

        # Assign inner material & UVMap0 on newly created cut faces (fdt_orig < 0.5)
        if inner_mat is not None:
            if inner_mat.name not in [m.name for m in work_mesh.materials if m]:
                work_mesh.materials.append(inner_mat)
        gn_uv = geonodes.ensure_cut_face_uv_group()
        m_uv = work_obj.modifiers.new(name="FDT_DmgCutUV", type="NODES")
        m_uv.node_group = gn_uv
        if inner_mat is not None:
            geonodes.set_modifier_socket(m_uv, "Cut Material", inner_mat)
        geonodes.set_modifier_socket(m_uv, "UV Scale", float(uv_scale))

        depsgraph = context.evaluated_depsgraph_get()
        depsgraph.update()
        eval_obj = work_obj.evaluated_get(depsgraph)
        eval_mesh = bpy.data.meshes.new_from_object(
            eval_obj,
            preserve_all_data_layers=True,
            depsgraph=depsgraph,
        )
        if len(eval_mesh.polygons) == 0:
            bpy.data.meshes.remove(eval_mesh)
            return False

        old_mesh = target_obj.data
        old_name = old_mesh.name if old_mesh is not None else target_obj.name
        target_obj.data = eval_mesh
        if old_mesh is not None and old_mesh.users == 0:
            try:
                bpy.data.meshes.remove(old_mesh)
            except Exception:
                pass
        if old_name not in bpy.data.meshes:
            eval_mesh.name = old_name
        return True
    finally:
        for obj in temp_linked:
            try:
                scene.collection.objects.unlink(obj)
            except Exception:
                pass
        try:
            bpy.data.objects.remove(work_obj, do_unlink=True)
        except Exception:
            pass
        if work_mesh.users == 0:
            try:
                bpy.data.meshes.remove(work_mesh)
            except Exception:
                pass


def evaluate_damage_entry(
    context,
    scene,
    entry: dict,
    dmg_settings=None,
    *,
    is_live: bool = True,
) -> DamageEvalResult:
    """Re-evaluate concrete damage onto `entry`'s target mesh."""
    t0 = time.perf_counter()
    did = str(entry.get("did") or "")
    target_obj = ds.find_target_by_did(did)
    orig_obj = ds.find_backup_by_did(did)
    if target_obj is None or orig_obj is None:
        return DamageEvalResult(ok=False, message="Missing target or backup object")

    params = ds.normalize_params(entry.get("params"))
    orig_tris = ds.count_mesh_tris(orig_obj.data)
    entry["orig_tris"] = orig_tris

    # Keep backup world transform synced with live target object
    orig_obj.parent = None
    orig_obj.matrix_world = target_obj.matrix_world.copy()
    orig_obj.matrix_basis = target_obj.matrix_world.copy()

    eff_seed = int(params.get("seed", 0)) + int(entry.get("seed_offset", 0))
    inner_mat = resolve_inner_material(scene, dmg_settings, params)
    uv_scale = float(params["texel_per_meter"]) / max(float(params["texture_size"]), 1.0)

    proc_bms = dc.build_procedural_cutter_batches(orig_obj.data, params, eff_seed)
    stamps = ds.list_stamps_for_did(did)

    # Zero cutters: restore clean original mesh
    if not proc_bms and not stamps:
        for bm in proc_bms:
            bm.free()
        ds.restore_backup_to_object(target_obj, orig_obj)
        cur_tris = ds.count_mesh_tris(target_obj.data)
        entry["cur_tris"] = cur_tris
        return DamageEvalResult(
            ok=True,
            orig_tris=orig_tris,
            cur_tris=cur_tris,
            cutter_batches=0,
            stamp_count=0,
            solver_used="NONE",
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    temp_objs: list[bpy.types.Object] = []
    temp_meshes: list[bpy.types.Mesh] = []
    try:
        for idx, bm in enumerate(proc_bms):
            try:
                c_mesh = bpy.data.meshes.new(f"_FDT_DmgCut_{did}_{idx:02d}")
                bm.to_mesh(c_mesh)
                c_mesh.update()
            finally:
                bm.free()
            c_obj = bpy.data.objects.new(f"_FDT_DmgCut_{did}_{idx:02d}", c_mesh)
            c_obj.matrix_world = target_obj.matrix_world.copy()
            c_obj.matrix_basis = target_obj.matrix_world.copy()
            temp_meshes.append(c_mesh)
            temp_objs.append(c_obj)

        # Append user stamps AFTER procedural batches so Rust prefix cache preserves procedural cuts
        all_cutters: list[bpy.types.Object] = temp_objs + stamps

        solver_req = str(params.get("solver", "RUST") or "RUST").upper()
        ok = False
        solver_used = solver_req

        if solver_req == "RUST" and rust_bridge.is_available():
            depsgraph = context.evaluated_depsgraph_get()
            res_ok, _ = rust_bridge.evaluate_target_with_cutters(
                session_id=f"dmg_{did}",
                target_obj=orig_obj,
                cutter_objs=all_cutters,
                depsgraph=depsgraph,
                cut_material=inner_mat,
                uv_scale=uv_scale,
                res_obj=target_obj,
                piece_objs=[],
                is_live=is_live,
                force_write=True,
                include_edges=False,
                apply_custom_normals=True,
            )
            ok = bool(res_ok)
            solver_used = "RUST"
            if not ok:
                # Graceful fallback to Blender MANIFOLD if Rust encounters an edge case
                solver_used = "MANIFOLD"
                ok = _blender_boolean_eval(
                    context, scene, orig_obj, target_obj, all_cutters, inner_mat, uv_scale, solver_used
                )
        else:
            if solver_req == "RUST":
                solver_used = "MANIFOLD"
            ok = _blender_boolean_eval(
                context, scene, orig_obj, target_obj, all_cutters, inner_mat, uv_scale, solver_used
            )

        if not ok:
            ds.restore_backup_to_object(target_obj, orig_obj)

        cur_tris = ds.count_mesh_tris(target_obj.data)
        entry["cur_tris"] = cur_tris
        return DamageEvalResult(
            ok=ok,
            orig_tris=orig_tris,
            cur_tris=cur_tris,
            cutter_batches=len(temp_objs),
            stamp_count=len(stamps),
            solver_used=solver_used,
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )
    finally:
        for obj in temp_objs:
            try:
                bpy.data.objects.remove(obj, do_unlink=True)
            except Exception:
                pass
        for m in temp_meshes:
            try:
                if m.users == 0:
                    bpy.data.meshes.remove(m)
            except Exception:
                pass


def release_damage_rust_session(did: str) -> None:
    if did:
        rust_bridge.destroy_session(f"dmg_{did}")
