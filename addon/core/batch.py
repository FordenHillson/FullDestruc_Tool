"""Timer-driven, step-major Batch pipeline orchestrator.

The runner never blocks the UI with a modal operator: each ``bpy.app.timers``
tick executes one enabled step across every surviving target object, updates
progress on ``Scene.fdt_batch`` and finishes by storing a ``BatchReport``.
"""

from __future__ import annotations

import time
from typing import Callable

import bpy

from .batch_common import (
    STATUS_FAILED,
    BatchReport,
    BatchState,
    StepResult,
    resolve_scope,
    store_report,
)
from .batch_geometry import ensure_object_mode
from .batch_registry import (  # noqa: F401
    STEPS,
    STEP_BY_ID,
    PreflightCheck,
    StepDef,
    bake_output_path,
    blocking_messages,
    enabled_steps,
    preflight_checks,
    step_enabled,
)

TICK_INTERVAL = 0.06


# ---------------------------------------------------------------------------
# Finished listeners (used by the result window)
# ---------------------------------------------------------------------------


_FINISHED_CALLBACKS: list[Callable] = []


def add_finished_callback(callback: Callable) -> None:
    if callback not in _FINISHED_CALLBACKS:
        _FINISHED_CALLBACKS.append(callback)


def remove_finished_callback(callback: Callable) -> None:
    if callback in _FINISHED_CALLBACKS:
        _FINISHED_CALLBACKS.remove(callback)


def _notify_finished(report) -> None:
    for callback in list(_FINISHED_CALLBACKS):
        try:
            callback(report)
        except Exception as exc:
            print(f"[FDT Batch] Finished callback failed: {exc}")


# ---------------------------------------------------------------------------
# Context snapshot (selection / active / mode)
# ---------------------------------------------------------------------------


def _snapshot_context(context) -> dict:
    view_layer = context.view_layer
    selected: list[str] = []
    for obj in view_layer.objects:
        try:
            if obj.select_get():
                selected.append(obj.name)
        except RuntimeError as exc:
            print(f"[FDT Batch] Could not read selection for {obj.name}: {exc}")
    active = view_layer.objects.active
    return {
        "mode": str(getattr(context, "mode", "OBJECT") or "OBJECT"),
        "selected": selected,
        "active": active.name if active is not None else "",
    }


def _restore_context(context, snapshot: dict | None) -> None:
    if not snapshot:
        return
    view_layer = getattr(context, "view_layer", None)
    if view_layer is None:
        return
    try:
        ensure_object_mode(context)
    except Exception as exc:
        print(f"[FDT Batch] Could not restore Object Mode: {exc}")
    try:
        for obj in view_layer.objects:
            if obj.select_get():
                obj.select_set(False)
        for name in snapshot.get("selected", []):
            obj = view_layer.objects.get(name)
            if obj is None:
                continue
            try:
                obj.select_set(True)
            except RuntimeError as exc:
                print(f"[FDT Batch] Could not restore selection for {name}: {exc}")
        active_name = str(snapshot.get("active", "") or "")
        if active_name:
            active = view_layer.objects.get(active_name)
            if active is not None:
                view_layer.objects.active = active
        else:
            view_layer.objects.active = None
        original_mode = str(snapshot.get("mode", "OBJECT") or "OBJECT")
        if original_mode != "OBJECT":
            active = view_layer.objects.active
            if active is not None:
                with context.temp_override(active_object=active, object=active):
                    bpy.ops.object.mode_set(mode=original_mode)
    except Exception as exc:
        print(f"[FDT Batch] Could not restore context state: {exc}")


def _tag_redraw(context) -> None:
    import sys

    gpu_host_mod = sys.modules.get(f"{__package__.rsplit('.', 1)[0]}.ui.gpu_ui.host")
    if gpu_host_mod is not None and hasattr(gpu_host_mod, "get_active_host"):
        host = gpu_host_mod.get_active_host()
        if host is not None:
            host.mark_dirty()
    window_manager = getattr(context, "window_manager", None)
    if window_manager is None:
        window_manager = getattr(bpy.context, "window_manager", None)
    if window_manager is None:
        return
    for window in getattr(window_manager, "windows", []) or []:
        for area in window.screen.areas:
            area.tag_redraw()


def _first_failure(report: BatchReport) -> str:
    for step in report.steps:
        if step.status == STATUS_FAILED:
            detail = step.step_error or step.summary()
            return f"{step.step_label}: {detail}"
    return ""


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


_ACTIVE_RUNNER: "BatchRunner | None" = None


class BatchRunner:
    """One run of the pipeline; ``tick()`` executes a single step."""

    def __init__(
        self,
        context,
        props,
        only_steps: tuple[str, ...] | None = None,
        progress_cb: Callable[[dict], None] | None = None,
        check_preflight: bool = True,
    ):
        self.context = context
        self.scene = context.scene
        self.props = props
        self.only_steps = tuple(only_steps) if only_steps is not None else None
        self.extra_progress_cb = progress_cb
        self.check_preflight = bool(check_preflight)
        self.state: BatchState | None = None
        self.report: BatchReport | None = None
        self.finished = False
        self._started = False
        self._aborted = False
        self._fatal_error = ""
        self._queue: list[StepDef] = []
        self._async_step_session = None
        self._snapshot: dict | None = None
        self._preflight: list[PreflightCheck] = []
        self._start_time = 0.0

    # -- lifecycle -------------------------------------------------------
    def start(self) -> "BatchRunner":
        global _ACTIVE_RUNNER
        if self._started:
            return self
        if _ACTIVE_RUNNER is not None and not _ACTIVE_RUNNER.finished and _ACTIVE_RUNNER is not self:
            raise RuntimeError("A batch run is already active")
        self._started = True
        _ACTIVE_RUNNER = self
        self._start_time = time.perf_counter()
        props = self.props
        props.is_running = True
        props.last_error = ""
        props.progress_step = ""
        props.progress_label = ""
        props.progress_current = 0
        props.progress_total = 0
        self._snapshot = _snapshot_context(self.context)
        try:
            ensure_object_mode(self.context)
        except Exception as exc:
            print(f"[FDT Batch] Could not switch to Object Mode: {exc}")
        try:
            self._prepare()
        except Exception as exc:
            self._fatal_error = f"Batch could not start: {exc}"
            self._finalize()
        return self

    def _prepare(self) -> None:
        props = self.props
        self._preflight = preflight_checks(props) if self.check_preflight else []
        if self.only_steps is not None:
            steps = [STEP_BY_ID[step_id] for step_id in self.only_steps if step_id in STEP_BY_ID]
        else:
            steps = enabled_steps(props)
        if not steps:
            self._finalize_blocked("Enable at least 1 step")
            return
        blocked = blocking_messages(self._preflight)
        if blocked:
            self._finalize_blocked(" | ".join(blocked))
            return
        objects = resolve_scope(self.context, props.scope)
        if not objects:
            self._finalize_blocked("No mesh objects found in this Scope")
            return
        self.state = BatchState(
            props.scope,
            objects,
            abort_on_error=props.abort_on_error,
            progress_cb=self._on_progress,
        )
        self._queue = list(steps)
        props.progress_total = len(steps)
        props.progress_current = 0
        props.progress_step = steps[0].step_id
        props.progress_label = f"Starting {steps[0].label}..."
        _tag_redraw(self.context)

    def _finalize_blocked(self, message: str) -> None:
        self.report = BatchReport(
            scope=self.props.scope,
            objects=0,
            steps=[],
            blocked=message,
            preflight=[check.to_dict() for check in self._preflight],
        )
        self._finalize()

    def tick(self):
        if self.finished:
            return None
        try:
            # Continue an in-flight non-blocking step (e.g., S7 Native Async OBJECT_BAKE job)
            if self._async_step_session is not None:
                res = self._async_step_session.tick()
                if res is None:
                    _tag_redraw(self.context)
                    return TICK_INTERVAL
                self._async_step_session = None
                try:
                    ensure_object_mode(self.context)
                except Exception as exc:
                    print(f"[FDT Batch] Could not return to Object Mode: {exc}")
                self.state.append(res)
                if res.status == STATUS_FAILED and self.state.abort_on_error:
                    self._aborted = True
                if not self._queue or self._aborted or self.state.cancelled:
                    self._finalize()
                    return None
                return TICK_INTERVAL

            if self.state is None or self.state.cancelled or self._aborted or not self._queue:
                self._finalize()
                return None
            step = self._queue.pop(0)
            if step.step_id == "s07" and not bpy.app.background and self.props.bake_mlod.step_bake:
                from . import batch_bake

                self._async_step_session = batch_bake.AsyncBakeSession(self.context, self.props, self.state)
                res = self._async_step_session.tick()
                if res is None:
                    _tag_redraw(self.context)
                    return TICK_INTERVAL
                self._async_step_session = None
                result = res
            else:
                result = self._execute_step(step)
            self.state.append(result)
            if result.status == STATUS_FAILED and self.state.abort_on_error:
                self._aborted = True
            if not self._queue or self._aborted or self.state.cancelled:
                self._finalize()
                return None
            return TICK_INTERVAL
        except Exception as exc:
            self._fatal_error = f"Batch runner error: {exc}"
            self._finalize()
            return None

    def _execute_step(self, step: StepDef) -> StepResult:
        try:
            result = step.func(self.context, self.props, self.state)
        except Exception as exc:
            result = StepResult(step.step_id, step.label)
            result.step_error = f"{type(exc).__name__}: {exc}"
        result.step_label = step.label
        result.step_id = step.step_id
        try:
            ensure_object_mode(self.context)
        except Exception as exc:
            print(f"[FDT Batch] Could not return to Object Mode: {exc}")
            if not result.step_error:
                result.step_error = f"Could not return to Object Mode: {exc}"
        return result

    def request_cancel(self) -> bool:
        if self.finished or self.state is None:
            return False
        self.state.cancelled = True
        return True

    def _on_progress(self, event: dict) -> None:
        self.props.progress_step = str(event.get("step_id", "") or "")
        self.props.progress_label = str(event.get("step_label", "") or "")
        self.props.progress_current = int(event.get("current", 0) or 0)
        self.props.progress_total = int(event.get("total", 0) or 0)
        if self.extra_progress_cb is not None:
            try:
                self.extra_progress_cb(event)
            except Exception as exc:
                print(f"[FDT Batch] Progress callback failed: {exc}")
        _tag_redraw(self.context)

    def _finalize(self) -> None:
        if self.finished:
            return
        try:
            if self.report is None:
                state = self.state
                self.report = BatchReport(
                    scope=self.props.scope,
                    objects=len(state.targets()) if state is not None else 0,
                    steps=list(state.step_results) if state is not None else [],
                    cancelled=bool(state.cancelled) if state is not None else False,
                    preflight=[check.to_dict() for check in self._preflight],
                )
            self.report.total_ms = (time.perf_counter() - self._start_time) * 1000.0
            if self._fatal_error:
                if self.report.blocked:
                    self.report.blocked = f"{self.report.blocked} | {self._fatal_error}"
                else:
                    self.report.blocked = self._fatal_error
            props = self.props
            if self.report.blocked:
                props.last_error = self.report.blocked
            elif not self.report.cancelled:
                failure = _first_failure(self.report)
                if failure:
                    props.last_error = failure
            try:
                store_report(self.scene, self.report)
            except Exception as exc:
                print(f"[FDT Batch] Could not store batch report: {exc}")
                props.last_error = props.last_error or f"Could not store report: {exc}"
        finally:
            self.finished = True
            try:
                self.props.is_running = False
            except ReferenceError as exc:
                print(f"[FDT Batch] Batch settings unavailable while finishing: {exc}")
            _restore_context(self.context, self._snapshot)
            global _ACTIVE_RUNNER
            if _ACTIVE_RUNNER is self:
                _ACTIVE_RUNNER = None
            _notify_finished(self.report)


def active_runner() -> BatchRunner | None:
    return _ACTIVE_RUNNER


def is_running() -> bool:
    runner = _ACTIVE_RUNNER
    return runner is not None and not runner.finished


def cancel_active() -> bool:
    runner = _ACTIVE_RUNNER
    if runner is None or runner.finished:
        return False
    return runner.request_cancel()


def _timer_tick():
    runner = _ACTIVE_RUNNER
    if runner is None or runner.finished:
        return None
    return runner.tick()


def start_async(
    context,
    props,
    only_steps: tuple[str, ...] | None = None,
    progress_cb: Callable[[dict], None] | None = None,
    check_preflight: bool = True,
) -> BatchRunner:
    if is_running():
        raise RuntimeError("A batch run is already active")
    runner = BatchRunner(
        context,
        props,
        only_steps=only_steps,
        progress_cb=progress_cb,
        check_preflight=check_preflight,
    )
    runner.start()
    if runner.finished:
        return runner
    try:
        if not bpy.app.timers.is_registered(_timer_tick):
            bpy.app.timers.register(_timer_tick, first_interval=TICK_INTERVAL)
    except Exception as exc:
        runner._fatal_error = f"Could not register timer: {exc}"
        runner._finalize()
    return runner


def run_sync(
    context,
    props,
    only_steps: tuple[str, ...] | None = None,
    progress_cb: Callable[[dict], None] | None = None,
    check_preflight: bool = True,
) -> BatchReport:
    """Run to completion on the current thread (headless tests / scripts)."""
    runner = BatchRunner(
        context,
        props,
        only_steps=only_steps,
        progress_cb=progress_cb,
        check_preflight=check_preflight,
    )
    runner.start()
    while not runner.finished:
        runner.tick()
    return runner.report
