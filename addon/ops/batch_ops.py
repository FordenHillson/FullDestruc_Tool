"""Operators for the Batch pipeline: run, cancel and clear report."""

from __future__ import annotations

import bpy

from ..core import batch, batch_export, batch_meta


def _settings(context):
    return context.scene.fdt_batch


def _tag_redraw(context) -> None:
    window_manager = getattr(context, "window_manager", None)
    if window_manager is None:
        return
    for window in getattr(window_manager, "windows", []) or []:
        for area in window.screen.areas:
            area.tag_redraw()


class FDT_OT_batch_run(bpy.types.Operator):
    bl_idname = "fdt.batch_run"
    bl_label = "Run Batch"
    bl_description = "Run every enabled Batch step on the chosen Scope using the background runner"
    bl_options = {"REGISTER"}

    def execute(self, context):
        props = _settings(context)
        if batch.is_running() or props.is_running:
            self.report({"WARNING"}, "Batch is already running")
            return {"CANCELLED"}
        if not batch.enabled_steps(props):
            self.report({"WARNING"}, "Enable at least 1 step")
            return {"CANCELLED"}
        try:
            runner = batch.start_async(context, props)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not start Batch: {exc}")
            return {"CANCELLED"}
        if runner.finished:
            report = runner.report
            message = report.blocked if report is not None and report.blocked else "Batch could not start"
            self.report({"ERROR"} if report is not None and report.blocked else {"INFO"}, message)
            _tag_redraw(context)
            return {"CANCELLED"} if report is not None and report.blocked else {"FINISHED"}
        self.report({"INFO"}, "Batch started")
        _tag_redraw(context)
        return {"FINISHED"}


class FDT_OT_batch_cancel(bpy.types.Operator):
    bl_idname = "fdt.batch_cancel"
    bl_label = "Cancel Batch"
    bl_description = "Stop the running Batch after the current step finishes"

    @classmethod
    def poll(cls, context):
        return batch.is_running()

    def execute(self, context):
        if not batch.cancel_active():
            self.report({"WARNING"}, "No Batch is running")
            return {"CANCELLED"}
        self.report({"INFO"}, "Cancelling Batch...")
        _tag_redraw(context)
        return {"FINISHED"}


class FDT_OT_batch_clear_report(bpy.types.Operator):
    bl_idname = "fdt.batch_clear_report"
    bl_label = "Clear Report"
    bl_description = "Clear the last Batch report and error message"

    def execute(self, context):
        props = _settings(context)
        props.report_json = ""
        props.last_error = ""
        _tag_redraw(context)
        return {"FINISHED"}


class FDT_OT_batch_meta_tag(bpy.types.Operator):
    bl_idname = "fdt.batch_meta_tag"
    bl_label = "Tag Meta File"
    bl_description = "Add a missing tag to one collection's .xob.meta file"

    collection_name: bpy.props.StringProperty(name="Collection", default="")
    tag_key: bpy.props.EnumProperty(
        name="Tag",
        items=(
            (batch_meta.TAG_SIMPLYGON, "Simplygon", 'Add Tags "simplygon"'),
            (
                batch_meta.TAG_HIERARCHY,
                "Export Scene Hierarchy",
                "Add ExportSceneHierarchy 1",
            ),
        ),
        default=batch_meta.TAG_SIMPLYGON,
    )

    def execute(self, context):
        props = _settings(context)
        ok, message = batch_export.tag_collection_meta(props, self.collection_name, self.tag_key)
        self.report({"INFO"} if ok else {"ERROR"}, message)
        _tag_redraw(context)
        return {"FINISHED"} if ok else {"CANCELLED"}


CLASSES = (
    FDT_OT_batch_run,
    FDT_OT_batch_cancel,
    FDT_OT_batch_clear_report,
    FDT_OT_batch_meta_tag,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
