"""Batch pipeline (Batching V2) — ported from Red Panda ``RP_Batching_V2``.

Red Panda ran each step as its own operator inside a modal timer
(``rp.batch_run_v2``). FullDestruc runs the same ordered steps synchronously
from one ``fdt.batch_run`` call, so the run is a single undo step and no modal
operator is ever left running (Blender 5.2 refuses *Reload Scripts* while a
modal is active).

Order::

    S1 Clean Scene → S2 Fix Name → S3 Fix Geometry
    → [FullDestruc extras: Fix Mat Slots → Find Texture → Cleanup Checklist → Validate Name]
    → S4 Generate Convex → S5 Generate LOD → S6 Mesh Cleanup
    → S7 Bake MLOD → S8 EBT Export (Quality Gate) → S10 Meta File

Settings live on ``Scene.fdt_batch`` with one sub-group per step (same names
as Red Panda's ``rp_batching_props_v2``). The last report is stored as JSON
on the Scene (``fdt_batch_report_json``) for the N-Panel.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Callable

import bpy

from . import batch_bake, batch_integrations, batch_steps
from .batch_common import SCOPE_ITEMS, BatchState, StepResult, ensure_object_mode, resolve_scope  # noqa: F401

REPORT_PROP = "fdt_batch_report_json"
MAX_REPORT_OBJECTS = 400


@dataclass(frozen=True)
class StepDef:
    step_id: str
    label: str
    sub: str  # settings sub-group on ``Scene.fdt_batch`` carrying ``.enabled``
    func: Callable
    fdt_extra: bool = False


STEPS: tuple[StepDef, ...] = (
    StepDef("s01", "S1  Clean Scene", "clean_scene", batch_steps.step_clean_scene),
    StepDef("s02", "S2  Fix Name", "fix_name", batch_steps.step_fix_name),
    StepDef("s03", "S3  Fix Geometry", "fix_geometry", batch_steps.step_fix_geometry),
    StepDef("x01", "Fix Mat Slots", "fix_mat_slots", batch_steps.step_fix_mat_slots, True),
    StepDef("x02", "Find Texture", "find_texture", batch_steps.step_find_texture, True),
    StepDef("x03", "Cleanup Checklist", "cleanup_checklist", batch_steps.step_cleanup_checklist, True),
    StepDef("x04", "Validate Name", "validate_name", batch_steps.step_validate_name, True),
    StepDef("s04", "S4  Generate Convex", "gen_convex", batch_steps.step_gen_convex),
    StepDef("s05", "S5  Generate LOD", "simplygon", batch_steps.step_generate_lod),
    StepDef("s06", "S6  Mesh Cleanup", "mesh_cleanup", batch_steps.step_mesh_cleanup),
    StepDef("s07", "S7  Bake MLOD", "bake_mlod", batch_bake.step_bake_mlod),
    StepDef("s08", "S8  EBT Export", "ebt_export", batch_bake.step_ebt_export),
    StepDef("s10", "S10 Meta File", "meta_file", batch_steps.step_meta_file),
)
STEP_BY_ID = {s.step_id: s for s in STEPS}


def step_enabled(props, step: StepDef) -> bool:
    return bool(getattr(getattr(props, step.sub, None), "enabled", False))


def enabled_steps(props) -> list[StepDef]:
    return [s for s in STEPS if step_enabled(props, s)]


def resolve_targets(context, scope: str) -> list[bpy.types.Object]:
    return resolve_scope(context, scope)


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


@dataclass
class BatchReport:
    scope: str
    objects: int
    steps: list[StepResult]
    total_ms: float = 0.0
    cancelled: bool = False
    blocked: str = ""
    quality_gate_blocked: bool = False

    @property
    def ok(self) -> bool:
        return not self.blocked and all(s.status != "FAILED" for s in self.steps)

    def counts(self) -> dict[str, int]:
        out = {"SUCCESS": 0, "WARNING": 0, "FAILED": 0, "SKIPPED": 0}
        for s in self.steps:
            for r in s.object_results:
                out[r.status] = out.get(r.status, 0) + 1
        return out

    def to_dict(self) -> dict:
        steps = []
        budget = MAX_REPORT_OBJECTS
        for s in self.steps:
            objs = []
            for r in s.object_results:
                if budget <= 0:
                    break
                objs.append(r.to_dict())
                budget -= 1
            steps.append({"step_id": s.step_id, "label": s.step_label, "status": s.status,
                          "message": s.summary(), "error": s.step_error or "",
                          "ms": round(s.duration_seconds * 1000.0, 1), "objects": objs})
        return {"scope": self.scope, "objects": self.objects, "total_ms": round(self.total_ms, 1),
                "cancelled": self.cancelled, "blocked": self.blocked,
                "quality_gate_blocked": self.quality_gate_blocked, "counts": self.counts(), "steps": steps}

    def to_json(self) -> str:
        return json.dumps(self.to_dict())


def store_report(scene, report: BatchReport) -> None:
    scene[REPORT_PROP] = report.to_json()


def load_report(scene) -> dict | None:
    raw = scene.get(REPORT_PROP)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------


def apply_default_visibility(objects) -> None:
    """LOD0 visible, LOD1+ hidden, colliders hidden (Red Panda ``_apply_default_visibility``)."""
    for obj in objects:
        try:
            if re.match(r"^(UCX|COM|UBX|USP|UCS|UCL|UTM)_", obj.name, re.IGNORECASE):
                obj.hide_set(True)
                continue
            m = re.search(r"_LOD(\d+)$", obj.name, re.IGNORECASE)
            if m:
                obj.hide_set(int(m.group(1)) > 0)
        except (ReferenceError, RuntimeError):
            continue


def _related_outputs(state: BatchState) -> list[bpy.types.Object]:
    bases = {batch_steps.get_base_name(o.name) for o in state.targets()}
    return [o for o in bpy.data.objects if batch_steps.get_base_name(o.name) in bases]


def run(context, props, *, only_steps: tuple[str, ...] | None = None, override_quality_gate: bool = False,
        check_preflight: bool = True) -> BatchReport:
    """Run every enabled step (or ``only_steps``) on ``props.scope``; stores the report on the Scene."""
    t0 = time.perf_counter()
    ensure_object_mode(context)
    objects = resolve_scope(context, props.scope)
    report = BatchReport(scope=props.scope, objects=len(objects), steps=[])

    if check_preflight:
        pf = batch_integrations.run_all(context, props, force=True)
        if batch_integrations.has_blocking_errors(pf):
            msgs = [v["message"] for v in pf.values() if not v["passed"] and v["level"] == "ERROR"]
            report.blocked = "Pre-flight failed: " + " | ".join(msgs)
            report.total_ms = (time.perf_counter() - t0) * 1000.0
            store_report(context.scene, report)
            return report

    state = BatchState(props.scope, objects, abort_on_error=props.abort_on_error)
    state.override_quality_gate = override_quality_gate
    if only_steps is not None:
        steps = [STEP_BY_ID[s] for s in only_steps if s in STEP_BY_ID]
    else:
        steps = enabled_steps(props)

    for step in steps:
        try:
            result = step.func(context, props, state)
        except Exception as exc:
            result = StepResult(step.step_id, step.label)
            result.step_error = str(exc)
        result.step_label = step.label
        state.append(result)
        if result.status == "FAILED" and state.abort_on_error:
            state.cancelled = True
            break
        ensure_object_mode(context)

    apply_default_visibility(_related_outputs(state))
    report.steps = state.step_results
    report.cancelled = state.cancelled
    report.quality_gate_blocked = state.quality_gate_blocked
    report.total_ms = (time.perf_counter() - t0) * 1000.0
    store_report(context.scene, report)
    if state.ebt_validation_pending and not state.cancelled and not bpy.app.background:
        batch_bake.open_ebt_validation_window()
    return report
