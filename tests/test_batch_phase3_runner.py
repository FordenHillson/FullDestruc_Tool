"""Phase 3 Batch tests: S4-S6 registry, step-major progress and failure paths."""

from __future__ import annotations

import bpy

from FullDestruc_Tool.core import batch, batch_common

from test_batch_phase2 import _find_result, _remove_object, _reset_batch_props, _select_only
from test_batch_phase3 import _make_box_object, _remove_collection


def _set_steps(props, enabled: dict) -> None:
    for sub in (
        "clean_scene",
        "fix_name",
        "fix_geometry",
        "gen_convex",
        "lod",
        "mesh_cleanup",
        "bake_mlod",
        "export",
        "meta_file",
    ):
        getattr(props, sub).enabled = bool(enabled.get(sub, False))


def test_batch_registry_includes_s04_s05_s06() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    try:
        step_ids = [step.step_id for step in batch.STEPS]
        assert step_ids[:6] == [
            "s01",
            "s02",
            "s03",
            "s04",
            "s05",
            "s06",
        ]
        assert batch.STEPS[3].label == "S4  Generate Convex"
        assert batch.STEPS[3].sub == "gen_convex"
        assert batch.STEPS[4].label == "S5  Generate LOD"
        assert batch.STEPS[4].sub == "lod"
        assert batch.STEPS[5].label == "S6  Mesh Cleanup"
        assert batch.STEPS[5].sub == "mesh_cleanup"
        _set_steps(props, {"gen_convex": True})
        assert [step.step_id for step in batch.enabled_steps(props)] == ["s04"]
        _set_steps(props, {"lod": True, "mesh_cleanup": True})
        assert [step.step_id for step in batch.enabled_steps(props)] == ["s05", "s06"]
    finally:
        _reset_batch_props()


def test_batch_s04_s05_s06_step_major_progress() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    props.scope = "SELECTED"
    _set_steps(props, {"gen_convex": True, "lod": True, "mesh_cleanup": True})
    convex = props.gen_convex
    convex.convex_mode = "SMART"
    convex.use_smart_mode = True
    convex.dissolve_angle = 5.0
    convex.collapse_ratio = 0.9
    convex.use_gamemat = False
    convex.use_layer_preset = False
    convex.create_com = False
    lod = props.lod
    lod.lod_count = 2
    lod.lod_face_stop = 10
    lod.engine = "LOD_TOOL"
    lod.lod1_ratio = 0.4
    lod.lod2_ratio = 0.2
    lod.use_collections = True
    cleanup = props.mesh_cleanup
    cleanup.remove_duplicate_materials = True
    cleanup.remove_unused_slots = True
    cleanup.smooth_by_angle = True
    cleanup.smooth_angle = 30.0
    cleanup.weighted_normal = True
    source = _make_box_object("PIPELINE_LOD0", cuts=2)
    events: list[dict] = []
    created_names = ["PIPELINE_LOD1", "PIPELINE_LOD2", "UCX_PIPELINE"]
    try:
        _select_only([source])
        report = batch.run_sync(
            bpy.context,
            props,
            progress_cb=events.append,
            check_preflight=False,
        )
        assert report.ok is True
        assert [step.step_id for step in report.steps] == ["s04", "s05", "s06"]
        sequence = [(event["step_id"], event["current"], event["total"]) for event in events]
        assert sequence == [
            ("s04", 0, 1),
            ("s04", 1, 1),
            ("s05", 0, 1),
            ("s05", 1, 1),
            ("s06", 0, 4),
            ("s06", 1, 4),
            ("s06", 2, 4),
            ("s06", 3, 4),
            ("s06", 4, 4),
        ]
        assert props.progress_step == "s06"
        assert props.progress_current == 4
        assert props.progress_total == 4
        assert bpy.data.objects.get("UCX_PIPELINE") is not None
        assert bpy.data.objects.get("PIPELINE_LOD1") is not None
        assert bpy.data.objects.get("PIPELINE_LOD2") is not None
        s06_names = {item["name"] for item in report.to_dict()["steps"][2]["objects"]}
        assert s06_names == {"PIPELINE_LOD0", "PIPELINE_LOD1", "PIPELINE_LOD2", "UCX_PIPELINE"}
        for name in ("PIPELINE_LOD0", "PIPELINE_LOD1", "PIPELINE_LOD2", "UCX_PIPELINE"):
            obj = bpy.data.objects.get(name)
            assert obj is not None and len(obj.modifiers) == 0
    finally:
        for name in ["PIPELINE_LOD0", *created_names]:
            _remove_object(bpy.data.objects.get(name))
        _remove_collection("PIPELINE_LODs")
        _reset_batch_props()


def test_batch_s04_failure_on_empty_mesh() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    props.scope = "SELECTED"
    _set_steps(props, {"gen_convex": True})
    props.gen_convex.use_gamemat = False
    props.gen_convex.use_layer_preset = False
    props.gen_convex.create_com = False
    mesh = bpy.data.meshes.new("FDT_EmptyConvexMesh")
    obj = bpy.data.objects.new("EMPTY_LOD0", mesh)
    bpy.context.scene.collection.objects.link(obj)
    try:
        _select_only([obj])
        report = batch.run_sync(
            bpy.context,
            props,
            only_steps=("s04",),
            check_preflight=False,
        )
        assert report.ok is False
        step = report.steps[0]
        assert step.status == batch_common.STATUS_FAILED
        entry = _find_result(report.to_dict()["steps"][0], "EMPTY_LOD0")
        assert entry["status"] == batch_common.STATUS_FAILED
        assert "Not enough points to build a convex hull" in entry["message"]
        assert "S4  Generate Convex" in props.last_error
        assert bpy.data.objects.get("UCX_EMPTY") is None
    finally:
        _remove_object(obj)
        _reset_batch_props()


def test_batch_s05_requires_lod0_object() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    props.scope = "SELECTED"
    _set_steps(props, {"lod": True})
    obj = _make_box_object("PLAIN_OBJECT")
    try:
        _select_only([obj])
        report = batch.run_sync(
            bpy.context,
            props,
            only_steps=("s05",),
            check_preflight=False,
        )
        assert report.ok is False
        step = report.steps[0]
        assert step.step_error is not None
        assert "No object ending in _LOD0" in step.step_error
        assert "S5  Generate LOD" in props.last_error
    finally:
        _remove_object(obj)
        _reset_batch_props()


ALL_TESTS = (
    test_batch_registry_includes_s04_s05_s06,
    test_batch_s04_s05_s06_step_major_progress,
    test_batch_s04_failure_on_empty_mesh,
    test_batch_s05_requires_lod0_object,
)
