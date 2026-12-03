"""Batch steps S1–S6, S10 and FullDestruc's optional extras.

Ported from Red Panda ``RP_Batching_V2/steps``. Every step is a plain function
``step(context, props, state) -> StepResult`` (no per-step operator) so the
whole run stays inside one ``fdt.batch_run`` call = one undo step.

S7 Bake MLOD / Re-Bake and S8 EBT Export live in ``batch_bake.py``.
"""

from __future__ import annotations

import math
import os
import re
import time

import bmesh
import bpy
from mathutils import Matrix, Vector

from . import batch_integrations as integ
from . import cleanup, naming, zone_shield
from .batch_common import (
    COLLIDER_PREFIXES,
    BatchState,
    StepResult,
    apply_all_modifiers,
    clear_custom_normals,
    decimate_collapse_mesh,
    ensure_object_mode,
    find_layer_collection,
    flat_shade,
    get_base_name,
    get_bb_max_dim,
    get_lod_index,
    get_or_create_collection,
    is_alive,
    is_collider_name,
    lod_strip,
    purge_unused_data,
    select_only,
    smooth_by_angle,
    unique_object_name,
)

# ---------------------------------------------------------------------------
# Shared slot helper
# ---------------------------------------------------------------------------


def remove_unused_slots(obj) -> int:
    """Drop material slots no face uses (face indices are remapped)."""
    mesh = obj.data
    mats = list(mesh.materials)
    if not mats:
        return 0
    idx = [0] * len(mesh.polygons)
    if idx:
        mesh.polygons.foreach_get("material_index", idx)
    used = sorted({i for i in idx if 0 <= i < len(mats)})
    if len(used) == len(mats):
        return 0
    remap = {old: new for new, old in enumerate(used)}
    cleanup.rebuild_slots(mesh, [mats[i] for i in used], [remap.get(i, 0) for i in idx])
    return len(mats) - len(used)


# ---------------------------------------------------------------------------
# S1 Clean Scene
# ---------------------------------------------------------------------------


def step_clean_scene(context, props, state: BatchState) -> StepResult:
    p = props.clean_scene
    result = StepResult("s01", "Clean Scene")
    surviving, to_remove = [], []
    for obj in state.targets():
        try:
            if p.visible_all:
                obj.hide_set(False)
                obj.hide_viewport = False
            reason = ""
            if obj.type == "MESH":
                if len(obj.data.vertices) == 0 or len(obj.data.polygons) == 0:
                    reason = "Empty mesh (no vertices/polygons)"
                elif p.remove_small and get_bb_max_dim(obj) < p.min_size:
                    reason = f"Too small (< {p.min_size}m)"
                elif p.remove_empty and len(obj.data.vertices) == 0:
                    reason = "Empty mesh"
            if reason:
                to_remove.append(obj)
                result.add(obj.name, "SKIPPED", f"Removed: {reason}", can_continue=False)
                continue
            if p.clean_uv and obj.type == "MESH":
                uvs = obj.data.uv_layers
                while len(uvs) > p.uv_keep_count:
                    uvs.remove(uvs[len(uvs) - 1])
            surviving.append(obj)
            result.add(obj.name)
        except Exception as exc:
            result.add(obj.name, "FAILED", str(exc), can_continue=False)

    if to_remove:
        state.drop(to_remove)
        meshes = [o.data for o in to_remove if o.type == "MESH" and o.data]
        try:
            bpy.data.batch_remove(to_remove)
            orphans = [m for m in meshes if m.users == 0]
            if orphans:
                bpy.data.batch_remove(orphans)
        except Exception as exc:
            result.step_error = f"batch_remove failed: {exc}"

    if p.remove_unused_slots:
        for o in surviving:
            if is_alive(o) and o.type == "MESH":
                remove_unused_slots(o)
    if p.purge_data:
        purge_unused_data()
    return result


# ---------------------------------------------------------------------------
# S2 Fix Name
# ---------------------------------------------------------------------------


def build_fdst_name(obj_name: str, base_input: str, counter: int) -> str:
    clean = re.sub(r"\.\d+(?=_LOD\d+|[._ ]|$)", "", obj_name, flags=re.IGNORECASE)
    base = base_input if base_input else "Object"
    pre_tags = []
    if "FDST" in clean.upper():
        pre_tags.append("FDST")
    id_m = re.search(r"ID[-_]([a-zA-Z0-9#]+)", clean, re.IGNORECASE)
    if id_m:
        pre_tags.append(f"ID-{id_m.group(1)}")
    post_tags = []
    vis_m = re.search(r"VIS[-_]([^_\s]+)", clean, re.IGNORECASE)
    if vis_m:
        post_tags.append(f"VIS-{vis_m.group(1)}")
    lod_m = re.search(r"(LOD\d+)", clean, re.IGNORECASE)
    lod_part = lod_m.group(1) if lod_m else "LOD0"
    return "_".join([base] + pre_tags + post_tags + [f"dbr_{counter:02d}", lod_part])


def shorten_input_for_fdst(input_name: str, names: list[str]) -> str:
    """Shorten ``input_name`` at ``_`` until every resulting name is ≤ 50 chars."""
    shortened = input_name
    while True:
        longest = max((len(build_fdst_name(n, shortened, 1)) for n in names), default=0)
        if longest > 50 and "_" in shortened:
            shortened = shortened.rsplit("_", 1)[0]
        else:
            return shortened


def _fix_name_skip(obj, preset: str, shortened: str) -> bool:
    if not re.search(r"_LOD\d+$", obj.name, re.IGNORECASE):
        return False
    if preset == "FDST":
        intended = shortened if shortened else "Object"
        if not obj.name.startswith(intended) or "_dbr_" not in obj.name.lower():
            return False
    return True


def step_fix_name(context, props, state: BatchState) -> StepResult:
    p = props.fix_name
    preset = p.preset
    input_name = p.input_name.strip()
    result = StepResult("s02", "Fix Name")
    objects = sorted((o for o in state.surviving() if o.type == "MESH"), key=lambda o: o.name)
    shortened = shorten_input_for_fdst(input_name, [o.name for o in objects]) if preset == "FDST" else input_name

    taken: set[int] = set()
    if preset == "FDST":
        for obj in objects:
            if _fix_name_skip(obj, preset, shortened):
                m = re.search(r"_dbr_(\d+)", obj.name, re.IGNORECASE)
                if m:
                    taken.add(int(m.group(1)))

    targets: dict = {}
    next_i = 1
    for obj in objects:
        try:
            if _fix_name_skip(obj, preset, shortened):
                result.add(obj.name, "SKIPPED", "Already has correct format")
                continue
            if preset == "FDST":
                while next_i in taken:
                    next_i += 1
                new_name = build_fdst_name(obj.name, shortened, next_i)
                obj["RP_Full_Name"] = build_fdst_name(obj.name, input_name, next_i)
                taken.add(next_i)
            else:
                clean = re.sub(r"\.\d+$", "", obj.name)
                new_name = f"{clean}_LOD0"
                obj["RP_Full_Name"] = new_name
            next_i += 1
            targets[obj] = new_name
            result.add(obj.name, "SUCCESS", f"→ {new_name}")
        except Exception as exc:
            result.add(obj.name, "FAILED", str(exc))

    ts = int(time.time())
    for i, (obj, target) in enumerate(targets.items()):
        if obj.name != target:
            obj.name = f"RP_TEMP_{ts}_{i}"
    for obj, target in targets.items():
        if obj.name != target:
            obj.name = target
    return result


# ---------------------------------------------------------------------------
# S3 Fix Geometry
# ---------------------------------------------------------------------------


def step_fix_geometry(context, props, state: BatchState) -> StepResult:
    p = props.fix_geometry
    result = StepResult("s03", "Fix Geometry")
    objects = state.surviving()
    meshes = [o for o in objects if o.type == "MESH"]
    ensure_object_mode(context)

    if p.apply_transforms and objects:
        try:
            select_only(context, objects)
            with context.temp_override(selected_editable_objects=objects, selected_objects=objects,
                                       active_object=objects[0], object=objects[0]):
                bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
        except Exception as exc:
            result.step_error = f"Apply transforms failed: {exc}"
            return result

    for obj in meshes:
        try:
            bm = bmesh.new()
            try:
                bm.from_mesh(obj.data)
                if p.reveal_hidden:
                    for seq in (bm.faces, bm.edges, bm.verts):
                        for el in seq:
                            el.hide_set(False)
                if p.merge_by_distance:
                    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=p.merge_distance)
                if p.delete_loose:
                    lv = [v for v in bm.verts if not v.link_edges]
                    if lv:
                        bmesh.ops.delete(bm, geom=lv, context="VERTS")
                    le = [e for e in bm.edges if not e.link_faces]
                    if le:
                        bmesh.ops.delete(bm, geom=le, context="EDGES")
                if p.limited_dissolve:
                    bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(p.dissolve_angle),
                                             use_dissolve_boundaries=False, verts=bm.verts[:],
                                             edges=bm.edges[:], delimit={"UV"})
                if p.triangulate:
                    bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
                bm.to_mesh(obj.data)
                obj.data.update()
            finally:
                bm.free()
            if p.remove_vcol:
                while obj.data.color_attributes:
                    obj.data.color_attributes.remove(obj.data.color_attributes[0])
            result.add(obj.name)
        except Exception as exc:
            result.add(obj.name, "FAILED", str(exc), can_continue=False)

    targets = [o for o in meshes if is_alive(o)]
    if targets and (p.auto_smooth or p.weighted_normal):
        for obj in targets:
            try:
                if p.auto_smooth or p.reset_vectors:
                    clear_custom_normals(context, obj)
                if p.auto_smooth:
                    smooth_by_angle(obj, p.auto_smooth_angle)
                if p.weighted_normal:
                    mod = obj.modifiers.new(name="WeightedNormal", type="WEIGHTED_NORMAL")
                    mod.weight = 100
                    mod.keep_sharp = True
                    apply_all_modifiers(context, obj)  # applied immediately — nothing left in the stack
            except Exception as exc:
                for r in result.object_results:
                    if r.object_name == obj.name:
                        r.status, r.message = "WARNING", f"Smooth/WN warning: {exc}"
    if p.apply_modifiers:
        for obj in targets:
            try:
                apply_all_modifiers(context, obj)
            except Exception:
                pass
    return result


# ---------------------------------------------------------------------------
# S4 Generate Convex (Collider Maker port)
# ---------------------------------------------------------------------------


def _ucx_exists(base: str) -> bool:
    if f"UCX_{base}" in bpy.data.objects:
        return True
    pat = re.compile(rf"^UCX_[^_]+_{re.escape(base)}$")
    return any(pat.match(o.name) for o in bpy.data.objects)


def _eval_points(context, obj) -> list[Vector]:
    """Evaluated vertex positions with the object's rotation + scale baked in (location stays on the object)."""
    m3 = obj.matrix_world.to_3x3()
    dg = context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    mesh = ev.to_mesh()
    try:
        return [m3 @ v.co for v in mesh.vertices]
    finally:
        ev.to_mesh_clear()


def _hull(points) -> bmesh.types.BMesh:
    bm = bmesh.new()
    for co in points:
        bm.verts.new(co)
    bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=1e-6)
    if len(bm.verts) < 4:
        bm.free()
        raise RuntimeError("Not enough points to build a convex hull")
    res = bmesh.ops.convex_hull(bm, input=bm.verts[:], use_existing_faces=False)
    kill = {g for g in list(res["geom_interior"]) + list(res["geom_unused"]) if isinstance(g, bmesh.types.BMVert)}
    if kill:
        bmesh.ops.delete(bm, geom=list(kill), context="VERTS")
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    return bm


def _bm_points(bm) -> list[Vector]:
    return [v.co.copy() for v in bm.verts]


def _bm_dims(bm) -> Vector:
    if not bm.verts:
        return Vector((0.0, 0.0, 0.0))
    lo = Vector((min(v.co[i] for v in bm.verts) for i in range(3)))
    hi = Vector((max(v.co[i] for v in bm.verts) for i in range(3)))
    return hi - lo


def _collapse(context, bm, ratio: float) -> list[Vector]:
    """COLLAPSE Decimate on the hull (temporary object, depsgraph evaluated)."""
    mesh = bpy.data.meshes.new("__fdt_ucx_tmp")
    bm.to_mesh(mesh)
    tmp = bpy.data.objects.new("__fdt_ucx_tmp", mesh)
    context.scene.collection.objects.link(tmp)
    try:
        out = decimate_collapse_mesh(context, tmp, ratio)
        pts = [v.co.copy() for v in out.vertices]
        bpy.data.meshes.remove(out)
        return pts
    finally:
        bpy.data.objects.remove(tmp, do_unlink=True)
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)


def build_convex_points(context, obj, *, smart: bool, angle_deg: float, ratio: float) -> list[Vector]:
    """Collider Maker ``obj.create_convex`` pipeline (Smart / manual) on BMesh."""
    bm = _hull(_eval_points(context, obj))
    try:
        dim = _bm_dims(bm)
        max_dim = max(dim) if max(dim) > 0 else 0.01
        min_dim = min([d for d in dim if d > 0.0001], default=0.01)
        thickness = min_dim / max_dim
        if smart:
            if thickness < 0.05:
                angle_deg = 1.0
            elif thickness < 0.15:
                angle_deg = 5.0
            elif thickness < 0.4:
                angle_deg = 15.0
            else:
                angle_deg = 30.0
        angle = math.radians(angle_deg)
        bmesh.ops.dissolve_limit(bm, angle_limit=angle, use_dissolve_boundaries=False,
                                 verts=bm.verts[:], edges=bm.edges[:])
        if smart:
            diag = dim.length
            merge = diag * 0.05
            merge = min(merge, min_dim * (0.1 if thickness < 0.1 else 0.25))
            merge = max(0.0005, min(merge, 1.0))
            bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=merge)
            target = 24.0 if thickness < 0.1 else 12.0
            count = len(bm.verts)
            skip = thickness < 0.06 and count < 48
            if count > target and not skip:
                ratio = max(0.1, min(1.0, target / float(count)))
            else:
                ratio = 1.0
        pts = _bm_points(bm)
        if ratio < 1.0 and bm.faces:
            bmesh.ops.triangulate(bm, faces=bm.faces[:])
            pts = _collapse(context, bm, ratio) or pts
    finally:
        bm.free()
    bm = _hull(pts)
    try:
        bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(angle_deg), use_dissolve_boundaries=False,
                                 verts=bm.verts[:], edges=bm.edges[:])
        return _bm_points(bm)
    finally:
        bm.free()


def build_lod_convex_points(context, obj) -> list[Vector]:
    """Red Panda ``LOD_CONVEX``: hull → decimate (≥10 tris, ratio ≥ 0.1) → hull."""
    bm = _hull(_eval_points(context, obj))
    try:
        tris = sum(len(f.verts) - 2 for f in bm.faces)
        ratio = min(1.0, max(0.1, 10 / tris)) if tris > 0 else 1.0
        pts = _bm_points(bm)
        if ratio < 1.0:
            bmesh.ops.triangulate(bm, faces=bm.faces[:])
            pts = _collapse(context, bm, ratio) or pts
    finally:
        bm.free()
    return pts


def create_ucx_object(context, source, points, name: str) -> bpy.types.Object:
    bm = _hull(points)
    mesh = bpy.data.meshes.new(name)
    try:
        bm.to_mesh(mesh)
    finally:
        bm.free()
    ucx = bpy.data.objects.new(name, mesh)
    ucx.matrix_world = Matrix.Translation(source.matrix_world.to_translation())
    cols = [c for c in source.users_collection if not zone_shield.is_protected_collection(c)]
    for c in cols or [context.scene.collection]:
        c.objects.link(ucx)
    flat_shade(ucx)
    return ucx


def _add_com(context, ucx, base: str) -> bpy.types.Object:
    corners = [ucx.matrix_world @ Vector(c) for c in ucx.bound_box]
    center = sum(corners, Vector()) / 8.0
    com = bpy.data.objects.new(unique_object_name(f"COM_{base}"), None)
    com.empty_display_type = "PLAIN_AXES"
    com.location = center
    for c in ucx.users_collection:
        c.objects.link(com)
    return com


def _finish_collider(context, p, source, ucx, base: str, msgs: list[str]) -> None:
    if p.use_gamemat:
        ok, msg = integ.apply_gamemat(context, ucx, source.get("Pre-gamemat", p.gamemat))
        if not ok:
            msgs.append(msg)
    if p.use_layer_preset and p.layer_preset:
        integ.apply_layer_preset(context, ucx, p.layer_preset)
    if p.create_com:
        _add_com(context, ucx, base)


def _rp_convex(context, p, obj, base: str) -> tuple[str, str]:
    """Red Panda Collider Maker path (only when Red Panda is enabled)."""
    scene = context.scene
    cs = getattr(scene, "RP_collider_settings", None)
    if cs is not None:
        cs.add_gamemat = p.use_gamemat
        cs.add_custom_property = p.use_layer_preset
        cs.pg_add_com = p.create_com
    gm = obj.get("Pre-gamemat", p.gamemat)
    settings = getattr(scene, "rp_gamemat_settings", None)
    if p.use_gamemat and settings is not None:
        for i, item in enumerate(settings.files):
            if item.name == gm:
                settings.files_index = i
    if p.use_layer_preset and hasattr(scene, "layerpreset"):
        for i, item in enumerate(scene.layerpreset):
            if item.name == p.layer_preset:
                scene.layerpreset_index = i
    before = set(scene.objects)
    integ.rp_create_convex(context, obj, float(p.dissolve_angle), float(p.collapse_ratio), p.use_smart_mode)
    names = []
    for new_obj in set(scene.objects) - before:
        prefix = ""
        if new_obj.type == "MESH":
            prefix = "UCX_"
            usage = new_obj.get("usage") or new_obj.get("Usage")
            if usage:
                abbr = "".join(c for c in str(usage) if c.isupper()) or str(usage)[0].upper()
                prefix = f"UCX_{abbr}_"
            flat_shade(new_obj)
        elif new_obj.type == "EMPTY":
            prefix = "COM_"
        new_obj.name = unique_object_name(f"{prefix}{base}")
        names.append(new_obj.name)
    return "SUCCESS", ", ".join(names)


def step_gen_convex(context, props, state: BatchState) -> StepResult:
    p = props.gen_convex
    result = StepResult("s04", "Generate Convex")
    ensure_object_mode(context)
    objects = [o for o in state.surviving() if o.type == "MESH" and not is_collider_name(o.name)]
    use_rp = p.convex_mode == "SMART" and integ.collider_maker_available()
    for obj in objects:
        base = get_base_name(obj.name)
        try:
            if _ucx_exists(base):
                result.add(obj.name, "SKIPPED", "UCX already exists")
                continue
            if use_rp:
                status, msg = _rp_convex(context, p, obj, base)
                result.add(obj.name, status, msg)
                continue
            if p.convex_mode == "LOD_CONVEX":
                pts = build_lod_convex_points(context, obj)
            else:
                pts = build_convex_points(context, obj, smart=p.use_smart_mode,
                                          angle_deg=p.dissolve_angle, ratio=p.collapse_ratio)
            ucx = create_ucx_object(context, obj, pts, unique_object_name(f"UCX_{base}"))
            msgs: list[str] = []
            _finish_collider(context, p, obj, ucx, base, msgs)
            label = "LOD Convex" if p.convex_mode == "LOD_CONVEX" else "Convex"
            if msgs:
                result.add(obj.name, "WARNING", f"{label} → {ucx.name} · " + " · ".join(msgs))
            else:
                result.add(obj.name, "SUCCESS", f"{label} → {ucx.name}")
        except integ.IntegrationError as exc:
            result.add(obj.name, "FAILED", str(exc), can_continue=not exc.recoverable)
        except Exception as exc:
            result.add(obj.name, "FAILED", str(exc))
    if objects:
        select_only(context, [o for o in objects if is_alive(o)])
    return result


# ---------------------------------------------------------------------------
# S5 Generate LOD (Simplygon / PyMeshLab / Blender Decimate)
# ---------------------------------------------------------------------------


def collect_lod0(context, state: BatchState) -> list[bpy.types.Object]:
    survivors = state.surviving()
    bases = {get_base_name(o.name) for o in survivors}
    out, seen = [], set()
    for o in survivors + [o for o in context.scene.objects if o.type == "MESH"]:
        if o.as_pointer() in seen:
            continue
        if o not in survivors and (not bases or get_base_name(o.name) not in bases):
            continue
        if zone_shield.is_protected_object(o):
            continue
        seen.add(o.as_pointer())
        if o.type == "MESH" and get_lod_index(o.name) == 0 and not is_collider_name(o.name):
            out.append(o)
    return out


def lod_plan(src_faces: int, ratios: list[float], face_stop: int) -> tuple[str, list[float]]:
    """Red Panda face budget: ``COPY`` under the stop, else trim/adjust ratios."""
    if src_faces < face_stop:
        return "COPY", [1.0]
    eff = list(ratios)
    for i, r in enumerate(eff):
        if max(1, int(src_faces * r)) < face_stop:
            eff = eff[: i + 1]
            break
    if max(1, int(src_faces * eff[-1])) >= face_stop:
        eff[-1] = (face_stop - 1) / src_faces
    return "DECIMATE", eff


def _link_lod(context, new_obj, base: str, use_collections: bool) -> None:
    if use_collections:
        get_or_create_collection(context.scene, f"{base}_LODs").objects.link(new_obj)
    else:
        context.scene.collection.objects.link(new_obj)


def _rp_generate(context, p, obj, eff: list[float]) -> list[str]:
    """Run Red Panda ``RP_Generate_LOD`` synchronously for one object (Simplygon / PyMeshLab)."""
    lod_ops = integ.rp_import("RP_Generate_LOD.lod_operators")
    ls = context.scene.lod_settings
    attrs = {"lod_count": len(eff), "engine": p.engine, "sg_max_concurrent": p.sg_max_concurrent,
             "use_collections": p.use_collections, "lod_face_stop": p.lod_face_stop}
    for i, r in enumerate(eff[:4], start=1):
        attrs[f"lod{i}_ratio"] = min(0.99, max(0.01, r))
    orig = {}
    for k, v in attrs.items():
        if hasattr(ls, k):
            orig[k] = getattr(ls, k)
            try:
                setattr(ls, k, v)
            except Exception:
                pass
    try:
        lod_ops.generate_lods_for_objects(context, [obj])
    finally:
        for k, v in orig.items():
            try:
                setattr(ls, k, v)
            except Exception:
                pass
    base = lod_strip(obj.name)
    return [f"{base}_LOD{i}" for i in range(1, len(eff) + 1) if f"{base}_LOD{i}" in bpy.data.objects]


def generate_lods(context, p, obj, engine_note: list[str]) -> tuple[int, str]:
    """Create ``<base>_LOD1..n`` for one LOD0 object. Returns (created, engine)."""
    base = lod_strip(obj.name)
    ratios = [p.lod1_ratio, p.lod2_ratio, p.lod3_ratio, p.lod4_ratio][: p.lod_count]
    mode, eff = lod_plan(len(obj.data.polygons), ratios, p.lod_face_stop)
    meshes = []
    engine = "Decimate"
    if mode == "COPY":
        meshes = [obj.data.copy()]
        engine = "COPY"
    else:
        use_rp = False
        if p.engine == "SIMPLYGON":
            use_rp = integ.simplygon_sdk_available() and integ.rp_lod_available(context)
        elif p.engine == "PYMESHLAB":
            use_rp = integ.pymeshlab_available() and integ.rp_lod_available(context)
        if use_rp:
            names = _rp_generate(context, p, obj, eff)
            if names:
                return len(names), "Simplygon" if p.engine == "SIMPLYGON" else "PyMeshLab"
            engine_note.append(f"{p.engine} did not produce LODs — fell back to Blender Decimate")
        elif p.engine != "BLENDER":
            engine_note.append(f"{p.engine} not available — fell back to Blender Decimate")
        for r in eff:
            meshes.append(decimate_collapse_mesh(context, obj, r, triangulate_first=True))
    for lv, mesh in enumerate(meshes, start=1):
        name = f"{base}_LOD{lv}"
        mesh.name = name
        new_obj = bpy.data.objects.new(name, mesh)
        new_obj.matrix_world = obj.matrix_world.copy()
        _link_lod(context, new_obj, base, p.use_collections)
        smooth_by_angle(new_obj, 30.0)
    return len(meshes), engine


def step_generate_lod(context, props, state: BatchState) -> StepResult:
    p = props.simplygon
    result = StepResult("s05", "Generate LOD")
    lod0 = collect_lod0(context, state)
    if not lod0:
        hint = ", ".join(o.name for o in state.surviving()[:8]) or "none"
        result.step_error = (f"No object ending in _LOD0 found — skipping LOD generation (checked: {hint}) "
                              "enable S2 Fix Name first")
        return result
    for obj in lod0:
        base = lod_strip(obj.name)
        if f"{base}_LOD1" in bpy.data.objects:
            result.add(obj.name, "SKIPPED", "LOD1 already exists")
            continue
        notes: list[str] = []
        try:
            n, engine = generate_lods(context, p, obj, notes)
            msg = f"{n} LODs ({engine})"
            result.add(obj.name, "WARNING" if notes else "SUCCESS", " · ".join([msg] + notes))
        except Exception as exc:
            result.add(obj.name, "FAILED", str(exc))
    return result


# ---------------------------------------------------------------------------
# S6 Mesh Cleanup (+ Create Collections)
# ---------------------------------------------------------------------------

_PURGE_CUSTOM_PROPS = [
    "rbd", "rbdlab", "neighbour", "hops", "hop", "color_stack",
    "rp_gamemat", "pre-gamemat", "rp_collapse ratio", "rp_dissolve(deg)",
    "rp_fullname", "rp_full_name", "m3", "mm",
]


def delete_custom_props(obj) -> int:
    """Remove Red Panda / RBD leftovers (FullDestruc's own ``fdt_*`` props are kept)."""
    keys = [k for k in obj.keys()
            if k != "_RNA_UI" and not k.lower().startswith("fdt_")
            and any(p in k.lower() for p in _PURGE_CUSTOM_PROPS)]
    for k in keys:
        try:
            del obj[k]
        except Exception:
            pass
    return len(keys)


def find_related_objects(base_name: str, all_objs) -> list:
    related = []
    exact = [f"{p}{base_name}" for p in COLLIDER_PREFIXES]
    abbr = [re.compile(f"^{p}[^_]+_{re.escape(base_name)}($|[._])") for p in COLLIDER_PREFIXES]
    for o in all_objs:
        if zone_shield.is_protected_object(o):
            continue
        name = o.name
        if get_base_name(name) == base_name:
            related.append(o)
            continue
        if any(name == ep or name.startswith(f"{ep}_") or name.startswith(f"{ep}.") for ep in exact) \
                or any(pat.match(name) for pat in abbr):
            related.append(o)
    return related


def _handle_collection(context, props, leader, all_objs, created: list) -> None:
    ebt = props.ebt_export
    coll_name = get_base_name(leader.get("RP_Full_Name", leader.name))
    base = get_base_name(leader.name)
    folder = ebt.export_path
    if not folder:
        for c in leader.users_collection:
            path = c.get("Folder Path") or c.get("RP_Export")
            if path:
                folder = path
                break
    coll = bpy.data.collections.get(coll_name)
    if coll is None or zone_shield.is_protected_collection(coll):
        coll = bpy.data.collections.new(coll_name)
        context.scene.collection.children.link(coll)
    if folder:
        coll["Folder Path"] = folder
    coll["Exporter"] = "EBT Export"
    coll["RP_NonCompound"] = ebt.non_compound
    coll["ExportSceneHierarchy"] = ebt.export_scene_hierarchy
    for cand in find_related_objects(base, all_objs):
        if coll.name not in {c.name for c in cand.users_collection}:
            coll.objects.link(cand)
        for old in list(cand.users_collection):
            if old != coll and not zone_shield.is_protected_collection(old):
                try:
                    old.objects.unlink(cand)
                except Exception:
                    pass
    if coll not in created:
        created.append(coll)
    if "RP_Full_Name" in leader:
        del leader["RP_Full_Name"]


def step_mesh_cleanup(context, props, state: BatchState) -> StepResult:
    p = props.mesh_cleanup
    result = StepResult("s06", "Mesh Cleanup")
    seeds = state.surviving()
    if not seeds:
        return result
    all_objs = list(bpy.data.objects)
    groups: dict[str, list] = {}
    for seed in seeds:
        base = get_base_name(seed.name)
        if base not in groups:
            groups[base] = [o for o in find_related_objects(base, all_objs) if o.type == "MESH"]
    created: list = []
    processed: list = []
    done: set[int] = set()
    for base, meshes in groups.items():
        if not meshes:
            continue
        leader = next((m for m in meshes if m.name.endswith("_LOD0") or m.name == base), meshes[0])
        if p.create_collections:
            _handle_collection(context, props, leader, all_objs, created)
        for obj in meshes:
            if obj.as_pointer() in done:
                continue
            done.add(obj.as_pointer())
            try:
                if p.del_custom_prop:
                    delete_custom_props(obj)
                if p.remove_dup_mats:
                    cleanup.fix_duplicated_materials([obj])
                result.add(obj.name)
                processed.append(obj)
            except Exception as exc:
                result.add(obj.name, "WARNING", str(exc))
    for o in processed:
        if p.remove_vcol:
            while o.data.color_attributes:
                o.data.color_attributes.remove(o.data.color_attributes[0])
        if p.reset_vectors:
            clear_custom_normals(context, o)
        if p.smooth_by_angle and len(o.data.polygons):
            smooth_by_angle(o, p.smooth_angle)
        if p.remove_unused_slots:
            remove_unused_slots(o)
    if p.create_collections:
        for c in list(bpy.data.collections):
            if c.name.endswith("_LODs") and not c.objects and not c.children:
                try:
                    bpy.data.collections.remove(c)
                except Exception:
                    pass
        if created:
            lc = find_layer_collection(context.view_layer.layer_collection, created[-1])
            if lc is not None:
                context.view_layer.active_layer_collection = lc
        state.created_collections = created
    return result


# ---------------------------------------------------------------------------
# S10 Meta File
# ---------------------------------------------------------------------------

META_TAG = 'Tags "simplygon"'


def inject_tag(file_path: str, tag_line: str = META_TAG) -> bool:
    """Insert ``tag_line`` before the last closing brace; ``False`` if already there."""
    with open(file_path, "r", encoding="utf-8") as handle:
        lines = handle.readlines()
    if tag_line in "".join(lines):
        return False
    for i in range(len(lines) - 1, -1, -1):
        if "}" in lines[i]:
            lines.insert(i, f" {tag_line}\n")
            with open(file_path, "w", encoding="utf-8") as handle:
                handle.writelines(lines)
            return True
    return False


def export_paths(props, state: BatchState | None) -> set[str]:
    paths = set()
    if props.ebt_export.export_path.strip():
        paths.add(bpy.path.abspath(props.ebt_export.export_path.strip()))
    for coll in getattr(state, "created_collections", []) or []:
        try:
            p = coll.get("Folder Path") or coll.get("RP_Export")
        except ReferenceError:
            continue
        if p:
            paths.add(bpy.path.abspath(p))
    return paths


def step_meta_file(context, props, state: BatchState) -> StepResult:
    result = StepResult("s10", "Meta File")
    tag_active = props.meta_file.tag_simplygon or props.ebt_export.tag_simplygon or props.simplygon.enabled
    if not tag_active:
        result.warn("Tag is disabled — skipping this step")
        return result
    paths = export_paths(props, state)
    if not paths:
        result.warn("No Export Path to search for .xob.meta")
        return result
    found = tagged = 0
    for path in paths:
        if not os.path.isdir(path):
            continue
        for root, _dirs, files in os.walk(path):
            for f in files:
                if f.lower().endswith(".xob.meta"):
                    found += 1
                    try:
                        if inject_tag(os.path.join(root, f)):
                            tagged += 1
                    except Exception as exc:
                        result.add(f, "WARNING", str(exc))
    if not found:
        result.warn("No .xob.meta files found yet (Workbench may still be building) — S8 will keep tagging for another 60 seconds")
    else:
        result.add("__global__", "SUCCESS", f"Tagged {tagged} .xob.meta file(s)")
    return result


# ---------------------------------------------------------------------------
# FullDestruc extras (off by default)
# ---------------------------------------------------------------------------


def _svn_root(context) -> str:
    pkg = __package__.rsplit(".", 1)[0]
    addon = context.preferences.addons.get(pkg)
    prefs = getattr(addon, "preferences", None) if addon else None
    return str(getattr(prefs, "svn_texture_path", "") or "")


def step_fix_mat_slots(context, props, state: BatchState) -> StepResult:
    result = StepResult("x01", "Fix Mat Slots")
    rep = cleanup.fix_material_slots(state.surviving(), props.fix_mat_slots.fallback_material)
    result.add("__global__", "SUCCESS",
                f"Fixed {rep.meshes_fixed} mesh(es) · {rep.faces_fixed} face(s) · removed {rep.empty_slots_removed} empty slot(s)")
    return result


def step_find_texture(context, props, state: BatchState) -> StepResult:
    result = StepResult("x02", "Find Texture")
    root = _svn_root(context)
    if not root:
        result.warn("No SVN Texture Folder set in Preferences — skipping")
        return result
    rep = cleanup.relink_missing_textures(cleanup.collect_materials(state.surviving()), root)
    result.add("__global__", "SUCCESS", rep.summary())
    return result


def step_cleanup_checklist(context, props, state: BatchState) -> StepResult:
    result = StepResult("x03", "Cleanup Checklist")
    res = cleanup.run_checklist(state.surviving(), context.scene.fdt_cleanup)
    result.add("__global__", "SUCCESS", ", ".join(f"{k} {v}" for k, v in res.items()) or "No items enabled")
    return result


def step_validate_name(context, props, state: BatchState) -> StepResult:
    result = StepResult("x04", "Validate Name")
    rep = naming.run_validate(context, state.surviving(), context.scene.fdt_naming)
    state.add_targets([bpy.data.objects[n] for n in rep.merged if n in bpy.data.objects])
    result.add("__global__", "SUCCESS", " · ".join(rep.lines()))
    return result
