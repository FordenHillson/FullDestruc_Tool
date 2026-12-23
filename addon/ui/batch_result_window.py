"""Singleton PySide6 Batch Result window with refresh-in-place and N-Panel fallback.

Pure formatting helpers work without PySide6 or Blender so error extraction and
summary text can be unit-tested in plain Python.
"""

from __future__ import annotations

import json
import logging

import bpy

from ..core import batch

_LOG = logging.getLogger(__name__)

PYSIDE_AVAILABLE = False
try:
    from PySide6 import QtCore, QtWidgets  # type: ignore

    PYSIDE_AVAILABLE = True
except ImportError:
    QtCore = None  # type: ignore
    QtWidgets = None  # type: ignore

_result_window = None


# ---------------------------------------------------------------------------
# Pure report formatting helpers (no Qt / bpy dependency)
# ---------------------------------------------------------------------------


def extract_error_lines(report_dict: dict) -> list[str]:
    """Collect blocked message, step errors, and FAILED object rows."""
    lines: list[str] = []
    if not isinstance(report_dict, dict):
        return lines
    blocked = str(report_dict.get("blocked") or "").strip()
    if blocked:
        lines.append(f"[BLOCKED] {blocked}")
    for step in report_dict.get("steps") or []:
        label = str(step.get("label") or step.get("step_id") or "Step")
        step_err = str(step.get("error") or "").strip()
        if step_err:
            lines.append(f"[{label}] {step_err}")
        for obj in step.get("objects") or []:
            if str(obj.get("status", "")).upper() == "FAILED":
                obj_name = str(obj.get("name") or "object")
                msg = str(obj.get("message") or "Failed")
                lines.append(f"[{label}] {obj_name}: {msg}")
    return lines


def format_report_summary(report_dict: dict) -> str:
    """Return a concise one-line status summary for the window header."""
    if not isinstance(report_dict, dict):
        return "No batch report"
    if report_dict.get("cancelled"):
        state = "CANCELLED"
    elif report_dict.get("blocked"):
        state = "BLOCKED"
    elif report_dict.get("ok", True):
        state = "OK"
    else:
        state = "FAILED"
    counts = report_dict.get("counts") or {}
    return (
        f"Batch {state} · "
        f"Success {counts.get('SUCCESS', 0)} · "
        f"Warn {counts.get('WARNING', 0)} · "
        f"Fail {counts.get('FAILED', 0)} · "
        f"Skip {counts.get('SKIPPED', 0)}"
    )


def format_error_clipboard(report_dict: dict) -> str:
    """Build copyable error details text (empty string when no errors)."""
    lines = extract_error_lines(report_dict)
    if not lines:
        return ""
    header = format_report_summary(report_dict)
    return "\n".join([header, *lines])


# ---------------------------------------------------------------------------
# Singleton PySide6 window
# ---------------------------------------------------------------------------


def _ensure_qapp():
    if not PYSIDE_AVAILABLE:
        return None
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def _event_pump():
    global _result_window
    if not PYSIDE_AVAILABLE or _result_window is None or not _result_window.isVisible():
        return None
    app = QtWidgets.QApplication.instance()
    if app is not None:
        app.processEvents()
    return 0.05


def _build_window_class():
    class BatchResultWindow(QtWidgets.QWidget):
        def __init__(self) -> None:
            super().__init__()
            self.setWindowTitle("FullDestruc — Batch Results")
            self.resize(620, 460)
            self._last_report: dict = {}

            root = QtWidgets.QVBoxLayout(self)
            self.summary_label = QtWidgets.QLabel("No batch report yet")
            root.addWidget(self.summary_label)

            self.tree = QtWidgets.QTreeWidget()
            self.tree.setHeaderLabels(["Step / Object", "Status", "Message"])
            self.tree.setColumnWidth(0, 220)
            self.tree.setColumnWidth(1, 90)
            root.addWidget(self.tree, stretch=1)

            root.addWidget(QtWidgets.QLabel("Error Details"))
            self.error_box = QtWidgets.QPlainTextEdit()
            self.error_box.setReadOnly(True)
            self.error_box.setMaximumHeight(120)
            root.addWidget(self.error_box)

            btn_row = QtWidgets.QHBoxLayout()
            self.copy_btn = QtWidgets.QPushButton("Copy Errors")
            self.copy_btn.clicked.connect(self.copy_errors)
            self.close_btn = QtWidgets.QPushButton("Close")
            self.close_btn.clicked.connect(self.close)
            btn_row.addWidget(self.copy_btn)
            btn_row.addStretch(1)
            btn_row.addWidget(self.close_btn)
            root.addLayout(btn_row)

        def update_report(self, report_dict: dict) -> None:
            self._last_report = dict(report_dict or {})
            self.summary_label.setText(format_report_summary(self._last_report))
            self.tree.clear()
            for step in self._last_report.get("steps") or []:
                step_item = QtWidgets.QTreeWidgetItem(
                    [
                        str(step.get("label") or step.get("step_id") or "Step"),
                        str(step.get("status") or ""),
                        str(step.get("message") or ""),
                    ]
                )
                for obj in step.get("objects") or []:
                    QtWidgets.QTreeWidgetItem(
                        step_item,
                        [
                            str(obj.get("name") or ""),
                            str(obj.get("status") or ""),
                            str(obj.get("message") or ""),
                        ],
                    )
                self.tree.addTopLevelItem(step_item)
                if str(step.get("status") or "") in ("WARNING", "FAILED"):
                    step_item.setExpanded(True)
            err_text = format_error_clipboard(self._last_report)
            self.error_box.setPlainText(err_text)
            self.copy_btn.setEnabled(bool(err_text))

        def copy_errors(self) -> None:
            text = format_error_clipboard(self._last_report)
            if not text:
                return
            clipboard = QtWidgets.QApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(text)

    return BatchResultWindow


def show_batch_result(report_dict: dict) -> tuple[bool, str]:
    """Open or refresh the singleton Batch Result window in place."""
    global _result_window
    if not PYSIDE_AVAILABLE:
        return False, "PySide6 is not available — view Batch results in the N-Panel"
    _ensure_qapp()
    if _result_window is None:
        window_cls = _build_window_class()
        _result_window = window_cls()
    _result_window.update_report(report_dict)
    _result_window.show()
    _result_window.raise_()
    _result_window.activateWindow()
    if not bpy.app.timers.is_registered(_event_pump):
        bpy.app.timers.register(_event_pump, first_interval=0.05, persistent=False)
    return True, "Batch Result window updated"


def close_result_window() -> None:
    global _result_window
    if bpy.app.timers.is_registered(_event_pump):
        bpy.app.timers.unregister(_event_pump)
    if _result_window is not None:
        try:
            _result_window.close()
        except RuntimeError as exc:
            _LOG.debug("Batch Result window already destroyed: %s", exc)
        _result_window = None


def on_batch_finished(report) -> None:
    """Callback wired into ``batch.add_finished_callback`` to auto-open results."""
    if report is None:
        return
    report_dict = report.to_dict() if hasattr(report, "to_dict") else dict(report)
    ok, msg = show_batch_result(report_dict)
    if not ok:
        _LOG.info("Batch Result fallback: %s", msg)


class FDT_OT_batch_open_results(bpy.types.Operator):
    bl_idname = "fdt.batch_open_results"
    bl_label = "Open Result Window"
    bl_description = "Open or refresh the external PySide6 Batch Result window"

    def execute(self, context):
        props = getattr(context.scene, "fdt_batch", None)
        raw = props.report_json.strip() if props is not None else ""
        if not raw:
            self.report({"WARNING"}, "No Batch report yet")
            return {"CANCELLED"}
        try:
            data = json.loads(raw)
        except ValueError as exc:
            self.report({"ERROR"}, f"Report JSON unreadable: {exc}")
            return {"CANCELLED"}
        ok, msg = show_batch_result(data)
        self.report({"INFO"} if ok else {"WARNING"}, msg)
        return {"FINISHED"} if ok else {"CANCELLED"}


CLASSES = (FDT_OT_batch_open_results,)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    batch.add_finished_callback(on_batch_finished)


def unregister() -> None:
    batch.remove_finished_callback(on_batch_finished)
    close_result_window()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
