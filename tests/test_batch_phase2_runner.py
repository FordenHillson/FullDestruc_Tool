"""Phase 2 Batch tests: timer orchestrator, pre-flight checks and operators."""

from __future__ import annotations

import bpy

from FullDestruc_Tool.core import batch, batch_common, batch_steps

from test_batch_phase2 import (
    _make_quad_object,
    _remove_object,
    _reset_batch_props,
    _select_only,
)


def test_batch_runner_timer_state_machine_and_cancel() -> None:
    props = bpy.context.scene.fdt_batch
    props.scope = "SELECTED"
    props.clean_scene.enabled = True
    props.clean_scene.backup_enabled = False
    props.fix_name.enabled = False
    props.fix_geometry.enabled = True
    props.gen_convex.enabled = False
    props.lod.enabled = False
    props.mesh_cleanup.enabled = False
    props.bake_mlod.enabled = False
    props.export.enabled = False
    props.meta_file.enabled = False
    obj_a = _make_quad_object("FDT_RunA", ("UVMap0", "UVMap1"))
    obj_b = _make_quad_object("FDT_RunB", ("UVMap0", "UVMap1"))
    events: list[dict] = []
    try:
        _select_only([obj_a, obj_b])
        runner = batch.BatchRunner(
            bpy.context,
            props,
            progress_cb=events.append,
            check_preflight=False,
        )
        runner.start()
        assert props.is_running is True
        assert batch.is_running() is True
        assert runner.finished is False
        assert events == []
        delay = runner.tick()
        assert delay == batch.TICK_INTERVAL
        assert props.is_running is True
        assert props.progress_step == "s01"
        assert props.progress_label == batch_steps.S01_LABEL
        assert props.progress_current == 2
        assert props.progress_total == 2
        assert events and events[0]["step_id"] == "s01"
        assert events[0]["total"] == 2
        assert any(event.get("current") == 2 for event in events)
        assert len(runner.state.step_results) == 1
        assert runner.request_cancel() is True
        end = runner.tick()
        assert end is None
        assert runner.finished is True
        assert batch.is_running() is False
        assert props.is_running is False
        assert runner.report.cancelled is True
        assert len(runner.report.steps) == 1
        assert "s03" not in [step.step_id for step in runner.report.steps]
        stored = batch_common.load_report(bpy.context.scene)
        assert stored is not None and stored["cancelled"] is True
        assert props.last_error == ""
        assert bpy.context.view_layer.objects.active == obj_a
        assert runner.request_cancel() is False
        assert batch.cancel_active() is False
    finally:
        _remove_object(obj_a)
        _remove_object(obj_b)
        _reset_batch_props()


def test_batch_preflight_only_input_and_bake_path() -> None:
    props = bpy.context.scene.fdt_batch
    props.fix_name.enabled = True
    props.fix_name.mode = "FDST"
    props.fix_name.input_name = ""
    props.bake_mlod.enabled = True
    props.bake_mlod.use_custom_bake_path = True
    props.bake_mlod.custom_bake_path = ""
    checks = batch.preflight_checks(props)
    assert [check.key for check in checks] == ["input_name", "bake_path"]
    by_key = {check.key: check for check in checks}
    assert by_key["input_name"].ok is False
    assert by_key["input_name"].level == "ERROR"
    assert by_key["bake_path"].ok is False
    assert by_key["bake_path"].level == "WARNING"
    assert batch.blocking_messages(checks) == ["Rename requires an Input Name first"]

    props.fix_name.input_name = "BOX"
    props.bake_mlod.custom_bake_path = "//bake_out"
    checks = batch.preflight_checks(props)
    assert all(check.ok for check in checks)
    assert batch.blocking_messages(checks) == []
    assert batch.bake_output_path(props) == "//bake_out"

    props.bake_mlod.use_custom_bake_path = False
    props.export.export_path = "//export_out"
    assert batch.bake_output_path(props) == "//export_out"
    props.export.export_path = ""
    by_key = {check.key: check for check in batch.preflight_checks(props)}
    assert by_key["bake_path"].ok is False
    assert "No Bake/Export folder" in by_key["bake_path"].message

    props.fix_name.input_name = ""
    obj = _make_quad_object("FDT_Blocked", ("UVMap0", "UVMap1"))
    try:
        _select_only([obj])
        props.scope = "SELECTED"
        report = batch.run_sync(bpy.context, props)
        assert report.blocked == "Rename requires an Input Name first"
        assert report.steps == []
        assert "Input Name" in props.last_error
        assert obj.name == "FDT_Blocked"
    finally:
        _remove_object(obj)
        _reset_batch_props()


def test_batch_runner_step_major_order() -> None:
    props = bpy.context.scene.fdt_batch
    props.scope = "SELECTED"
    props.clean_scene.enabled = True
    props.clean_scene.backup_enabled = False
    props.fix_name.enabled = False
    props.fix_geometry.enabled = True
    props.gen_convex.enabled = False
    props.lod.enabled = False
    props.mesh_cleanup.enabled = False
    props.bake_mlod.enabled = False
    props.export.enabled = False
    props.meta_file.enabled = False
    obj_a = _make_quad_object("FDT_OrderA", ("UVMap0", "UVMap1"))
    obj_b = _make_quad_object("FDT_OrderB", ("UVMap0", "UVMap1"))
    events: list[dict] = []
    try:
        _select_only([obj_a, obj_b])
        report = batch.run_sync(
            bpy.context,
            props,
            progress_cb=events.append,
            check_preflight=False,
        )
        assert report.ok is True
        assert [step.step_id for step in report.steps] == ["s01", "s03"]
        sequence = [(event["step_id"], event["current"], event["total"]) for event in events]
        assert sequence == [
            ("s01", 0, 2),
            ("s01", 1, 2),
            ("s01", 2, 2),
            ("s03", 0, 2),
            ("s03", 1, 2),
            ("s03", 2, 2),
        ]
        first_s03 = next(index for index, event in enumerate(events) if event["step_id"] == "s03")
        assert all(event["step_id"] == "s01" for event in events[:first_s03])
        assert props.progress_step == "s03"
        assert props.progress_current == 2
    finally:
        _remove_object(obj_a)
        _remove_object(obj_b)
        _reset_batch_props()


def test_batch_runner_abort_on_error() -> None:
    props = bpy.context.scene.fdt_batch
    props.scope = "SELECTED"
    props.fix_name.input_name = "BOX"
    props.abort_on_error = True
    obj = _make_quad_object("FDT_Abort", ("UVMap0", "UVMap1"))
    original_s02 = batch.STEP_BY_ID["s02"]

    def failing_step(context, batch_props, state):
        result = batch_common.StepResult("s02", "S2  Failing")
        result.step_error = "intentional failure"
        return result

    failure_def = batch.StepDef("s02", "S2  Failing", "fix_name", failing_step)
    batch.STEP_BY_ID["s02"] = failure_def
    try:
        _select_only([obj])
        report = batch.run_sync(
            bpy.context,
            props,
            only_steps=("s01", "s02", "s03"),
            check_preflight=False,
        )
        assert report.ok is False
        assert [step.step_id for step in report.steps] == ["s01", "s02"]
        assert report.steps[1].step_error == "intentional failure"
        assert "intentional failure" in props.last_error
        assert props.is_running is False
        assert batch.is_running() is False

        props.abort_on_error = False
        report = batch.run_sync(
            bpy.context,
            props,
            only_steps=("s01", "s02", "s03"),
            check_preflight=False,
        )
        assert [step.step_id for step in report.steps] == ["s01", "s02", "s03"]
        assert report.steps[2].status == batch_common.STATUS_SUCCESS
    finally:
        batch.STEP_BY_ID["s02"] = original_s02
        _remove_object(obj)
        _reset_batch_props()


def test_batch_ops_registered() -> None:
    assert hasattr(bpy.ops.fdt, "batch_run")
    assert hasattr(bpy.ops.fdt, "batch_cancel")
    assert hasattr(bpy.ops.fdt, "batch_clear_report")
    props = bpy.context.scene.fdt_batch
    props.report_json = '{"ok": true}'
    props.last_error = "old error"
    result = bpy.ops.fdt.batch_clear_report()
    assert "FINISHED" in result
    assert props.report_json == ""
    assert props.last_error == ""


ALL_TESTS = (
    test_batch_runner_timer_state_machine_and_cancel,
    test_batch_preflight_only_input_and_bake_path,
    test_batch_runner_step_major_order,
    test_batch_runner_abort_on_error,
    test_batch_ops_registered,
)
