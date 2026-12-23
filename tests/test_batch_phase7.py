"""Phase 7 Batch tests: Batch Result window formatting, singleton & fallback."""

from __future__ import annotations

import bpy

from FullDestruc_Tool.core import batch
from FullDestruc_Tool.ui import batch_result_window


def test_result_formatting_summary_and_error_clipboard() -> None:
    report = {
        "ok": False,
        "cancelled": False,
        "blocked": "",
        "counts": {"SUCCESS": 2, "WARNING": 1, "FAILED": 1, "SKIPPED": 0},
        "steps": [
            {
                "step_id": "s07",
                "label": "S7  Bake MLOD",
                "status": "FAILED",
                "error": "No Bake/Export output path set",
                "objects": [
                    {"name": "Wall_LOD1", "status": "FAILED", "message": "Missing UV"},
                    {"name": "Crate_LOD1", "status": "SUCCESS", "message": "Baked"},
                ],
            }
        ],
    }
    summary = batch_result_window.format_report_summary(report)
    assert "Batch FAILED" in summary
    assert "Success 2" in summary and "Fail 1" in summary

    errors = batch_result_window.extract_error_lines(report)
    assert len(errors) == 2
    assert "No Bake/Export output path set" in errors[0]
    assert "Wall_LOD1: Missing UV" in errors[1]

    clip = batch_result_window.format_error_clipboard(report)
    assert summary in clip and "Wall_LOD1: Missing UV" in clip

    ok_report = {"ok": True, "counts": {"SUCCESS": 1}, "steps": []}
    assert batch_result_window.format_error_clipboard(ok_report) == ""


def test_batch_result_operator_and_callback_registered() -> None:
    assert hasattr(bpy.ops.fdt, "batch_open_results")
    assert batch_result_window.on_batch_finished in batch._FINISHED_CALLBACKS


def test_show_batch_result_fallback_without_pyside() -> None:
    original = batch_result_window.PYSIDE_AVAILABLE
    batch_result_window.PYSIDE_AVAILABLE = False
    try:
        ok, msg = batch_result_window.show_batch_result({"ok": True, "counts": {}, "steps": []})
        assert ok is False
        assert "N-Panel" in msg
    finally:
        batch_result_window.PYSIDE_AVAILABLE = original


ALL_TESTS = (
    test_result_formatting_summary_and_error_clipboard,
    test_batch_result_operator_and_callback_registered,
    test_show_batch_result_fallback_without_pyside,
)
