"""Headless Blender subprocess worker for non-blocking S7 Bake MLOD.

Invoked by ``AsyncBakeSession`` via:
``blender --factory-startup --background --python batch_bake_worker.py -- <payload.json>``
"""

from __future__ import annotations

import json
import os
import sys
import traceback

import bpy
import numpy as np


def _parse_payload_path(argv: list[str]) -> str:
    if "--" not in argv:
        raise ValueError("Missing '-- <payload.json>' argument")
    idx = argv.index("--")
    if idx + 1 >= len(argv):
        raise ValueError("Missing payload JSON path after '--'")
    return argv[idx + 1]


def _write_result(result_path: str, data: dict) -> None:
    with open(result_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)


def _load_targets_from_library(context, tmp_blend: str, target_names: list[str]) -> list:
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)

    wanted = set(target_names)
    with bpy.data.libraries.load(tmp_blend, link=False) as (data_from, data_to):
        data_to.objects = [name for name in data_from.objects if name in wanted]

    for obj in data_to.objects:
        if obj is not None and obj.name not in context.scene.collection.objects:
            context.scene.collection.objects.link(obj)

    targets = []
    for name in target_names:
        obj = bpy.data.objects.get(name)
        if obj is not None and obj.type == "MESH":
            targets.append(obj)
    return targets


def _export_uv_arrays(targets: list, uv_name: str, uv_channel: int, tmp_dir: str) -> dict[str, str]:
    uv_files: dict[str, str] = {}
    target_idx = max(0, int(uv_channel) - 1)
    for idx, obj in enumerate(targets):
        uv_layers = obj.data.uv_layers
        layer = uv_layers.get(uv_name)
        if layer is None and len(uv_layers) > target_idx:
            layer = uv_layers[target_idx]
        if layer is None or not layer.data:
            continue
        arr = np.empty(len(layer.data) * 2, dtype=np.float32)
        layer.data.foreach_get("uv", arr)
        uv_path = os.path.join(tmp_dir, f"uv_{idx}.npy")
        np.save(uv_path, arr)
        uv_files[obj.name] = uv_path
    return uv_files


def _run_worker(payload: dict) -> dict:
    parent_dir = str(payload["addon_parent_dir"])
    pkg_name = str(payload["addon_pkg"])
    if parent_dir and parent_dir not in sys.path:
        sys.path.insert(0, parent_dir)

    batch_bake = __import__(f"{pkg_name}.core.batch_bake", fromlist=["batch_bake"])
    batch_image = __import__(f"{pkg_name}.core.batch_image", fromlist=["batch_image"])
    batch_geometry = __import__(f"{pkg_name}.core.batch_geometry", fromlist=["batch_geometry"])

    context = bpy.context
    tmp_blend = str(payload["tmp_blend"])
    tmp_dir = str(payload["tmp_dir"])
    target_names = list(payload.get("target_names", []))

    targets = _load_targets_from_library(context, tmp_blend, target_names)
    if not targets:
        return {"ok": False, "error": "No valid bake targets found in worker library"}

    batch_geometry.ensure_object_mode(context)

    out_dir = str(payload["out_dir"])
    os.makedirs(out_dir, exist_ok=True)
    tex_base = str(payload["tex_base"])
    uv_name = str(payload["uv_name"])
    uv_channel = int(payload["uv_channel"])
    uv_margin = float(payload["uv_margin"])
    res = int(payload["resolution"])

    if payload.get("step_uv_unwrap", True):
        batch_bake.unwrap_bake_uv(context, targets, uv_name, uv_channel, uv_margin)
    elif payload.get("step_uv_create", True):
        for obj in targets:
            batch_bake.ensure_bake_uv_layer(obj, uv_name, uv_channel)

    uv_files = _export_uv_arrays(targets, uv_name, uv_channel, tmp_dir)

    diff_name = f"{tex_base}_BaseColor"
    rough_name = f"{tex_base}_Roughness"
    bcr_name = f"{tex_base}_BCR"
    diff_path = os.path.join(out_dir, f"{diff_name}.tif")
    rough_path = os.path.join(out_dir, f"{rough_name}.tif")
    bcr_path = os.path.join(out_dir, f"{bcr_name}.tif")

    diff_img = batch_image.new_bake_image(diff_name, res, non_color=False)
    rough_img = batch_image.new_bake_image(rough_name, res, non_color=True)

    context.scene.render.engine = "CYCLES"
    batch_bake._bake_pass(context, targets, diff_img, "_FDT_Bake_BaseColor", "DIFFUSE", {"COLOR"}, async_job=False)
    batch_bake._bake_pass(context, targets, rough_img, "_FDT_Bake_Roughness", "ROUGHNESS", None, async_job=False)

    if payload.get("step_save", True):
        batch_image.save_image_tiff(diff_img, diff_path)
        batch_image.save_image_tiff(rough_img, rough_path)

    final_bcr = ""
    if payload.get("step_merge", True):
        batch_image.merge_bcr_images(diff_img, rough_img, bcr_path, bcr_name, pack=False)
        final_bcr = bcr_path

    return {
        "ok": True,
        "bcr_path": final_bcr,
        "bcr_name": bcr_name,
        "diff_path": diff_path,
        "rough_path": rough_path,
        "uv_files": uv_files,
        "targets": [o.name for o in targets],
        "error": "",
    }


def main() -> int:
    payload_path = _parse_payload_path(sys.argv)
    with open(payload_path, "r", encoding="utf-8") as fh:
        payload = json.load(fh)
    result_path = str(payload["result_json"])
    try:
        outcome = _run_worker(payload)
    except Exception as exc:
        outcome = {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(),
        }
    _write_result(result_path, outcome)
    return 0 if outcome.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
