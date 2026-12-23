"""S8 Export adapter and S9 Meta Inspector steps for the Batch pipeline.

External export backends plug in through ``register_exporter_adapter`` so the
addon never binds directly to a specific third-party exporter API.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from . import batch_meta
from .batch_common import (
    STATUS_FAILED,
    STATUS_SKIPPED,
    STATUS_SUCCESS,
    STATUS_WARNING,
    StepResult,
)

S08_LABEL = "S8  Export"
S09_LABEL = "S9  Meta Inspector"
_IGNORED_COLLECTIONS = {"Source Bake"}


@dataclass(frozen=True)
class ExportOutcome:
    """Result returned by an external exporter adapter for one collection."""

    ok: bool
    message: str = ""
    output_file: str = ""


ExporterAdapter = Callable[[object, object, str, dict], ExportOutcome]

_ADAPTERS: dict[str, ExporterAdapter] = {}
_ACTIVE_ADAPTER: str | None = None


def register_exporter_adapter(name: str, adapter: ExporterAdapter, *, activate: bool = True) -> None:
    """Register a pluggable external exporter callback under ``name``."""
    clean = str(name or "").strip()
    if not clean:
        raise ValueError("Exporter adapter name cannot be empty")
    if not callable(adapter):
        raise TypeError("Exporter adapter must be callable")
    _ADAPTERS[clean] = adapter
    if activate:
        global _ACTIVE_ADAPTER
        _ACTIVE_ADAPTER = clean


def unregister_exporter_adapter(name: str) -> None:
    """Remove a registered external exporter adapter."""
    clean = str(name or "").strip()
    _ADAPTERS.pop(clean, None)
    global _ACTIVE_ADAPTER
    if _ACTIVE_ADAPTER == clean:
        _ACTIVE_ADAPTER = next(iter(_ADAPTERS), None)


def clear_exporter_adapters() -> None:
    """Remove all registered exporter adapters (mainly for tests)."""
    global _ACTIVE_ADAPTER
    _ADAPTERS.clear()
    _ACTIVE_ADAPTER = None


def list_exporter_adapters() -> list[str]:
    return sorted(_ADAPTERS)


def get_exporter_adapter(name: str | None = None) -> tuple[str | None, ExporterAdapter | None]:
    key = name if name is not None else _ACTIVE_ADAPTER
    if key is None:
        return None, None
    return key, _ADAPTERS.get(key)


# ---------------------------------------------------------------------------
# Path & collection discovery
# ---------------------------------------------------------------------------


def resolve_export_dir(props) -> str:
    """Return the absolute export directory or raise ``ValueError`` if empty."""
    import bpy

    raw = props.export.export_path.strip()
    if not raw:
        raise ValueError("Export Path is empty — set Export Path before running Export")
    return bpy.path.abspath(raw)


def build_export_options(props) -> dict:
    """Extract exporter-agnostic settings from ``props.export``."""
    p = props.export
    return {
        "non_compound": bool(p.non_compound),
        "export_scene_hierarchy": bool(p.export_scene_hierarchy),
        "com_autocenter": bool(p.com_autocenter),
    }


def collect_export_collections(context, state=None) -> list:
    """Collect candidate collections containing surviving targets (or scene children)."""
    from . import zone_shield

    scene = context.scene
    candidates = []
    if state is not None:
        target_ptrs = {obj.as_pointer() for obj in state.surviving()}
        for coll in scene.collection.children_recursive:
            if coll.name in _IGNORED_COLLECTIONS or zone_shield.is_protected_collection(coll):
                continue
            if any(obj.as_pointer() in target_ptrs for obj in coll.objects):
                candidates.append(coll)
    if not candidates:
        for coll in scene.collection.children:
            if coll.name in _IGNORED_COLLECTIONS or zone_shield.is_protected_collection(coll):
                continue
            if any(obj.type == "MESH" for obj in coll.all_objects):
                candidates.append(coll)
    return candidates


def _lod_step_succeeded(state) -> bool:
    if state is None:
        return False
    for step_res in getattr(state, "step_results", ()) or ():
        if step_res.step_id == "s05" and step_res.status == STATUS_SUCCESS:
            return True
    return False


# ---------------------------------------------------------------------------
# Pipeline steps
# ---------------------------------------------------------------------------


def step_export(context, props, state) -> StepResult:
    """S8: export each target collection through the registered adapter."""
    result = StepResult("s08", S08_LABEL)
    try:
        export_dir = resolve_export_dir(props)
    except ValueError as exc:
        result.step_error = str(exc)
        return result

    collections = collect_export_collections(context, state)
    if not collections:
        result.step_error = "No exportable collection found in the scene"
        return result

    adapter_name, adapter = get_exporter_adapter()
    if state is not None:
        state.begin_step("s08", S08_LABEL, len(collections))
        state.created_collections = list(collections)

    if adapter is None:
        result.warn("No external exporter adapter registered — skipped actual export")
        for coll in collections:
            result.add(coll.name, STATUS_SKIPPED, "No external exporter adapter registered")
            if state is not None:
                state.advance(coll.name)
        return result

    options = build_export_options(props)
    for coll in collections:
        coll_name = coll.name
        try:
            outcome = adapter(context, coll, export_dir, options)
            if outcome.ok:
                detail = outcome.message or f"Exported via {adapter_name}"
                result.add(coll_name, STATUS_SUCCESS, detail)
            else:
                result.add(
                    coll_name,
                    STATUS_FAILED,
                    outcome.message or f"Exporter adapter {adapter_name} returned failure",
                )
        except Exception as exc:
            result.add(coll_name, STATUS_FAILED, f"{type(exc).__name__}: {exc}")
        finally:
            if state is not None:
                state.advance(coll_name)
    return result


def step_meta_inspector(context, props, state) -> StepResult:
    """S9: inspect ``<export>/<collection>.xob.meta`` and auto-tag Simplygon."""
    result = StepResult("s09", S09_LABEL)
    try:
        export_dir = resolve_export_dir(props)
    except ValueError as exc:
        result.warn(str(exc))
        return result

    collections = collect_export_collections(context, state)
    if not collections:
        result.warn("No collections found for Meta Inspector")
        return result

    names = [coll.name for coll in collections]
    if state is not None:
        state.begin_step("s09", S09_LABEL, len(names))

    required = (batch_meta.TAG_SIMPLYGON, batch_meta.TAG_HIERARCHY)
    statuses = batch_meta.inspect_collections(names, export_dir, required)

    if props.meta_file.auto_tag_simplygon and _lod_step_succeeded(state):
        tag_report = batch_meta.tag_missing(statuses, (batch_meta.TAG_SIMPLYGON,))
        if tag_report["tagged"]:
            result.info(
                f"Auto-tagged {batch_meta.TAG_SIMPLYGON} on {tag_report['tagged']} meta file(s)"
            )
        for err in tag_report["errors"]:
            result.warn(f"Auto-tag error: {err}")
        statuses = batch_meta.inspect_collections(names, export_dir, required)

    for status in statuses:
        if status.error:
            result.add(status.collection_name, STATUS_FAILED, status.error)
        elif not status.exists:
            result.add(
                status.collection_name,
                STATUS_WARNING,
                f"Missing meta file: {status.meta_path}",
            )
        elif status.missing_tags:
            missing = ", ".join(status.missing_tags)
            result.add(
                status.collection_name,
                STATUS_WARNING,
                f"Missing tag(s): {missing}",
            )
        else:
            result.add(status.collection_name, STATUS_SUCCESS, "Meta OK (all tags present)")
        if state is not None:
            state.advance(status.collection_name)
    return result


def tag_collection_meta(props, collection_name: str, tag_key: str) -> tuple[bool, str]:
    """Tag one missing tag on ``<export>/<collection_name>.xob.meta``."""
    try:
        export_dir = resolve_export_dir(props)
    except ValueError as exc:
        return False, str(exc)
    path = batch_meta.expected_meta_path(collection_name, export_dir)
    try:
        changed = batch_meta.inject_tag_file(path, tag_key)
    except (OSError, ValueError) as exc:
        return False, str(exc)
    if changed:
        return True, f"Tagged '{tag_key}' in {collection_name}{batch_meta.META_SUFFIX}"
    return True, f"Tag '{tag_key}' already present in {collection_name}{batch_meta.META_SUFFIX}"
