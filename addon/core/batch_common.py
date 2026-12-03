"""Shared data model + helpers for the Batch pipeline (ported from Red Panda ``RP_Batching_V2``).

Red Panda spread these over ``core/batch_state.py``, ``utils/naming.py``,
``utils/scope.py`` and ``utils/geometry.py``. FullDestruc keeps them in one
module so every ``batch_*`` file imports from one place.

Differences from Red Panda:

* ``BatchState`` tracks the target *objects* (not only names) so renames by
  Fix Name / Validate Name never lose a target; names are still reported.
* Scope never returns objects inside a protected vault (``zone_shield``).
* Blender 5.2: no ``use_auto_smooth`` — smooth-by-angle is written through
  BMesh face/edge smooth flags; modifiers are applied through the depsgraph
  (``meshes.new_from_object``) instead of ``object.convert``.
"""

from __future__ import annotations

import math
import re
import time
import uuid
from dataclasses import dataclass, field

import bmesh
import bpy

from . import zone_shield

# ---------------------------------------------------------------------------
# Results (core/batch_state.py)
# ---------------------------------------------------------------------------

_STATUS_RANK = {"SUCCESS": 0, "SKIPPED": 1, "WARNING": 2, "FAILED": 3}


@dataclass
class ObjectResult:
    object_name: str
    step_id: str
    status: str = "SUCCESS"  # SUCCESS | WARNING | FAILED | SKIPPED
    message: str = ""
    can_continue: bool = True  # False → object excluded from later steps

    def to_dict(self) -> dict:
        return {"name": self.object_name, "status": self.status, "message": self.message}


@dataclass
class StepResult:
    step_id: str
    step_label: str
    started_at: float = field(default_factory=time.perf_counter)
    finished_at: float = 0.0
    object_results: list[ObjectResult] = field(default_factory=list)
    step_error: str | None = None

    def finish(self) -> "StepResult":
        self.finished_at = time.perf_counter()
        return self

    def add(self, name: str, status: str = "SUCCESS", message: str = "", can_continue: bool = True) -> ObjectResult:
        res = ObjectResult(name, self.step_id, status, message, can_continue)
        self.object_results.append(res)
        return res

    def warn(self, message: str) -> None:
        self.add("__global__", "WARNING", message)

    @property
    def status(self) -> str:
        if self.step_error:
            return "FAILED"
        if not self.object_results:
            return "SKIPPED"
        return max(self.object_results, key=lambda r: _STATUS_RANK.get(r.status, 0)).status

    @property
    def duration_seconds(self) -> float:
        end = self.finished_at or time.perf_counter()
        return end - self.started_at

    def summary(self) -> str:
        if self.step_error:
            return self.step_error
        counts: dict[str, int] = {}
        for r in self.object_results:
            counts[r.status] = counts.get(r.status, 0) + 1
        globals_ = [r.message for r in self.object_results if r.object_name == "__global__" and r.message]
        parts = [f"{k} {v}" for k, v in counts.items()]
        if globals_:
            parts.append(globals_[0])
        return " · ".join(parts) or "No work items"


class BatchState:
    """One run of the pipeline. Steps read targets from here and append results."""

    def __init__(self, scope: str, objects, abort_on_error: bool = True):
        self.run_id = str(uuid.uuid4())
        self.scope = scope
        self.abort_on_error = abort_on_error
        self._targets: list[bpy.types.Object] = list(objects)
        self._excluded: set[int] = set()
        self.step_results: list[StepResult] = []
        self.created_collections: list[bpy.types.Collection] = []
        self.quality_gate_blocked = False
        self.cancelled = False
        self.override_quality_gate = False
        self.ebt_validation_pending = False

    # -- targets ----------------------------------------------------------
    @property
    def target_object_names(self) -> list[str]:
        return [o.name for o in self.targets()]

    def targets(self) -> list[bpy.types.Object]:
        alive = []
        for o in self._targets:
            if is_alive(o):
                alive.append(o)
        self._targets = alive
        return list(alive)

    def surviving(self) -> list[bpy.types.Object]:
        return [o for o in self.targets() if o.as_pointer() not in self._excluded]

    def get_surviving_objects(self) -> list[str]:
        return [o.name for o in self.surviving()]

    def exclude(self, obj) -> None:
        try:
            self._excluded.add(obj.as_pointer())
        except ReferenceError:
            pass

    def drop(self, objs) -> None:
        ptrs = set()
        for o in objs:
            try:
                ptrs.add(o.as_pointer())
            except ReferenceError:
                continue
        self._targets = [o for o in self._targets if is_alive(o) and o.as_pointer() not in ptrs]

    def add_targets(self, objs) -> None:
        have = {o.as_pointer() for o in self.targets()}
        for o in objs:
            if is_alive(o) and o.as_pointer() not in have:
                self._targets.append(o)
                have.add(o.as_pointer())

    def append(self, result: StepResult) -> StepResult:
        result.finish()
        for r in result.object_results:
            if not r.can_continue and r.object_name in bpy.data.objects:
                self.exclude(bpy.data.objects[r.object_name])
        self.step_results.append(result)
        return result


def is_alive(obj) -> bool:
    try:
        return obj is not None and obj.name in bpy.data.objects and bpy.data.objects[obj.name] == obj
    except ReferenceError:
        return False


# ---------------------------------------------------------------------------
# Names (utils/naming.py)
# ---------------------------------------------------------------------------

COLLIDER_PREFIXES = ("UCX_", "COM_", "UBX_", "USP_", "UCS_", "UCL_", "UTM_")


def get_base_name(name: str) -> str:
    """Strip UCX/COM/LOD suffixes and ``.001`` (two-pass LOD strip like Red Panda)."""
    clean = name
    clean = re.sub(r"^(UCX|UBX|USP|UCS|UCL|UTM|COM)_", "", clean, flags=re.IGNORECASE)
    clean = re.sub(r"^(_ucx|_com)_?", "", clean, flags=re.IGNORECASE)
    clean = re.sub(r"(_LOD\d+)$", "", clean, flags=re.IGNORECASE)
    clean = re.sub(r"\.\d+$", "", clean)
    clean = re.sub(r"(_LOD\d+)$", "", clean, flags=re.IGNORECASE)
    return clean


def has_lod_suffix(name: str) -> bool:
    return bool(re.search(r"_LOD\d+$", name, re.IGNORECASE))


def is_collider_name(name: str) -> bool:
    return bool(re.match(r"^(UCX|UBX|USP|UCS|UCL|UTM|COM)_", name, re.IGNORECASE))


def get_lod_index(name: str) -> int | None:
    m = re.search(r"_LOD(\d+)$", name, re.IGNORECASE)
    return int(m.group(1)) if m else None


def lod_strip(name: str) -> str:
    """Red Panda ``RP_Generate_LOD.lod_core._strip``: ``X_LOD0`` / ``X_LOD0.001`` → ``X``."""
    for i in range(8):
        sfx = f"_LOD{i}"
        if name.endswith(sfx):
            return name[: -len(sfx)]
    m = re.match(r"^(.*?)(\.\d+)$", name)
    if m:
        clean = m.group(1)
        for i in range(8):
            sfx = f"_LOD{i}"
            if clean.endswith(sfx):
                return clean[: -len(sfx)]
    return name


def unique_object_name(name: str) -> str:
    if name not in bpy.data.objects:
        return name
    i = 1
    while f"{name}_{i:02d}" in bpy.data.objects:
        i += 1
    return f"{name}_{i:02d}"


# ---------------------------------------------------------------------------
# Scope (utils/scope.py)
# ---------------------------------------------------------------------------

SCOPE_ITEMS = (
    ("SCENE", "Scene", "Process every object in the Scene"),
    ("SELECTED", "Selected", "Process only the selected objects"),
    ("ACTIVE_COLLECTION", "Selected Collections", "Process every object in the collection selected in the Outliner"),
)


def _outliner_selected_collections(context) -> list:
    try:
        ids = list(getattr(context, "selected_ids", []) or [])
    except Exception:
        ids = []
    return [item for item in ids if isinstance(item, bpy.types.Collection)]


def resolve_scope(context, scope: str) -> list[bpy.types.Object]:
    """Mesh objects in scope (``SELECTED`` / ``ACTIVE_COLLECTION`` / ``SCENE``), vault excluded."""
    scope = str(scope or "SCENE").upper()
    if scope == "SELECTED":
        objs = [o for o in (getattr(context, "selected_objects", None) or []) if o.type == "MESH"]
    elif scope == "ACTIVE_COLLECTION":
        cols = _outliner_selected_collections(context)
        if not cols:
            lc = getattr(context.view_layer, "active_layer_collection", None)
            if lc is not None and lc.collection is not None:
                cols = [lc.collection]
        objs = []
        for col in cols:
            objs.extend(o for o in col.all_objects if o.type == "MESH")
    else:
        objs = [o for o in context.scene.objects if o.type == "MESH"]
    seen: set[int] = set()
    out = []
    for o in objs:
        ptr = o.as_pointer()
        if ptr in seen or zone_shield.is_protected_object(o):
            continue
        seen.add(ptr)
        out.append(o)
    return out


# ---------------------------------------------------------------------------
# Geometry helpers (utils/geometry.py + Blender 5.2 replacements)
# ---------------------------------------------------------------------------


def get_bb_max_dim(obj) -> float:
    bb = obj.bound_box
    sc = obj.scale
    return max((max(v[i] for v in bb) - min(v[i] for v in bb)) * abs(sc[i]) for i in range(3))


def purge_unused_data() -> int:
    try:
        return int(bpy.data.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True) or 0)
    except TypeError:
        return int(bpy.data.orphans_purge() or 0)


def select_only(context, objs, active=None) -> None:
    for o in context.view_layer.objects:
        if o.select_get():
            o.select_set(False)
    for o in objs:
        try:
            o.select_set(True)
        except RuntimeError:
            pass
    act = active if active is not None else (objs[0] if objs else None)
    if act is not None:
        context.view_layer.objects.active = act


def ensure_object_mode(context) -> None:
    if context.mode != "OBJECT" and context.view_layer.objects.active is not None:
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except RuntimeError:
            pass


def clear_custom_normals(context, obj) -> bool:
    """Drop custom split normals (Blender 5.x stores them as the ``custom_normal`` attribute)."""
    mesh = obj.data
    if not getattr(mesh, "has_custom_normals", False):
        return False
    attr = mesh.attributes.get("custom_normal") if hasattr(mesh, "attributes") else None
    if attr is not None:
        try:
            mesh.attributes.remove(attr)
            mesh.update()
            return True
        except Exception:
            pass
    try:
        with context.temp_override(object=obj, active_object=obj, selected_objects=[obj],
                                   selected_editable_objects=[obj]):
            bpy.ops.mesh.customdata_custom_splitnormals_clear()
        return True
    except Exception:
        return False


def smooth_by_angle(obj, angle_deg: float) -> None:
    """Shade smooth + sharp edges above ``angle_deg`` (Blender 5.2 has no ``use_auto_smooth``)."""
    mesh = obj.data
    cos_thresh = math.cos(math.radians(max(0.01, float(angle_deg))))
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.normal_update()
        for f in bm.faces:
            f.smooth = True
        for e in bm.edges:
            if len(e.link_faces) == 2:
                e.smooth = e.link_faces[0].normal.dot(e.link_faces[1].normal) >= cos_thresh
            else:
                e.smooth = True
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()


def flat_shade(obj) -> None:
    if obj is not None and obj.type == "MESH" and obj.data:
        n = len(obj.data.polygons)
        if n:
            obj.data.polygons.foreach_set("use_smooth", [False] * n)
        obj.data.update()


def apply_all_modifiers(context, obj) -> int:
    """Bake the whole modifier stack into the mesh (what ``object.convert`` did in Red Panda)."""
    if obj.type != "MESH" or not obj.modifiers:
        return 0
    count = len(obj.modifiers)
    obj.update_tag()
    dg = context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    new_mesh = bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=True, depsgraph=dg)
    old = obj.data
    new_mesh.name = old.name
    obj.modifiers.clear()
    obj.data = new_mesh
    if old.users == 0:
        bpy.data.meshes.remove(old)
    return count


def decimate_collapse_mesh(context, obj, ratio: float, *, triangulate_first: bool = False) -> bpy.types.Mesh:
    """Evaluated copy of ``obj`` with a temporary COLLAPSE Decimate (``simplify_with_blender``)."""
    tri_mod = None
    dec = None
    try:
        if triangulate_first:
            tri_mod = obj.modifiers.new("_fdtlod_tri", "TRIANGULATE")
            tri_mod.quad_method = "BEAUTY"
            tri_mod.ngon_method = "BEAUTY"
        dec = obj.modifiers.new("_fdtlod_tmp", "DECIMATE")
        dec.decimate_type = "COLLAPSE"
        dec.ratio = max(0.001, min(float(ratio), 1.0))
        obj.update_tag()
        dg = context.evaluated_depsgraph_get()
        ev = obj.evaluated_get(dg)
        return bpy.data.meshes.new_from_object(ev, preserve_all_data_layers=True, depsgraph=dg)
    finally:
        if dec is not None:
            obj.modifiers.remove(dec)
        if tri_mod is not None:
            obj.modifiers.remove(tri_mod)


def find_layer_collection(root, target):
    if root.collection == target:
        return root
    for child in root.children:
        found = find_layer_collection(child, target)
        if found is not None:
            return found
    return None


def get_or_create_collection(scene, name: str) -> bpy.types.Collection:
    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
        scene.collection.children.link(col)
    return col


def tag_redraw(context) -> None:
    wm = getattr(context, "window_manager", None)
    for window in getattr(wm, "windows", []) or []:
        for area in window.screen.areas:
            area.tag_redraw()
