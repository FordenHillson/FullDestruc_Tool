"""Phase 5 Batch tests: pluggable export adapter and .xob.meta inspector."""

from __future__ import annotations

import os
import tempfile

import bpy

from FullDestruc_Tool.core import batch, batch_common, batch_export, batch_meta

from test_batch_phase2 import _make_quad_object, _remove_object, _reset_batch_props


def _make_collection_with_object(coll_name: str, obj_name: str):
    coll = bpy.data.collections.new(coll_name)
    bpy.context.scene.collection.children.link(coll)
    obj = _make_quad_object(obj_name, ("UVMap0",))
    for parent in list(obj.users_collection):
        parent.objects.unlink(obj)
    coll.objects.link(obj)
    return coll, obj


def _cleanup_collection(coll, obj) -> None:
    if obj is not None:
        _remove_object(obj)
    if coll is not None and coll.name in bpy.data.collections:
        bpy.data.collections.remove(coll)


def test_batch_registry_includes_s08_and_s09() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    try:
        step_ids = [step.step_id for step in batch.STEPS]
        assert "s08" in step_ids and "s09" in step_ids
        assert batch.STEP_BY_ID["s08"].label == "S8  Export"
        assert batch.STEP_BY_ID["s09"].label == "S9  Meta Inspector"
        props.export.enabled = True
        props.meta_file.enabled = True
        assert [step.step_id for step in batch.enabled_steps(props)] == ["s08", "s09"]
    finally:
        _reset_batch_props()


def test_meta_inject_tag_text_and_idempotency() -> None:
    raw = 'MeshObject {\n Name "Crate"\n}\n'
    updated, changed = batch_meta.inject_tag_text(raw, batch_meta.TAG_SIMPLYGON)
    assert changed is True
    assert batch_meta.has_tag(updated, batch_meta.TAG_SIMPLYGON) is True
    assert updated.index('Tags "simplygon"') < updated.rindex("}")

    updated2, changed2 = batch_meta.inject_tag_text(updated, batch_meta.TAG_SIMPLYGON)
    assert changed2 is False
    assert updated2 == updated

    updated3, changed3 = batch_meta.inject_tag_text(updated2, batch_meta.TAG_HIERARCHY)
    assert changed3 is True
    assert batch_meta.has_tag(updated3, batch_meta.TAG_HIERARCHY) is True


def test_meta_inspect_and_tag_missing_only() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        path_a = os.path.join(tmp, "CollA.xob.meta")
        path_b = os.path.join(tmp, "CollB.xob.meta")
        with open(path_a, "w", encoding="utf-8") as handle:
            handle.write('MeshObject {\n Tags "simplygon"\n ExportSceneHierarchy 1\n}\n')
        with open(path_b, "w", encoding="utf-8") as handle:
            handle.write('MeshObject {\n Name "B"\n}\n')

        statuses = batch_meta.inspect_collections(["CollA", "CollB", "CollMissing"], tmp)
        by_name = {item.collection_name: item for item in statuses}
        assert by_name["CollA"].ok is True
        assert by_name["CollB"].exists is True
        assert set(by_name["CollB"].missing_tags) == {
            batch_meta.TAG_SIMPLYGON,
            batch_meta.TAG_HIERARCHY,
        }
        assert by_name["CollMissing"].exists is False

        report = batch_meta.tag_missing(statuses, (batch_meta.TAG_SIMPLYGON,))
        assert report["tagged"] == 1
        assert report["errors"] == []

        refreshed = batch_meta.inspect_meta_file("CollB", tmp)
        assert refreshed.has_simplygon is True
        assert refreshed.has_hierarchy is False


def test_step_export_skips_cleanly_without_adapter() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    batch_export.clear_exporter_adapters()
    coll, obj = _make_collection_with_object("EXP_NO_ADAPTER", "EXP_A_LOD0")
    state = batch_common.BatchState("SELECTED", [obj])
    with tempfile.TemporaryDirectory() as tmp:
        props.export.enabled = True
        props.export.export_path = tmp
        try:
            res = batch_export.step_export(bpy.context, props, state)
            assert res.step_error is None
            assert res.status == batch_common.STATUS_WARNING
            assert any(
                item.object_name == coll.name and item.status == batch_common.STATUS_SKIPPED
                for item in res.object_results
            )
        finally:
            _cleanup_collection(coll, obj)
            _reset_batch_props()
            batch_export.clear_exporter_adapters()


def test_step_export_calls_registered_adapter() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    batch_export.clear_exporter_adapters()
    calls: list[tuple[str, str, dict]] = []

    def fake_adapter(_context, collection, export_dir, options):
        calls.append((collection.name, export_dir, dict(options)))
        return batch_export.ExportOutcome(ok=True, message="Exported OK")

    batch_export.register_exporter_adapter("fake", fake_adapter)
    coll, obj = _make_collection_with_object("EXP_WITH_ADAPTER", "EXP_B_LOD0")
    state = batch_common.BatchState("SELECTED", [obj])
    with tempfile.TemporaryDirectory() as tmp:
        props.export.enabled = True
        props.export.export_path = tmp
        props.export.non_compound = True
        props.export.export_scene_hierarchy = False
        try:
            res = batch_export.step_export(bpy.context, props, state)
            assert res.step_error is None
            assert res.status == batch_common.STATUS_SUCCESS
            assert len(calls) == 1
            assert calls[0][0] == "EXP_WITH_ADAPTER"
            assert calls[0][2]["non_compound"] is True
            assert calls[0][2]["export_scene_hierarchy"] is False
        finally:
            _cleanup_collection(coll, obj)
            _reset_batch_props()
            batch_export.clear_exporter_adapters()


def test_step_meta_inspector_auto_tags_simplygon_after_lod() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    coll, obj = _make_collection_with_object("META_AUTO", "META_A_LOD0")
    state = batch_common.BatchState("SELECTED", [obj])
    lod_res = batch_common.StepResult("s05", "S5  Generate LOD")
    lod_res.add(obj.name, batch_common.STATUS_SUCCESS, "1 LOD")
    state.step_results.append(lod_res)
    with tempfile.TemporaryDirectory() as tmp:
        meta_path = os.path.join(tmp, "META_AUTO.xob.meta")
        with open(meta_path, "w", encoding="utf-8") as handle:
            handle.write('MeshObject {\n ExportSceneHierarchy 1\n}\n')
        props.export.export_path = tmp
        props.meta_file.enabled = True
        props.meta_file.auto_tag_simplygon = True
        try:
            res = batch_export.step_meta_inspector(bpy.context, props, state)
            assert res.status == batch_common.STATUS_SUCCESS
            status = batch_meta.inspect_meta_file("META_AUTO", tmp)
            assert status.ok is True
        finally:
            _cleanup_collection(coll, obj)
            _reset_batch_props()


ALL_TESTS = (
    test_batch_registry_includes_s08_and_s09,
    test_meta_inject_tag_text_and_idempotency,
    test_meta_inspect_and_tag_missing_only,
    test_step_export_skips_cleanly_without_adapter,
    test_step_export_calls_registered_adapter,
    test_step_meta_inspector_auto_tags_simplygon_after_lod,
)
