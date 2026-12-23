"""Shared data model and scope helpers for the Batch pipeline.

This module owns the report model (object / step / run results), the per-run
state container and the scope resolver. Step implementations consume these
types; nothing here touches mesh data.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

import bpy

from . import zone_shield

REPORT_PROP = "fdt_batch_report_json"
MAX_REPORT_OBJECTS = 400
PRE_GAMEMAT_PROP = "fdt_pre_gamemat"

STATUS_SUCCESS = "SUCCESS"
STATUS_WARNING = "WARNING"
STATUS_FAILED = "FAILED"
STATUS_SKIPPED = "SKIPPED"

_STATUS_RANK = {
    STATUS_SUCCESS: 0,
    STATUS_SKIPPED: 1,
    STATUS_WARNING: 2,
    STATUS_FAILED: 3,
}

SCOPE_ITEMS = (
    ("SCENE", "Scene", "Process every mesh object in the Scene"),
    ("SELECTED", "Selected", "Process only the selected mesh objects"),
    (
        "ACTIVE_COLLECTION",
        "Selected Collections",
        "Process every mesh object in the collection selected in the Outliner",
    ),
)


# ---------------------------------------------------------------------------
# Result records
# ---------------------------------------------------------------------------


@dataclass
class ObjectResult:
    """One object's outcome inside a single step."""

    object_name: str
    step_id: str
    status: str = STATUS_SUCCESS
    message: str = ""
    can_continue: bool = True

    def to_dict(self) -> dict:
        return {
            "name": self.object_name,
            "status": self.status,
            "message": self.message,
            "can_continue": bool(self.can_continue),
        }

    @classmethod
    def from_dict(cls, data: dict, step_id: str = "") -> "ObjectResult":
        return cls(
            object_name=str(data.get("name", "")),
            step_id=str(data.get("step_id", step_id)),
            status=str(data.get("status", STATUS_SUCCESS)),
            message=str(data.get("message", "")),
            can_continue=bool(data.get("can_continue", True)),
        )


@dataclass
class StepResult:
    """Outcome of one step across all target objects."""

    step_id: str
    step_label: str
    started_at: float = field(default_factory=time.perf_counter)
    finished_at: float = 0.0
    object_results: list[ObjectResult] = field(default_factory=list)
    step_error: str | None = None

    def finish(self) -> "StepResult":
        self.finished_at = time.perf_counter()
        return self

    def add(
        self,
        name: str,
        status: str = STATUS_SUCCESS,
        message: str = "",
        can_continue: bool = True,
    ) -> ObjectResult:
        result = ObjectResult(
            object_name=str(name),
            step_id=self.step_id,
            status=status,
            message=message,
            can_continue=can_continue,
        )
        self.object_results.append(result)
        return result

    def warn(self, message: str) -> None:
        self.add("__global__", STATUS_WARNING, message)

    def info(self, message: str, status: str = STATUS_SUCCESS) -> None:
        self.add("__global__", status, message)

    @property
    def status(self) -> str:
        if self.step_error:
            return STATUS_FAILED
        if not self.object_results:
            return STATUS_SKIPPED
        return max(
            (r.status for r in self.object_results),
            key=lambda s: _STATUS_RANK.get(s, 0),
        )

    @property
    def duration_seconds(self) -> float:
        end = self.finished_at or time.perf_counter()
        return end - self.started_at

    @property
    def counts(self) -> dict[str, int]:
        out = {STATUS_SUCCESS: 0, STATUS_WARNING: 0, STATUS_FAILED: 0, STATUS_SKIPPED: 0}
        for item in self.object_results:
            out[item.status] = out.get(item.status, 0) + 1
        return out

    def summary(self) -> str:
        if self.step_error:
            return self.step_error
        counts: dict[str, int] = {}
        for item in self.object_results:
            counts[item.status] = counts.get(item.status, 0) + 1
        parts = [f"{key} {value}" for key, value in counts.items()]
        globals_ = [
            item.message
            for item in self.object_results
            if item.object_name == "__global__" and item.message
        ]
        if globals_:
            parts.append(globals_[0])
        return " · ".join(parts) or "No work items"

    def to_dict(self) -> dict:
        return {
            "step_id": self.step_id,
            "label": self.step_label,
            "status": self.status,
            "message": self.summary(),
            "error": self.step_error or "",
            "ms": round(self.duration_seconds * 1000.0, 1),
            "counts": self.counts,
            "objects": [item.to_dict() for item in self.object_results],
        }


# ---------------------------------------------------------------------------
# Run state
# ---------------------------------------------------------------------------


def is_alive(obj) -> bool:
    """Return True while ``obj`` still points at a live datablock."""
    try:
        return obj is not None and bpy.data.objects.get(obj.name) == obj
    except ReferenceError:
        return False


class BatchState:
    """Mutable state for one pipeline run.

    Steps run step-major: each step iterates every surviving target before the
    next step starts. Objects that fail with ``can_continue=False`` are excluded
    from later steps but keep their recorded results.
    """

    def __init__(
        self,
        scope: str,
        objects,
        abort_on_error: bool = True,
        progress_cb: Callable[[dict], None] | None = None,
    ):
        self.run_id = str(uuid.uuid4())
        self.scope = str(scope or "SCENE").upper()
        self.abort_on_error = bool(abort_on_error)
        self._targets: list = list(objects)
        self._excluded: set[int] = set()
        self.step_results: list[StepResult] = []
        self.created_collections: list = []
        self.backup_path: str = ""
        self.color_attributes: dict[str, list[str]] = {}
        self.cancelled = False
        self.progress_cb = progress_cb
        self.current_step_id = ""
        self.current_step_label = ""
        self.current_object_name = ""
        self.current_index = 0
        self.current_total = 0

    # -- targets ---------------------------------------------------------
    def targets(self) -> list:
        self._targets = [obj for obj in self._targets if is_alive(obj)]
        return list(self._targets)

    @property
    def target_object_names(self) -> list[str]:
        return [obj.name for obj in self.targets()]

    def _pointer(self, obj) -> int | None:
        if not is_alive(obj):
            return None
        return int(obj.as_pointer())

    def surviving(self) -> list:
        return [
            obj
            for obj in self.targets()
            if self._pointer(obj) not in self._excluded
        ]

    def get_surviving_objects(self) -> list[str]:
        return [obj.name for obj in self.surviving()]

    def exclude(self, obj) -> None:
        ptr = self._pointer(obj)
        if ptr is not None:
            self._excluded.add(ptr)

    def insert(self, obj) -> None:
        if is_alive(obj) and all(existing != obj for existing in self.targets()):
            self._targets.append(obj)

    def add_targets(self, objs) -> None:
        for obj in objs:
            self.insert(obj)

    def drop(self, objs) -> None:
        drop_ptrs = {ptr for obj in objs if (ptr := self._pointer(obj)) is not None}
        self._targets = [
            obj for obj in self.targets() if self._pointer(obj) not in drop_ptrs
        ]

    def append(self, result: StepResult) -> StepResult:
        result.finish()
        for item in result.object_results:
            if item.can_continue or item.object_name == "__global__":
                continue
            linked = bpy.data.objects.get(item.object_name)
            if linked is not None:
                self.exclude(linked)
        self.step_results.append(result)
        return result

    # -- progress --------------------------------------------------------
    def begin_step(self, step_id: str, label: str, total: int) -> None:
        self.current_step_id = str(step_id)
        self.current_step_label = str(label)
        self.current_index = 0
        self.current_total = max(0, int(total))
        self.current_object_name = ""
        self._emit_progress()

    def advance(self, object_name: str = "") -> None:
        self.current_index += 1
        self.current_object_name = str(object_name)
        self._emit_progress()

    def _emit_progress(self) -> None:
        if self.progress_cb is None:
            return
        self.progress_cb(
            {
                "run_id": self.run_id,
                "step_id": self.current_step_id,
                "step_label": self.current_step_label,
                "object_name": self.current_object_name,
                "current": self.current_index,
                "total": self.current_total,
            }
        )


# ---------------------------------------------------------------------------
# Run report
# ---------------------------------------------------------------------------


@dataclass
class BatchReport:
    scope: str
    objects: int
    steps: list[StepResult] = field(default_factory=list)
    total_ms: float = 0.0
    cancelled: bool = False
    blocked: str = ""
    preflight: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.blocked and all(step.status != STATUS_FAILED for step in self.steps)

    def counts(self) -> dict[str, int]:
        out = {STATUS_SUCCESS: 0, STATUS_WARNING: 0, STATUS_FAILED: 0, STATUS_SKIPPED: 0}
        for step in self.steps:
            for item in step.object_results:
                out[item.status] = out.get(item.status, 0) + 1
        return out

    def to_dict(self) -> dict:
        budget = MAX_REPORT_OBJECTS
        steps: list[dict] = []
        for step in self.steps:
            data = step.to_dict()
            if budget <= 0:
                data["objects"] = []
                data["truncated"] = True
            else:
                kept = data["objects"][:budget]
                data["truncated"] = len(data["objects"]) > len(kept)
                data["objects"] = kept
                budget -= len(kept)
            steps.append(data)
        return {
            "scope": self.scope,
            "objects": self.objects,
            "total_ms": round(self.total_ms, 1),
            "cancelled": bool(self.cancelled),
            "blocked": self.blocked,
            "ok": self.ok,
            "counts": self.counts(),
            "preflight": list(self.preflight),
            "steps": steps,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


def store_report(scene, report: BatchReport) -> None:
    """Persist the report JSON on ``scene.fdt_batch`` (or a scene prop fallback)."""
    if scene is None:
        raise ValueError("Cannot store a batch report without a scene")
    payload = report.to_json()
    props = getattr(scene, "fdt_batch", None)
    if props is not None:
        props.report_json = payload
    else:
        scene[REPORT_PROP] = payload


def load_report(scene) -> dict | None:
    """Read the last stored report as a dictionary; ``None`` when absent/invalid."""
    if scene is None:
        return None
    props = getattr(scene, "fdt_batch", None)
    raw = str(getattr(props, "report_json", "") or "") if props is not None else ""
    if not raw:
        raw = str(scene.get(REPORT_PROP, "") or "")
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError) as exc:
        print(f"[FDT Batch] Invalid stored report JSON: {exc}")
        return None
    return data if isinstance(data, dict) else None


# ---------------------------------------------------------------------------
# Scope resolution
# ---------------------------------------------------------------------------


def _outliner_selected_collections(context) -> list:
    selected = getattr(context, "selected_ids", None) or []
    return [item for item in selected if isinstance(item, bpy.types.Collection)]


def resolve_scope(context, scope: str) -> list[bpy.types.Object]:
    """Mesh objects in ``scope``; protected vault objects are always excluded."""
    key = str(scope or "SCENE").upper()
    if key == "SELECTED":
        source = [
            obj for obj in (getattr(context, "selected_objects", None) or [])
            if obj.type == "MESH"
        ]
    elif key == "ACTIVE_COLLECTION":
        collections = _outliner_selected_collections(context)
        if not collections:
            layer = getattr(getattr(context, "view_layer", None), "active_layer_collection", None)
            if layer is not None and layer.collection is not None:
                collections = [layer.collection]
        source = []
        for collection in collections:
            source.extend(obj for obj in collection.all_objects if obj.type == "MESH")
    else:
        scene = getattr(context, "scene", None)
        source = [obj for obj in (scene.objects if scene is not None else []) if obj.type == "MESH"]

    seen: set[int] = set()
    result: list[bpy.types.Object] = []
    for obj in source:
        if zone_shield.is_protected_object(obj):
            continue
        ptr = obj.as_pointer()
        if ptr in seen:
            continue
        seen.add(ptr)
        result.append(obj)
    return result
