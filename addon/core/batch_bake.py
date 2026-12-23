"""S7 Bake MLOD and Re-Bake TEXTURE from Source Bake (no external material API).

Flow:
1. Pick the last LOD (highest ``_LODn`` index) per base name across surviving
   targets, falling back to ``_LOD0`` when only LOD0 exists.
2. Validate that a Bake/Export output path is configured before baking/saving.
3. Ensure the bake UV channel (default 1-based channel 3) and Smart UV Project.
4. Duplicate and join targets into the ``Source Bake`` collection for re-baking.
5. Bake BaseColor (DIFFUSE color pass) and Roughness to TIFF, then merge BCR.
6. Remove the bake UV channel from every target except ``Source Bake``.
7. Build a basic Blender Principled BSDF material wired to the merged BCR image.
"""

from __future__ import annotations

import math
import os
import re
from collections import defaultdict

import bpy

from . import batch_geometry, batch_image, batch_naming, zone_shield
from .batch_common import (
    STATUS_SUCCESS,
    StepResult,
    is_alive,
)

S07_LABEL = "S7  Bake MLOD"
S07_REBAKE_LABEL = "S7  Re-Bake TEXTURE"
SOURCE_BAKE_COLL = "Source Bake"
SOURCE_BAKE_MARKER = "_source_bake_marker"
BCR_NODE_LABEL = "BCR Map"
_ROTATE_METHOD = "AXIS_ALIGNED"
_DEFAULT_BAKE_MARGIN = 4
_INVALID_NAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")


# ---------------------------------------------------------------------------
# Pure naming & path helpers
# ---------------------------------------------------------------------------


def sanitize_asset_name(name: str, fallback: str = "MLOD") -> str:
    """Return a filesystem-safe texture/material base name."""
    cleaned = _INVALID_NAME_RE.sub("_", str(name or "").strip()).strip("_.")
    return cleaned or fallback


def mlod_names(props, fallback_obj=None, *, custom_tex_name: str = "") -> tuple[str, str]:
    """Return ``(texture_base_name, material_name)`` for S7 bake or re-bake."""
    p = props.bake_mlod
    fallback = batch_naming.get_base_name(fallback_obj.name) if fallback_obj is not None else "MLOD"
    if custom_tex_name and custom_tex_name.strip():
        base = sanitize_asset_name(custom_tex_name, fallback)
        return base, f"{base}_mlod"
    if p.use_custom_name and p.custom_name.strip():
        base = p.custom_name.strip()
    elif props.fix_name.input_name.strip():
        base = props.fix_name.input_name.strip()
    else:
        base = fallback
    if p.use_tag_name and p.tag_name.strip():
        base = f"{base}_{p.tag_name.strip()}"
    if p.name_suffix.strip():
        base = f"{base}_{p.name_suffix.strip()}"
    tex_base = sanitize_asset_name(base, fallback)
    return tex_base, f"{tex_base}_mlod"


def resolve_bake_output_dir(props) -> str:
    """Return the absolute bake output directory or raise ``ValueError`` if empty."""
    bake = props.bake_mlod
    raw = ""
    if bake.use_custom_bake_path and bake.custom_bake_path.strip():
        raw = bake.custom_bake_path.strip()
    elif props.export.export_path.strip():
        raw = props.export.export_path.strip()
    if not raw:
        raise ValueError(
            "No Bake/Export output path set — configure Custom Bake Path or Export Path "
            "before running S7 Bake MLOD"
        )
    return bpy.path.abspath(raw)


def _bake_uv_index(props) -> int:
    return max(0, int(props.bake_mlod.uv_channel_index) - 1)


def _bake_uv_name(props) -> str:
    return props.bake_mlod.uv_channel_name.strip() or "MLOD_UV"


# ---------------------------------------------------------------------------
# Target & Source Bake discovery
# ---------------------------------------------------------------------------


def _find_layer_collection(layer_coll, target_coll):
    if layer_coll.collection == target_coll:
        return layer_coll
    for child in layer_coll.children:
        found = _find_layer_collection(child, target_coll)
        if found is not None:
            return found
    return None


def _is_source_bake_object(obj) -> bool:
    if obj is None or obj.type != "MESH":
        return False
    if obj.vertex_groups.get(SOURCE_BAKE_MARKER) is not None:
        return True
    coll = bpy.data.collections.get(SOURCE_BAKE_COLL)
    return coll is not None and obj.name in coll.objects


def get_source_bake_objects(scene=None) -> list:
    """Return mesh objects stored in the ``Source Bake`` collection or marked."""
    pool = scene.objects if scene is not None else bpy.data.objects
    out = []
    seen: set[int] = set()
    for obj in pool:
        if not _is_source_bake_object(obj):
            continue
        ptr = obj.as_pointer()
        if ptr not in seen:
            seen.add(ptr)
            out.append(obj)
    return out


def collect_bake_targets(context, state=None) -> list:
    """Pick the last LOD (highest ``_LODn`` index) per base name."""
    scope_bases: set[str] | None = None
    if state is not None:
        survivors = state.surviving()
        scope_bases = {batch_naming.get_base_name(obj.name) for obj in survivors}
        if not scope_bases:
            return []

    groups: dict[str, list[tuple[int, str, object]]] = defaultdict(list)
    for obj in context.view_layer.objects:
        if obj.type != "MESH":
            continue
        if zone_shield.is_protected_object(obj):
            continue
        if batch_naming.is_collider_name(obj.name):
            continue
        if _is_source_bake_object(obj):
            continue
        lod_idx = batch_naming.get_lod_index(obj.name)
        if lod_idx is None:
            continue
        base = batch_naming.get_base_name(obj.name)
        if scope_bases is not None and base not in scope_bases:
            continue
        groups[base].append((lod_idx, obj.name, obj))

    targets = []
    for base in sorted(groups):
        candidates = sorted(groups[base], key=lambda item: (item[0], item[1]))
        targets.append(candidates[-1][2])
    return targets


# ---------------------------------------------------------------------------
# UV channel 3 management
# ---------------------------------------------------------------------------


def ensure_bake_uv_layer(obj, uv_name: str, uv_index_1based: int):
    """Ensure ``obj.data.uv_layers`` has a layer at 1-based ``uv_index_1based``."""
    target_idx = max(0, int(uv_index_1based) - 1)
    mesh = obj.data
    while len(mesh.uv_layers) <= target_idx:
        mesh.uv_layers.new()
    layer = mesh.uv_layers[target_idx]
    layer.name = uv_name
    mesh.uv_layers.active_index = target_idx
    if hasattr(mesh.uv_layers, "active_render_index"):
        mesh.uv_layers.active_render_index = target_idx
    return layer


def unwrap_bake_uv(context, targets: list, uv_name: str, uv_index_1based: int, uv_margin: float) -> None:
    """Create the bake UV channel and Smart UV Project all targets together."""
    valid = [obj for obj in targets if is_alive(obj) and obj.type == "MESH"]
    if not valid:
        return
    batch_geometry.ensure_object_mode(context)
    for obj in valid:
        if obj.data.users > 1:
            obj.data = obj.data.copy()
        ensure_bake_uv_layer(obj, uv_name, uv_index_1based)

    for obj in context.view_layer.objects:
        obj.select_set(False)
    for obj in valid:
        obj.select_set(True)
    context.view_layer.objects.active = valid[0]

    with context.temp_override(
        active_object=valid[0],
        object=valid[0],
        selected_objects=valid,
        selected_editable_objects=valid,
    ):
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    bpy.ops.object.mode_set(mode="EDIT")
    try:
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.select_all(action="SELECT")
        bpy.ops.uv.smart_project(
            angle_limit=math.radians(66.0),
            island_margin=float(uv_margin),
            correct_aspect=True,
            scale_to_bounds=False,
            rotate_method=_ROTATE_METHOD,
        )
        bpy.ops.uv.average_islands_scale()
        bpy.ops.uv.pack_islands(
            rotate=True,
            rotate_method=_ROTATE_METHOD,
            scale=True,
            margin=float(uv_margin),
        )
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")


def remove_bake_uv_from_targets(targets: list, uv_name: str, uv_index_1based: int) -> int:
    """Remove the bake UV channel from non-Source-Bake objects, keeping UV0/UV1."""
    removed = 0
    target_idx = max(0, int(uv_index_1based) - 1)
    for obj in targets:
        if not is_alive(obj) or obj.type != "MESH" or _is_source_bake_object(obj):
            continue
        uv_layers = obj.data.uv_layers
        layer = uv_layers.get(uv_name)
        if layer is None and len(uv_layers) > target_idx and target_idx >= 2:
            layer = uv_layers[target_idx]
        if layer is not None and len(uv_layers) > 1:
            uv_layers.remove(layer)
            removed += 1
        if len(uv_layers) > 0:
            uv_layers.active_index = 0
    return removed


# ---------------------------------------------------------------------------
# Source Bake creation
# ---------------------------------------------------------------------------


def create_source_bake(context, targets: list, joined_name: str):
    """Duplicate ``targets`` into ``Source Bake`` and join them into one mesh."""
    coll = batch_geometry.get_or_create_collection(context.scene, SOURCE_BAKE_COLL)
    lc = _find_layer_collection(context.view_layer.layer_collection, coll)
    if lc is not None:
        lc.exclude = False

    dups = []
    for obj in targets:
        dup = obj.copy()
        dup.data = obj.data.copy()
        dup.name = batch_geometry.unique_object_name(f"_SB_{joined_name}")
        vg = dup.vertex_groups.new(name=obj.name[:63])
        if dup.data.vertices:
            vg.add(list(range(len(dup.data.vertices))), 1.0, "REPLACE")
        coll.objects.link(dup)
        dups.append(dup)

    if not dups:
        return None
    joined = dups[0]
    if len(dups) > 1:
        with context.temp_override(
            active_object=joined,
            object=joined,
            selected_objects=dups,
            selected_editable_objects=dups,
        ):
            bpy.ops.object.join()
    joined.name = batch_geometry.unique_object_name(f"_SB_{joined_name}")
    if joined.vertex_groups.get(SOURCE_BAKE_MARKER) is None:
        joined.vertex_groups.new(name=SOURCE_BAKE_MARKER)
    joined.hide_set(True)
    joined.hide_render = True
    return joined


# ---------------------------------------------------------------------------
# Bake image nodes & basic Principled BSDF material
# ---------------------------------------------------------------------------


def _ensure_bake_image_node(mat, img, label: str):
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    node = next((n for n in nodes if n.type == "TEX_IMAGE" and n.label == label), None)
    if node is None:
        node = nodes.new("ShaderNodeTexImage")
        node.label = label
        node.name = label
    node.image = img
    return node


def _activate_bake_node(targets: list, img, label: str) -> None:
    for obj in targets:
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None or not mat.use_nodes:
                continue
            nodes = mat.node_tree.nodes
            target = _ensure_bake_image_node(mat, img, label)
            for node in nodes:
                node.select = False
            target.select = True
            nodes.active = target


def _bake_pass(
    context,
    targets: list,
    img,
    label: str,
    pass_type: str,
    pass_filter: set[str] | None,
    *,
    async_job: bool = False,
) -> None:
    _activate_bake_node(targets, img, label)
    for obj in context.view_layer.objects:
        obj.select_set(False)
    for obj in targets:
        obj.select_set(True)
    context.view_layer.objects.active = targets[0]
    with context.temp_override(
        active_object=targets[0],
        object=targets[0],
        selected_objects=targets,
        selected_editable_objects=targets,
    ):
        kwargs = {
            "type": pass_type,
            "margin": _DEFAULT_BAKE_MARGIN,
            "use_clear": True,
        }
        if pass_filter is not None:
            kwargs["pass_filter"] = pass_filter
        if async_job:
            bpy.ops.object.bake("INVOKE_DEFAULT", **kwargs)
        else:
            bpy.ops.object.bake(**kwargs)


def build_basic_bcr_material(mat_name: str, bcr_img):
    """Create or update a basic Principled BSDF material using ``bcr_img``."""
    mat = bpy.data.materials.get(mat_name)
    if mat is None:
        mat = bpy.data.materials.new(name=mat_name)
    mat.use_nodes = True
    tree = mat.node_tree
    nodes = tree.nodes
    links = tree.links
    nodes.clear()

    output = nodes.new("ShaderNodeOutputMaterial")
    output.location = (400, 0)
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (100, 0)
    links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])

    if bcr_img is not None:
        tex_node = nodes.new("ShaderNodeTexImage")
        tex_node.location = (-250, 0)
        tex_node.label = BCR_NODE_LABEL
        tex_node.name = "BCRMap"
        tex_node.image = bcr_img
        links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


def assign_basic_material(targets: list, mat, *, clear_existing: bool = False) -> None:
    """Assign ``mat`` to every target object (duplicating shared mesh data)."""
    for obj in targets:
        if not is_alive(obj) or obj.type != "MESH" or _is_source_bake_object(obj):
            continue
        if obj.data.users > 1:
            obj.data = obj.data.copy()
        if clear_existing:
            obj.data.materials.clear()
        if mat.name not in obj.data.materials:
            obj.data.materials.append(mat)


# ---------------------------------------------------------------------------
# Public step entrypoints
# ---------------------------------------------------------------------------


def bake_mlod(
    context,
    props,
    state=None,
    *,
    use_source_bake: bool = False,
    custom_tex_name: str = "",
) -> StepResult:
    """Execute S7 Bake MLOD or Re-Bake TEXTURE from ``Source Bake``."""
    p = props.bake_mlod
    step_label = S07_REBAKE_LABEL if use_source_bake else S07_LABEL
    result = StepResult("s07", step_label)

    if p.step_save or p.step_bake or p.step_merge:
        try:
            out_dir = resolve_bake_output_dir(props)
        except ValueError as exc:
            result.step_error = str(exc)
            return result
    else:
        out_dir = ""

    batch_geometry.ensure_object_mode(context)
    targets: list = []
    source_lc = None
    lc_backup = None
    prev_engine = context.scene.render.engine
    prev_uv_idx = _bake_uv_index(props)
    uv_name = _bake_uv_name(props)
    uv_channel = int(p.uv_channel_index)

    try:
        if use_source_bake:
            targets = get_source_bake_objects(context.scene)
            if not targets:
                result.step_error = "No Source Bake object found — run S7 Bake MLOD at least once first"
                return result
            coll = bpy.data.collections.get(SOURCE_BAKE_COLL)
            source_lc = _find_layer_collection(context.view_layer.layer_collection, coll) if coll else None
            if source_lc is not None:
                lc_backup = (source_lc.exclude, source_lc.hide_viewport, source_lc.collection.hide_render)
                source_lc.exclude = False
                source_lc.hide_viewport = False
                source_lc.collection.hide_render = False
        else:
            targets = collect_bake_targets(context, state)
            if not targets:
                result.step_error = "No object with a _LOD suffix found for S7 Bake MLOD"
                return result

        if state is not None:
            state.begin_step("s07", step_label, len(targets))

        tex_base, mat_name = mlod_names(props, targets[0], custom_tex_name=custom_tex_name)
        diff_name = f"{tex_base}_BaseColor"
        rough_name = f"{tex_base}_Roughness"
        bcr_name = f"{tex_base}_BCR"
        diff_path = os.path.join(out_dir, f"{diff_name}.tif") if out_dir else ""
        rough_path = os.path.join(out_dir, f"{rough_name}.tif") if out_dir else ""
        bcr_path = os.path.join(out_dir, f"{bcr_name}.tif") if out_dir else ""

        if not use_source_bake:
            if p.step_uv_unwrap:
                unwrap_bake_uv(context, targets, uv_name, uv_channel, float(p.uv_margin))
            elif p.step_uv_create:
                for obj in targets:
                    ensure_bake_uv_layer(obj, uv_name, uv_channel)
            create_source_bake(context, targets, tex_base)

        diff_img = None
        rough_img = None
        bcr_img = None
        if p.step_image_setup or p.step_bake or p.step_merge:
            res = int(p.resolution)
            diff_img = batch_image.new_bake_image(diff_name, res, non_color=False)
            rough_img = batch_image.new_bake_image(rough_name, res, non_color=True)

        if p.step_bake:
            context.scene.render.engine = "CYCLES"
            _bake_pass(context, targets, diff_img, "_FDT_Bake_BaseColor", "DIFFUSE", {"COLOR"})
            _bake_pass(context, targets, rough_img, "_FDT_Bake_Roughness", "ROUGHNESS", None)

        if p.step_save and diff_img is not None and rough_img is not None:
            batch_image.save_image_tiff(diff_img, diff_path)
            batch_image.save_image_tiff(rough_img, rough_path)

        if p.step_merge and diff_img is not None and rough_img is not None:
            bcr_img = batch_image.merge_bcr_images(
                diff_img,
                rough_img,
                bcr_path,
                bcr_name,
                pack=bool(p.keep_source_bake),
            )

        if not use_source_bake and p.step_remove_uv3:
            removed_count = remove_bake_uv_from_targets(targets, uv_name, uv_channel)
            result.info(f"Removed bake UV ({uv_name}) from {removed_count} object(s)", status=STATUS_SUCCESS)

        if not use_source_bake and p.step_create_material:
            mat = build_basic_bcr_material(mat_name, bcr_img)
            assign_basic_material(targets, mat, clear_existing=bool(p.step_remove_materials))
            result.info(f"Material ready: {mat.name} (Principled BSDF)", status=STATUS_SUCCESS)
        elif use_source_bake and bcr_img is not None:
            mat = bpy.data.materials.get(mat_name) or build_basic_bcr_material(mat_name, bcr_img)
            if mat.use_nodes:
                node = _ensure_bake_image_node(mat, bcr_img, BCR_NODE_LABEL)
                node.name = "BCRMap"
            result.info(f"Re-baked BCR: {bcr_path}", status=STATUS_SUCCESS)

        for obj in targets:
            detail = f"Baked {bcr_name}" if bcr_img is not None else f"Prepared {tex_base}"
            result.add(obj.name, STATUS_SUCCESS, detail)
            if state is not None:
                state.advance(obj.name)
    except Exception as exc:
        result.step_error = f"{type(exc).__name__}: {exc}"
    finally:
        context.scene.render.engine = prev_engine
        if source_lc is not None and lc_backup is not None:
            source_lc.exclude, source_lc.hide_viewport, source_lc.collection.hide_render = lc_backup
        if use_source_bake:
            for obj in targets:
                if is_alive(obj):
                    obj.hide_set(True)
                    obj.hide_render = True
        else:
            for obj in targets:
                if is_alive(obj) and obj.data.uv_layers:
                    if prev_uv_idx < len(obj.data.uv_layers) and not p.step_remove_uv3:
                        obj.data.uv_layers.active_index = prev_uv_idx
    return result


class AsyncBakeSession:
    """True non-blocking S7 Bake MLOD runner using an isolated headless Blender subprocess.

    Main Blender stays 100% responsive (60fps UI & Spinner) while Cycles bakes in a
    child process; ``Cancel Batch`` terminates the worker immediately.
    """

    def __init__(self, context, props, state=None) -> None:
        self.context = context
        self.props = props
        self.state = state
        self.phase = "PREPARE"
        self.result = StepResult("s07", S07_LABEL)
        self.uv_name = _bake_uv_name(props)
        self.uv_channel = int(props.bake_mlod.uv_channel_index)
        self.targets: list = []
        self.out_dir = ""
        self.tex_base = ""
        self.mat_name = ""
        self._tmp_dir = ""
        self._result_json = ""
        self._proc = None

    def _cleanup(self) -> None:
        import shutil

        if self._proc is not None and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except OSError as exc:
                print(f"[FDT Bake Worker] terminate failed: {exc}")
        self._proc = None
        if self._tmp_dir and os.path.isdir(self._tmp_dir):
            shutil.rmtree(self._tmp_dir, ignore_errors=True)
        self._tmp_dir = ""

    def _apply_worker_uvs(self, uv_files: dict) -> None:
        import numpy as np

        for obj in self.targets:
            if not is_alive(obj) or obj.type != "MESH":
                continue
            uv_path = uv_files.get(obj.name)
            if not uv_path or not os.path.isfile(uv_path):
                continue
            if obj.data.users > 1:
                obj.data = obj.data.copy()
            layer = ensure_bake_uv_layer(obj, self.uv_name, self.uv_channel)
            arr = np.load(uv_path)
            if len(arr) == len(layer.data) * 2:
                layer.data.foreach_set("uv", arr)

    def tick(self) -> StepResult | None:
        """Advance one non-blocking tick. Returns ``None`` while worker runs, else ``StepResult``."""
        import json
        import subprocess
        import tempfile
        from pathlib import Path

        p = self.props.bake_mlod
        try:
            if self.state is not None and self.state.cancelled:
                self._cleanup()
                self.result.info("Bake cancelled by user", status=STATUS_SUCCESS)
                return self.result

            if self.phase == "PREPARE":
                self.out_dir = resolve_bake_output_dir(self.props)
                batch_geometry.ensure_object_mode(self.context)
                self.targets = collect_bake_targets(self.context, self.state)
                if not self.targets:
                    self.result.step_error = "No object with a _LOD suffix found for S7 Bake MLOD"
                    return self.result
                if self.state is not None:
                    self.state.begin_step("s07", S07_LABEL, len(self.targets))
                self.props.progress_label = "S7 Bake MLOD · Launching Worker..."
                self.phase = "SPAWN"
                return None  # Yield 1 tick so UI highlights S7 + spins before spawning

            if self.phase == "SPAWN":
                self.tex_base, self.mat_name = mlod_names(self.props, self.targets[0])

                self._tmp_dir = tempfile.mkdtemp(prefix="fdt_bake_")
                tmp_blend = os.path.join(self._tmp_dir, "bake_targets.blend")
                payload_json = os.path.join(self._tmp_dir, "payload.json")
                self._result_json = os.path.join(self._tmp_dir, "result.json")

                bpy.data.libraries.write(
                    tmp_blend,
                    set(self.targets),
                    path_remap="ABSOLUTE",
                    compress=False,
                )

                addon_root = Path(__file__).resolve().parents[1]
                payload = {
                    "addon_parent_dir": str(addon_root.parent),
                    "addon_pkg": addon_root.name,
                    "tmp_blend": tmp_blend,
                    "tmp_dir": self._tmp_dir,
                    "target_names": [o.name for o in self.targets if is_alive(o)],
                    "out_dir": self.out_dir,
                    "tex_base": self.tex_base,
                    "mat_name": self.mat_name,
                    "uv_name": self.uv_name,
                    "uv_channel": self.uv_channel,
                    "uv_margin": float(p.uv_margin),
                    "resolution": int(p.resolution),
                    "step_uv_unwrap": bool(p.step_uv_unwrap),
                    "step_uv_create": bool(p.step_uv_create),
                    "step_save": bool(p.step_save),
                    "step_merge": bool(p.step_merge),
                    "result_json": self._result_json,
                }
                with open(payload_json, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, indent=2)

                worker_script = str(Path(__file__).resolve().with_name("batch_bake_worker.py"))
                cmd = [
                    bpy.app.binary_path,
                    "--factory-startup",
                    "--background",
                    "--python",
                    worker_script,
                    "--",
                    payload_json,
                ]
                creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                self._proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creation_flags,
                )
                self.props.progress_label = "S7 Bake MLOD · Cycles Worker"
                self.phase = "POLL"
                return None

            if self.phase == "POLL":
                if self._proc is None:
                    self.result.step_error = "Bake worker process missing"
                    self._cleanup()
                    return self.result
                rc = self._proc.poll()
                if rc is None:
                    return None  # Still baking in background process — 0ms main-thread block!

                if not os.path.isfile(self._result_json):
                    self.result.step_error = f"Bake worker exited (code {rc}) without result"
                    self._cleanup()
                    return self.result

                with open(self._result_json, "r", encoding="utf-8") as fh:
                    outcome = json.load(fh)
                if not outcome.get("ok"):
                    self.result.step_error = str(outcome.get("error") or f"Bake worker failed (code {rc})")
                    self._cleanup()
                    return self.result

                uv_files = outcome.get("uv_files") or {}
                if uv_files:
                    self._apply_worker_uvs(uv_files)
                create_source_bake(self.context, self.targets, self.tex_base)

                bcr_path = str(outcome.get("bcr_path") or "")
                bcr_name = str(outcome.get("bcr_name") or f"{self.tex_base}_BCR")
                bcr_img = None
                if bcr_path and os.path.isfile(bcr_path):
                    bcr_img = bpy.data.images.load(bcr_path, check_existing=True)
                    bcr_img.name = bcr_name
                    if bool(p.keep_source_bake):
                        bcr_img.pack()

                if p.step_remove_uv3:
                    removed_count = remove_bake_uv_from_targets(self.targets, self.uv_name, self.uv_channel)
                    self.result.info(f"Removed bake UV ({self.uv_name}) from {removed_count} object(s)", status=STATUS_SUCCESS)

                if p.step_create_material:
                    mat = build_basic_bcr_material(self.mat_name, bcr_img)
                    assign_basic_material(self.targets, mat, clear_existing=bool(p.step_remove_materials))
                    self.result.info(f"Material ready: {mat.name} (Principled BSDF)", status=STATUS_SUCCESS)

                for obj in self.targets:
                    if not is_alive(obj):
                        continue
                    detail = f"Baked {bcr_name}" if bcr_img is not None else f"Prepared {self.tex_base}"
                    self.result.add(obj.name, STATUS_SUCCESS, detail)
                    if self.state is not None:
                        self.state.advance(obj.name)

                self._cleanup()
                return self.result
        except Exception as exc:
            self.result.step_error = f"{type(exc).__name__}: {exc}"
            self._cleanup()
            return self.result
        return self.result


def step_bake_mlod(context, props, state) -> StepResult:
    """Registry entrypoint for S7 Bake MLOD."""
    return bake_mlod(context, props, state, use_source_bake=False)


def step_rebake_texture(context, props, state=None) -> StepResult:
    """Re-Bake TEXTURE mode using ``Source Bake`` only (no Re-Make LOD)."""
    rebake = props.rebake
    custom_name = rebake.texture_name.strip() if rebake.use_custom_texture_name else ""
    return bake_mlod(context, props, state, use_source_bake=True, custom_tex_name=custom_name)
