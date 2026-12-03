"""Batch S7 Bake MLOD, Re-Bake and S8 EBT Export.

Ported from Red Panda ``steps/s07_bake_mlod.py``, ``steps/s07_rebake.py``,
``utils/uv_mlod.py``, ``steps/s08_ebt_export.py`` and ``integrations/ebt_wrapper.py``.

* The Cycles bake, UV unwrap, image save and BCR merge are self-contained.
  Red Panda merged Diffuse + Roughness with its own ``Module_TiffFile``; here the
  merge writes an RGBA TIFF (RGB = BaseColor, A = Roughness) through Blender's
  image API, so it works without Red Panda.
* Creating / registering the Enfusion material needs EnfusionBlenderTools and a
  connected Workbench — otherwise the step reports a WARNING and keeps the plain
  Blender ``*_mlod`` material.
* Re-Bake runs synchronously (no modal, no deferred timers); RE_MAKE uses Red
  Panda's LOD engines when they are available, Blender Decimate otherwise.
* EBT Export needs EnfusionBlenderTools. With Red Panda enabled it goes through
  Red Panda's collection exporter (same as Red Panda); otherwise it calls
  ``ebt.export_fbx`` directly per collection.
"""

from __future__ import annotations

import contextlib
import math
import os
import re
import time
from collections import defaultdict

import bmesh
import bpy

from . import batch_integrations as integ
from . import zone_shield
from .batch_common import (
    BatchState,
    ObjectResult,
    StepResult,
    decimate_collapse_mesh,
    ensure_object_mode,
    find_layer_collection,
    get_base_name,
    select_only,
)
from .batch_steps import META_TAG, export_paths, inject_tag

MLOD_UV_NAME = "MLOD_UV"
MLOD_UV_INDEX = 2
SOURCE_BAKE_COLL = "Source Bake"
_ROTATE_METHOD = "AXIS_ALIGNED"

# ---------------------------------------------------------------------------
# UV (utils/uv_mlod.py)
# ---------------------------------------------------------------------------


def ensure_mlod_uv_layer(obj) -> None:
    mesh = obj.data
    while len(mesh.uv_layers) < MLOD_UV_INDEX + 1:
        mesh.uv_layers.new()
    mesh.uv_layers[MLOD_UV_INDEX].name = MLOD_UV_NAME
    mesh.uv_layers.active_index = MLOD_UV_INDEX
    if hasattr(mesh.uv_layers, "active_render_index"):
        mesh.uv_layers.active_render_index = MLOD_UV_INDEX


def unwrap_mlod_uv_targets(context, targets, uv_margin: float) -> None:
    """Smart UV Project all MLOD targets together, average scale, pack to fill 0..1."""
    valid = [o for o in targets if o is not None and o.type == "MESH"]
    if not valid:
        return
    ensure_object_mode(context)
    select_only(context, valid)
    for obj in valid:
        ensure_mlod_uv_layer(obj)
    with contextlib.suppress(Exception):
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    context.view_layer.objects.active = valid[0]
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        bpy.ops.mesh.select_all(action="SELECT")
        with contextlib.suppress(Exception):
            bpy.ops.uv.select_all(action="SELECT")
        try:
            bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=uv_margin,
                                     correct_aspect=True, scale_to_bounds=False, rotate_method=_ROTATE_METHOD)
        except Exception:
            with contextlib.suppress(Exception):
                bpy.ops.uv.smart_project(island_margin=uv_margin)
        with contextlib.suppress(Exception):
            bpy.ops.uv.average_islands_scale()
        try:
            bpy.ops.uv.pack_islands(rotate=True, rotate_method=_ROTATE_METHOD, scale=True, margin=uv_margin)
        except Exception:
            with contextlib.suppress(Exception):
                bpy.ops.uv.pack_islands()
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")


# ---------------------------------------------------------------------------
# Targets / names
# ---------------------------------------------------------------------------


def last_lod_targets(context, scope_bases: set[str] | None) -> list[bpy.types.Object]:
    """Last LOD of every base name (sorted by name, like Red Panda)."""
    sets: dict[str, list] = defaultdict(list)
    for o in context.view_layer.objects:
        if o.type != "MESH" or "_LOD" not in o.name.upper() or zone_shield.is_protected_object(o):
            continue
        base = get_base_name(o.name)
        if scope_bases is None or base in scope_bases:
            sets[base].append(o)
    out = []
    for objs in sets.values():
        objs.sort(key=lambda o: o.name)
        out.append(objs[-1])
    return out


def mlod_names(props, main_obj) -> tuple[str, str]:
    """(texture base, material name) — ``<Input|Custom><suffix><_tag>_mlod``."""
    bake = props.bake_mlod
    clean = re.sub(r"(_LOD\d+|_ID\w+|_VIS\w+)", "", main_obj.name, flags=re.IGNORECASE)
    clean = re.sub(r"\.\d+$", "", clean)
    tag = f"_{bake.tag_name.strip()}" if bake.use_tag_name and bake.tag_name.strip() else ""
    if bake.use_custom_name and bake.custom_name.strip():
        custom = bake.custom_name.strip()
        base = custom[:-5] if custom.lower().endswith("_mlod") else custom
        name = f"{base}{tag}_mlod"
    else:
        base = props.fix_name.input_name.strip() or clean
        name = f"{base}{bake.name_suffix or ''}{tag}_mlod"
    return name, name


def get_source_bake_objects() -> list[bpy.types.Object]:
    coll = bpy.data.collections.get(SOURCE_BAKE_COLL)
    if coll is None:
        return []
    return [o for o in coll.objects if o.name.startswith("_SB_")]


# ---------------------------------------------------------------------------
# Images
# ---------------------------------------------------------------------------


def _bake_node(mat, img, label: str):
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    nd = next((n for n in nodes if n.type == "TEX_IMAGE" and (n.image == img or n.label == label)), None)
    if nd is None:
        nd = nodes.new("ShaderNodeTexImage")
        nd.label = label
    nd.image = img
    return nd


def _activate_bake_node(obj, img, label: str) -> None:
    for slot in obj.material_slots:
        mat = slot.material
        if mat is None or not mat.use_nodes:
            continue
        nodes = mat.node_tree.nodes
        for nd in nodes:
            nd.select = False
        target = next((n for n in nodes if n.type == "TEX_IMAGE" and (n.image == img or n.label == label)), None)
        if target is not None:
            target.select = True
            nodes.active = target


def save_tiff(img, path: str) -> None:
    img.filepath_raw = path
    img.file_format = "TIFF"
    img.save()


def merge_bcr(diff_img, rough_img, path: str, name: str) -> bpy.types.Image:
    """RGBA TIFF: RGB = BaseColor, A = Roughness (Red Panda's BCR layout)."""
    import numpy as np

    w, h = diff_img.size
    rgba = np.empty(w * h * 4, dtype=np.float32)
    diff_img.pixels.foreach_get(rgba)
    rough = np.empty(rough_img.size[0] * rough_img.size[1] * 4, dtype=np.float32)
    rough_img.pixels.foreach_get(rough)
    if rough_img.size[:] == diff_img.size[:]:
        rgba[3::4] = rough[0::4]
    old = bpy.data.images.get(name)
    if old is not None:
        bpy.data.images.remove(old)
    out = bpy.data.images.new(name, width=w, height=h, alpha=True)
    out.alpha_mode = "STRAIGHT"
    out.pixels.foreach_set(rgba)
    out.update()
    save_tiff(out, path)
    with contextlib.suppress(Exception):
        out.pack()
    return out


# ---------------------------------------------------------------------------
# EBT material (S7 register)
# ---------------------------------------------------------------------------


def _find_bcr_node(mat):
    groups = [n for n in mat.node_tree.nodes if n.type == "GROUP" and n.node_tree]
    for g in groups:
        for n in g.node_tree.nodes:
            if n.type == "TEX_IMAGE" and (n.label == "BCR Map" or n.name == "BCRMap"):
                return n
    for g in groups:
        for n in g.node_tree.nodes:
            if n.type == "TEX_IMAGE" and ("bcr" in n.label.lower() or "bcr" in n.name.lower()):
                return n
    if groups:
        return next((n for n in groups[0].node_tree.nodes if n.type == "TEX_IMAGE"), None)
    return None


def _remove_output_outside_group(mat) -> None:
    if mat and mat.use_nodes and mat.node_tree:
        for n in [n for n in mat.node_tree.nodes if n.type == "OUTPUT_MATERIAL"]:
            mat.node_tree.nodes.remove(n)


def _register_enfusion_material(context, props, mat, final_img, bake_path, targets, result) -> None:
    import pathlib

    if not integ.ebt_available():
        result.warn("EnfusionBlenderTools not available — skipping Enfusion Material creation/registration")
        return
    if not integ.ebt_workbench_connected():
        result.warn("Workbench not connected — skipping EBT material registration")
        return
    abs_path = bpy.path.abspath(bake_path.strip()) if bake_path else ""
    if not abs_path:
        result.warn("No Bake Path — skipping Enfusion Material registration")
        return
    emat_path = pathlib.Path(abs_path) / "data" / f"{mat.name}.emat"
    io_mod = "EnfusionBlenderTools.core.materials.material_io"
    try:
        existed = emat_path.exists()
        if existed:
            integ.ebt_call(io_mod, "load_workbench_material_from_path", emat_path, mat)
        else:
            integ.ebt_call(io_mod, "create_new_material", mat, "MatPBRBasic")
            _remove_output_outside_group(mat)
        if final_img is not None and mat.use_nodes:
            node = _find_bcr_node(mat)
            if node is not None:
                node.image = final_img
                node.mute = False
            else:
                result.warn("BCR Map node not found in any GROUP — texture not assigned")
        with contextlib.suppress(Exception):
            from EnfusionBlenderTools.core.materials.ebt_material import EBTMaterial  # type: ignore

            acc = EBTMaterial.create_from_material(mat)
            for slot_name, value in (("MetalnessScale", 0.0), ("AlphaMul", 1.0), ("UVTransform", [1.0, 1.0, 0.0, 0.0])):
                slot = acc.get_slot_by_name(slot_name)
                if slot:
                    acc.set_value(slot, value)
        if existed:
            integ.ebt_call(io_mod, "update_workbench_material", mat)
        else:
            integ.ebt_call(io_mod, "create_workbench_material", emat_path, mat, True)
        if props.bake_mlod.step_update_blender_mat and integ.ebt_update_material_callable():
            for obj in targets:
                if any(s.material == mat for s in obj.material_slots):
                    with contextlib.suppress(Exception):
                        with context.temp_override(active_object=obj, object=obj):
                            bpy.ops.ebt.update_blender_material()
                    break
        _remove_output_outside_group(mat)
    except integ.IntegrationError as exc:
        result.warn(f"Register mat: {exc}")


# ---------------------------------------------------------------------------
# S7 Bake MLOD
# ---------------------------------------------------------------------------


def _strip_to_mlod_uv(obj) -> None:
    keep = obj.data.uv_layers.get(MLOD_UV_NAME)
    if keep is None:
        return
    for name in [ul.name for ul in obj.data.uv_layers if ul.name != MLOD_UV_NAME]:
        ul = obj.data.uv_layers.get(name)
        if ul is not None:
            obj.data.uv_layers.remove(ul)
    obj.data.uv_layers[0].name = "UVMap0"
    while obj.data.color_attributes:
        obj.data.color_attributes.remove(obj.data.color_attributes[0])


def _move_to_source_bake(context, objects, joined_name: str) -> None:
    coll = bpy.data.collections.get(SOURCE_BAKE_COLL)
    if coll is None:
        coll = bpy.data.collections.new(SOURCE_BAKE_COLL)
        context.scene.collection.children.link(coll)
    lc = find_layer_collection(context.view_layer.layer_collection, coll)
    if lc is not None:
        lc.exclude = False
    dups = []
    for obj in objects:
        dup = obj.copy()
        dup.data = obj.data.copy()
        dup.name = f"_SB_{joined_name}"
        vg = dup.vertex_groups.new(name=obj.name[:63])
        vg.add([v.index for v in dup.data.vertices], 1.0, "REPLACE")
        coll.objects.link(dup)
        dups.append(dup)
    joined = dups[0]
    if len(dups) > 1:
        with context.temp_override(active_object=joined, object=joined, selected_objects=dups,
                                   selected_editable_objects=dups):
            bpy.ops.object.join()
    joined.hide_set(True)
    joined.hide_render = True
    joined.vertex_groups.new(name="_source_bake_marker")


def bake_mlod(context, props, state: BatchState | None, *, use_source_bake: bool = False) -> StepResult:
    p = props.bake_mlod
    result = StepResult("s07", "Bake MLOD")
    bake_path = integ.bake_output_path(props)
    ensure_object_mode(context)

    source_lc = None
    lc_state = None
    vis_backup: dict = {}
    if use_source_bake:
        targets = get_source_bake_objects()
        if not targets:
            result.step_error = "No Source Bake found — run S7 at least once first"
            return result
        coll = bpy.data.collections.get(SOURCE_BAKE_COLL)
        source_lc = find_layer_collection(context.view_layer.layer_collection, coll) if coll else None
        if source_lc is not None:
            lc_state = (source_lc.exclude, source_lc.hide_viewport, source_lc.collection.hide_render)
            source_lc.exclude = False
            source_lc.hide_viewport = False
            source_lc.collection.hide_render = False
    else:
        bases = {get_base_name(n) for n in state.get_surviving_objects()} if state else None
        targets = last_lod_targets(context, bases)
    if not targets:
        result.step_error = "No objects with a _LOD found for Bake MLOD"
        return result

    tex_base, mat_name = mlod_names(props, targets[0])
    tex_diff, tex_rough = f"{tex_base}_BaseColor", f"{tex_base}_Roughness"
    prev_engine = context.scene.render.engine
    context.scene.render.engine = "CYCLES"
    try:
        for obj in targets:
            vis_backup[obj] = (obj.hide_viewport, obj.hide_get(), obj.hide_render)
            obj.hide_viewport = False
            obj.hide_set(False)
            obj.hide_render = False
        select_only(context, targets)

        if p.step_uv_create:
            for obj in targets:
                ensure_mlod_uv_layer(obj)
        if p.step_uv_unwrap:
            unwrap_mlod_uv_targets(context, targets, p.uv_margin)

        img_diff = img_rough = None
        if p.step_image_setup:
            for n in (tex_diff, tex_rough):
                if n in bpy.data.images:
                    bpy.data.images.remove(bpy.data.images[n])
            img_diff = bpy.data.images.new(tex_diff, width=p.resolution, height=p.resolution, alpha=True)
            img_diff.generated_color = (0.5, 0.5, 0.5, 1.0)
            img_rough = bpy.data.images.new(tex_rough, width=p.resolution, height=p.resolution, alpha=False)
            img_rough.colorspace_settings.name = "Non-Color"
            img_rough.generated_color = (0.5, 0.5, 0.5, 1.0)
            for obj in targets:
                for slot in obj.material_slots:
                    if slot.material:
                        _bake_node(slot.material, img_diff, "BAKE_DIFF")
                        _bake_node(slot.material, img_rough, "BAKE_ROUGH")

        if p.step_bake:
            img_diff = img_diff or bpy.data.images.get(tex_diff) or bpy.data.images.new(
                tex_diff, width=p.resolution, height=p.resolution)
            if img_rough is None:
                img_rough = bpy.data.images.get(tex_rough) or bpy.data.images.new(
                    tex_rough, width=p.resolution, height=p.resolution, alpha=False)
                img_rough.colorspace_settings.name = "Non-Color"
            dups = []
            for obj in targets:
                dup = obj.copy()
                dup.data = obj.data.copy()
                context.scene.collection.objects.link(dup)
                dup.hide_viewport = False
                dup.hide_render = False
                dup.hide_set(False)
                dups.append(dup)
            joined = dups[0]
            if len(dups) > 1:
                with context.temp_override(active_object=joined, object=joined, selected_objects=dups,
                                           selected_editable_objects=dups):
                    bpy.ops.object.join()
            select_only(context, [joined])
            uv = joined.data.uv_layers.get(MLOD_UV_NAME)
            if uv is not None:
                joined.data.uv_layers.active = uv
                with contextlib.suppress(Exception):
                    uv.active_render = True
            for slot in joined.material_slots:
                if slot.material:
                    _bake_node(slot.material, img_diff, "BAKE_DIFF")
                    _bake_node(slot.material, img_rough, "BAKE_ROUGH")
            try:
                _activate_bake_node(joined, img_diff, "BAKE_DIFF")
                bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, margin=128, use_clear=False)
                _activate_bake_node(joined, img_rough, "BAKE_ROUGH")
                bpy.ops.object.bake(type="ROUGHNESS", margin=128, use_clear=False)
            finally:
                bpy.data.objects.remove(joined, do_unlink=True)

        final_img = None
        data_dir = os.path.join(bpy.path.abspath(bake_path), "data") if bake_path else ""
        if data_dir and (p.step_save or p.step_merge):
            os.makedirs(data_dir, exist_ok=True)
            diff_path = os.path.join(data_dir, f"{tex_diff}.tif")
            rough_path = os.path.join(data_dir, f"{tex_rough}.tif")
            img_d = bpy.data.images.get(tex_diff) or img_diff
            img_r = bpy.data.images.get(tex_rough) or img_rough
            if img_d is not None and (p.step_save or not os.path.exists(diff_path)):
                save_tiff(img_d, diff_path)
            if img_r is not None and (p.step_save or not os.path.exists(rough_path)):
                save_tiff(img_r, rough_path)
            if p.step_merge and img_d is not None and img_r is not None:
                try:
                    final_img = merge_bcr(img_d, img_r, os.path.join(data_dir, f"{tex_base}_BCR.tif"), f"{tex_base}_BCR")
                    for path in (diff_path, rough_path):
                        with contextlib.suppress(OSError):
                            os.remove(path)
                    for n in (tex_diff, tex_rough):
                        img = bpy.data.images.get(n)
                        if img is not None:
                            bpy.data.images.remove(img)
                except Exception as exc:
                    result.warn(f"BCR merge failed: {exc}")
        elif not bake_path:
            result.warn("No Export/Bake Folder — image not saved and BCR not merged")

        if p.step_remove_uv or p.step_register_mat or use_source_bake:
            final_img = final_img or bpy.data.images.get(f"{tex_base}_BCR")
            mat = bpy.data.materials.get(mat_name) or bpy.data.materials.new(mat_name)
            if hasattr(mat, "ebt_enfusion_shader_type"):
                with contextlib.suppress(Exception):
                    mat.ebt_enfusion_shader_type = "MatPBRBasic"
            mat.use_nodes = True
            nodes, links = mat.node_tree.nodes, mat.node_tree.links
            nodes.clear()
            out = nodes.new("ShaderNodeOutputMaterial")
            bsdf = nodes.new("ShaderNodeBsdfPrincipled")
            links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
            if final_img is not None:
                tex = nodes.new("ShaderNodeTexImage")
                tex.image = final_img
                tex.location = (-300, 300)
                links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
                links.new(tex.outputs["Alpha"], bsdf.inputs["Roughness"])
            lod_objs = last_lod_targets(context, None) if use_source_bake else targets
            if not use_source_bake and p.keep_source_bake:
                try:
                    _move_to_source_bake(context, targets, tex_base)
                except Exception as exc:
                    result.warn(f"Source Bake collection failed: {exc}")
            for obj in lod_objs:
                if p.step_remove_uv:
                    _strip_to_mlod_uv(obj)
                for slot in obj.material_slots:
                    slot.link = "DATA"
                obj.data.materials.clear()
                obj.data.materials.append(mat)
            if p.step_register_mat:
                _register_enfusion_material(context, props, mat, final_img, bake_path, lod_objs, result)
        elif p.step_remove_mats:
            for obj in targets:
                obj.data.materials.clear()

        for obj in targets:
            if not any(r.object_name == obj.name for r in result.object_results):
                result.add(obj.name, "SUCCESS", f"MLOD → {mat_name}")
    except Exception as exc:
        result.step_error = str(exc)
    finally:
        for obj, (hv, hs, hr) in vis_backup.items():
            with contextlib.suppress(Exception):
                obj.hide_viewport = hv
                obj.hide_set(hs)
                obj.hide_render = hr
        if source_lc is not None and lc_state is not None:
            with contextlib.suppress(Exception):
                source_lc.exclude, source_lc.hide_viewport, source_lc.collection.hide_render = lc_state
        context.scene.render.engine = prev_engine
    return result


def step_bake_mlod(context, props, state: BatchState) -> StepResult:
    return bake_mlod(context, props, state)


# ---------------------------------------------------------------------------
# Re-Bake (steps/s07_rebake.py) — synchronous
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def _override(obj, **values):
    orig = {k: getattr(obj, k) for k in values}
    try:
        for k, v in values.items():
            setattr(obj, k, v)
        yield
    finally:
        for k, v in orig.items():
            with contextlib.suppress(Exception):
                setattr(obj, k, v)


def _lod_number(name: str) -> int:
    m = re.search(r"_LOD(\d+)$", name, re.IGNORECASE)
    return int(m.group(1)) if m else -1


def _find_last_lods(context) -> dict[str, list]:
    groups: dict[str, list] = defaultdict(list)
    for o in context.view_layer.objects:
        if o.type == "MESH" and re.search(r"_LOD\d+$", o.name, re.IGNORECASE) \
                and not zone_shield.is_protected_object(o):
            groups[get_base_name(o.name)].append(o)
    out = {}
    for base, objs in groups.items():
        if len(objs) < 2:
            continue
        objs.sort(key=lambda o: _lod_number(o.name))
        mlod = [o for o in objs if any(s.material and "_mlod" in s.material.name.lower() for s in o.material_slots)]
        out[base] = mlod or [objs[-1]]
    return out


def rebake(context, props) -> StepResult:
    """Re-Bake MLOD: ``TEXTURE`` from Source Bake, or ``RE_MAKE`` the last LOD then bake."""
    rb = props.rebake
    bake = props.bake_mlod
    name_override = {}
    if rb.use_custom_texture_name and rb.texture_name.strip():
        name_override = {"use_custom_name": True, "custom_name": rb.texture_name.strip()}

    if rb.rebake_mode == "TEXTURE":
        if not get_source_bake_objects():
            res = StepResult("s07", "Re-Bake")
            res.step_error = "Source Bake collection not found — Please run S7 at least once."
            return res
        with _override(bake, step_uv_create=False, step_uv_unwrap=False, step_register_mat=False,
                       keep_source_bake=True, **name_override):
            return bake_mlod(context, props, None, use_source_bake=True)

    res = StepResult("s07", "Re-Make LOD")
    last = _find_last_lods(context)
    if not last:
        res.step_error = "LOD objects not found (requires at least 2 LODs per object)"
        return res
    coll = bpy.data.collections.get(SOURCE_BAKE_COLL)
    if coll is not None:
        for obj in list(coll.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(coll)
    for base, last_objs in last.items():
        colls = []
        for obj in last_objs:
            colls.extend(c for c in obj.users_collection if c not in colls)
        next_num = max(_lod_number(o.name) for o in last_objs)
        last_names = {o.name for o in last_objs}
        remaining = sorted((o for o in bpy.data.objects if o.type == "MESH" and get_base_name(o.name) == base
                            and re.search(r"_LOD\d+$", o.name, re.IGNORECASE) and o.name not in last_names),
                           key=lambda o: _lod_number(o.name))
        matrix = last_objs[0].matrix_world.copy()
        for obj in last_objs:
            bpy.data.objects.remove(obj, do_unlink=True)
        if not remaining:
            res.add(base, "SKIPPED", "No LODs remaining after deletion")
            continue
        src = remaining[-1]
        mesh = decimate_collapse_mesh(context, src, rb.last_lod_ratio, triangulate_first=True)
        if rb.engine != "BLENDER":
            res.add(base, "WARNING", f"{rb.engine}: Re-Make uses Blender Decimate (Simplygon is not called async)")
        name = f"{base}_LOD{next_num}"
        mesh.name = name
        new_obj = bpy.data.objects.new(name, mesh)
        new_obj.matrix_world = matrix
        for c in colls or [context.scene.collection]:
            with contextlib.suppress(Exception):
                c.objects.link(new_obj)
        res.add(new_obj.name, "SUCCESS", f"Re-Make → {new_obj.name}")
    with _override(bake, **name_override):
        baked = bake_mlod(context, props, None)
    baked.object_results = res.object_results + baked.object_results
    baked.step_label = "Re-Make & Bake"
    return baked


# ---------------------------------------------------------------------------
# S8 EBT Export
# ---------------------------------------------------------------------------

_EXCLUDED_COLLECTION_NAMES = {SOURCE_BAKE_COLL}


class _MockOp:
    """Operator shim so Red Panda's ``do_export_ebt_fbx`` can ``report()``."""

    def __init__(self):
        self._reports: list[tuple[str, str]] = []
        self.coll_results: list[tuple[str, bool, str]] = []

    def report(self, level, message: str) -> None:
        tag = next(iter(level), "INFO")
        print(f"[FDT EBT Export] [{tag}] {message}")
        self._reports.append((tag, message))


@contextlib.contextmanager
def _skip_ebt_export_validation():
    try:
        from EnfusionBlenderTools.core.fbx import fbx_io  # type: ignore

        original = fbx_io._validate_export_collections
    except Exception:
        yield
        return
    fbx_io._validate_export_collections = lambda collections: []
    try:
        yield
    finally:
        fbx_io._validate_export_collections = original


def _patch_collection_paths(props, collections) -> None:
    path = props.ebt_export.export_path.strip()
    if not path:
        return
    for coll in collections:
        if not (coll.get("Folder Path") or coll.get("RP_Export")):
            coll["Folder Path"] = path


def _export_direct(context, props, collections) -> list[tuple[str, bool, str]]:
    """Minimal EBT export without Red Panda: mark XOB → ``ebt.export_fbx`` per collection."""
    out = []
    try:
        rna = bpy.ops.ebt.export_fbx.get_rna_type().properties
    except Exception as exc:
        raise integ.IntegrationError("ebt", f"ebt.export_fbx not available: {exc}") from exc
    for coll in collections:
        path = coll.get("Folder Path") or coll.get("RP_Export") or props.ebt_export.export_path
        if not path:
            out.append((coll.name, False, "No Export Path defined"))
            continue
        filepath = os.path.join(bpy.path.abspath(path), f"{coll.name}.fbx")
        try:
            ebt_props = getattr(coll, "ebt", None)
            if ebt_props is not None and hasattr(ebt_props, "is_xob_asset") and not ebt_props.is_xob_asset:
                with context.temp_override(selected_ids=[coll]):
                    bpy.ops.ebt.mark_xob_asset("EXEC_DEFAULT")
            lc = find_layer_collection(context.view_layer.layer_collection, coll)
            if lc is not None:
                context.view_layer.active_layer_collection = lc
            kw = {"filepath": filepath}
            if "collection" in rna:
                kw["collection"] = coll.name
            if "export_as_single_simple_collider" in rna:
                kw["export_as_single_simple_collider"] = bool(props.ebt_export.non_compound)
            with _skip_ebt_export_validation():
                bpy.ops.ebt.export_fbx("EXEC_DEFAULT", **kw)
            out.append((coll.name, True, ""))
        except Exception as exc:
            out.append((coll.name, False, str(exc)))
    return out


def export_collections(context, props, collections) -> list[tuple[str, bool, str]]:
    if not integ.ebt_available():
        raise integ.IntegrationError("ebt", "EBT addon not available", recoverable=False)
    _patch_collection_paths(props, collections)
    rp_export = integ.rp_import("RP_X_Enfusion.Addon_Export_Collection")
    if rp_export is None or not hasattr(rp_export, "do_export_ebt_fbx"):
        return _export_direct(context, props, collections)
    mock = _MockOp()
    try:
        with _skip_ebt_export_validation():
            rp_export.do_export_ebt_fbx(mock, context, list(collections), reset_log=True,
                                        use_batching_path=False, validation_level="CRITICAL")
    except Exception as exc:
        raise integ.IntegrationError("ebt", f"EBT export failed: {exc}") from exc
    critical = [m for lvl, m in mock._reports if lvl in ("CRITICAL", "ERROR")]
    return [(n, ok, f"{err} — {' | '.join(critical)}" if (not ok and critical) else err)
            for n, ok, err in mock.coll_results]


def _inject_com_autocenter(file_path: str) -> bool:
    try:
        with open(file_path, "r", encoding="utf-8") as handle:
            lines = handle.readlines()
        in_pc = False
        cleaned = []
        for line in lines:
            if "FBXResourceClass PC" in line and ":" not in line:
                in_pc = True
            elif line.lstrip().startswith("FBXResourceClass ") and ":" in line:
                in_pc = False
            if not in_pc and "COMAutocenter" in line:
                continue
            cleaned.append(line)
        if "COMAutocenter" in "".join(cleaned):
            return False
        in_pc = False
        for i, line in enumerate(cleaned):
            if "FBXResourceClass PC" in line and ":" not in line:
                in_pc = True
            elif in_pc and "Common TXOCommonClass" in line:
                cleaned.insert(i, "   COMAutocenter 1\n")
                with open(file_path, "w", encoding="utf-8") as handle:
                    handle.writelines(cleaned)
                return True
    except Exception:
        pass
    return False


def tag_meta_files(paths, tag_simplygon: bool, com_autocenter: bool, scene_hierarchy: bool) -> int:
    found = 0
    esh = integ.rp_import("RP_X_Enfusion.Addon_ExportSceneHierarchy") if scene_hierarchy else None
    for path in paths:
        if not os.path.isdir(path):
            continue
        for root, _dirs, files in os.walk(path):
            for f in files:
                if not f.lower().endswith(".xob.meta"):
                    continue
                found += 1
                full = os.path.join(root, f)
                if tag_simplygon:
                    with contextlib.suppress(Exception):
                        inject_tag(full, META_TAG)
                if com_autocenter:
                    _inject_com_autocenter(full)
                if esh is not None and hasattr(esh, "insert_export_scene_hierarchy"):
                    with contextlib.suppress(Exception):
                        esh.insert_export_scene_hierarchy(full)
    return found


def _poll_and_tag_after_export(paths, tag_simplygon, com_autocenter, scene_hierarchy) -> None:
    """One-shot ``bpy.app.timers`` poll (≤ 60 s, not a modal) for ``.xob.meta`` written by Workbench."""
    deadline = time.perf_counter() + 60.0

    def _poll():
        if tag_meta_files(paths, tag_simplygon, com_autocenter, scene_hierarchy):
            return None
        return None if time.perf_counter() > deadline else 2.0

    bpy.app.timers.register(_poll, first_interval=2.0)


def _scope_collections(objects) -> list:
    colls = []
    for obj in objects:
        for c in obj.users_collection:
            if c not in colls:
                colls.append(c)
    return colls


def step_ebt_export(context, props, state: BatchState) -> StepResult:
    result = StepResult("s08", "EBT Export")
    ebt = props.ebt_export
    if state.created_collections:
        colls = [c for c in state.created_collections if c.name in bpy.data.collections]
    else:
        colls = _scope_collections(state.targets())
    colls = [c for c in colls if c.name not in _EXCLUDED_COLLECTION_NAMES and not c.get("RP_ExcludeExport", False)
             and not zone_shield.is_protected_collection(c)]
    names = sorted({o.name for c in colls for o in c.all_objects if o.type == "MESH"})

    issues = integ.run_quality_gate(context, names)
    for n in names:
        result.object_results.append(integ.object_result_from_issues(n, issues))
    if integ.quality_blocking(issues) and not state.override_quality_gate:
        state.quality_gate_blocked = True
        result.step_error = 'Quality gate blocked export — fix errors or use "Export Anyway"'
        return result

    for coll in colls:
        coll["RP_NonCompound"] = ebt.non_compound
        coll["ExportSceneHierarchy"] = ebt.export_scene_hierarchy

    if not integ.ebt_available():
        result.step_error = "EnfusionBlenderTools not available — cannot export (install/enable EBT and run again)"
        return result
    try:
        coll_results = export_collections(context, props, colls)
        for name, ok, err in coll_results:
            result.add(name, "SUCCESS" if ok else "FAILED", "Exported" if ok else err)
        failed = [e for _, ok, e in coll_results if not ok]
        if failed:
            result.step_error = f"{len(failed)} collection(s) failed: {failed[0]}"
        else:
            state.ebt_validation_pending = True
        tag = ebt.tag_simplygon or props.simplygon.enabled
        if tag or ebt.com_autocenter or ebt.export_scene_hierarchy:
            paths = export_paths(props, state)
            if paths and not tag_meta_files(paths, tag, ebt.com_autocenter, ebt.export_scene_hierarchy) \
                    and not bpy.app.background:
                _poll_and_tag_after_export(paths, tag, ebt.com_autocenter, ebt.export_scene_hierarchy)
    except integ.IntegrationError as exc:
        result.step_error = str(exc)
        for r in result.object_results:
            if r.status == "SUCCESS":
                r.status, r.message = "FAILED", str(exc)
    return result


def open_ebt_validation_window() -> None:
    try:
        from EnfusionBlenderTools.core.validation.validation_window import get_or_create_window  # type: ignore

        win = get_or_create_window()
        win.run_for_scope(None)
        win.show()
        open_ebt_validation_window._window = win  # keep a reference so Qt does not collect it
    except Exception as exc:
        print(f"[FDT Batch] EBT validation window: {exc}")
