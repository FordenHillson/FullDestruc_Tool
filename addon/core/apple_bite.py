"""Apple Bite v2.1 core engine (guided flow, multi-object, per-cutter name & color, mute/delete, re-edit).

Zero UI code here — called by N-Panel, Floating Menu, PySide6 Window, and automated tests.
"""

from __future__ import annotations

import json
import re
import time
from typing import Iterable, Sequence

import bmesh
import bpy
from mathutils import Matrix, Vector

from . import live_sync, profiler, rust_bridge
from .geonodes import (
    ORIG_ATTR_NAME,
    ensure_cut_face_uv_group,
    ensure_mark_orig_group,
    ensure_rough_cutter_group,
    set_modifier_socket,
)
from .session import (
    ACTIVE_ROOT_NAME,
    CUTTER_COLOR_PALETTE,
    CUTTER_COLOR_PROP,
    CUTTER_ID_PROP,
    CUTTER_LABEL_PROP,
    DEFAULT_CUTTER_COLOR,
    HISTORY_GROUP_PREFIX,
    HISTORY_ROOT_NAME,
    LEGACY_BITE_PREFIX,
    OBJ_SESSION_ID_PROP,
    PARKED_CUTTER_PREFIX,
    PASS_COL_PREFIX,
    SESSION_COL_META_PROP,
    AppleBiteSession,
    CutterEntry,
    _build_family_graph,
    collect_related_session_family,
    find_session_id_for_object,
    get_cut_history_tree,
    get_descendant_sessions,
    has_legacy_sessions,
    legacy_zone_to_color,
    list_cut_families,
    load_all_stored_sessions,
    load_session,
    load_session_readonly,
    load_stored_session_by_id,
    new_cutter_id,
    normalize_rgba,
    save_session,
)
from .vault import (
    create_vault_collection,
    get_or_create_collection,
    move_object_to_collection,
    relink_collection,
    remove_collection_if_empty,
    restore_originals_from_vault,
    set_collection_excluded,
    set_collection_hidden,
    store_originals_in_vault,
    temporary_vault_evaluation,
)
from .zone_shield import is_protected_object

BITE_ROOT_PREFIX = "FDT_Bite_"
FINAL_ROOT_PREFIX = "FDT_Final_"
CUTTER_PROP = "fdt_is_cutter"
CUTTER_ROUGH_PROP = "fdt_cutter_rough"
RESULT_SOURCE_PROP = "fdt_source_name"
PIECE_COLOR_PROP = "fdt_piece_color"
STASHED_NAME_PROP = "fdt_stashed_name"
BAKED_SIG_PROP = "fdt_mesh_sig"
SOURCE_SIG_PROP = "fdt_source_sig"
MAX_BLENDER_NAME = 63

COLOR_PALETTE = CUTTER_COLOR_PALETTE


def get_active_brush_color(scene: bpy.types.Scene | None = None) -> tuple[float, float, float, float]:
    """Return the Scene's active painting brush RGBA color for newly created cutters."""
    sc = scene if scene is not None else getattr(bpy.context, "scene", None)
    settings = _get_settings(sc) if sc is not None else None
    raw = getattr(settings, "active_cutter_color", None) if settings is not None else None
    return normalize_rgba(raw, fallback=DEFAULT_CUTTER_COLOR)


def get_cutter_color(
    cutter: bpy.types.Object | None,
    entry: CutterEntry | None = None,
) -> tuple[float, float, float, float]:
    """Return the stored RGBA color for a cutter (with fallback for legacy zone-tagged objects)."""
    fallback = normalize_rgba(entry.color) if entry is not None else DEFAULT_CUTTER_COLOR
    if cutter is None:
        return fallback
    raw = cutter.get(CUTTER_COLOR_PROP)
    if raw is not None:
        return normalize_rgba(raw, fallback=fallback)
    legacy_z = cutter.get("fdt_cutter_zone")
    if legacy_z is not None:
        return legacy_zone_to_color(legacy_z)
    return fallback


def _assign_cutter_color(cutter: bpy.types.Object, rgba: tuple[float, float, float, float]) -> None:
    col = normalize_rgba(rgba)
    cutter[CUTTER_COLOR_PROP] = [col[0], col[1], col[2], 1.0]


def get_selected_session_cutters(
    context: bpy.types.Context | None,
    session: AppleBiteSession | None = None,
) -> list[bpy.types.Object]:
    """Return currently selected (or active) cutter objects belonging to the active session."""
    if context is None:
        return []
    sess = session if session is not None else load_session_readonly(getattr(context, "scene", None))
    known = {c.name for c in sess.cutters} if sess is not None else None
    result: list[bpy.types.Object] = []
    seen: set[bpy.types.Object] = set()
    for obj in list(getattr(context, "selected_objects", ()) or ()):
        if obj is None or obj in seen or not bool(obj.get(CUTTER_PROP, False)):
            continue
        if known is not None and obj.name not in known:
            continue
        seen.add(obj)
        result.append(obj)
    active = getattr(context, "active_object", None)
    if active is not None and active not in seen and bool(active.get(CUTTER_PROP, False)):
        if known is None or active.name in known:
            result.insert(0, active)
    return result


def get_active_session_cutter(
    context: bpy.types.Context | None,
    session: AppleBiteSession | None = None,
) -> bpy.types.Object | None:
    """Return the active cutter object if selected/active in the session, else None."""
    if context is None:
        return None
    sess = session if session is not None else load_session_readonly(getattr(context, "scene", None))
    known = {c.name for c in sess.cutters} if sess is not None else None
    active = getattr(context, "active_object", None)
    if active is not None and bool(active.get(CUTTER_PROP, False)):
        if known is None or active.name in known:
            return active
    for obj in getattr(context, "selected_objects", ()) or ():
        if obj is not None and bool(obj.get(CUTTER_PROP, False)):
            if known is None or obj.name in known:
                return obj
    return None


_ROUGH_WIRE_PREVIEW_UNTIL: dict[str, float] = {}
_ROUGH_WIRE_TIMER_ACTIVE: bool = False


def is_rough_wire_visible(cutter: bpy.types.Object, is_rough: bool) -> bool:
    """Return True if the cutter should render its full WIRE mesh; False hides rough mesh as clean BOUNDS."""
    if not is_rough:
        return True
    if cutter.mode == "EDIT":
        return True
    until = _ROUGH_WIRE_PREVIEW_UNTIL.get(cutter.name, 0.0)
    return until > 0.0 and time.monotonic() < until


def _rough_wire_hide_timer() -> float | None:
    """Debounced timer that hides rough wireframes back to BOUNDS once setting tweaks stop."""
    global _ROUGH_WIRE_TIMER_ACTIVE
    now = time.monotonic()
    next_wait: float | None = None
    for cname in list(_ROUGH_WIRE_PREVIEW_UNTIL.keys()):
        rem = _ROUGH_WIRE_PREVIEW_UNTIL[cname] - now
        if rem > 0.01:
            next_wait = rem if next_wait is None else min(next_wait, rem)
            continue
        _ROUGH_WIRE_PREVIEW_UNTIL.pop(cname, None)
        obj = bpy.data.objects.get(cname)
        if obj is not None and obj.type == "MESH":
            is_rough = bool(obj.get(CUTTER_ROUGH_PROP, False))
            want_disp = "WIRE" if is_rough_wire_visible(obj, is_rough) else "BOUNDS"
            if obj.display_type != want_disp:
                obj.display_type = want_disp
    if next_wait is not None:
        return min(max(next_wait, 0.05), 1.0)
    _ROUGH_WIRE_TIMER_ACTIVE = False
    wm = getattr(bpy.context, "window_manager", None)
    if wm is not None:
        for win in wm.windows:
            if win.screen is None:
                continue
            for area in win.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
    return None


def flash_rough_wire_preview(cutter_name: str | None = None, duration: float = 1.5) -> None:
    """Temporarily reveal a rough cutter's wireframe while actively tweaking its Rough settings."""
    global _ROUGH_WIRE_TIMER_ACTIVE
    if cutter_name:
        _ROUGH_WIRE_PREVIEW_UNTIL[cutter_name] = time.monotonic() + float(duration)
        obj = bpy.data.objects.get(cutter_name)
        if obj is not None and obj.type == "MESH" and obj.display_type != "WIRE":
            obj.display_type = "WIRE"
    if not bpy.app.background and not _ROUGH_WIRE_TIMER_ACTIVE and _ROUGH_WIRE_PREVIEW_UNTIL:
        _ROUGH_WIRE_TIMER_ACTIVE = True
        try:
            bpy.app.timers.register(_rough_wire_hide_timer, first_interval=min(float(duration), 0.5))
        except Exception:
            _ROUGH_WIRE_TIMER_ACTIVE = False


def apply_cutter_visuals(
    cutter: bpy.types.Object,
    color: tuple[float, float, float, float] | None = None,
    muted: bool = False,
    is_rough: bool | None = None,
) -> None:
    """Style a cutter with its RGBA color; hide noisy black rough wireframe when idle."""
    rough_flag = bool(cutter.get(CUTTER_ROUGH_PROP, False)) if is_rough is None else bool(is_rough)
    want_disp = "WIRE" if is_rough_wire_visible(cutter, rough_flag) else "BOUNDS"
    if cutter.display_type != want_disp:
        cutter.display_type = want_disp
    cutter.show_in_front = cutter.mode == "EDIT"
    cutter.hide_render = True
    r, g, b, _ = normalize_rgba(color, fallback=get_cutter_color(cutter))
    if muted:
        cutter.color = (0.45, 0.45, 0.45, 0.45)
    else:
        cutter.color = (r, g, b, 1.0)


def _sanitize_id(name: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_")
    return clean[:24] or "Session"


def _next_default_cutter_name(session: AppleBiteSession) -> str:
    """Return the next clean short cutter name: Cut_01, Cut_02, ... (never colliding)."""
    existing = set(bpy.data.objects.keys()) | {c.name for c in session.cutters} | {c.label for c in session.cutters}
    idx = 1
    while f"Cut_{idx:02d}" in existing:
        idx += 1
    return f"Cut_{idx:02d}"


def _park_session_cutters(session: AppleBiteSession) -> None:
    """Rename session cutters to internal ``_FDT_Cutter_<cid>`` names before baking/parking.

    Frees the exact user-chosen names in ``bpy.data.objects`` so baked Final pieces never get ``.001``.
    """
    for entry in session.cutters:
        obj = bpy.data.objects.get(entry.name)
        if obj is None:
            continue
        if not entry.cid:
            entry.cid = str(obj.get(CUTTER_ID_PROP, "") or "") or new_cutter_id()
            obj[CUTTER_ID_PROP] = entry.cid
        user_name = entry.label or obj.name
        if not obj.name.startswith(PARKED_CUTTER_PREFIX):
            user_name = obj.name
            entry.label = user_name
            obj[CUTTER_LABEL_PROP] = user_name
        parked_name = f"{PARKED_CUTTER_PREFIX}{entry.cid}"[:MAX_BLENDER_NAME]
        if obj.name != parked_name:
            old_name = obj.name
            obj.name = parked_name
            if old_name in _ROUGH_WIRE_PREVIEW_UNTIL:
                _ROUGH_WIRE_PREVIEW_UNTIL[obj.name] = _ROUGH_WIRE_PREVIEW_UNTIL.pop(old_name)
        entry.name = obj.name


def _unpark_session_cutters(session: AppleBiteSession) -> None:
    """Restore parked ``_FDT_Cutter_<cid>`` objects back to their exact user-chosen names on Re-edit."""
    for entry in session.cutters:
        obj = bpy.data.objects.get(entry.name)
        if obj is None and entry.cid:
            for cand in bpy.data.objects:
                if str(cand.get(CUTTER_ID_PROP, "") or "") == entry.cid:
                    obj = cand
                    break
        if obj is None:
            continue
        desired = (entry.label or str(obj.get(CUTTER_LABEL_PROP, "") or "")).strip()
        if desired and not desired.startswith(PARKED_CUTTER_PREFIX) and obj.name != desired:
            old_name = obj.name
            obj.name = desired[:MAX_BLENDER_NAME]
            if old_name in _ROUGH_WIRE_PREVIEW_UNTIL:
                _ROUGH_WIRE_PREVIEW_UNTIL[obj.name] = _ROUGH_WIRE_PREVIEW_UNTIL.pop(old_name)
        entry.name = obj.name
        entry.label = obj.name
        obj[CUTTER_LABEL_PROP] = obj.name


def _stash_session_baked_names(session: AppleBiteSession) -> None:
    """Temporarily rename this session's baked Final pieces during Re-edit so cutters can reuse their exact names."""
    final_col = session.get_collections().get("final")
    if final_col is None:
        return
    idx = 0
    for obj in list(final_col.objects):
        if str(obj.get(OBJ_SESSION_ID_PROP, "") or "") != session.session_id:
            continue
        if STASHED_NAME_PROP not in obj:
            obj[STASHED_NAME_PROP] = obj.name
        idx += 1
        stashed = f"_FDT_Baked_{session.session_id[:16]}_{idx:02d}"[:MAX_BLENDER_NAME]
        if obj.name != stashed:
            obj.name = stashed


def _unstash_session_baked_names(session: AppleBiteSession) -> None:
    """Restore baked Final piece names when pausing Re-edit without applying."""
    final_col = session.get_collections().get("final")
    if final_col is None:
        return
    for obj in list(final_col.objects):
        if str(obj.get(OBJ_SESSION_ID_PROP, "") or "") != session.session_id:
            continue
        orig_name = str(obj.get(STASHED_NAME_PROP, "") or "")
        if orig_name:
            if obj.name != orig_name:
                obj.name = orig_name[:MAX_BLENDER_NAME]
            del obj[STASHED_NAME_PROP]


def _set_boolean_solver(mod: bpy.types.BooleanModifier, prefer: str = "EXACT") -> None:
    """Assign a valid Boolean solver enum for Blender 5.2+ safely."""
    prop = mod.bl_rna.properties.get("solver")
    if prop is None:
        return
    valid = {item.identifier for item in prop.enum_items}
    candidates = [prefer, "EXACT", "FLOAT", "FAST", "MANIFOLD"]
    for cand in candidates:
        if cand in valid:
            mod.solver = cand
            if cand == "EXACT" and hasattr(mod, "use_hole_tolerant"):
                mod.use_hole_tolerant = True
            return


def safe_select_objects(
    context: bpy.types.Context,
    objects: Iterable[bpy.types.Object],
    active: bpy.types.Object | None = None,
) -> None:
    """Safely select only objects that are visible in the current view layer."""
    vl_objs = context.view_layer.objects
    for obj in list(context.selected_objects):
        try:
            obj.select_set(False)
        except RuntimeError:
            pass

    first_selected = None
    for obj in objects:
        if obj is None or obj.name not in vl_objs:
            continue
        if obj.hide_viewport or obj.hide_get():
            continue
        try:
            obj.select_set(True)
            if first_selected is None:
                first_selected = obj
        except RuntimeError:
            continue

    target_active = active if (active is not None and active.name in vl_objs) else first_selected
    if target_active is not None:
        try:
            vl_objs.active = target_active
        except RuntimeError:
            pass


def is_valid_target_mesh(obj: bpy.types.Object | None) -> bool:
    """Return True if obj can be used as a fresh Apple Bite target mesh."""
    if obj is None or obj.type != "MESH":
        return False
    if is_protected_object(obj):
        return False
    if bool(obj.get(CUTTER_PROP, False)):
        return False
    if RESULT_SOURCE_PROP in obj:
        return False
    return True


def detect_step1_action(context: bpy.types.Context) -> dict:
    """Inspect current selection for Step 1.

    Returns dict with keys:
    - mode: 'BOTH' | 'REEDIT' | 'START' | 'NONE'
    - session_id: str | None (when mode in ('REEDIT', 'BOTH'))
    - root_session_id: str | None (earliest root original session when mode in ('REEDIT', 'BOTH'))
    - targets: list[Object] (when mode in ('START', 'BOTH'))
    - button_label: str
    - reedit_label: str
    - reset_label: str
    - guide_text: str
    """
    selected = list(context.selected_objects)
    valid = [o for o in selected if is_valid_target_mesh(o)]

    found_sid = None
    for obj in selected:
        sid = find_session_id_for_object(obj)
        if sid is not None:
            found_sid = sid
            break

    root_sid = None
    reset_label = ""
    if found_sid is not None:
        root_ids, _family_ids = collect_related_session_family(context.scene, found_sid)
        root_sid = root_ids[0] if root_ids else found_sid
        reset_label = f"Reset to Original ({root_sid})"

    if found_sid is not None and valid:
        return {
            "mode": "BOTH",
            "session_id": found_sid,
            "root_session_id": root_sid,
            "targets": valid,
            "button_label": f"Cut Further ({len(valid)})",
            "reedit_label": f"Re-edit Previous ({found_sid})",
            "reset_label": reset_label,
            "guide_text": f"From '{found_sid}': cut further, or re-edit old cut",
        }

    if found_sid is not None:
        return {
            "mode": "REEDIT",
            "session_id": found_sid,
            "root_session_id": root_sid,
            "targets": [],
            "button_label": f"Re-edit Previous ({found_sid})",
            "reedit_label": f"Re-edit Previous ({found_sid})",
            "reset_label": reset_label,
            "guide_text": f"Found session '{found_sid}' — click to re-open old cutters",
        }

    if valid:
        preview_names = ", ".join(o.name for o in valid[:3])
        if len(valid) > 3:
            preview_names += f" +{len(valid) - 3}"
        return {
            "mode": "START",
            "session_id": None,
            "root_session_id": None,
            "targets": valid,
            "button_label": f"Start Apple Bite ({len(valid)})",
            "reedit_label": "",
            "reset_label": "",
            "guide_text": f"Ready to cut: {preview_names}",
        }

    return {
        "mode": "NONE",
        "session_id": None,
        "root_session_id": None,
        "targets": [],
        "button_label": "Select Meshes to Start",
        "reedit_label": "",
        "reset_label": "",
        "guide_text": "Step 1: Select 1 or more building meshes in 3D View",
    }


def _compute_true_matrix_world(obj: bpy.types.Object) -> Matrix:
    """Compute world matrix from matrix_basis + parent chain (never stale even inside hidden/excluded Vaults)."""
    mat = obj.matrix_basis.copy()
    cur = obj
    while cur.parent is not None:
        mat = cur.parent.matrix_basis @ cur.matrix_parent_inverse @ mat
        cur = cur.parent
    return mat


def compute_targets_bounds(targets: Iterable[bpy.types.Object]) -> tuple[Vector, Vector] | None:
    """Compute world-space `(min_v, max_v)` bounding box across all target meshes."""
    min_v = Vector((float("inf"), float("inf"), float("inf")))
    max_v = Vector((float("-inf"), float("-inf"), float("-inf")))
    found = False
    for obj in targets:
        if obj is None or obj.type != "MESH":
            continue
        mw = _compute_true_matrix_world(obj)
        for corner in obj.bound_box:
            wc = mw @ Vector(corner)
            min_v.x = min(min_v.x, wc.x)
            min_v.y = min(min_v.y, wc.y)
            min_v.z = min(min_v.z, wc.z)
            max_v.x = max(max_v.x, wc.x)
            max_v.y = max(max_v.y, wc.y)
            max_v.z = max(max_v.z, wc.z)
            found = True
    if not found:
        return None
    return min_v, max_v


def compute_targets_center(targets: Iterable[bpy.types.Object]) -> Vector:
    """Compute world-space bounding-box center across all target meshes."""
    bounds = compute_targets_bounds(targets)
    if bounds is None:
        return Vector((0.0, 0.0, 0.0))
    return (bounds[0] + bounds[1]) * 0.5


def get_apply_preview_summary(scene: bpy.types.Scene) -> dict:
    """Return a clean pre-Apply summary of what meshes & cut pieces will be created."""
    session = load_session_readonly(scene)
    if session is None:
        return {"main_count": 0, "piece_count": 0, "cutter_names": [], "active_cutters": 0, "muted_cutters": 0}

    settings = _get_settings(scene)
    keep_res = bool(settings.apply_keep_result) if settings else True
    keep_pcs = bool(settings.apply_keep_pieces) if settings else True

    existing_names = set(bpy.data.objects.keys())
    target_count = sum(1 for n in session.target_names if n in existing_names)
    cutter_names: list[str] = []
    active_c = 0
    muted_c = 0
    for entry in session.cutters:
        if entry.name not in existing_names:
            continue
        if entry.muted:
            muted_c += 1
        else:
            active_c += 1
            cutter_names.append(entry.display_name)

    return {
        "main_count": target_count if keep_res else 0,
        "piece_count": (active_c * target_count) if keep_pcs else 0,
        "cutter_names": cutter_names,
        "active_cutters": active_c,
        "muted_cutters": muted_c,
    }


def _get_settings(scene: bpy.types.Scene):
    return getattr(scene, "fdt_settings", None)


def _ensure_default_cut_material_nodes(mat: bpy.types.Material) -> None:
    """Ensure fallback FDT_CutFace_Mat shows a clear terracotta color in Material Preview & Solid."""
    mat.diffuse_color = (0.72, 0.32, 0.18, 1.0)
    try:
        mat.use_nodes = True
        nt = mat.node_tree
        if nt is not None:
            bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            if bsdf is not None:
                if "Base Color" in bsdf.inputs:
                    bsdf.inputs["Base Color"].default_value = (0.72, 0.32, 0.18, 1.0)
                if "Roughness" in bsdf.inputs:
                    bsdf.inputs["Roughness"].default_value = 0.85
    except Exception:
        pass


def _get_cut_material(scene: bpy.types.Scene) -> bpy.types.Material | None:
    settings = _get_settings(scene)
    if settings is not None and settings.cut_material is not None:
        return settings.cut_material
    mat = bpy.data.materials.get("FDT_CutFace_Mat")
    if mat is None:
        mat = bpy.data.materials.new(name="FDT_CutFace_Mat")
    _ensure_default_cut_material_nodes(mat)
    return mat


def assign_cut_material_to_objects(
    context: bpy.types.Context,
    objects: list[bpy.types.Object],
    material: bpy.types.Material | None,
) -> tuple[bool, str, int]:
    """Assign/replace cut-face material on already-applied meshes (only faces with fdt_orig < 0.5)."""
    if material is None:
        return False, "Please select a Cut Material first", 0

    mesh_objs = [o for o in objects if o is not None and o.type == "MESH" and o.data is not None]
    if not mesh_objs:
        return False, "Please select the model(s) whose cut faces should get the material", 0

    updated_objs = 0
    total_faces = 0
    fallback_mat = bpy.data.materials.get("FDT_CutFace_Mat")

    for obj in mesh_objs:
        mesh = obj.data
        if len(mesh.polygons) == 0:
            continue

        target_poly_indices: list[int] = []
        orig_attr = mesh.attributes.get(ORIG_ATTR_NAME)
        if orig_attr is not None and orig_attr.domain == "FACE" and len(orig_attr.data) == len(mesh.polygons):
            vals = [1.0] * len(mesh.polygons)
            orig_attr.data.foreach_get("value", vals)
            target_poly_indices = [i for i, v in enumerate(vals) if v < 0.5]
        elif fallback_mat is not None:
            fb_idx = next((i for i, m in enumerate(mesh.materials) if m == fallback_mat), -1)
            if fb_idx >= 0:
                target_poly_indices = [p.index for p in mesh.polygons if p.material_index == fb_idx]

        if not target_poly_indices:
            continue

        # Find or append material slot (replace FDT_CutFace_Mat slot if it exists and is unused elsewhere)
        slot_idx = next((i for i, m in enumerate(mesh.materials) if m == material), -1)
        if slot_idx < 0:
            mesh.materials.append(material)
            slot_idx = len(mesh.materials) - 1

        for pi in target_poly_indices:
            mesh.polygons[pi].material_index = slot_idx

        mesh.update()
        updated_objs += 1
        total_faces += len(target_poly_indices)

    if updated_objs == 0:
        return False, "No cut faces (fdt_orig) found on the selected pieces", 0

    return True, f"Applied material '{material.name}' to {total_faces} cut face(s) on {updated_objs} object(s)", updated_objs


def init_cutter_rough_settings(
    cutter: bpy.types.Object,
    scene: bpy.types.Scene | None,
    ref_cutter: bpy.types.Object | None = None,
) -> None:
    """Initialize a newly created cutter's per-object fdt_rough from ref_cutter or scene defaults."""
    cr = getattr(cutter, "fdt_rough", None)
    if cr is None:
        return
    from .. import props as _props

    prev = getattr(_props, "_LOADING_CUTTER_ROUGH", False)
    _props._LOADING_CUTTER_ROUGH = True
    try:
        ref_r = getattr(ref_cutter, "fdt_rough", None) if ref_cutter is not None else None
        if ref_r is not None:
            cr.inward_depth = float(ref_r.inward_depth)
            cr.jaggedness = float(ref_r.jaggedness)
            cr.noise_scale = float(ref_r.noise_scale)
            cr.detail = max(1, min(3, int(ref_r.detail)))
            cr.seed = float(ref_r.seed)
            return
        settings = _get_settings(scene) if scene is not None else None
        if settings is not None:
            cr.inward_depth = float(getattr(settings, "rough_inward_ratio", 0.0))
            cr.jaggedness = float(getattr(settings, "rough_jaggedness", 0.45))
            cr.noise_scale = float(getattr(settings, "rough_scale", 2.5))
            cr.detail = max(1, min(3, int(getattr(settings, "rough_subdiv", 2))))
            cr.seed = float(getattr(settings, "rough_seed", 0.0))
    finally:
        _props._LOADING_CUTTER_ROUGH = prev


def get_active_rough_cutter(
    context: bpy.types.Context | None,
    session: AppleBiteSession | None,
) -> tuple[bpy.types.Object | None, bool]:
    """Return (cutter_obj, is_rough) for the active/selected cutter in the session (or first rough cutter)."""
    if session is None or not session.cutters:
        return None, False
    by_name = {c.name: c for c in session.cutters}

    active = getattr(context, "active_object", None) if context is not None else None
    if active is not None and active.name in by_name:
        return active, bool(by_name[active.name].rough)

    selected = list(getattr(context, "selected_objects", []) or []) if context is not None else []
    for obj in selected:
        if obj is not None and obj.name in by_name:
            return obj, bool(by_name[obj.name].rough)

    # Fallback: first rough cutter in the session
    for entry in session.cutters:
        if entry.rough:
            obj = bpy.data.objects.get(entry.name)
            if obj is not None:
                return obj, True
    return None, False


def _ensure_rough_modifier(
    cutter: bpy.types.Object,
    scene: bpy.types.Scene,
    is_rough: bool,
    preview_mode: bool = True,
) -> None:
    settings = _get_settings(scene)
    mod_name = "FDT_RoughCutter"
    mod = cutter.modifiers.get(mod_name)

    if not is_rough:
        if mod is not None:
            cutter.modifiers.remove(mod)
        return

    if mod is None or mod.type != "NODES":
        if mod is not None:
            cutter.modifiers.remove(mod)
        mod = cutter.modifiers.new(name=mod_name, type="NODES")
    mod.node_group = ensure_rough_cutter_group()

    cr = getattr(cutter, "fdt_rough", None)
    if cr is not None:
        inward = float(cr.inward_depth)
        jagged = float(cr.jaggedness)
        scale = float(cr.noise_scale)
        detail = max(1, min(3, int(cr.detail)))
        seed = float(cr.seed)
    elif settings is not None:
        inward = float(getattr(settings, "rough_inward_ratio", 0.0))
        jagged = float(getattr(settings, "rough_jaggedness", 0.45))
        scale = float(getattr(settings, "rough_scale", 1.5))
        detail = max(1, min(3, int(getattr(settings, "rough_subdiv", 2))))
        seed = float(getattr(settings, "rough_seed", 0.0))
    else:
        return

    set_modifier_socket(mod, "Inward Depth", inward)
    set_modifier_socket(mod, "Jaggedness", jagged)
    set_modifier_socket(mod, "Noise Scale", scale)
    set_modifier_socket(mod, "Detail", detail)
    set_modifier_socket(mod, "Seed", seed)


def _ensure_mark_and_uv_stack(
    obj: bpy.types.Object,
    scene: bpy.types.Scene,
    bool_ops: list[tuple[str, bpy.types.Object]],
    solver: str = "EXACT",
) -> None:
    """Rebuild clean non-destructive stack: MarkOrig -> Booleans -> CutFaceUV."""
    obj.modifiers.clear()

    m_orig = obj.modifiers.new(name="FDT_MarkOrig", type="NODES")
    m_orig.node_group = ensure_mark_orig_group()

    for idx, (op_type, cutter_obj) in enumerate(bool_ops):
        m_bool = obj.modifiers.new(name=f"FDT_Bool_{idx:02d}_{op_type}", type="BOOLEAN")
        m_bool.operation = op_type
        m_bool.operand_type = "OBJECT"
        m_bool.object = cutter_obj
        _set_boolean_solver(m_bool, prefer=solver)

    cut_mat = _get_cut_material(scene)
    settings = _get_settings(scene)
    tpm = float(settings.texel_per_meter) if settings else 512.0
    tex_size = float(settings.texture_size) if settings else 1024.0

    m_uv = obj.modifiers.new(name="FDT_CutFaceUV", type="NODES")
    m_uv.node_group = ensure_cut_face_uv_group()
    if cut_mat is not None:
        set_modifier_socket(m_uv, "Cut Material", cut_mat)
    set_modifier_socket(m_uv, "Texel Per Meter", tpm)
    set_modifier_socket(m_uv, "Texture Size", tex_size)


def _create_working_copy(
    source_obj: bpy.types.Object,
    name: str,
    target_col: bpy.types.Collection,
    session_id: str,
) -> bpy.types.Object:
    mesh_copy = source_obj.data.copy()
    mesh_copy.name = f"{name}_Mesh"
    obj = bpy.data.objects.new(name, mesh_copy)
    obj.matrix_world = _compute_true_matrix_world(source_obj)
    obj[RESULT_SOURCE_PROP] = source_obj.name
    obj[OBJ_SESSION_ID_PROP] = session_id
    obj[SOURCE_SIG_PROP] = _encode_mesh_sig(source_obj)
    target_col.objects.link(obj)
    return obj


def _encode_mesh_sig(obj: bpy.types.Object | None) -> str:
    """Serialize a pointer-free mesh geometry/topology fingerprint for edit detection."""
    fp = rust_bridge.compute_mesh_fingerprint(obj, include_pointer=False)
    return json.dumps(fp)


def _stamp_mesh_sig(obj: bpy.types.Object | None) -> None:
    """Record current mesh geometry fingerprint on a baked Final or paused Result object."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        return
    obj[BAKED_SIG_PROP] = _encode_mesh_sig(obj)


def _is_mesh_edited_since_stamp(obj: bpy.types.Object | None) -> bool:
    """Return True if `obj` was stamped previously and its mesh/transform has since changed."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        return False
    stamped = obj.get(BAKED_SIG_PROP)
    if not stamped:
        return False
    return str(stamped) != _encode_mesh_sig(obj)


def detect_external_mesh_edits(session: AppleBiteSession | None) -> list[str]:
    """Return names of baked Final or paused Result meshes edited externally after Pause/Apply."""
    if session is None:
        return []
    cols = session.get_collections()
    edited: list[str] = []
    seen: set[str] = set()

    final_col = cols.get("final")
    if final_col is not None:
        for obj in final_col.objects:
            if str(obj.get(OBJ_SESSION_ID_PROP, "") or "") != session.session_id:
                continue
            if obj.name not in seen and _is_mesh_edited_since_stamp(obj):
                seen.add(obj.name)
                edited.append(obj.name)

    results_col = cols.get("results")
    if results_col is not None:
        for obj in results_col.objects:
            if obj.name not in seen and _is_mesh_edited_since_stamp(obj):
                seen.add(obj.name)
                edited.append(obj.name)

    return edited


def can_auto_sync_res_edits(session: AppleBiteSession | None) -> bool:
    """Return True when session is paused before first Apply with 0 active cutters (safe 1:1 sync)."""
    if session is None:
        return False
    cols = session.get_collections()
    final_col = cols.get("final")
    has_baked_self = (
        final_col is not None
        and any(str(o.get(OBJ_SESSION_ID_PROP, "")) == session.session_id for o in final_col.objects)
    )
    if has_baked_self:
        return False
    return len(session.get_valid_cutters(include_muted=False)) == 0


def _refresh_working_copy_from_source(
    res_obj: bpy.types.Object,
    source_obj: bpy.types.Object,
) -> None:
    """Replace `res_obj.data` with a fresh copy of `source_obj.data` and sync transform/sig."""
    if res_obj.type != "MESH" or source_obj.type != "MESH" or source_obj.data is None:
        return
    old_m = res_obj.data
    new_m = source_obj.data.copy()
    new_m.name = f"{res_obj.name}_Mesh"[:MAX_BLENDER_NAME]
    res_obj.data = new_m
    res_obj.matrix_world = _compute_true_matrix_world(source_obj)
    res_obj[SOURCE_SIG_PROP] = _encode_mesh_sig(source_obj)
    if old_m is not None and old_m.users == 0:
        bpy.data.meshes.remove(old_m)


def _ensure_history_pass_containers(
    view_layer: bpy.types.ViewLayer,
    scene: bpy.types.Scene,
    root_session_id: str,
    session_id: str,
) -> tuple[bpy.types.Collection, bpy.types.Collection, bpy.types.Collection, bpy.types.Collection]:
    """Ensure _FDT_History / FDT_Hist_<Root> / FDT_Pass_<sid> / FDT_Vault_<sid> exist and stay excluded."""
    history_root = get_or_create_collection(HISTORY_ROOT_NAME, parent=scene.collection, color_tag="COLOR_01")
    hist_group = get_or_create_collection(
        f"{HISTORY_GROUP_PREFIX}{root_session_id}",
        parent=history_root,
        color_tag="COLOR_02",
    )
    pass_col = get_or_create_collection(
        f"{PASS_COL_PREFIX}{session_id}",
        parent=hist_group,
        color_tag="COLOR_02",
    )
    vault_col = create_vault_collection(view_layer, session_id, parent_col=pass_col)
    set_collection_excluded(view_layer, history_root, True)
    return history_root, hist_group, pass_col, vault_col


def _ensure_active_workspace(
    view_layer: bpy.types.ViewLayer,
    scene: bpy.types.Scene,
    session_id: str,
    existing_cutters_col: bpy.types.Collection | None = None,
) -> tuple[bpy.types.Collection, bpy.types.Collection, bpy.types.Collection, bpy.types.Collection]:
    """Create ephemeral _FDT_Active workspace for live editing (Results + Pieces + active Cutters)."""
    active_root = get_or_create_collection(ACTIVE_ROOT_NAME, parent=scene.collection, color_tag="COLOR_03")
    set_collection_excluded(view_layer, active_root, False)

    if existing_cutters_col is not None:
        cutters_col = existing_cutters_col
        relink_collection(cutters_col, active_root)
    else:
        cutters_col = get_or_create_collection(f"FDT_Cutters_{session_id}", parent=active_root, color_tag="COLOR_03")
    set_collection_excluded(view_layer, cutters_col, False)

    results_col = get_or_create_collection(f"FDT_Results_{session_id}", parent=active_root, color_tag="COLOR_05")
    pieces_col = get_or_create_collection(f"FDT_Pieces_{session_id}", parent=active_root, color_tag="COLOR_06")
    set_collection_excluded(view_layer, results_col, False)
    set_collection_excluded(view_layer, pieces_col, False)
    return active_root, cutters_col, results_col, pieces_col


def _teardown_active_workspace(
    view_layer: bpy.types.ViewLayer,
    session: AppleBiteSession,
    park_cutters_in_pass: bool = True,
) -> None:
    """Remove ephemeral Results/Pieces/_FDT_Active and return Cutters back under the Pass history collection."""
    cols = session.get_collections()
    root_col = cols.get("root")
    vault_col = cols.get("vault")
    cutters_col = cols.get("cutters")

    # 1. Always delete ephemeral working objects & collections (rebuilt from Vault + Cutters on Re-edit)
    for key in ("results", "pieces"):
        col = cols.get(key)
        if col is None:
            continue
        _remove_objects_in_collection(col)
        try:
            bpy.data.collections.remove(col)
        except ReferenceError:
            pass

    # 2. Park Cutters back inside the Pass collection and keep History excluded
    if park_cutters_in_pass and cutters_col is not None and root_col is not None:
        relink_collection(cutters_col, root_col)
        set_collection_hidden(view_layer, cutters_col, True)

    if vault_col is not None:
        if root_col is not None:
            relink_collection(vault_col, root_col)
        set_collection_hidden(view_layer, vault_col, True)

    if session.is_legacy:
        if root_col is not None:
            set_collection_excluded(view_layer, root_col, True)
    else:
        history_root = bpy.data.collections.get(HISTORY_ROOT_NAME)
        if history_root is not None:
            set_collection_excluded(view_layer, history_root, True)

    # 3. Clean up _FDT_Active container if empty
    remove_collection_if_empty(bpy.data.collections.get(ACTIVE_ROOT_NAME))


def _remove_session_baked_objects(
    final_col: bpy.types.Collection | None,
    session_id: str,
    include_untagged: bool = False,
) -> int:
    """Remove ONLY baked objects in final_col belonging to session_id (preserving sibling passes)."""
    if final_col is None:
        return 0
    removed = 0
    for obj in list(final_col.objects):
        owner_sid = str(obj.get(OBJ_SESSION_ID_PROP, "") or "")
        if owner_sid == session_id or (include_untagged and not owner_sid):
            _remove_object_and_orphan_mesh(obj)
            removed += 1
    return removed


def enter_session(
    context: bpy.types.Context,
    target_objects: list[bpy.types.Object] | None = None,
    session_id: str | None = None,
) -> tuple[bool, str, AppleBiteSession | None]:
    """Start a new Apple Bite session on 1 or multiple mesh objects (unified _FDT_History + 1 Final per Root)."""
    scene = context.scene
    existing = load_session(scene)
    if existing is not None:
        return True, f"Resumed active session '{existing.session_id}'", existing

    if target_objects is None:
        candidates = list(context.selected_objects)
        if not candidates and context.active_object is not None:
            candidates = [context.active_object]
    else:
        candidates = list(target_objects)

    valid_targets = [obj for obj in candidates if is_valid_target_mesh(obj)]
    if not valid_targets:
        return False, "Please select at least 1 building mesh before starting the cut", None

    # Ensure matrix_world is up-to-date before cloning transforms
    context.view_layer.update()

    # Detect whether this is a Cut Further pass on already-baked piece(s)
    parent_sid = ""
    root_sid = ""
    pass_index = 1
    inherited_final_col = ""
    for orig in valid_targets:
        found = find_session_id_for_object(orig)
        if found:
            parent_sid = found
            parent_sess = load_stored_session_by_id(found)
            if parent_sess is not None:
                root_ids, family_ids = collect_related_session_family(scene, found)
                root_sid = root_ids[0] if root_ids else parent_sess.effective_root_id
                all_s = load_all_stored_sessions(scene)
                max_p = max((all_s[fid].pass_index for fid in family_ids if fid in all_s), default=1)
                pass_index = max_p + 1
                root_s = all_s.get(root_sid) or parent_sess
                inherited_final_col = root_s.final_col_name or f"{FINAL_ROOT_PREFIX}{root_sid}"
            break

    if session_id is None:
        base = _sanitize_id(valid_targets[0].name)
        session_id = base
        counter = 1
        while (
            f"{PASS_COL_PREFIX}{session_id}" in bpy.data.collections
            or f"{BITE_ROOT_PREFIX}{session_id}" in bpy.data.collections
            or f"FDT_Vault_{session_id}" in bpy.data.collections
        ):
            counter += 1
            session_id = f"{base}_{counter:02d}"

    if not root_sid:
        root_sid = session_id
    final_col_name = inherited_final_col or f"{FINAL_ROOT_PREFIX}{root_sid}"

    _hist_root, _hist_group, pass_col, vault_col = _ensure_history_pass_containers(
        context.view_layer, scene, root_sid, session_id
    )
    _active_root, cutters_col, results_col, pieces_col = _ensure_active_workspace(
        context.view_layer, scene, session_id
    )

    # Store originals safely in the protected vault (hidden inside _FDT_History)
    store_originals_in_vault(context.view_layer, vault_col, valid_targets)

    # Create working Result objects for each target inside _FDT_Active
    result_objs: list[bpy.types.Object] = []
    for orig in valid_targets:
        res_name = f"FDT_Res_{orig.name}"[:MAX_BLENDER_NAME]
        res_obj = _create_working_copy(orig, res_name, results_col, session_id)
        result_objs.append(res_obj)

    session = AppleBiteSession(
        session_id=session_id,
        root_col_name=pass_col.name,
        vault_col_name=vault_col.name,
        cutters_col_name=cutters_col.name,
        results_col_name=results_col.name,
        pieces_col_name=pieces_col.name,
        final_col_name=final_col_name,
        target_names=[obj.name for obj in valid_targets],
        cutters=[],
        root_session_id=root_sid,
        parent_session_id=parent_sid,
        pass_index=pass_index,
        is_legacy=False,
    )
    save_session(scene, session)
    profiler.record_marker("ENTER_SESSION", f"{session_id} ({len(valid_targets)} targets)")
    with profiler.action_scope("ENTER_SESSION", session_id):
        rebuild_session(context)
    safe_select_objects(context, result_objs)
    return True, f"Cutting {len(valid_targets)} piece(s) — press '+ Add Box Cutter' to get started", session


_REEDIT_KEEP_VISIBLE_TYPES = frozenset({"CAMERA", "LIGHT", "LIGHT_PROBE"})


def _collect_session_objects(session: AppleBiteSession) -> set[bpy.types.Object]:
    """Return every working/cutter/vault Blender object belonging to `session` (excludes shared Final)."""
    cols = session.get_collections()
    objs: set[bpy.types.Object] = set()
    for key in ("cutters", "results", "pieces", "vault"):
        col = cols.get(key)
        if col is not None:
            objs.update(col.all_objects)
    return objs


def _isolate_reedit_session_objects(
    context: bpy.types.Context,
    session: AppleBiteSession,
) -> list[str]:
    """Hide all currently visible non-session objects so Re-edit focuses solely on this session."""
    view_layer = getattr(context, "view_layer", None)
    if view_layer is None:
        return list(session.reedit_hidden_names)
    session_objs = _collect_session_objects(session)
    recorded = list(session.reedit_hidden_names)
    recorded_set = set(recorded)

    for obj in list(view_layer.objects):
        if obj in session_objs:
            continue
        if obj.type in _REEDIT_KEEP_VISIBLE_TYPES:
            continue
        if obj.hide_viewport:
            continue
        try:
            if obj.hide_get():
                continue
            obj.hide_set(True)
            if obj.name not in recorded_set:
                recorded.append(obj.name)
                recorded_set.add(obj.name)
        except Exception:
            pass

    session.reedit_hidden_names = recorded
    return recorded


def _restore_reedit_hidden_objects(session: AppleBiteSession | None) -> int:
    """Restore visibility of all non-session objects temporarily hidden when entering Re-edit."""
    if session is None or not session.reedit_hidden_names:
        return 0
    hidden_set = set(session.reedit_hidden_names)
    restored = 0
    for obj in bpy.data.objects:
        if obj.name not in hidden_set:
            continue
        try:
            obj.hide_set(False)
            restored += 1
        except Exception:
            pass
    session.reedit_hidden_names.clear()
    return restored


def resume_session(
    context: bpy.types.Context,
    session_id: str,
    rollback_descendants: bool = False,
) -> tuple[bool, str, AppleBiteSession | None]:
    """Re-open an exited or already-applied Apple Bite pass for further editing.

    If child Cut Further passes exist on top of this pass:
    - When `rollback_descendants=False`, blocks safely and reports the child count.
    - When `rollback_descendants=True`, cleanly rolls back descendant passes bottom-up first.
    """
    scene = context.scene
    sess = load_stored_session_by_id(session_id)
    if sess is None:
        return False, f"Cut session data for '{session_id}' not found", None

    descendants = get_descendant_sessions(scene, session_id)
    if descendants:
        if not rollback_descendants:
            return (
                False,
                f"งานตัด '{session_id}' มี Cut Further ต่อยอดอยู่ {len(descendants)} ขั้น — กรุณายืนยันการย้อนขั้นลูกก่อนแก้ไข",
                None,
            )
        for dsid in descendants:
            undo_pass(context, dsid, _allow_descendants=False)
        sess = load_stored_session_by_id(session_id)
        if sess is None:
            return False, f"ไม่พบข้อมูลงานตัด '{session_id}' หลังย้อนขั้นลูก", None

    prev_active = load_session(scene)
    if prev_active is not None and prev_active.session_id != sess.session_id:
        _restore_reedit_hidden_objects(prev_active)
        _teardown_active_workspace(context.view_layer, prev_active, park_cutters_in_pass=True)

    cols = sess.get_collections()
    # Exclude & hide baked Final collection during Re-edit so user ONLY sees live working cuts (zero overlap!)
    if cols.get("final") is not None:
        set_collection_excluded(context.view_layer, cols["final"], True)

    # Free user-chosen names from Final pieces and restore them onto the cutters for Re-edit
    _stash_session_baked_names(sess)
    _unpark_session_cutters(sess)

    # Recreate ephemeral _FDT_Active workspace (Results + Pieces + temporarily relinked Cutters)
    _active_root, cutters_col, results_col, pieces_col = _ensure_active_workspace(
        context.view_layer,
        scene,
        sess.session_id,
        existing_cutters_col=cols.get("cutters"),
    )
    sess.cutters_col_name = cutters_col.name
    sess.results_col_name = results_col.name
    sess.pieces_col_name = pieces_col.name

    # Keep vault strictly hidden & protected
    if cols.get("vault") is not None:
        set_collection_hidden(context.view_layer, cols["vault"], True)

    # Isolate view to ONLY this re-edited session (hides baked Final pieces & all other objects)
    _isolate_reedit_session_objects(context, sess)

    # If paused before first Apply with 0 active cutters and user edited FDT_Res_*,
    # auto-sync those topology edits cleanly back into the uncut Vault originals!
    synced_from_res = 0
    if can_auto_sync_res_edits(sess) and cols.get("results") is not None and cols.get("vault") is not None:
        vault_by_name = {o.name: o for o in cols["vault"].objects if o.type == "MESH"}
        for res_obj in list(cols["results"].objects):
            if not _is_mesh_edited_since_stamp(res_obj):
                continue
            src_name = str(res_obj.get(RESULT_SOURCE_PROP, "") or "")
            orig = vault_by_name.get(src_name)
            if orig is None or orig.data is None or res_obj.data is None:
                continue
            old_m = orig.data
            new_m = res_obj.data.copy()
            new_m.name = old_m.name if old_m.users <= 1 else f"{orig.name}_Mesh"[:MAX_BLENDER_NAME]
            orig.data = new_m
            orig.matrix_world = _compute_true_matrix_world(res_obj)
            if old_m is not None and old_m.users == 0:
                bpy.data.meshes.remove(old_m)
            rust_bridge.invalidate_session_targets(sess.session_id, [orig.name])
            synced_from_res += 1

    # Flush view-layer / depsgraph so newly un-excluded cutters & modifiers evaluate cleanly
    context.view_layer.update()

    save_session(scene, sess)
    rebuild_session(context, force_refresh_source=(synced_from_res > 0))

    # Select cutters (or results if no cutters) so user can immediately edit
    cutters = [c for c, _ in sess.get_valid_cutters(include_muted=True)]
    if cutters:
        safe_select_objects(context, [cutters[-1]], active=cutters[-1])
    elif results_col is not None:
        safe_select_objects(context, list(results_col.objects))

    if synced_from_res > 0:
        return True, f"Re-opened '{session_id}' and synced {synced_from_res} edited mesh(es) into source", sess
    return True, f"Re-opened cut session '{session_id}' for editing", sess


def enter_edit_source_mode(context: bpy.types.Context) -> tuple[bool, str]:
    """Temporarily reveal the uncut Vault source mesh(es) for non-destructive topology editing.

    Keeps `_FDT_History` excluded by relinking only this session's Vault under `_FDT_Active`,
    hides working Results/Pieces, and locks Cutters as non-selectable reference wireframes.
    """
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return False, "No open Apple Bite cut job"
    if session.editing_source:
        return True, "Already editing source mesh"

    if context.mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except RuntimeError as exc:
            print(f"[FullDestruc_Tool] enter_edit_source mode_set(OBJECT) skipped: {exc}")

    cols = session.get_collections()
    vault_col = cols.get("vault")
    results_col = cols.get("results")
    pieces_col = cols.get("pieces")
    if vault_col is None:
        return False, "Original Vault collection not found for this session"

    targets = session.get_target_objects()
    if not targets:
        return False, "No source mesh found in Vault"

    with live_sync.suspend():
        active_root = get_or_create_collection(ACTIVE_ROOT_NAME, parent=scene.collection, color_tag="COLOR_03")
        set_collection_excluded(context.view_layer, active_root, False)

        # Hide working Results & Pieces so only the true uncut source mesh is visible
        if results_col is not None:
            set_collection_hidden(context.view_layer, results_col, True)
        if pieces_col is not None:
            set_collection_hidden(context.view_layer, pieces_col, True)

        # Relink ONLY this session's Vault under _FDT_Active so other buildings' history stays excluded
        relink_collection(vault_col, active_root)
        set_collection_excluded(context.view_layer, vault_col, False)
        for orig in targets:
            orig.hide_viewport = False
            try:
                orig.hide_set(False)
            except RuntimeError as exc:
                print(f"[FullDestruc_Tool] enter_edit_source hide_set skipped for '{orig.name}': {exc}")

        # Lock Cutters as non-selectable wireframe guides so artist sees cut boundaries while modeling
        sel_backup: dict[str, bool] = {}
        for entry in session.cutters:
            c_obj = bpy.data.objects.get(entry.name)
            if c_obj is None or c_obj.type != "MESH":
                continue
            sel_backup[c_obj.name] = bool(c_obj.hide_select)
            c_obj.hide_select = True
            c_obj.display_type = "WIRE"

        session.edit_source_cutter_select = sel_backup
        session.editing_source = True
        save_session(scene, session)
        context.view_layer.update()

    safe_select_objects(context, targets, active=targets[0])
    if len(targets) == 1:
        try:
            bpy.ops.object.mode_set(mode="EDIT")
        except RuntimeError as exc:
            print(f"[FullDestruc_Tool] enter_edit_source mode_set(EDIT) skipped: {exc}")

    return True, f"Editing source mesh ({len(targets)}) — click 'Back to Cut' when done"


def exit_edit_source_mode(
    context: bpy.types.Context,
    rebuild: bool = True,
) -> tuple[bool, str]:
    """Commit source mesh topology edits, return Vault to _FDT_History, and rebuild cuts."""
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return False, "No open Apple Bite cut job"
    if not session.editing_source:
        return True, "Already in Cut Mode"

    # Flush any Edit Mode BMesh changes into orig.data before parking Vault
    if context.mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except RuntimeError as exc:
            print(f"[FullDestruc_Tool] exit_edit_source mode_set(OBJECT) skipped: {exc}")

    cols = session.get_collections()
    root_col = cols.get("root")
    vault_col = cols.get("vault")
    results_col = cols.get("results")
    pieces_col = cols.get("pieces")

    with live_sync.suspend():
        if vault_col is not None:
            if root_col is not None:
                relink_collection(vault_col, root_col)
            set_collection_hidden(context.view_layer, vault_col, True)

        if not session.is_legacy:
            history_root = bpy.data.collections.get(HISTORY_ROOT_NAME)
            if history_root is not None:
                set_collection_excluded(context.view_layer, history_root, True)

        if results_col is not None:
            set_collection_hidden(context.view_layer, results_col, False)
        if pieces_col is not None:
            set_collection_hidden(context.view_layer, pieces_col, False)

        # Restore Cutter selectability & normal visuals
        saved_sel = dict(session.edit_source_cutter_select or {})
        for entry in session.cutters:
            c_obj = bpy.data.objects.get(entry.name)
            if c_obj is None or c_obj.type != "MESH":
                continue
            c_obj.hide_select = bool(saved_sel.get(c_obj.name, False))
            apply_cutter_visuals(c_obj, get_cutter_color(c_obj, entry), muted=entry.muted)

        session.edit_source_cutter_select.clear()
        session.editing_source = False
        rust_bridge.invalidate_session_targets(session.session_id)
        save_session(scene, session)
        context.view_layer.update()

    if rebuild:
        rebuild_session(context, force_refresh_source=True)
        cutters = [c for c, _ in session.get_valid_cutters(include_muted=True)]
        if cutters:
            safe_select_objects(context, [cutters[-1]], active=cutters[-1])
        elif results_col is not None:
            safe_select_objects(context, list(results_col.objects))

    return True, "Returned to Cut Mode with updated source topology"


def _remove_objects_in_collection(col: bpy.types.Collection | None) -> None:
    if col is None:
        return
    for obj in list(col.objects):
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if data is not None and data.users == 0 and isinstance(data, bpy.types.Mesh):
            bpy.data.meshes.remove(data)


def _uv_scale_for_scene(scene: bpy.types.Scene) -> float:
    settings = _get_settings(scene)
    if settings is None:
        return 0.5
    texel = float(getattr(settings, "texel_per_meter", 512.0) or 512.0)
    tex_size = max(float(getattr(settings, "texture_size", 1024.0) or 1024.0), 1.0)
    return texel / tex_size


def _clear_fdt_modifiers(obj: bpy.types.Object) -> None:
    for mod in list(obj.modifiers):
        if mod.name.startswith("FDT_"):
            obj.modifiers.remove(mod)


def _sync_rust_session(
    scene: bpy.types.Scene,
    session: AppleBiteSession,
    depsgraph: bpy.types.Depsgraph | None,
    recreate_pieces: bool = False,
    is_live: bool = False,
    force_write: bool = False,
    include_edges: bool | None = None,
    apply_custom_normals: bool = True,
) -> bool:
    """Evaluate all targets & active cutters via the Rust Boolean Engine (O(N) single-pass split)."""
    cols = session.get_collections()
    results_col = cols["results"]
    pieces_col = cols["pieces"]
    if not results_col or not pieces_col:
        return False

    active_cutters = session.get_valid_cutters(include_muted=False)
    cutter_objs = [c_obj for c_obj, _ in active_cutters]
    targets = session.get_target_objects()
    cut_mat = _get_cut_material(scene)
    uv_scale = _uv_scale_for_scene(scene)

    # Map existing Result objects by source name
    res_by_source: dict[str, bpy.types.Object] = {}
    for obj in list(results_col.objects):
        src = obj.get(RESULT_SOURCE_PROP)
        if src:
            res_by_source[str(src)] = obj

    # Map existing Piece objects by (source_name, cutter_name) so live dragging updates in-place
    if recreate_pieces:
        _remove_objects_in_collection(pieces_col)
    piece_map: dict[tuple[str, str], bpy.types.Object] = {}
    for obj in list(pieces_col.objects):
        src = str(obj.get(RESULT_SOURCE_PROP, ""))
        cname = str(obj.get("fdt_piece_cutter", ""))
        if src and cname:
            piece_map[(src, cname)] = obj

    valid_piece_keys: set[tuple[str, str]] = set()

    for orig in targets:
        res_obj = res_by_source.get(orig.name)
        if res_obj is None:
            res_name = f"FDT_Res_{orig.name}"[:MAX_BLENDER_NAME]
            res_obj = _create_working_copy(orig, res_name, results_col, session.session_id)
        _clear_fdt_modifiers(res_obj)
        orig_mw = _compute_true_matrix_world(orig)
        res_obj.matrix_world = orig_mw.copy()

        target_piece_objs: list[bpy.types.Object] = []
        for idx, (cutter_obj, rgba) in enumerate(active_cutters):
            key = (orig.name, cutter_obj.name)
            valid_piece_keys.add(key)
            p_obj = piece_map.get(key)
            if p_obj is None:
                piece_name = f"FDT_Piece_{orig.name}_{cutter_obj.name}"[:MAX_BLENDER_NAME]
                p_obj = _create_working_copy(orig, piece_name, pieces_col, session.session_id)
                piece_map[key] = p_obj
            _clear_fdt_modifiers(p_obj)
            p_obj.matrix_world = orig_mw.copy()
            p_obj[PIECE_COLOR_PROP] = [rgba[0], rgba[1], rgba[2], 1.0]
            p_obj.color = (rgba[0], rgba[1], rgba[2], 1.0)
            p_obj["fdt_piece_cutter"] = cutter_obj.name
            p_obj["fdt_piece_cutter_id"] = str(cutter_obj.get(CUTTER_ID_PROP, "") or "")
            target_piece_objs.append(p_obj)

        rust_bridge.evaluate_target_with_cutters(
            session_id=session.session_id,
            target_obj=orig,
            cutter_objs=cutter_objs,
            depsgraph=depsgraph,
            cut_material=cut_mat,
            uv_scale=uv_scale,
            res_obj=res_obj,
            piece_objs=target_piece_objs,
            is_live=is_live,
            force_write=force_write,
            include_edges=include_edges,
            apply_custom_normals=apply_custom_normals,
        )

    # Remove stale piece objects (e.g., muted or deleted cutters)
    for key, obj in list(piece_map.items()):
        if key not in valid_piece_keys:
            _remove_object_and_orphan_mesh(obj)

    # Refresh Zone Grid GPU overlay immediately so cut area always tracks the moving cutter
    try:
        from ..ops import apple_bite_ops

        apple_bite_ops.invalidate_zone_grid_cache(tag_redraw=True)
    except Exception:
        pass

    return True


def sync_rust_session_live(scene: bpy.types.Scene, depsgraph: bpy.types.Depsgraph | None) -> bool:
    """Fast real-time entry point called by `live_sync.py` when dragging a cutter (classic mode)."""
    session = load_session(scene)
    if session is None:
        return False
    return _sync_rust_session(scene, session, depsgraph, recreate_pieces=False, is_live=True)


def submit_rust_session_async(scene: bpy.types.Scene, depsgraph: bpy.types.Depsgraph | None) -> dict[str, int]:
    """Non-blocking async job submission for Zero-Switch Textured GPU Mode (< 0.3 ms on main thread)."""
    session = load_session_readonly(scene)
    if session is None:
        return {}
    active_cutters = session.get_valid_cutters(include_muted=False)
    cutter_objs = [c_obj for c_obj, _ in active_cutters]
    targets = session.get_target_objects()
    cut_mat = _get_cut_material(scene)
    uv_scale = _uv_scale_for_scene(scene)

    job_map: dict[str, int] = {}
    for orig in targets:
        jid = rust_bridge.submit_target_async(
            session_id=session.session_id,
            target_obj=orig,
            cutter_objs=cutter_objs,
            depsgraph=depsgraph,
            cut_material=cut_mat,
            uv_scale=uv_scale,
        )
        job_map[orig.name] = jid
    return job_map


def submit_rust_session_async_delta(
    scene: bpy.types.Scene,
    depsgraph: bpy.types.Depsgraph | None,
    dirty_cutter_names: set[str] | None = None,
) -> dict[str, int]:
    """v200 Non-blocking Delta async job submission: uploads ONLY dirty cutters (< 0.2 ms for 500 boxes)."""
    session = load_session_readonly(scene)
    if session is None:
        return {}
    active_cutters = session.get_valid_cutters(include_muted=False)
    cutter_objs = [c_obj for c_obj, _ in active_cutters]
    targets = session.get_target_objects()
    cut_mat = _get_cut_material(scene)
    uv_scale = _uv_scale_for_scene(scene)

    job_map: dict[str, int] = {}
    for orig in targets:
        jid = rust_bridge.submit_target_async_delta(
            session_id=session.session_id,
            target_obj=orig,
            cutter_objs=cutter_objs,
            depsgraph=depsgraph,
            cut_material=cut_mat,
            uv_scale=uv_scale,
            dirty_cutter_names=dirty_cutter_names,
        )
        job_map[orig.name] = jid
    return job_map


def commit_rust_gpu_drag(
    scene: bpy.types.Scene,
    write_orig_attr: bool = False,
    include_edges: bool = True,
    apply_custom_normals: bool = True,
) -> bool:
    """Commit the already-computed Rust async cache ONCE into real Blender meshes (0 ms Rust recompute)."""
    session = load_session(scene)
    if session is None:
        return False
    cols = session.get_collections()
    results_col = cols["results"]
    pieces_col = cols["pieces"]
    if not results_col or not pieces_col:
        return False

    active_cutters = session.get_valid_cutters(include_muted=False)
    targets = session.get_target_objects()
    cut_mat = _get_cut_material(scene)

    res_by_source: dict[str, bpy.types.Object] = {}
    for obj in list(results_col.objects):
        src = obj.get(RESULT_SOURCE_PROP)
        if src:
            res_by_source[str(src)] = obj

    piece_map: dict[tuple[str, str], bpy.types.Object] = {}
    for obj in list(pieces_col.objects):
        src = str(obj.get(RESULT_SOURCE_PROP, ""))
        cname = str(obj.get("fdt_piece_cutter", ""))
        if src and cname:
            piece_map[(src, cname)] = obj

    valid_piece_keys: set[tuple[str, str]] = set()

    for orig in targets:
        res_obj = res_by_source.get(orig.name)
        if res_obj is None:
            res_name = f"FDT_Res_{orig.name}"[:MAX_BLENDER_NAME]
            res_obj = _create_working_copy(orig, res_name, results_col, session.session_id)
        _clear_fdt_modifiers(res_obj)
        orig_mw = _compute_true_matrix_world(orig)
        res_obj.matrix_world = orig_mw.copy()

        target_piece_objs: list[bpy.types.Object] = []
        for idx, (cutter_obj, rgba) in enumerate(active_cutters):
            key = (orig.name, cutter_obj.name)
            valid_piece_keys.add(key)
            p_obj = piece_map.get(key)
            if p_obj is None:
                piece_name = f"FDT_Piece_{orig.name}_{cutter_obj.name}"[:MAX_BLENDER_NAME]
                p_obj = _create_working_copy(orig, piece_name, pieces_col, session.session_id)
                piece_map[key] = p_obj
            _clear_fdt_modifiers(p_obj)
            p_obj.matrix_world = orig_mw.copy()
            p_obj[PIECE_COLOR_PROP] = [rgba[0], rgba[1], rgba[2], 1.0]
            p_obj.color = (rgba[0], rgba[1], rgba[2], 1.0)
            p_obj["fdt_piece_cutter"] = cutter_obj.name
            p_obj["fdt_piece_cutter_id"] = str(cutter_obj.get(CUTTER_ID_PROP, "") or "")
            target_piece_objs.append(p_obj)

        rust_bridge.commit_target_cached_eval(
            session_id=session.session_id,
            target_obj=orig,
            cut_material=cut_mat,
            res_obj=res_obj,
            piece_objs=target_piece_objs,
            write_orig_attr=write_orig_attr,
            include_edges=include_edges,
            apply_custom_normals=apply_custom_normals,
        )

    for key, obj in list(piece_map.items()):
        if key not in valid_piece_keys:
            _remove_object_and_orphan_mesh(obj)

    try:
        from ..ops import apple_bite_ops

        apple_bite_ops.invalidate_zone_grid_cache(tag_redraw=True)
    except Exception:
        pass
    return True


def rebuild_session(
    context: bpy.types.Context,
    solver_override: str | None = None,
    for_apply: bool = False,
    dirty_cutter_names: set[str] | None = None,
    force_refresh_source: bool = False,
) -> bool:
    """Rebuild all non-destructive Results and Pieces (uses Rust Engine when selected, else Blender modifiers)."""
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return False

    cols = session.get_collections()
    vault_col = cols["vault"]
    results_col = cols["results"]
    pieces_col = cols["pieces"]
    if not results_col or not pieces_col:
        return False

    settings = _get_settings(scene)
    solver = solver_override or (settings.boolean_solver if settings else "RUST")

    # Style cutters and update per-cutter rough modifier (O(K) when dirty_cutter_names is supplied!)
    style_subset = dirty_cutter_names if (dirty_cutter_names is not None and not for_apply) else None
    for entry in session.cutters:
        if style_subset is not None and entry.name not in style_subset:
            continue
        c_obj = bpy.data.objects.get(entry.name)
        if c_obj is None or c_obj.type != "MESH":
            continue
        rgba = get_cutter_color(c_obj, entry)
        entry.color = rgba
        _assign_cutter_color(c_obj, rgba)
        is_rough = bool(entry.rough)
        c_obj[CUTTER_ROUGH_PROP] = is_rough
        apply_cutter_visuals(c_obj, rgba, muted=entry.muted)
        _ensure_rough_modifier(c_obj, scene, is_rough=is_rough, preview_mode=not for_apply)

    # Fast path: Rust Boolean Engine (v2.1 Spatial Islands + Chunked Delta GPU + Async Target Upload)
    if solver == "RUST" and rust_bridge.is_available():
        active_cutters = session.get_valid_cutters(include_muted=False)

        # v2.1 Instant 0-cutter path (Enter Cut Mode / all cutters muted or deleted):
        # Never block Main Thread building a 4M-tri BVH or rewriting uncut 4M-tri mesh!
        # Instead, keep untouched `FDT_Res_*` directly and pre-warm Rust BVH + Base GPU asynchronously!
        if not for_apply and len(active_cutters) == 0:
            live_sync.reset_sync_cache(session.session_id)
            _remove_objects_in_collection(pieces_col)
            res_by_source: dict[str, bpy.types.Object] = {}
            for obj in list(results_col.objects):
                src = obj.get(RESULT_SOURCE_PROP)
                if src:
                    res_by_source[str(src)] = obj
            for orig in session.get_target_objects():
                res_obj = res_by_source.get(orig.name)
                if res_obj is None:
                    res_name = f"FDT_Res_{orig.name}"[:MAX_BLENDER_NAME]
                    res_obj = _create_working_copy(orig, res_name, results_col, session.session_id)
                elif (
                    res_obj.type == "MESH"
                    and orig.type == "MESH"
                    and (
                        force_refresh_source
                        or _encode_mesh_sig(res_obj) != _encode_mesh_sig(orig)
                    )
                ):
                    # Restore clean uncut working mesh if last cutter was deleted/muted or source changed
                    _refresh_working_copy_from_source(res_obj, orig)
                _clear_fdt_modifiers(res_obj)
                # Kick off non-blocking background BVH + SpatialChunks + Base GPU build!
                rust_bridge.preupload_target_async(session.session_id, orig)
            if vault_col is not None:
                set_collection_hidden(context.view_layer, vault_col, True)
            save_session(scene, session)
            live_sync.record_current_cutter_states(scene)
            return True

        with live_sync.suppress_depsgraph():
            context.view_layer.update()
        depsgraph = context.evaluated_depsgraph_get()
        use_gpu_mode = (
            not for_apply
            and settings is not None
            and bool(getattr(settings, "gpu_fast_drag", True))
            and len(active_cutters) > 0
        )
        if use_gpu_mode:
            # Zero-Switch Textured GPU Mode: stay on GPU seamlessly without flickering!
            if vault_col is not None:
                set_collection_hidden(context.view_layer, vault_col, True)
            save_session(scene, session)
            live_sync.record_current_cutter_states(scene, only_names=style_subset)
            live_sync.start_gpu_async_update(scene, depsgraph, dirty_cutter_names=style_subset)
            return True

        # Direct real-mesh sync (Apply or GPU Fast Drag turned OFF)
        live_sync.reset_sync_cache(session.session_id)
        _sync_rust_session(
            scene,
            session,
            depsgraph,
            recreate_pieces=False,
            is_live=not for_apply,
            force_write=for_apply,
            include_edges=True if for_apply else None,
            apply_custom_normals=not for_apply,
        )
        if vault_col is not None:
            set_collection_hidden(context.view_layer, vault_col, True)
        save_session(scene, session)
        live_sync.record_current_cutter_states(scene)
        context.view_layer.update()
        return True

    # Fallback: legacy Blender modifier stack (EXACT / FLOAT)
    if solver == "RUST":
        solver = "EXACT"

    active_cutters = session.get_valid_cutters(include_muted=False)

    # Map existing result objects by source name
    res_by_source: dict[str, bpy.types.Object] = {}
    for obj in list(results_col.objects):
        src = obj.get(RESULT_SOURCE_PROP)
        if src:
            res_by_source[str(src)] = obj

    # Rebuild Results stack using only unmuted cutters
    diff_ops = [("DIFFERENCE", c_obj) for c_obj, _ in active_cutters]
    targets = session.get_target_objects()
    for orig in targets:
        res_obj = res_by_source.get(orig.name)
        if res_obj is None:
            res_name = f"FDT_Res_{orig.name}"[:MAX_BLENDER_NAME]
            res_obj = _create_working_copy(orig, res_name, results_col, session.session_id)
        elif force_refresh_source or str(res_obj.get(SOURCE_SIG_PROP, "")) != _encode_mesh_sig(orig):
            _refresh_working_copy_from_source(res_obj, orig)
        _ensure_mark_and_uv_stack(res_obj, scene, diff_ops, solver=solver)

    # Rebuild Pieces cleanly (one piece per target x active cutter, non-overlapping)
    _remove_objects_in_collection(pieces_col)
    for orig in targets:
        for idx, (cutter_obj, rgba) in enumerate(active_cutters):
            piece_name = f"FDT_Piece_{orig.name}_{cutter_obj.name}"[:MAX_BLENDER_NAME]
            piece_obj = _create_working_copy(orig, piece_name, pieces_col, session.session_id)
            piece_obj[PIECE_COLOR_PROP] = [rgba[0], rgba[1], rgba[2], 1.0]
            piece_obj.color = (rgba[0], rgba[1], rgba[2], 1.0)
            piece_obj["fdt_piece_cutter"] = cutter_obj.name
            piece_obj["fdt_piece_cutter_id"] = str(cutter_obj.get(CUTTER_ID_PROP, "") or "")
            bool_ops: list[tuple[str, bpy.types.Object]] = [("INTERSECT", cutter_obj)]
            for prev_cutter, _ in active_cutters[:idx]:
                bool_ops.append(("DIFFERENCE", prev_cutter))
            _ensure_mark_and_uv_stack(piece_obj, scene, bool_ops, solver=solver)

    # Ensure Vault stays hidden and protected
    if vault_col is not None:
        set_collection_hidden(context.view_layer, vault_col, True)

    save_session(scene, session)
    context.view_layer.update()
    return True


def add_box_cutter(
    context: bpy.types.Context,
    location: Vector | tuple[float, float, float] | None = None,
    normal: Vector | None = None,
    size: float = 2.0,
    color: tuple[float, float, float, float] | None = None,
    name: str | None = None,
) -> tuple[bool, str, bpy.types.Object | None]:
    """Spawn a new colored-wireframe Box Cutter at the target center (or given location)."""
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return False, "Apple Bite mode has not been started", None

    cols = session.get_collections()
    cutters_col = cols["cutters"]
    if cutters_col is None:
        return False, "Cutter folder not found", None

    settings = _get_settings(scene)
    rgba = normalize_rgba(color, fallback=get_active_brush_color(scene))
    raw_name = str(name or "").strip()
    cutter_name = (raw_name or _next_default_cutter_name(session))[:MAX_BLENDER_NAME]

    mesh = bpy.data.meshes.new(f"{cutter_name}_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=float(size))
    bm.to_mesh(mesh)
    bm.free()

    cutter = bpy.data.objects.new(cutter_name, mesh)
    cutters_col.objects.link(cutter)

    if location is None:
        bounds = compute_targets_bounds(session.get_target_objects())
        if bounds is not None:
            min_v, max_v = bounds
            cx = (min_v.x + max_v.x) * 0.5
            cy = (min_v.y + max_v.y) * 0.5
            # Place near the top of the building so the box is immediately visible without X-ray
            cz = max_v.z - float(size) * 0.15
            loc = Vector((cx, cy, cz))
        else:
            loc = Vector((0.0, 0.0, 0.0))
    else:
        loc = Vector(location)

    if normal is not None and normal.length > 1e-5:
        rot_quat = normal.normalized().to_track_quat("Z", "Y")
        cutter.matrix_world = Matrix.Translation(loc) @ rot_quat.to_matrix().to_4x4()
    else:
        cutter.location = loc

    default_rough = bool(settings.enable_rough) if settings else False
    cid = new_cutter_id()
    cutter[CUTTER_PROP] = True
    cutter[CUTTER_ID_PROP] = cid
    cutter[CUTTER_LABEL_PROP] = cutter.name
    _assign_cutter_color(cutter, rgba)
    cutter[CUTTER_ROUGH_PROP] = default_rough
    init_cutter_rough_settings(cutter, scene)
    cutter[OBJ_SESSION_ID_PROP] = session.session_id
    apply_cutter_visuals(cutter, rgba, muted=False)

    session.cutters.insert(
        0,
        CutterEntry(name=cutter.name, cid=cid, color=rgba, label=cutter.name, muted=False, rough=default_rough),
    )
    save_session(scene, session)
    with profiler.action_scope("ADD_BOX", cutter.name):
        rebuild_session(context, dirty_cutter_names={cutter.name})
    safe_select_objects(context, [cutter], active=cutter)
    return True, f"Placed box cutter '{cutter.name}' — press G/R/S to move it", cutter


def add_mesh_data_cutter(
    context: bpy.types.Context,
    vertices,
    faces,
    color: tuple[float, float, float, float] | None = None,
    name: str | None = None,
) -> tuple[bool, str, bpy.types.Object | None]:
    """Create a Blender cutter object from plain (vertices, faces) produced by the standalone Draw Engine."""
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return False, "Apple Bite mode has not been started", None

    cols = session.get_collections()
    cutters_col = cols["cutters"]
    if cutters_col is None:
        return False, "Cutter folder not found", None

    verts_list = [(float(v[0]), float(v[1]), float(v[2])) for v in vertices]
    faces_list = [tuple(int(i) for i in f) for f in faces]
    if len(verts_list) < 4 or len(faces_list) < 4:
        return False, "The drawn shape has not enough points to build a cutter", None

    # Center local geometry at bounding-box center so G/R/S and 3D Gear Gizmo sit neatly on the cutter
    xs = [v[0] for v in verts_list]
    ys = [v[1] for v in verts_list]
    zs = [v[2] for v in verts_list]
    cx = (min(xs) + max(xs)) * 0.5
    cy = (min(ys) + max(ys)) * 0.5
    cz = (min(zs) + max(zs)) * 0.5
    local_verts = [(v[0] - cx, v[1] - cy, v[2] - cz) for v in verts_list]

    settings = _get_settings(scene)
    rgba = normalize_rgba(color, fallback=get_active_brush_color(scene))
    raw_name = str(name or "").strip()
    cutter_name = (raw_name or _next_default_cutter_name(session))[:MAX_BLENDER_NAME]

    mesh = bpy.data.meshes.new(f"{cutter_name}_Mesh")
    mesh.from_pydata(local_verts, [], faces_list)
    mesh.update(calc_edges=True)

    cutter = bpy.data.objects.new(cutter_name, mesh)
    cutter.location = Vector((cx, cy, cz))
    cutters_col.objects.link(cutter)

    default_rough = bool(settings.enable_rough) if settings else False
    cid = new_cutter_id()
    cutter[CUTTER_PROP] = True
    cutter[CUTTER_ID_PROP] = cid
    cutter[CUTTER_LABEL_PROP] = cutter.name
    _assign_cutter_color(cutter, rgba)
    cutter[CUTTER_ROUGH_PROP] = default_rough
    init_cutter_rough_settings(cutter, scene)
    cutter[OBJ_SESSION_ID_PROP] = session.session_id
    apply_cutter_visuals(cutter, rgba, muted=False)

    session.cutters.insert(
        0,
        CutterEntry(name=cutter.name, cid=cid, color=rgba, label=cutter.name, muted=False, rough=default_rough),
    )
    save_session(scene, session)
    with profiler.action_scope("ADD_DRAW_CUTTER", cutter.name):
        rebuild_session(context, dirty_cutter_names={cutter.name})
    safe_select_objects(context, [cutter], active=cutter)
    return True, f"Built cutter from the drawn shape '{cutter.name}'", cutter


_SCULPT_OP_LABELS: dict[str, str] = {
    "DIFFERENCE": "Carve Out",
    "INTERSECT": "Keep Inside",
    "UNION": "Add Shape",
}


def _build_face_mask_mesh(
    cutter: bpy.types.Object,
    mask_face_indices: Sequence[int],
    mask_depth: float = 1.5,
    outward_pad: float = 0.25,
) -> bpy.types.Mesh | None:
    """Build a watertight world-space slab volume extruded inward/outward from selected cutter faces."""
    src_mesh = cutter.data
    if not isinstance(src_mesh, bpy.types.Mesh) or len(src_mesh.polygons) == 0:
        return None

    mw = cutter.matrix_world.copy()
    depth_in = max(float(mask_depth), 0.05)
    pad_out = max(float(outward_pad), 0.05)

    bm = bmesh.new()
    built_any = False
    n_polys = len(src_mesh.polygons)

    for raw_idx in mask_face_indices:
        fi = int(raw_idx)
        if fi < 0 or fi >= n_polys:
            continue
        poly = src_mesh.polygons[fi]
        if len(poly.vertices) < 3:
            continue

        world_pts = [mw @ src_mesh.vertices[vi].co for vi in poly.vertices]
        center = sum(world_pts, Vector((0.0, 0.0, 0.0))) / len(world_pts)

        # Compute true world-space face normal via Newell's method (robust under non-uniform scale)
        normal = Vector((0.0, 0.0, 0.0))
        k_len = len(world_pts)
        for i in range(k_len):
            p0 = world_pts[i]
            p1 = world_pts[(i + 1) % k_len]
            normal.x += (p0.y - p1.y) * (p0.z + p1.z)
            normal.y += (p0.z - p1.z) * (p0.x + p1.x)
            normal.z += (p0.x - p1.x) * (p0.y + p1.y)
        if normal.length <= 1e-8:
            continue
        normal.normalize()

        # Slightly expand face perimeter in-plane (2 cm) to avoid coplanar boolean slivers at face edges
        expanded = []
        for p in world_pts:
            radial = p - center
            r_len = radial.length
            if r_len > 1e-6:
                expanded.append(p + (radial / r_len) * 0.02)
            else:
                expanded.append(p.copy())

        out_verts = [bm.verts.new(p + normal * pad_out) for p in expanded]
        in_verts = [bm.verts.new(p - normal * depth_in) for p in expanded]

        try:
            bm.faces.new(out_verts)
            bm.faces.new(list(reversed(in_verts)))
            for i in range(k_len):
                j = (i + 1) % k_len
                bm.faces.new((out_verts[i], in_verts[i], in_verts[j], out_verts[j]))
            built_any = True
        except ValueError:
            continue

    if not built_any or len(bm.faces) < 4:
        bm.free()
        return None

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mask_mesh = bpy.data.meshes.new("_FDT_TempFaceMask_Mesh")
    bm.to_mesh(mask_mesh)
    bm.free()
    mask_mesh.update(calc_edges=True)
    return mask_mesh


def sculpt_existing_cutter_with_mesh_data(
    context: bpy.types.Context,
    cutter_name: str,
    vertices,
    faces,
    operation: str = "DIFFERENCE",
    mask_face_indices: Sequence[int] | None = None,
    mask_depth: float = 1.5,
) -> tuple[bool, str, bpy.types.Object | None]:
    """Boolean-sculpt an existing cutter mesh in place (DIFFERENCE / INTERSECT / UNION).

    Temporarily disables FDT_RoughCutter during the boolean so we always sculpt the clean
    base mesh, preserves cutter transform/origin centering, and aborts safely if the result
    would become empty.

    When mask_face_indices is provided, restricts the sculpt strictly to the slab volume
    extruded from the selected cutter faces so other parts of the cutter stay 100% untouched.
    """
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return False, "Apple Bite mode has not been started", None

    cutter = bpy.data.objects.get(cutter_name)
    if cutter is None or cutter.type != "MESH" or not bool(cutter.get(CUTTER_PROP, False)):
        return False, f"Cutter '{cutter_name}' not found", None

    op_type = (operation or "DIFFERENCE").upper()
    if op_type not in ("DIFFERENCE", "INTERSECT", "UNION"):
        op_type = "DIFFERENCE"

    verts_list = [(float(v[0]), float(v[1]), float(v[2])) for v in vertices]
    faces_list = [tuple(int(i) for i in f) for f in faces]
    if len(verts_list) < 4 or len(faces_list) < 4:
        return False, "The drawn shape has not enough points to sculpt the cutter", None

    cols = session.get_collections()
    temp_col = cols.get("cutters") or scene.collection

    # Create temporary world-space prism mesh object for exact boolean
    temp_mesh = bpy.data.meshes.new("_FDT_TempSculpt_Mesh")
    temp_mesh.from_pydata(verts_list, [], faces_list)
    temp_mesh.update(calc_edges=True)
    temp_obj = bpy.data.objects.new("_FDT_TempSculpt", temp_mesh)
    temp_col.objects.link(temp_obj)

    mask_obj = None
    mask_mesh = None
    tool_obj = temp_obj
    cutter_bool_op = op_type
    used_mask = False

    # Temporarily disable FDT_RoughCutter so boolean operates on clean base geometry
    rough_mod = cutter.modifiers.get("FDT_RoughCutter")
    prev_rough_show = rough_mod.show_viewport if rough_mod is not None else False
    if rough_mod is not None:
        rough_mod.show_viewport = False

    bool_mod = None
    new_mesh = None
    temp_cleanup_objs: list[bpy.types.Object] = [temp_obj]
    temp_cleanup_meshes: list[bpy.types.Mesh] = [temp_mesh]

    try:
        # Optional Face Mask clamping: protect everything outside the selected cutter face slab(s)
        if mask_face_indices:
            out_pad = max(float(mask_depth), 0.5) if op_type == "UNION" else 0.25
            mask_mesh = _build_face_mask_mesh(
                cutter,
                mask_face_indices=mask_face_indices,
                mask_depth=mask_depth,
                outward_pad=out_pad,
            )
            if mask_mesh is not None:
                mask_obj = bpy.data.objects.new("_FDT_TempFaceMask", mask_mesh)
                temp_col.objects.link(mask_obj)
                temp_cleanup_objs.append(mask_obj)
                temp_cleanup_meshes.append(mask_mesh)
                used_mask = True

                # Masked set algebra:
                # - Carve Out (DIFFERENCE):   tool = P ∩ M,  cutter = cutter - tool
                # - Add Shape (UNION):        tool = P ∩ M,  cutter = cutter ∪ tool
                # - Keep Inside (INTERSECT):  tool = M - P,  cutter = cutter - tool
                if op_type == "INTERSECT":
                    m_mod = mask_obj.modifiers.new(name="_FDT_MaskSub", type="BOOLEAN")
                    m_mod.operation = "DIFFERENCE"
                    m_mod.operand_type = "OBJECT"
                    m_mod.object = temp_obj
                    _set_boolean_solver(m_mod, prefer="EXACT")
                    context.view_layer.update()
                    deps_m = context.evaluated_depsgraph_get()
                    eff_mesh = bpy.data.meshes.new_from_object(mask_obj.evaluated_get(deps_m), depsgraph=deps_m)
                    cutter_bool_op = "DIFFERENCE"
                else:
                    m_mod = temp_obj.modifiers.new(name="_FDT_MaskClamp", type="BOOLEAN")
                    m_mod.operation = "INTERSECT"
                    m_mod.operand_type = "OBJECT"
                    m_mod.object = mask_obj
                    _set_boolean_solver(m_mod, prefer="EXACT")
                    context.view_layer.update()
                    deps_m = context.evaluated_depsgraph_get()
                    eff_mesh = bpy.data.meshes.new_from_object(temp_obj.evaluated_get(deps_m), depsgraph=deps_m)
                    cutter_bool_op = op_type

                if eff_mesh is None or len(eff_mesh.polygons) == 0:
                    if eff_mesh is not None:
                        bpy.data.meshes.remove(eff_mesh)
                    return False, "The drawn line does not overlap the selected Face Mask area (cancelled automatically)", None

                eff_obj = bpy.data.objects.new("_FDT_TempMaskedTool", eff_mesh)
                temp_col.objects.link(eff_obj)
                temp_cleanup_objs.append(eff_obj)
                temp_cleanup_meshes.append(eff_mesh)
                tool_obj = eff_obj

        bool_mod = cutter.modifiers.new(name="_FDT_TempSculptBool", type="BOOLEAN")
        bool_mod.operation = cutter_bool_op
        bool_mod.operand_type = "OBJECT"
        bool_mod.object = tool_obj
        _set_boolean_solver(bool_mod, prefer="EXACT")

        with live_sync.suppress_depsgraph():
            context.view_layer.update()
        depsgraph = context.evaluated_depsgraph_get()
        eval_cutter = cutter.evaluated_get(depsgraph)
        new_mesh = bpy.data.meshes.new_from_object(eval_cutter, depsgraph=depsgraph)
    finally:
        if bool_mod is not None:
            try:
                cutter.modifiers.remove(bool_mod)
            except Exception:
                pass
        if rough_mod is not None:
            try:
                rough_mod.show_viewport = prev_rough_show
            except Exception:
                pass
        for obj in temp_cleanup_objs:
            try:
                bpy.data.objects.remove(obj, do_unlink=True)
            except Exception:
                pass
        for m in temp_cleanup_meshes:
            if m is not None and m.users == 0:
                try:
                    bpy.data.meshes.remove(m)
                except Exception:
                    pass

    if new_mesh is None or len(new_mesh.polygons) == 0:
        if new_mesh is not None:
            bpy.data.meshes.remove(new_mesh)
        return False, "The drawn shape does not overlap the original cutter, or the carve removed everything (cancelled automatically)", None

    # Recenter local vertices around bbox center and ensure clean outward normals
    bm = bmesh.new()
    bm.from_mesh(new_mesh)
    bm.verts.ensure_lookup_table()
    if len(bm.verts) < 4 or len(bm.faces) < 4:
        bm.free()
        bpy.data.meshes.remove(new_mesh)
        return False, "The result has not enough geometry after sculpting (cancelled automatically)", None

    min_l = Vector((float("inf"), float("inf"), float("inf")))
    max_l = Vector((float("-inf"), float("-inf"), float("-inf")))
    for v in bm.verts:
        min_l.x = min(min_l.x, v.co.x)
        min_l.y = min(min_l.y, v.co.y)
        min_l.z = min(min_l.z, v.co.z)
        max_l.x = max(max_l.x, v.co.x)
        max_l.y = max(max_l.y, v.co.y)
        max_l.z = max(max_l.z, v.co.z)
    local_center = (min_l + max_l) * 0.5
    for v in bm.verts:
        v.co -= local_center

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(new_mesh)
    bm.free()
    new_mesh.update(calc_edges=True)

    mw = cutter.matrix_world.copy()
    world_center = mw @ local_center

    old_mesh = cutter.data
    base_mesh_name = old_mesh.name if old_mesh is not None else f"{cutter.name}_Mesh"
    cutter.data = new_mesh
    cutter.matrix_world.translation = world_center

    if old_mesh is not None and old_mesh.users == 0 and isinstance(old_mesh, bpy.types.Mesh):
        bpy.data.meshes.remove(old_mesh)
    new_mesh.name = base_mesh_name[:MAX_BLENDER_NAME]

    rebuild_session(context)
    safe_select_objects(context, [cutter], active=cutter)
    op_label = _SCULPT_OP_LABELS.get(op_type, op_type)
    mask_tag = f" [Mask {len(mask_face_indices)} face(s) / depth {float(mask_depth):.2f}m]" if (used_mask and mask_face_indices) else ""
    return True, f"Sculpted cutter '{cutter.name}' with {op_label}{mask_tag} (Ctrl+Z to undo)", cutter


_DIR_VECTORS: dict[str, tuple[int, float]] = {
    "+X": (0, 1.0),
    "-X": (0, -1.0),
    "+Y": (1, 1.0),
    "-Y": (1, -1.0),
    "+Z": (2, 1.0),
    "-Z": (2, -1.0),
}


_CUTTER_TRAILING_IDX_RE = re.compile(r"_(\d+)(?:\.\d+)?$")


def _make_duplicate_cutter_name(session: AppleBiteSession, src_name: str) -> str:
    """Generate a clean sequential name for a duplicated cutter, preserving custom names."""
    base_src = re.sub(r"\.\d+$", "", str(src_name or "")).strip()
    if not base_src or re.fullmatch(r"Cut_\d+", base_src):
        return _next_default_cutter_name(session)
    existing = set(bpy.data.objects.keys()) | {c.name for c in session.cutters}
    m = _CUTTER_TRAILING_IDX_RE.search(base_src)
    stem = base_src[: m.start()] if m is not None else base_src
    idx = (int(m.group(1)) + 1) if m is not None else 2
    while True:
        suffix = f"_{idx:02d}"
        cand = f"{stem[: MAX_BLENDER_NAME - len(suffix)]}{suffix}"
        if cand not in existing:
            return cand
        idx += 1


def add_adjacent_box_cutter(
    context: bpy.types.Context,
    direction: str = "+X",
    overlap: float = 0.05,
    color: tuple[float, float, float, float] | None = None,
    size: float | None = None,
) -> tuple[bool, str, bpy.types.Object | None]:
    """Spawn a fresh standard Cube cutter flush-adjacent to the active/last cutter along direction.

    Always spawns a uniform standard Cube (``settings.cutter_size``, default 2.0 m) rather than
    inheriting the previous cutter's stretched dimensions or custom mesh shape.
    Because Pieces subtract all prior cutters (DIFFERENCE cutter_0..i-1), overlapping the
    previous cutter by a few cm eliminates both gaps and coplanar boolean precision slivers.
    """
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return False, "Apple Bite mode has not been started", None

    cols = session.get_collections()
    cutters_col = cols["cutters"]
    if cutters_col is None:
        return False, "Cutter folder not found", None

    # Find reference cutter: active/selected cutter, else last cutter in session
    ref_cutter = None
    active = context.active_object
    if active is not None and bool(active.get(CUTTER_PROP, False)):
        ref_cutter = active
    else:
        for obj in context.selected_objects:
            if bool(obj.get(CUTTER_PROP, False)):
                ref_cutter = obj
                break
    if ref_cutter is None:
        valid = session.get_valid_cutters(include_muted=True)
        if valid:
            ref_cutter = valid[-1][0]
    if ref_cutter is None:
        return False, "Place the first box cutter first, then use Add Adjacent Box", None

    context.view_layer.update()
    axis_idx, sign = _DIR_VECTORS.get(direction.upper(), (0, 1.0))

    # Measure reference cutter's clean local bounding box to place the new Cube flush-adjacent
    mw = ref_cutter.matrix_world
    rot_mat = mw.to_quaternion().to_matrix()
    col_scales = [max(mw.col[i].xyz.length, 1e-4) for i in range(3)]
    ref_verts = getattr(getattr(ref_cutter, "data", None), "vertices", None)
    if ref_verts and len(ref_verts) > 0:
        xs = [v.co.x for v in ref_verts]
        ys = [v.co.y for v in ref_verts]
        zs = [v.co.z for v in ref_verts]
        local_min = Vector((min(xs), min(ys), min(zs)))
        local_max = Vector((max(xs), max(ys), max(zs)))
    else:
        bb = [Vector(c) for c in ref_cutter.bound_box]
        local_min = Vector((min(v.x for v in bb), min(v.y for v in bb), min(v.z for v in bb)))
        local_max = Vector((max(v.x for v in bb), max(v.y for v in bb), max(v.z for v in bb)))

    local_center = (local_min + local_max) * 0.5
    ref_world_center = mw @ local_center
    ref_extent = max((local_max[axis_idx] - local_min[axis_idx]) * col_scales[axis_idx], 0.05)

    settings = _get_settings(scene)
    if size is not None and float(size) > 1e-4:
        cube_size = float(size)
    elif settings is not None and float(getattr(settings, "cutter_size", 0.0)) > 1e-4:
        cube_size = float(settings.cutter_size)
    else:
        cube_size = 2.0

    safe_overlap = min(max(float(overlap), 0.005), min(ref_extent, cube_size) * 0.25)
    step_dist = (ref_extent * 0.5) + (cube_size * 0.5) - safe_overlap

    local_axis = Vector((0.0, 0.0, 0.0))
    local_axis[axis_idx] = sign
    world_offset = rot_mat @ (local_axis * step_dist)

    rgba = normalize_rgba(color, fallback=get_active_brush_color(scene))
    cutter_name = _next_default_cutter_name(session)

    # Always spawn a fresh standard uniform Cube (8 verts, 6 faces)
    mesh_box = bpy.data.meshes.new(f"{cutter_name}_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=cube_size)
    bm.to_mesh(mesh_box)
    bm.free()

    cutter = bpy.data.objects.new(cutter_name, mesh_box)
    cutters_col.objects.link(cutter)

    cutter.matrix_world = Matrix.Translation(ref_world_center + world_offset) @ rot_mat.to_4x4()

    default_rough = bool(settings.enable_rough) if settings else False
    cid = new_cutter_id()
    cutter[CUTTER_PROP] = True
    cutter[CUTTER_ID_PROP] = cid
    cutter[CUTTER_LABEL_PROP] = cutter.name
    _assign_cutter_color(cutter, rgba)
    cutter[CUTTER_ROUGH_PROP] = default_rough
    init_cutter_rough_settings(cutter, scene, ref_cutter=ref_cutter)
    cutter[OBJ_SESSION_ID_PROP] = session.session_id
    apply_cutter_visuals(cutter, rgba, muted=False)

    session.cutters.insert(
        0,
        CutterEntry(name=cutter.name, cid=cid, color=rgba, label=cutter.name, muted=False, rough=default_rough),
    )
    save_session(scene, session)
    rebuild_session(context, dirty_cutter_names={cutter.name})
    safe_select_objects(context, [cutter], active=cutter)
    return True, f"Placed adjacent box ({direction}) '{cutter.name}' (overlap {safe_overlap*100:.1f} cm)", cutter


def duplicate_selected_cutters(
    context: bpy.types.Context,
    cutters: Sequence[bpy.types.Object] | None = None,
) -> tuple[bool, str, list[bpy.types.Object]]:
    """Duplicate selected Apple Bite cutter(s) cleanly before Apply (Ctrl+D)."""
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return False, "Apple Bite mode has not been started", []

    cols = session.get_collections()
    cutters_col = cols["cutters"]
    if cutters_col is None:
        return False, "Cutter folder not found", []

    if cutters is None:
        sources = [o for o in context.selected_objects if o is not None and bool(o.get(CUTTER_PROP, False))]
        if not sources:
            active = context.active_object
            if active is not None and bool(active.get(CUTTER_PROP, False)):
                sources = [active]
    else:
        sources = [o for o in cutters if o is not None and bool(o.get(CUTTER_PROP, False))]

    if not sources:
        return False, "Please select the cutter(s) to duplicate first", []

    entry_by_name = {c.name: c for c in session.cutters}
    created: list[bpy.types.Object] = []
    for src in sources:
        if src.type != "MESH" or src.data is None:
            continue
        src_entry = entry_by_name.get(src.name)
        rgba = get_cutter_color(src, src_entry)
        is_rough = bool(src.get(CUTTER_ROUGH_PROP, src_entry.rough if src_entry else False))

        dup_name = _make_duplicate_cutter_name(session, src.name)
        mesh_copy = src.data.copy()
        mesh_copy.name = f"{dup_name}_Mesh"[:MAX_BLENDER_NAME]

        dup = bpy.data.objects.new(dup_name, mesh_copy)
        cutters_col.objects.link(dup)
        dup.matrix_world = src.matrix_world.copy()
        cid = new_cutter_id()
        dup[CUTTER_PROP] = True
        dup[CUTTER_ID_PROP] = cid
        dup[CUTTER_LABEL_PROP] = dup.name
        _assign_cutter_color(dup, rgba)
        dup[CUTTER_ROUGH_PROP] = is_rough
        init_cutter_rough_settings(dup, scene, ref_cutter=src)
        dup[OBJ_SESSION_ID_PROP] = session.session_id
        apply_cutter_visuals(dup, rgba, muted=False, is_rough=is_rough)

        session.cutters.insert(
            0,
            CutterEntry(name=dup.name, cid=cid, color=rgba, label=dup.name, muted=False, rough=is_rough),
        )
        created.append(dup)

    if not created:
        return False, "No box cutter found that can be duplicated", []

    save_session(scene, session)
    with profiler.action_scope("DUPLICATE_CUTTER", f"n={len(created)}"):
        rebuild_session(context, dirty_cutter_names={c.name for c in created})
    safe_select_objects(context, created, active=created[-1])
    if len(created) == 1:
        msg = f"Duplicated cutter '{created[0].name}' — you can move it now"
    else:
        msg = f"Duplicated {len(created)} cutter(s) — you can move them now"
    return True, msg, created


def adopt_duplicated_cutters(scene: bpy.types.Scene | None) -> list[bpy.types.Object]:
    """Detect and adopt cutters duplicated via Blender's Shift+D / Alt+D / Ctrl+C+V / Outliner.

    Safe to call from depsgraph_update_post: does not alter selection or interrupt modal transforms.
    """
    if scene is None:
        return []
    session_ro = load_session_readonly(scene)
    if session_ro is None:
        return []
    cols = session_ro.get_collections()
    cutters_col = cols.get("cutters")
    if cutters_col is None:
        return []

    known_names = {c.name for c in session_ro.cutters}
    known_cids = {c.cid for c in session_ro.cutters if c.cid}
    candidates: list[bpy.types.Object] = []
    seen: set[bpy.types.Object] = set()

    # 1. Any unregistered mesh inside the active session's FDT_Cutters_* collection (Shift+D / Alt+D / Outliner)
    for obj in list(cutters_col.objects):
        if obj is not None and obj.type == "MESH" and obj.name not in known_names and obj not in seen:
            # Skip objects whose cid is already registered (that's a pending F2 rename, not a duplicate!)
            obj_cid = str(obj.get(CUTTER_ID_PROP, "") or "")
            if obj_cid and obj_cid in known_cids:
                owner_exists = any(c.cid == obj_cid and c.name in bpy.data.objects for c in session_ro.cutters)
                if not owner_exists:
                    continue
            if not is_protected_object(obj) and RESULT_SOURCE_PROP not in obj:
                seen.add(obj)
                candidates.append(obj)

    # 2. Any pasted cutter tagged for this exact active session_id (Ctrl+C / Ctrl+V into Scene Collection)
    for obj in list(scene.objects):
        if obj is None or obj.type != "MESH" or obj.name in known_names or obj in seen:
            continue
        if bool(obj.get(CUTTER_PROP, False)) and str(obj.get(OBJ_SESSION_ID_PROP, "")) == session_ro.session_id:
            obj_cid = str(obj.get(CUTTER_ID_PROP, "") or "")
            if obj_cid and obj_cid in known_cids:
                owner_exists = any(c.cid == obj_cid and c.name in bpy.data.objects for c in session_ro.cutters)
                if not owner_exists:
                    continue
            if not is_protected_object(obj) and RESULT_SOURCE_PROP not in obj:
                seen.add(obj)
                candidates.append(obj)

    if not candidates:
        return []

    session = load_session(scene)
    if session is None:
        return []

    adopted: list[bpy.types.Object] = []
    for obj in candidates:
        if obj.name not in cutters_col.objects:
            move_object_to_collection(obj, cutters_col)

        rgba = get_cutter_color(obj)
        is_rough = bool(obj.get(CUTTER_ROUGH_PROP, False))

        # Ensure linked duplicates (Alt+D) get an independent mesh datablock
        if obj.data is not None and getattr(obj.data, "users", 1) > 1:
            obj.data = obj.data.copy()

        # Give Blender .001 duplicates a clean sequential name
        if re.search(r"\.\d{3}$", obj.name):
            clean_name = _make_duplicate_cutter_name(session, obj.name)
            if clean_name != obj.name:
                obj.name = clean_name

        if obj.data is not None and getattr(obj.data, "users", 0) == 1:
            new_mname = f"{obj.name}_Mesh"[:MAX_BLENDER_NAME]
            if obj.data.name != new_mname:
                obj.data.name = new_mname

        cid = new_cutter_id()
        obj[CUTTER_PROP] = True
        obj[CUTTER_ID_PROP] = cid
        obj[CUTTER_LABEL_PROP] = obj.name
        _assign_cutter_color(obj, rgba)
        obj[CUTTER_ROUGH_PROP] = is_rough
        obj[OBJ_SESSION_ID_PROP] = session.session_id
        apply_cutter_visuals(obj, rgba, muted=False, is_rough=is_rough)
        _ensure_rough_modifier(obj, scene, is_rough=is_rough, preview_mode=True)

        session.cutters.insert(
            0,
            CutterEntry(name=obj.name, cid=cid, color=rgba, label=obj.name, muted=False, rough=is_rough),
        )
        known_names.add(obj.name)
        adopted.append(obj)

    if adopted:
        save_session(scene, session)
    return adopted


def add_custom_mesh_cutters(
    context: bpy.types.Context,
    mesh_objects: list[bpy.types.Object],
    color: tuple[float, float, float, float] | None = None,
) -> tuple[bool, str, list[bpy.types.Object]]:
    """Register existing custom mesh object(s) as Apple Bite cutters (keeping their user names)."""
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return False, "Apple Bite mode has not been started", []

    cols = session.get_collections()
    cutters_col = cols["cutters"]
    if cutters_col is None:
        return False, "Cutter folder not found", []

    settings = _get_settings(scene)
    rgba = normalize_rgba(color, fallback=get_active_brush_color(scene))
    existing_names = {c.name for c in session.cutters}

    added: list[bpy.types.Object] = []
    for obj in mesh_objects:
        if obj is None or obj.type != "MESH":
            continue
        if is_protected_object(obj) or RESULT_SOURCE_PROP in obj:
            continue
        if obj.name in existing_names:
            continue
        default_rough = bool(settings.enable_rough) if settings else False
        move_object_to_collection(obj, cutters_col)
        cid = new_cutter_id()
        obj[CUTTER_PROP] = True
        obj[CUTTER_ID_PROP] = cid
        obj[CUTTER_LABEL_PROP] = obj.name
        _assign_cutter_color(obj, rgba)
        obj[CUTTER_ROUGH_PROP] = default_rough
        init_cutter_rough_settings(obj, scene)
        obj[OBJ_SESSION_ID_PROP] = session.session_id
        apply_cutter_visuals(obj, rgba, muted=False)
        session.cutters.insert(
            0,
            CutterEntry(name=obj.name, cid=cid, color=rgba, label=obj.name, muted=False, rough=default_rough),
        )
        existing_names.add(obj.name)
        added.append(obj)

    if not added:
        return False, "Please select the custom model(s) to add as cutters first", []

    save_session(scene, session)
    rebuild_session(context)
    safe_select_objects(context, added, active=added[-1])
    return True, f"Added {len(added)} custom cutter(s)", added


def rename_cutter(
    context: bpy.types.Context | None,
    cutter: bpy.types.Object | str | None,
    new_name: str,
) -> tuple[bool, str, str]:
    """Rename a cutter freely (keeping session, working pieces, GPU preview & UIList in sync)."""
    scene = getattr(context, "scene", None) if context is not None else getattr(bpy.context, "scene", None)
    session = load_session(scene) if scene is not None else None
    obj = bpy.data.objects.get(cutter) if isinstance(cutter, str) else cutter
    if obj is None or not bool(obj.get(CUTTER_PROP, False)):
        return False, "ไม่พบตัวตัดที่ต้องการเปลี่ยนชื่อ", ""

    desired = str(new_name or "").strip()[:MAX_BLENDER_NAME]
    if not desired:
        return False, "ชื่อตัวตัดต้องไม่ว่าง", obj.name
    if desired == obj.name:
        return True, f"ชื่อตัวตัดคือ '{obj.name}' อยู่แล้ว", obj.name

    old_name = obj.name
    obj.name = desired
    actual_name = obj.name
    obj[CUTTER_LABEL_PROP] = actual_name

    data = getattr(obj, "data", None)
    if data is not None and getattr(data, "users", 0) == 1:
        new_mesh_name = f"{actual_name}_Mesh"[:MAX_BLENDER_NAME]
        if data.name != new_mesh_name:
            data.name = new_mesh_name

    if old_name in _ROUGH_WIRE_PREVIEW_UNTIL:
        _ROUGH_WIRE_PREVIEW_UNTIL[actual_name] = _ROUGH_WIRE_PREVIEW_UNTIL.pop(old_name)

    if session is not None:
        cid = str(obj.get(CUTTER_ID_PROP, "") or "")
        for entry in session.cutters:
            if entry.name == old_name or (cid and entry.cid == cid):
                entry.name = actual_name
                entry.label = actual_name
                break
        pieces_col = session.get_collections().get("pieces")
        if pieces_col is not None:
            for piece in pieces_col.objects:
                if str(piece.get("fdt_piece_cutter", "") or "") == old_name:
                    piece["fdt_piece_cutter"] = actual_name
        save_session(scene, session)
        try:
            live_sync.record_current_cutter_states(scene)
        except Exception:
            pass
        try:
            from . import gpu_preview

            if gpu_preview.is_active():
                gpu_preview.rename_cutter_state(old_name, actual_name)
        except Exception:
            pass

    try:
        from ..ops import apple_bite_ops

        apple_bite_ops.invalidate_zone_grid_cache(tag_redraw=True)
    except Exception:
        pass
    return True, f"เปลี่ยนชื่อตัวตัดเป็น '{actual_name}' แล้ว", actual_name


def set_cutters_color(
    context: bpy.types.Context | None,
    cutters: Sequence[bpy.types.Object],
    color: tuple[float, float, float, float],
    update_brush: bool = False,
) -> int:
    """Paint one or more cutters with ``color`` (0ms instant visual + GPU preview update)."""
    scene = getattr(context, "scene", None) if context is not None else getattr(bpy.context, "scene", None)
    rgba = normalize_rgba(color)

    if update_brush and scene is not None:
        settings = _get_settings(scene)
        if settings is not None:
            from ..props import set_active_color_silent

            set_active_color_silent(settings, rgba)

    session = load_session(scene) if scene is not None else None
    if session is None:
        return 0

    entry_by_name = {c.name: c for c in session.cutters}
    updated = 0
    seen: set[bpy.types.Object] = set()
    painted_names: set[str] = set()
    for obj in cutters:
        if obj is None or obj in seen or not bool(obj.get(CUTTER_PROP, False)):
            continue
        seen.add(obj)
        entry = entry_by_name.get(obj.name)
        _assign_cutter_color(obj, rgba)
        muted = entry.muted if entry is not None else False
        if entry is not None:
            entry.color = rgba
        apply_cutter_visuals(obj, rgba, muted=muted)
        painted_names.add(obj.name)
        updated += 1

    if updated:
        pieces_col = session.get_collections().get("pieces")
        if pieces_col is not None:
            for p_obj in pieces_col.objects:
                if str(p_obj.get("fdt_piece_cutter", "") or "") in painted_names:
                    p_obj[PIECE_COLOR_PROP] = [rgba[0], rgba[1], rgba[2], 1.0]
                    p_obj.color = (rgba[0], rgba[1], rgba[2], 1.0)
        save_session(scene, session)
        try:
            from . import gpu_preview

            if gpu_preview.is_active():
                gpu_preview.update_cutter_colors(painted_names, rgba)
        except Exception:
            pass
        try:
            from ..ops import apple_bite_ops

            apple_bite_ops.invalidate_zone_grid_cache(tag_redraw=True)
        except Exception:
            pass
    return updated


def toggle_cutter_mute(context: bpy.types.Context, cutter_name: str) -> tuple[bool, bool]:
    """Pause or resume a single cutter without deleting it. Returns (ok, new_muted_state)."""
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return False, False
    for entry in session.cutters:
        if entry.name == cutter_name:
            entry.muted = not entry.muted
            obj = bpy.data.objects.get(cutter_name)
            if obj is not None:
                apply_cutter_visuals(obj, entry.color, muted=entry.muted)
            save_session(scene, session)
            rebuild_session(context)
            return True, entry.muted
    return False, False


def toggle_cutter_rough(context: bpy.types.Context, cutter_name: str) -> tuple[bool, bool]:
    """Toggle rough cut edge independently on a single cutter. Returns (ok, new_rough_state)."""
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return False, False
    for entry in session.cutters:
        if entry.name == cutter_name:
            entry.rough = not entry.rough
            if not entry.rough:
                _ROUGH_WIRE_PREVIEW_UNTIL.pop(cutter_name, None)
            obj = bpy.data.objects.get(cutter_name)
            if obj is not None:
                obj[CUTTER_ROUGH_PROP] = entry.rough
            save_session(scene, session)
            with profiler.action_scope("TOGGLE_ROUGH", f"{cutter_name}={entry.rough}"):
                rebuild_session(context)
            return True, entry.rough
    return False, False


def set_all_cutters_rough(context: bpy.types.Context, enabled: bool) -> int:
    """Apply rough cut edge ON/OFF across all cutters in the active session."""
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return 0
    val = bool(enabled)
    for entry in session.cutters:
        entry.rough = val
        if not val:
            _ROUGH_WIRE_PREVIEW_UNTIL.pop(entry.name, None)
        obj = bpy.data.objects.get(entry.name)
        if obj is not None:
            obj[CUTTER_ROUGH_PROP] = val
    save_session(scene, session)
    rebuild_session(context)
    return len(session.cutters)


def delete_cutter(context: bpy.types.Context, cutter_name: str) -> tuple[bool, str]:
    """Remove a single cutter cleanly from the session and rebuild stacks."""
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return False, "No open cut job"

    before = len(session.cutters)
    session.cutters = [c for c in session.cutters if c.name != cutter_name]
    obj = bpy.data.objects.get(cutter_name)
    if obj is not None:
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if data is not None and data.users == 0 and isinstance(data, bpy.types.Mesh):
            bpy.data.meshes.remove(data)

    if len(session.cutters) == before and obj is None:
        return False, f"Cutter '{cutter_name}' not found"

    save_session(scene, session)
    rebuild_session(context)
    return True, f"Deleted cutter '{cutter_name}'"


def select_cutter(context: bpy.types.Context, cutter_name: str) -> bool:
    """Select a cutter by name in the 3D Viewport."""
    obj = bpy.data.objects.get(cutter_name)
    if obj is None:
        return False
    safe_select_objects(context, [obj], active=obj)
    try:
        from ..props import sync_cutter_layer_items

        sync_cutter_layer_items(context.scene, active_name=cutter_name)
    except Exception:
        pass
    return True


def move_cutter_layer(
    context: bpy.types.Context,
    cutter_name: str,
    direction: str = "UP",
) -> tuple[bool, str]:
    """Move a cutter up or down by 1 layer (index 0 = top priority) and rebuild cuts."""
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return False, "No open cut job"

    idx = next((i for i, c in enumerate(session.cutters) if c.name == cutter_name), -1)
    if idx < 0:
        return False, f"Cutter '{cutter_name}' not found"

    step = -1 if direction.upper() == "UP" else 1
    new_idx = idx + step
    if new_idx < 0 or new_idx >= len(session.cutters):
        return False, "The cutter is already at the edge of the layer stack"

    session.cutters[idx], session.cutters[new_idx] = session.cutters[new_idx], session.cutters[idx]
    save_session(scene, session)
    try:
        from ..props import sync_cutter_layer_items

        sync_cutter_layer_items(scene, session=session, active_name=cutter_name)
    except Exception:
        pass
    rebuild_session(context)
    return True, f"Moved '{cutter_name}' to Layer #{new_idx + 1}"


def move_cutter_relative_to(
    context: bpy.types.Context,
    source_name: str,
    target_name: str,
    position: str = "ABOVE",
) -> tuple[bool, str]:
    """Move a single cutter directly ABOVE or BELOW another target cutter (index 0 = top priority)."""
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return False, "No open cut job"
    if not source_name or not target_name or source_name == target_name:
        return False, "Please choose a target cutter that is different from the source"

    src_idx = next((i for i, c in enumerate(session.cutters) if c.name == source_name), -1)
    if src_idx < 0:
        return False, f"Cutter '{source_name}' not found"
    if not any(c.name == target_name for c in session.cutters):
        return False, f"Target cutter '{target_name}' not found"

    src_entry = session.cutters.pop(src_idx)
    tgt_idx = next((i for i, c in enumerate(session.cutters) if c.name == target_name), -1)
    if tgt_idx < 0:
        session.cutters.insert(src_idx, src_entry)
        return False, f"Target cutter '{target_name}' not found"

    pos = str(position or "ABOVE").upper()
    insert_idx = tgt_idx if pos == "ABOVE" else (tgt_idx + 1)
    session.cutters.insert(insert_idx, src_entry)

    save_session(scene, session)
    rebuild_session(context)
    rel_word = "above" if pos == "ABOVE" else "below"
    return True, f"Moved '{source_name}' to {rel_word} '{target_name}' (Layer #{insert_idx + 1})"


def reorder_cutter_layers(
    context: bpy.types.Context,
    ordered_names: list[str],
) -> tuple[bool, str]:
    """Reorder session.cutters to match ordered_names (from Drag & Drop) and rebuild cuts."""
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return False, "No open cut job"

    by_name = {c.name: c for c in session.cutters}
    new_order: list[CutterEntry] = []
    seen: set[str] = set()
    for name in ordered_names:
        if name in by_name and name not in seen:
            new_order.append(by_name[name])
            seen.add(name)
    # Preserve any cutter not included in ordered_names
    for entry in session.cutters:
        if entry.name not in seen:
            new_order.append(entry)

    if [c.name for c in new_order] == [c.name for c in session.cutters]:
        return True, "Layer order unchanged"

    session.cutters = new_order
    save_session(scene, session)
    rebuild_session(context)
    return True, f"Updated layer order ({len(new_order)} layer(s))"


_HIGHPOLY_POSTPROCESS_THRESHOLD = 50_000


def _restore_custom_normals_vectorized(
    mesh: bpy.types.Mesh,
    obj_name: str,
    preloaded_nrm_3=None,
    preloaded_good=None,
) -> None:
    """Restore preserved per-corner split normals in pure vectorized NumPy (0 Python loops)."""
    import numpy as np

    nrm_attr = mesh.attributes.get(rust_bridge.PRESERVED_NRM_ATTR)
    if nrm_attr is None or nrm_attr.domain != "CORNER" or len(mesh.loops) == 0:
        return
    try:
        nl = len(mesh.loops)
        np_count = len(mesh.polygons)
        if preloaded_nrm_3 is not None and preloaded_good is not None:
            nrm_3 = preloaded_nrm_3
            good = preloaded_good
        else:
            nrm_flat = np.empty(nl * 3, dtype=np.float32)
            nrm_attr.data.foreach_get("vector", nrm_flat)
            nrm_3 = nrm_flat.reshape(-1, 3)
            nx = nrm_3[:, 0]
            ny = nrm_3[:, 1]
            nz = nrm_3[:, 2]
            lens = np.sqrt(nx * nx + ny * ny + nz * nz)
            good = lens > 1e-5
            if np.all(good):
                inv_l = 1.0 / lens
                nrm_3[:, 0] *= inv_l
                nrm_3[:, 1] *= inv_l
                nrm_3[:, 2] *= inv_l
            else:
                inv_l = 1.0 / lens[good]
                nrm_3[good, 0] *= inv_l
                nrm_3[good, 1] *= inv_l
                nrm_3[good, 2] *= inv_l

        if not np.all(good) and np_count > 0:
            poly_totals = np.empty(np_count, dtype=np.int32)
            poly_nrms = np.empty(np_count * 3, dtype=np.float32)
            mesh.polygons.foreach_get("loop_total", poly_totals)
            mesh.polygons.foreach_get("normal", poly_nrms)
            loop_poly = np.repeat(np.arange(np_count, dtype=np.int32), poly_totals)
            if loop_poly.size == nl:
                bad = ~good
                nrm_3[bad] = poly_nrms.reshape(-1, 3)[loop_poly[bad]]
            else:
                nrm_3[~good] = (0.0, 0.0, 1.0)

        mesh.attributes.remove(nrm_attr)
        mesh.polygons.foreach_set("use_smooth", np.ones(np_count, dtype=bool))
        mesh.normals_split_custom_set(nrm_3)
    except Exception as exc:
        print(f"[FullDestruc_Tool] Custom split normal restore warning on {obj_name}: {exc}")


def _ensure_cut_material_vectorized(mesh: bpy.types.Mesh, cut_material: bpy.types.Material | None) -> None:
    """Ensure cut material is assigned to cut faces in pure vectorized NumPy."""
    if cut_material is None or cut_material.name in mesh.materials:
        return
    orig_attr = mesh.attributes.get(ORIG_ATTR_NAME)
    if orig_attr is None or orig_attr.domain != "FACE" or len(mesh.polygons) == 0:
        return
    import numpy as np

    np_count = len(mesh.polygons)
    vals = np.empty(np_count, dtype=np.float32)
    orig_attr.data.foreach_get("value", vals)
    cut_mask = vals < 0.5
    if np.any(cut_mask):
        mesh.materials.append(cut_material)
        slot_idx = len(mesh.materials) - 1
        mat_ids = np.empty(np_count, dtype=np.int32)
        mesh.polygons.foreach_get("material_index", mat_ids)
        mat_ids[cut_mask] = slot_idx
        mesh.polygons.foreach_set("material_index", mat_ids)


def _postprocess_highpoly_numpy(
    obj: bpy.types.Object,
    cut_material: bpy.types.Material | None,
    orig_is_smooth: bool | None = None,
) -> int:
    """Vectorized NumPy post-processor for high-poly (>= 50K poly) Rust meshes (~50-200ms vs 45s bmesh!).

    Computes exact `freestyle_edge` (`orig != cut` border edges) and `sharp_edge` (border + split-normal
    discontinuity across shared edge) in O(N) NumPy without ever converting 4M tris into BMesh.
    When `fdt_nrm` is present (source mesh had custom split normals), restores exact custom split normals;
    otherwise applies clean vectorized smooth/flat shading (smooth original surface + crisp flat cut caps),
    avoiding Blender's 8-10s RNA conversion inside `normals_split_custom_set` on 8M+ loops!
    """
    import numpy as np

    mesh = obj.data
    np_count = len(mesh.polygons)
    nl = len(mesh.loops)
    ne = len(mesh.edges)
    if np_count == 0 or nl == 0 or ne == 0:
        _restore_custom_normals_vectorized(mesh, obj.name)
        _ensure_cut_material_vectorized(mesh, cut_material)
        return 0

    orig_attr = mesh.attributes.get(ORIG_ATTR_NAME)
    nrm_attr = mesh.attributes.get(rust_bridge.PRESERVED_NRM_ATTR)

    loop_edges = np.empty(nl, dtype=np.int32)
    mesh.loops.foreach_get("edge_index", loop_edges)

    poly_starts = np.empty(np_count, dtype=np.int32)
    poly_totals = np.empty(np_count, dtype=np.int32)
    mesh.polygons.foreach_get("loop_start", poly_starts)
    mesh.polygons.foreach_get("loop_total", poly_totals)
    loop_poly = np.repeat(np.arange(np_count, dtype=np.int32), poly_totals)

    # O(NL) edge-to-2-loops scatter (ZERO sorting!)
    edge_count = np.bincount(loop_edges, minlength=ne)
    two_edges = np.flatnonzero(edge_count == 2)

    border_flags = np.zeros(ne, dtype=bool)
    sharp_flags = np.zeros(ne, dtype=bool)
    preloaded_nrm_3 = None
    preloaded_good = None
    is_orig_face = None

    if orig_attr is not None and orig_attr.domain == "FACE":
        orig_vals = np.empty(np_count, dtype=np.float32)
        orig_attr.data.foreach_get("value", orig_vals)
        is_orig_face = orig_vals >= 0.5

    if two_edges.size > 0 and loop_poly.size == nl:
        lp_seq = np.arange(nl, dtype=np.int32)
        second_lp = np.empty(ne, dtype=np.int32)
        second_lp[loop_edges] = lp_seq
        first_lp = np.empty(ne, dtype=np.int32)
        first_lp[loop_edges[::-1]] = lp_seq[::-1]

        l0 = first_lp[two_edges]
        l1 = second_lp[two_edges]

        if is_orig_face is not None:
            is_border_2 = is_orig_face[loop_poly[l0]] != is_orig_face[loop_poly[l1]]
            border_edges = two_edges[is_border_2]
            border_flags[border_edges] = True
            sharp_flags[border_edges] = True
        else:
            is_border_2 = np.zeros(two_edges.size, dtype=bool)

        # Sharp edges from preserved split-normal discontinuity across shared edge endpoints
        non_border_idx = np.flatnonzero(~is_border_2)
        if (
            non_border_idx.size > 0
            and nrm_attr is not None
            and nrm_attr.domain == "CORNER"
        ):
            nrm_flat = np.empty(nl * 3, dtype=np.float32)
            nrm_attr.data.foreach_get("vector", nrm_flat)
            nrm_3 = nrm_flat.reshape(-1, 3)
            nx = nrm_3[:, 0]
            ny = nrm_3[:, 1]
            nz = nrm_3[:, 2]
            lens = np.sqrt(nx * nx + ny * ny + nz * nz)
            valid_n = lens > 1e-5
            if np.all(valid_n):
                inv_l = 1.0 / lens
                nx *= inv_l
                ny *= inv_l
                nz *= inv_l
            else:
                inv_l = 1.0 / lens[valid_n]
                nrm_3[valid_n, 0] *= inv_l
                nrm_3[valid_n, 1] *= inv_l
                nrm_3[valid_n, 2] *= inv_l
            preloaded_nrm_3 = nrm_3
            preloaded_good = valid_n

            loop_verts = np.empty(nl, dtype=np.int32)
            mesh.loops.foreach_get("vertex_index", loop_verts)

            next_lp = lp_seq + 1
            poly_ends = poly_starts + poly_totals - 1
            next_lp[poly_ends] = poly_starts

            nb_e = two_edges[non_border_idx]
            a0 = l0[non_border_idx]
            b0 = next_lp[a0]
            a1 = l1[non_border_idx]
            b1 = next_lp[a1]

            # Match loop pairs at the SAME shared vertex (handles both opposite & same winding)
            same_dir = loop_verts[a0] == loop_verts[a1]
            c0_peer = np.where(same_dir, a1, b1)
            c1_peer = np.where(same_dir, b1, a1)

            dot0 = nx[a0] * nx[c0_peer] + ny[a0] * ny[c0_peer] + nz[a0] * nz[c0_peer]
            dot1 = nx[b0] * nx[c1_peer] + ny[b0] * ny[c1_peer] + nz[b0] * nz[c1_peer]
            if np.all(valid_n):
                is_sharp_nb = (dot0 < 0.995) | (dot1 < 0.995)
            else:
                ok0 = valid_n[a0] & valid_n[c0_peer]
                ok1 = valid_n[b0] & valid_n[c1_peer]
                is_sharp_nb = (ok0 & (dot0 < 0.995)) | (ok1 & (dot1 < 0.995))
            if np.any(is_sharp_nb):
                sharp_flags[nb_e[is_sharp_nb]] = True

    if np.any(border_flags):
        fs_attr = mesh.attributes.get("freestyle_edge")
        if fs_attr is None:
            fs_attr = mesh.attributes.new(name="freestyle_edge", type="BOOLEAN", domain="EDGE")
        fs_attr.data.foreach_set("value", border_flags)

    if np.any(sharp_flags):
        sh_attr = mesh.attributes.get("sharp_edge")
        if sh_attr is not None and (sh_attr.data_type != "BOOLEAN" or sh_attr.domain != "EDGE"):
            mesh.attributes.remove(sh_attr)
            sh_attr = None
        if sh_attr is None:
            sh_attr = mesh.attributes.new(name="sharp_edge", type="BOOLEAN", domain="EDGE")
        sh_attr.data.foreach_set("value", sharp_flags)

    if nrm_attr is not None and nrm_attr.domain == "CORNER":
        _restore_custom_normals_vectorized(
            mesh,
            obj.name,
            preloaded_nrm_3=preloaded_nrm_3,
            preloaded_good=preloaded_good,
        )
    elif is_orig_face is not None and orig_is_smooth is not None:
        # High-poly mesh without custom split normals (e.g. Subdivided Suzanne / sculpt):
        # Smooth original surface + crisp flat cut caps in ~2 ms (skips 9s normals_split_custom_set!)
        smooth_flags = is_orig_face if orig_is_smooth else np.zeros(np_count, dtype=bool)
        mesh.polygons.foreach_set("use_smooth", smooth_flags)
    _ensure_cut_material_vectorized(mesh, cut_material)
    return 0


def _is_safe_coplanar_interior_edge(
    edge: bmesh.types.BMEdge,
    uv_layers: Sequence,
    nrm_layer,
    coplanar_dot: float = 0.9998,
    uv_tol: float = 1e-4,
    nrm_dot: float = 0.998,
) -> bool:
    """Return True iff `edge` is a strictly coplanar interior edge safe to dissolve without altering shape, UVs, or normals."""
    if not edge.is_valid or len(edge.link_faces) != 2 or edge.seam:
        return False
    f0, f1 = edge.link_faces[0], edge.link_faces[1]
    if f0.material_index != f1.material_index:
        return False
    if f0.normal.length < 1e-6 or f1.normal.length < 1e-6:
        return False
    if f0.normal.dot(f1.normal) < coplanar_dot:
        return False

    if uv_layers or nrm_layer is not None:
        v_a, v_b = edge.verts[0], edge.verts[1]
        for sv in (v_a, v_b):
            lp0 = next((lp for lp in f0.loops if lp.vert == sv), None)
            lp1 = next((lp for lp in f1.loops if lp.vert == sv), None)
            if lp0 is None or lp1 is None:
                return False
            for uv_l in uv_layers:
                if (lp0[uv_l].uv - lp1[uv_l].uv).length > uv_tol:
                    return False
            if nrm_layer is not None:
                n0 = lp0[nrm_layer]
                n1 = lp1[nrm_layer]
                if n0.length > 1e-5 and n1.length > 1e-5:
                    if n0.normalized().dot(n1.normalized()) < nrm_dot:
                        return False
    return True


def _dissolve_cut_triangulation_in_bmesh(
    bm: bmesh.types.BMesh,
    orig_layer,
    nrm_layer,
    uv_layers: Sequence,
    dissolve_all_coplanar_tris: bool = False,
) -> None:
    """Safely merge coplanar CDT triangles created by cutting (cut caps + cut-touched original triangles).

    When `dissolve_all_coplanar_tris=True` (used on cleaned Debris Pieces), also dissolves
    coplanar triangulation created by self-intersection splits on original walls.
    Untouched original quads/n-gons stay 100% intact; UV seams, material boundaries, sharp split normals,
    cut-border edges, rough displaced surfaces, and hole-bridging edges are strictly preserved.
    """
    if len(bm.faces) < 2:
        return
    if orig_layer is None and not dissolve_all_coplanar_tris:
        return

    from collections import deque

    coplanar_dot = 0.999 if dissolve_all_coplanar_tris else 0.9998
    uv_tol = 1e-3 if dissolve_all_coplanar_tris else 1e-4
    nrm_dot = 0.995 if dissolve_all_coplanar_tris else 0.998

    bm.normal_update()
    grp_layer = bm.faces.layers.int.new("_fdt_merge_grp")
    try:
        # 1. Tag Group 1 = Cut cap faces (`fdt_orig < 0.5`), seed Group 2 = orig triangles to dissolve
        queue: deque[bmesh.types.BMFace] = deque()
        for f in bm.faces:
            if not f.is_valid:
                continue
            if orig_layer is not None and f[orig_layer] < 0.5:
                f[grp_layer] = 1
            elif dissolve_all_coplanar_tris and len(f.verts) == 3:
                f[grp_layer] = 2
            else:
                f[grp_layer] = 0

        if not dissolve_all_coplanar_tris and orig_layer is not None:
            for e in bm.edges:
                if not e.is_valid or len(e.link_faces) != 2:
                    continue
                f0, f1 = e.link_faces[0], e.link_faces[1]
                o0 = f0[orig_layer] >= 0.5
                o1 = f1[orig_layer] >= 0.5
                if o0 != o1:
                    orig_f = f0 if o0 else f1
                    if len(orig_f.verts) == 3 and orig_f[grp_layer] == 0:
                        orig_f[grp_layer] = 2
                        queue.append(orig_f)

            # Flood-fill Group 2 across coplanar, continuous-UV, smooth-normal original triangles only
            # (stops at untouched quads/n-gons, sharp edges, UV seams, material changes, and cut borders)
            while queue:
                cur = queue.popleft()
                for e in cur.edges:
                    if len(e.link_faces) != 2:
                        continue
                    nb = e.link_faces[0] if e.link_faces[1] == cur else e.link_faces[1]
                    if nb[grp_layer] != 0 or nb[orig_layer] < 0.5 or len(nb.verts) != 3:
                        continue
                    if _is_safe_coplanar_interior_edge(
                        e, uv_layers, nrm_layer, coplanar_dot=coplanar_dot, uv_tol=uv_tol, nrm_dot=nrm_dot
                    ):
                        nb[grp_layer] = 2
                        queue.append(nb)

        # 2. Pass A: Dissolve purely interior Steiner/CDT vertices (all incident faces in same non-zero group
        #    and all incident edges safe to dissolve)
        interior_verts: list[bmesh.types.BMVert] = []
        for v in bm.verts:
            if not v.is_valid or len(v.link_edges) < 3 or len(v.link_faces) < 3:
                continue
            g0 = v.link_faces[0][grp_layer]
            if g0 == 0:
                continue
            if any(f[grp_layer] != g0 for f in v.link_faces[1:]):
                continue
            if all(
                _is_safe_coplanar_interior_edge(
                    e, uv_layers, nrm_layer, coplanar_dot=coplanar_dot, uv_tol=uv_tol, nrm_dot=nrm_dot
                )
                for e in v.link_edges
            ):
                interior_verts.append(v)
        if interior_verts:
            bmesh.ops.dissolve_verts(bm, verts=interior_verts)
            bm.normal_update()

        # 3. Pass B: Dissolve remaining safe coplanar interior edges within each merge group.
        #    When `dissolve_all_coplanar_tris=True`, also allow dissolving coplanar edges between
        #    a triangle and an adjacent coplanar quad/n-gon on the same original plane (e.g. a
        #    partial self-intersection split on a flat box face).
        for _ in range(2):
            candidate_edges: list[bmesh.types.BMEdge] = []
            for e in bm.edges:
                if not e.is_valid or len(e.link_faces) != 2:
                    continue
                f0, f1 = e.link_faces[0], e.link_faces[1]
                g0 = f0[grp_layer]
                g1 = f1[grp_layer]
                if g0 == 0 and g1 == 0:
                    continue
                if g0 != g1:
                    if not (dissolve_all_coplanar_tris and ((g0 == 2 and g1 == 0) or (g1 == 2 and g0 == 0))):
                        continue
                if _is_safe_coplanar_interior_edge(
                    e, uv_layers, nrm_layer, coplanar_dot=coplanar_dot, uv_tol=uv_tol, nrm_dot=nrm_dot
                ):
                    candidate_edges.append(e)
            if not candidate_edges:
                break
            bmesh.ops.dissolve_edges(
                bm,
                edges=candidate_edges,
                use_verts=False,
                use_face_split=False,
            )
            bm.normal_update()

        # Remove any loose vertices left behind by dissolving interior faces
        loose_verts = [v for v in bm.verts if v.is_valid and not v.link_edges]
        if loose_verts:
            bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")
    finally:
        bm.faces.layers.int.remove(grp_layer)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()


def _remove_degenerate_sliver_faces(
    bm: bmesh.types.BMesh,
    area_eps: float = 1e-7,
    altitude_eps: float = 1e-4,
) -> int:
    """Remove zero-area and collinear needle/sliver triangles (altitude < 0.1 mm) plus any
    resulting loose edges/vertices."""
    degen: list[bmesh.types.BMFace] = []
    for f in bm.faces:
        if not f.is_valid:
            continue
        area = f.calc_area()
        if area < area_eps:
            degen.append(f)
            continue
        if len(f.verts) == 3:
            max_e = max((e.calc_length() for e in f.edges), default=0.0)
            if max_e > 1e-6 and (2.0 * area / max_e) < altitude_eps:
                degen.append(f)
    if not degen:
        return 0
    bmesh.ops.delete(bm, geom=degen, context="FACES")
    loose_edges = [e for e in bm.edges if e.is_valid and not e.link_faces]
    if loose_edges:
        bmesh.ops.delete(bm, geom=loose_edges, context="EDGES")
    loose_verts = [v for v in bm.verts if v.is_valid and not v.link_edges]
    if loose_verts:
        bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    return len(degen)


def _postprocess_baked_mesh(
    obj: bpy.types.Object,
    cut_material: bpy.types.Material | None,
    cut_planes: Sequence[tuple[Vector, Vector]] | None = None,
    uv_scale: float = 0.5,
    is_cut_main: bool = False,
    orig_is_smooth: bool | None = None,
    dissolve_all_coplanar_tris: bool = False,
    weld_distance: float = 0.0,
) -> int:
    """Clean degenerate slivers, auto-fill unfilled solid cut-plane cavities, dissolve coplanar
    cut-created triangulation, safely dissolve collinear 2-way vertices (preserving UVs & normals),
    mark cut border as `freestyle_edge`, reconstruct `sharp_edge`, and restore exact custom split normals.

    Returns the number of auto-filled triangles added.
    """
    mesh = obj.data
    if not isinstance(mesh, bpy.types.Mesh) or len(mesh.polygons) == 0:
        return 0

    # High-poly fast path (>= 50K polys, e.g. 1M–4M tri sculpted/subd models):
    # Pure vectorized NumPy post-process (~50ms vs 45s pure-Python BMesh loops!).
    if len(mesh.polygons) >= _HIGHPOLY_POSTPROCESS_THRESHOLD and mesh.attributes.get(ORIG_ATTR_NAME) is not None:
        return _postprocess_highpoly_numpy(obj, cut_material, orig_is_smooth=orig_is_smooth)

    import numpy as np
    from . import cap_fill

    cut_mat_slot = cap_fill._ensure_cut_material_slot(mesh, cut_material) if cut_planes else 0

    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()

    uv_layers = list(bm.loops.layers.uv.values())
    orig_layer = bm.faces.layers.float.get(ORIG_ATTR_NAME)
    nrm_layer = bm.loops.layers.float_vector.get(rust_bridge.PRESERVED_NRM_ATTR)

    # 0. Weld island-boundary seam vertices (and close/overlapping vertices when enabled)
    #    BEFORE cap_fill, coplanar dissolve, and 2-way collinear dissolve so seams stitch watertight.
    if weld_distance > 0.0 and len(bm.verts) > 0:
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=float(weld_distance))
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()

    # 1. Remove microscopic zero-area & collinear needle/sliver faces cleanly
    _remove_degenerate_sliver_faces(bm)

    # 1b. Auto-fill remaining unfilled solid holes strictly on active cut planes (never windows/rooms!)
    auto_filled_tris = 0
    if cut_planes:
        _, auto_filled_tris = cap_fill.fill_unclosed_cut_planes_in_bmesh(
            bm=bm,
            matrix_world=obj.matrix_world,
            cut_mat_slot=cut_mat_slot,
            uv_scale=uv_scale,
            planes=cut_planes,
            is_cut_main=is_cut_main,
        )
        orig_layer = bm.faces.layers.float.get(ORIG_ATTR_NAME)
        nrm_layer = bm.loops.layers.float_vector.get(rust_bridge.PRESERVED_NRM_ATTR)

    # 1c. Dissolve coplanar CDT triangles on cut caps & cut-touched original faces (keeps untouched quads intact!)
    _dissolve_cut_triangulation_in_bmesh(
        bm,
        orig_layer,
        nrm_layer,
        uv_layers,
        dissolve_all_coplanar_tris=dissolve_all_coplanar_tris,
    )
    # 1d. Catch any collinear needle/sliver triangles exposed by coplanar edge dissolve
    _remove_degenerate_sliver_faces(bm)

    # 2. Dissolve straight 2-way collinear vertices safely (including along 90-degree corners,
    #    UV seams, material boundaries, and cut borders!):
    #    Check per-face linearity along `va -> v -> vb` instead of comparing across different
    #    incident faces — dissolving `v` preserves the seam between faces 100% identically as
    #    long as each face's own UV & normal at `v` matches the linear interpolation of `va..vb`.
    for _ in range(3):
        straight_verts = []
        for v in bm.verts:
            if not v.is_valid or len(v.link_edges) != 2:
                continue
            e1, e2 = v.link_edges[0], v.link_edges[1]
            va = e1.other_vert(v)
            vb = e2.other_vert(v)
            v1 = va.co - v.co
            v2 = vb.co - v.co
            l1 = v1.length
            l2 = v2.length
            if l1 > 1e-6 and l2 > 1e-6:
                if (v1 / l1).dot(v2 / l2) < -0.9999:
                    t = l1 / (l1 + l2)
                    skip = False
                    for lp in v.link_loops:
                        lp_prev = lp.link_loop_prev
                        lp_next = lp.link_loop_next
                        # Match `va`/`vb` to `lp_prev`/`lp_next` on this face
                        if lp_prev.vert == va and lp_next.vert == vb:
                            la, lb = lp_prev, lp_next
                        elif lp_prev.vert == vb and lp_next.vert == va:
                            la, lb = lp_next, lp_prev
                        else:
                            skip = True
                            break
                        # Check per-face UV linearity along the straight edge
                        for uv_l in uv_layers:
                            uv_interp = la[uv_l].uv.lerp(lb[uv_l].uv, t)
                            if (lp[uv_l].uv - uv_interp).length > 1e-3:
                                skip = True
                                break
                        if skip:
                            break
                        # Check per-face custom split normal continuity along the straight edge
                        if nrm_layer is not None:
                            nv = lp[nrm_layer]
                            na = la[nrm_layer]
                            nb = lb[nrm_layer]
                            if nv.length > 1e-5 and na.length > 1e-5 and nb.length > 1e-5:
                                n_interp = na.lerp(nb, t)
                                if n_interp.length > 1e-5 and nv.normalized().dot(n_interp.normalized()) < 0.995:
                                    skip = True
                                    break
                    if not skip:
                        straight_verts.append(v)
        if not straight_verts:
            break
        bmesh.ops.dissolve_verts(bm, verts=straight_verts)
    _remove_degenerate_sliver_faces(bm)

    # 3. Identify outer cut border edges (`orig != cut`) AND sharp edges from preserved split normals
    border_edge_indices: set[int] = set()
    sharp_edge_indices: set[int] = set()
    bm.edges.ensure_lookup_table()

    for idx, edge in enumerate(bm.edges):
        if len(edge.link_faces) != 2:
            continue
        f0, f1 = edge.link_faces[0], edge.link_faces[1]
        is_border = False
        if orig_layer is not None:
            a = f0[orig_layer] >= 0.5
            b = f1[orig_layer] >= 0.5
            if a != b:
                is_border = True
                border_edge_indices.add(idx)
                sharp_edge_indices.add(idx)

        if not is_border and nrm_layer is not None:
            # Compare preserved split normals across the edge at both shared vertices
            v_a, v_b = edge.verts[0], edge.verts[1]
            is_sharp = False
            for sv in (v_a, v_b):
                lp0 = next((lp for lp in f0.loops if lp.vert == sv), None)
                lp1 = next((lp for lp in f1.loops if lp.vert == sv), None)
                if lp0 is not None and lp1 is not None:
                    n0 = lp0[nrm_layer]
                    n1 = lp1[nrm_layer]
                    if n0.length > 1e-5 and n1.length > 1e-5:
                        if n0.normalized().dot(n1.normalized()) < 0.995:
                            is_sharp = True
                            break
            if is_sharp:
                sharp_edge_indices.add(idx)
        elif not is_border and nrm_layer is None:
            # Fallback for non-Rust (Blender solver) meshes: sharp if dihedral > 35 deg
            if f0.normal.dot(f1.normal) < 0.819:
                sharp_edge_indices.add(idx)

    bm.to_mesh(mesh)
    bm.free()
    mesh.update()

    # 4. Write `freestyle_edge` on cut border edges
    num_edges = len(mesh.edges)
    if border_edge_indices and num_edges > 0:
        fs_attr = mesh.attributes.get("freestyle_edge")
        if fs_attr is None:
            fs_attr = mesh.attributes.new(name="freestyle_edge", type="BOOLEAN", domain="EDGE")
        flags = np.zeros(num_edges, dtype=bool)
        flags[list(border_edge_indices)] = True
        fs_attr.data.foreach_set("value", flags)

    # 5. Reconstruct `sharp_edge` boolean attribute (matches original game mesh export!)
    if sharp_edge_indices and num_edges > 0:
        sh_attr = mesh.attributes.get("sharp_edge")
        if sh_attr is not None and (sh_attr.data_type != "BOOLEAN" or sh_attr.domain != "EDGE"):
            mesh.attributes.remove(sh_attr)
            sh_attr = None
        if sh_attr is None:
            sh_attr = mesh.attributes.new(name="sharp_edge", type="BOOLEAN", domain="EDGE")
        sflags = np.zeros(num_edges, dtype=bool)
        sflags[list(sharp_edge_indices)] = True
        sh_attr.data.foreach_set("value", sflags)

    # 6. Restore exact preserved custom split normals (`has_custom_normals = True`) and remove temp attr
    _restore_custom_normals_vectorized(mesh, obj.name)

    # 7. Ensure cut material is present on mesh if needed
    _ensure_cut_material_vectorized(mesh, cut_material)
    return auto_filled_tris


def fill_cut_caps(context: bpy.types.Context) -> tuple[bool, str, int]:
    """1-click Manual Fill Cut Cap (Edit Mode: selected open edges; Object Mode: auto cut-plane scan)."""
    from . import cap_fill

    scene = context.scene
    settings = _get_settings(scene)
    cut_mat = _get_cut_material(scene)
    uv_scale = (
        float(settings.texel_per_meter) / max(1.0, float(settings.texture_size))
        if settings is not None
        else 0.5
    )
    return cap_fill.manual_fill_cut_caps(context, cut_mat, uv_scale)


def apply_session(
    context: bpy.types.Context,
    keep_result: bool = True,
    keep_pieces: bool = True,
) -> tuple[bool, str, list[bpy.types.Object]]:
    """Bake Results and/or Pieces into Final collection (cleanly overwriting previous Final on re-edit)."""
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return False, "No open Apple Bite cut job", []

    # A re-cut invalidates any rebar generator whose tagged faces live on the
    # affected hosts.  Mark them stale only — the user must press Re-apply
    # and then Bake.
    try:
        from . import rebar_state

        for name in list(session.target_names):
            host = bpy.data.objects.get(name)
            if host is not None:
                rebar_state.mark_stale_for_host(host, scene)
    except Exception:
        pass

    # Flush any active Edit Mode edits (e.g. resized cutter box face or source topology) before baking
    if context.mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except Exception:
            pass

    # If user clicks Apply directly while in Edit Source mode, seamlessly commit source edits first
    was_editing_source = bool(session.editing_source)
    if was_editing_source:
        exit_edit_source_mode(context, rebuild=False)
        session = load_session(scene)
        if session is None:
            return False, "No open Apple Bite cut job", []

    cols = session.get_collections()
    root_col = cols["root"]
    vault_col = cols["vault"]
    cutters_col = cols["cutters"]
    results_col = cols["results"]
    pieces_col = cols["pieces"]

    final_col = get_or_create_collection(
        session.final_col_name or f"{FINAL_ROOT_PREFIX}{session.effective_root_id}",
        parent=scene.collection,
        color_tag="COLOR_04",
    )
    session.final_col_name = final_col.name
    # Scoped overwrite: remove ONLY previous baked objects from THIS pass (preserves sibling passes in shared Final!)
    _remove_session_baked_objects(final_col, session.session_id, include_untagged=session.is_legacy)
    set_collection_excluded(context.view_layer, final_col, False)

    cut_mat = _get_cut_material(scene)
    baked_objects: list[bpy.types.Object] = []

    settings = _get_settings(scene)
    use_rust = (
        settings is not None
        and getattr(settings, "boolean_solver", "RUST") == "RUST"
        and rust_bridge.is_available()
    )
    auto_fill_caps = bool(getattr(settings, "apply_auto_fill_caps", True)) if settings is not None else True
    clean_debris_shell = bool(getattr(settings, "apply_clean_debris_shell", True)) if settings is not None else True
    debris_merge_dist = (
        max(0.0, float(getattr(settings, "apply_debris_merge_distance", 0.001)))
        if settings is not None
        else 0.001
    )
    uv_scale = (
        float(settings.texel_per_meter) / max(1.0, float(settings.texture_size))
        if settings is not None
        else 0.5
    )
    total_auto_filled_tris = 0
    total_debris_faces_removed = 0
    total_debris_verts_merged = 0

    t_apply_start = time.perf_counter()
    profiler.record_marker("APPLY_START", f"{session.session_id} (rust={use_rust})")

    from . import gpu_preview

    gpu_was_active = gpu_preview.is_active()
    has_rough_active = any(bool(e.rough) for e in session.cutters if not e.muted)
    targets_for_cache = session.get_target_objects() if use_rust else []
    can_reuse_rust_cache = (
        use_rust
        and not was_editing_source
        and gpu_was_active
        and not has_rough_active
        and len(session.get_valid_cutters(include_muted=False)) > 0
        and len(targets_for_cache) > 0
        and all(rust_bridge.has_session_target(session.session_id, t) for t in targets_for_cache)
    )

    with live_sync.suspend():
        with temporary_vault_evaluation(
            context,
            [root_col, vault_col, cutters_col, results_col, pieces_col],
        ):
            with profiler.action_scope("APPLY_EVAL", session.session_id):
                if can_reuse_rust_cache:
                    # 0 ms Rust boolean recomputation: reuse the exact already-evaluated Rust cache
                    # WITH precomputed Rust edges (skips Blender calc_edges) and deferred normals!
                    commit_rust_gpu_drag(
                        scene,
                        write_orig_attr=True,
                        include_edges=True,
                        apply_custom_normals=False,
                    )
                    if vault_col is not None:
                        set_collection_hidden(context.view_layer, vault_col, True)
                    save_session(scene, session)
                else:
                    rebuild_session(
                        context,
                        solver_override="RUST" if use_rust else "EXACT",
                        for_apply=True,
                        force_refresh_source=True,
                    )
            depsgraph = context.evaluated_depsgraph_get()

            from . import cap_fill

            active_cutter_objs = [c_obj for c_obj, _ in session.get_valid_cutters(include_muted=False)]
            _planes_cache: dict[tuple, list] = {}

            # Detect per-target smooth shading once (O(1) NumPy, ~1 ms on 2M quads) so high-poly
            # meshes without custom normals preserve exact smooth surface + crisp flat cut caps!
            _target_smooth_map: dict[str, bool] = {}
            if use_rust:
                import numpy as np

                for orig_t in targets_for_cache:
                    if orig_t.type == "MESH" and orig_t.data is not None and len(orig_t.data.polygons) > 0:
                        sm_arr = np.empty(len(orig_t.data.polygons), dtype=bool)
                        orig_t.data.polygons.foreach_get("use_smooth", sm_arr)
                        _target_smooth_map[orig_t.name] = bool(np.any(sm_arr))

            def _mw_cache_key(mw) -> tuple:
                return tuple(round(float(mw[r][c]), 5) for r in range(4) for c in range(4))

            def _bake_one(
                src_obj: bpy.types.Object,
                final_name: str,
                is_cut_main: bool = False,
                orig_name_key: str = "",
            ) -> bpy.types.Object | None:
                nonlocal total_auto_filled_tris, total_debris_faces_removed, total_debris_verts_merged
                if use_rust and src_obj.type == "MESH" and src_obj.data is not None:
                    n_src_polys = len(src_obj.data.polygons)
                    if n_src_polys == 0:
                        return None
                    if n_src_polys >= _HIGHPOLY_POSTPROCESS_THRESHOLD:
                        # Zero-Copy Move-to-Final: FDT_Bite_* is excluded immediately after Apply
                        # (and Re-edit rebuilds from Vault), so moving `src_obj.data` avoids cloning
                        # a 4M-triangle mesh (~2.5s & ~1.5 GB Peak RAM saved!).
                        baked_mesh = src_obj.data
                        placeholder = bpy.data.meshes.new(f"{src_obj.name}_Empty"[:MAX_BLENDER_NAME])
                        src_obj.data = placeholder
                    else:
                        # Rust already wrote the final evaluated mesh directly into src_obj.data
                        baked_mesh = src_obj.data.copy()
                        baked_mesh.validate(verbose=False, clean_customdata=False)
                else:
                    eval_obj = src_obj.evaluated_get(depsgraph)
                    baked_mesh = bpy.data.meshes.new_from_object(
                        eval_obj,
                        preserve_all_data_layers=True,
                        depsgraph=depsgraph,
                    )
                if len(baked_mesh.polygons) == 0:
                    bpy.data.meshes.remove(baked_mesh)
                    return None
                baked_mesh.name = f"{final_name}_Mesh"
                new_obj = bpy.data.objects.new(final_name, baked_mesh)
                new_obj.matrix_world = src_obj.matrix_world.copy()
                new_obj[OBJ_SESSION_ID_PROP] = session.session_id
                final_col.objects.link(new_obj)

                is_highpoly_rust = (
                    use_rust
                    and len(baked_mesh.polygons) >= _HIGHPOLY_POSTPROCESS_THRESHOLD
                    and baked_mesh.attributes.get(ORIG_ATTR_NAME) is not None
                )
                if is_highpoly_rust:
                    planes = None
                else:
                    mw_key = _mw_cache_key(new_obj.matrix_world) if active_cutter_objs else ()
                    if auto_fill_caps and active_cutter_objs:
                        planes = _planes_cache.get(mw_key)
                        if planes is None:
                            planes = cap_fill.extract_cutter_planes_local(
                                active_cutter_objs, new_obj.matrix_world, depsgraph
                            )
                            _planes_cache[mw_key] = planes
                    else:
                        planes = None

                # Apply-only Debris Outer-Shell Cleaning + Merge by Distance:
                # When Rust v221+ pre-cleaned the working source mesh before cutting, all cutters
                # (including overlapping cutters) already cut a clean shell; otherwise (Exact solver
                # or legacy DLL) run post-apply cleaning on Debris Pieces here.
                source_precleaned = use_rust and rust_bridge.supports_source_preclean() and clean_debris_shell
                if not is_cut_main and clean_debris_shell and not source_precleaned:
                    from . import debris_clean

                    f_rem, v_mrg, _used_rust = debris_clean.clean_debris_mesh(
                        new_obj,
                        cut_mat,
                        remove_internal_faces=True,
                        merge_distance=debris_merge_dist,
                    )
                    total_debris_faces_removed += f_rem
                    total_debris_verts_merged += v_mrg

                total_auto_filled_tris += _postprocess_baked_mesh(
                    new_obj,
                    cut_mat,
                    cut_planes=planes if auto_fill_caps else None,
                    uv_scale=uv_scale,
                    is_cut_main=is_cut_main,
                    orig_is_smooth=_target_smooth_map.get(orig_name_key, True),
                    dissolve_all_coplanar_tris=(clean_debris_shell and (source_precleaned or not is_cut_main)),
                    weld_distance=(debris_merge_dist if (clean_debris_shell and (source_precleaned or not is_cut_main)) else 1e-5),
                )
                _stamp_mesh_sig(new_obj)
                return new_obj

            # Snapshot each cutter's user-chosen name & color, then park cutters under internal
            # `_FDT_Cutter_<cid>` names so baked Final pieces get exact verbatim names with zero `.001`!
            cutter_meta_by_name: dict[str, tuple[str, tuple[float, float, float, float]]] = {}
            cutter_meta_by_cid: dict[str, tuple[str, tuple[float, float, float, float]]] = {}
            for entry in session.cutters:
                c_obj = bpy.data.objects.get(entry.name)
                uname = (
                    c_obj.name
                    if (c_obj is not None and not c_obj.name.startswith(PARKED_CUTTER_PREFIX))
                    else (entry.label or entry.name)
                )
                rgba = get_cutter_color(c_obj, entry)
                cutter_meta_by_name[entry.name] = (uname, rgba)
                if entry.cid:
                    cutter_meta_by_cid[entry.cid] = (uname, rgba)
                if c_obj is not None:
                    c_cid = str(c_obj.get(CUTTER_ID_PROP, "") or "")
                    if c_cid:
                        cutter_meta_by_cid[c_cid] = (uname, rgba)

            _park_session_cutters(session)
            multi_target = len(session.target_names) > 1

            if keep_result and results_col is not None:
                for res_obj in list(results_col.objects):
                    orig_name = str(res_obj.get(RESULT_SOURCE_PROP, res_obj.name))
                    final_name = f"{orig_name}_Cut"[:MAX_BLENDER_NAME]
                    baked = _bake_one(res_obj, final_name, is_cut_main=True, orig_name_key=orig_name)
                    if baked is not None:
                        baked_objects.append(baked)

            if keep_pieces and pieces_col is not None:
                for piece_obj in list(pieces_col.objects):
                    orig_name = str(piece_obj.get(RESULT_SOURCE_PROP, piece_obj.name))
                    p_cid = str(piece_obj.get("fdt_piece_cutter_id", "") or "")
                    p_cname = str(piece_obj.get("fdt_piece_cutter", "") or "")
                    meta = cutter_meta_by_cid.get(p_cid) or cutter_meta_by_name.get(p_cname)
                    if meta is not None:
                        user_name, rgba = meta
                    else:
                        user_name = p_cname or "Cut"
                        rgba = normalize_rgba(piece_obj.get(PIECE_COLOR_PROP), fallback=DEFAULT_CUTTER_COLOR)
                    if multi_target:
                        final_name = f"{orig_name}_{user_name}"[:MAX_BLENDER_NAME]
                    else:
                        final_name = user_name[:MAX_BLENDER_NAME]
                    baked = _bake_one(piece_obj, final_name, is_cut_main=False, orig_name_key=orig_name)
                    if baked is not None:
                        baked.color = (rgba[0], rgba[1], rgba[2], 1.0)
                        baked_objects.append(baked)

    # Restore any non-session objects temporarily hidden when entering Re-edit mode
    _restore_reedit_hidden_objects(session)

    # Persist metadata on root_col BEFORE clearing active scene flag so Re-edit works later!
    save_session(scene, session, persist_meta=True)

    # Park Cutters inside Pass history, keep _FDT_History excluded, and delete ephemeral Results/Pieces/_FDT_Active!
    _teardown_active_workspace(context.view_layer, session, park_cutters_in_pass=True)

    # Ensure Final collection is visible and ready to focus on
    set_collection_excluded(context.view_layer, final_col, False)
    context.view_layer.update()

    save_session(scene, None)
    _s_reset = _get_settings(scene)
    if _s_reset is not None and getattr(_s_reset, "preview_display_mode", "ALL") != "ALL":
        _s_reset.preview_display_mode = "ALL"
    rust_bridge.destroy_session(session.session_id)
    live_sync.reset_sync_cache(session.session_id)
    safe_select_objects(context, baked_objects)
    apply_ms = (time.perf_counter() - t_apply_start) * 1000.0
    profiler.record_marker("APPLY_DONE", f"{len(baked_objects)} baked pieces", duration_ms=apply_ms)
    extra = ""
    if total_debris_faces_removed > 0 or total_debris_verts_merged > 0:
        extra = f" (cleaned -{total_debris_faces_removed} internal face(s), -{total_debris_verts_merged} vert(s))"
    return True, f"Apply finished: {len(baked_objects)} piece(s) total{extra}", baked_objects


def exit_session(context: bpy.types.Context) -> tuple[bool, str]:
    """Exit Apple Bite mode cleanly while keeping non-destructive setup intact for later re-edit."""
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return True, "No open cut job"

    if session.editing_source:
        exit_edit_source_mode(context, rebuild=True)
        session = load_session(scene)
        if session is None:
            return True, "No open cut job"

    from . import gpu_preview

    if gpu_preview.is_active():
        with live_sync.suspend():
            commit_rust_gpu_drag(scene)

    _restore_reedit_hidden_objects(session)

    # If this session already has baked Final pieces, tear down ephemeral _FDT_Active so only Final is visible.
    # If paused BEFORE first Apply, keep _FDT_Active visible so user can still see & click to Resume!
    cols = session.get_collections()
    final_col = cols.get("final")
    has_baked_self = (
        final_col is not None
        and any(str(o.get(OBJ_SESSION_ID_PROP, "")) == session.session_id for o in final_col.objects)
    )
    if has_baked_self:
        _park_session_cutters(session)
        _unstash_session_baked_names(session)
        save_session(scene, session, persist_meta=True)
        _teardown_active_workspace(context.view_layer, session, park_cutters_in_pass=True)
        set_collection_excluded(context.view_layer, final_col, False)
    else:
        results_col = cols.get("results")
        if results_col is not None:
            for res_obj in results_col.objects:
                _stamp_mesh_sig(res_obj)
        save_session(scene, session, persist_meta=True)
        if cols.get("vault") is not None:
            set_collection_hidden(context.view_layer, cols["vault"], True)

    save_session(scene, None)
    _s_reset = _get_settings(scene)
    if _s_reset is not None and getattr(_s_reset, "preview_display_mode", "ALL") != "ALL":
        _s_reset.preview_display_mode = "ALL"
    rust_bridge.destroy_session(session.session_id)
    live_sync.reset_sync_cache(session.session_id)
    return True, f"Paused cut job '{session.session_id}' (click the original piece to resume)"


def _remove_object_and_orphan_mesh(obj: bpy.types.Object) -> None:
    data = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    if data is not None and data.users == 0 and isinstance(data, bpy.types.Mesh):
        bpy.data.meshes.remove(data)


def _prune_empty_fdt_containers(root_ids: Iterable[str] = ()) -> None:
    """Remove empty _FDT_Active, FDT_Hist_<Root>, and _FDT_History containers."""
    remove_collection_if_empty(bpy.data.collections.get(ACTIVE_ROOT_NAME))
    for rid in set(root_ids):
        if rid:
            remove_collection_if_empty(bpy.data.collections.get(f"{HISTORY_GROUP_PREFIX}{rid}"))
    remove_collection_if_empty(bpy.data.collections.get(HISTORY_ROOT_NAME))


def _cleanup_session_collections_and_strays(
    session_ids: Iterable[str],
    all_sessions: dict[str, AppleBiteSession],
    keep_objects: set[bpy.types.Object],
    remove_final_collections: bool = True,
) -> None:
    """Remove working/history collections and stray objects belonging to session_ids."""
    sid_set = set(session_ids)
    root_ids: set[str] = set()

    # 1. Remove objects & collections recorded in each session
    for sid in sid_set:
        sess = all_sessions.get(sid)
        if sess is not None:
            root_ids.add(sess.effective_root_id)
            cols = sess.get_collections()
            final_col = cols.get("final")
            if final_col is not None:
                if remove_final_collections:
                    for obj in list(final_col.objects):
                        if obj not in keep_objects:
                            _remove_object_and_orphan_mesh(obj)
                    remove_collection_if_empty(final_col)
                else:
                    # Scoped cleanup: delete only objects owned by this session from shared Final
                    for obj in list(final_col.objects):
                        if obj in keep_objects:
                            continue
                        if str(obj.get(OBJ_SESSION_ID_PROP, "")) == sid:
                            _remove_object_and_orphan_mesh(obj)
                    remove_collection_if_empty(final_col)

            for key in ("results", "pieces", "cutters", "vault", "root"):
                col = cols.get(key)
                if col is None:
                    continue
                for obj in list(col.objects):
                    if obj not in keep_objects:
                        _remove_object_and_orphan_mesh(obj)
                try:
                    bpy.data.collections.remove(col)
                except ReferenceError:
                    pass

        # Fallback: also remove any pass/legacy collections by exact name
        fallback_names = [
            f"{PASS_COL_PREFIX}{sid}",
            f"{BITE_ROOT_PREFIX}{sid}",
            f"FDT_Results_{sid}",
            f"FDT_Pieces_{sid}",
            f"FDT_Cutters_{sid}",
            f"FDT_Vault_{sid}",
        ]
        if remove_final_collections:
            fallback_names.insert(0, f"{FINAL_ROOT_PREFIX}{sid}")
        for col_name in fallback_names:
            col = bpy.data.collections.get(col_name)
            if col is None:
                continue
            for obj in list(col.objects):
                if obj not in keep_objects:
                    _remove_object_and_orphan_mesh(obj)
            try:
                bpy.data.collections.remove(col)
            except ReferenceError:
                pass

    # 2. Sweep any stray objects still tagged with fdt_session_id in sid_set
    for obj in list(bpy.data.objects):
        if obj in keep_objects:
            continue
        if str(obj.get(OBJ_SESSION_ID_PROP, "")) in sid_set:
            _remove_object_and_orphan_mesh(obj)

    # 3. Prune empty containers
    _prune_empty_fdt_containers(root_ids)


def cancel_session(context: bpy.types.Context) -> tuple[bool, str]:
    """Cancel active Apple Bite session, restore its vault originals, and clean up only this pass."""
    scene = context.scene
    session = load_session(scene)
    if session is None:
        return False, "No open cut job"

    if session.editing_source:
        if context.mode != "OBJECT":
            try:
                bpy.ops.object.mode_set(mode="OBJECT")
            except RuntimeError as exc:
                print(f"[FullDestruc_Tool] cancel_session mode_set(OBJECT) skipped: {exc}")
        saved_sel = dict(session.edit_source_cutter_select or {})
        for entry in session.cutters:
            c_obj = bpy.data.objects.get(entry.name)
            if c_obj is not None and c_obj.type == "MESH":
                c_obj.hide_select = bool(saved_sel.get(c_obj.name, False))
        session.edit_source_cutter_select.clear()
        session.editing_source = False

    cols = session.get_collections()
    final_col = cols.get("final")
    is_child_pass = bool(session.parent_session_id)
    restore_target = final_col if (is_child_pass and final_col is not None) else scene.collection
    restored = restore_originals_from_vault(scene, cols["vault"], target_col=restore_target)
    if not is_child_pass:
        for obj in restored:
            if OBJ_SESSION_ID_PROP in obj:
                del obj[OBJ_SESSION_ID_PROP]
    keep_set = set(restored)

    _restore_reedit_hidden_objects(session)

    _cleanup_session_collections_and_strays(
        [session.session_id],
        {session.session_id: session},
        keep_set,
        remove_final_collections=not is_child_pass,
    )

    if is_child_pass and final_col is not None and final_col.name in bpy.data.collections:
        set_collection_excluded(context.view_layer, final_col, False)

    save_session(scene, None)
    _s_reset = _get_settings(scene)
    if _s_reset is not None and getattr(_s_reset, "preview_display_mode", "ALL") != "ALL":
        _s_reset.preview_display_mode = "ALL"
    rust_bridge.destroy_session(session.session_id)
    live_sync.reset_sync_cache(session.session_id)
    context.view_layer.update()
    safe_select_objects(context, restored)
    return True, f"Cancelled the cut job and restored {len(restored)} original(s)"


def undo_pass(
    context: bpy.types.Context,
    session_id: str,
    _allow_descendants: bool = True,
) -> tuple[bool, str, list[bpy.types.Object]]:
    """Step back 1 pass (and any child Cut Further passes bottom-up), restoring its vaulted inputs cleanly."""
    scene = context.scene
    sess = load_stored_session_by_id(session_id)
    if sess is None:
        return False, f"ไม่พบงานตัด '{session_id}'", []

    # 1. If this pass has Cut Further descendants, undo them bottom-up first
    if _allow_descendants:
        for dsid in get_descendant_sessions(scene, session_id):
            undo_pass(context, dsid, _allow_descendants=False)
        sess = load_stored_session_by_id(session_id)
        if sess is None:
            return False, f"ไม่พบงานตัด '{session_id}'", []

    # Clear active session if it is the one being undone
    active_sess = load_session(scene)
    if active_sess is not None and active_sess.session_id == session_id:
        _restore_reedit_hidden_objects(active_sess)
        save_session(scene, None)

    _restore_reedit_hidden_objects(sess)

    cols = sess.get_collections()
    final_col = cols.get("final")
    is_child_pass = bool(sess.parent_session_id)
    if not is_child_pass:
        # Also check legacy parent inference via vaulted object tags
        vault_col = cols.get("vault")
        if vault_col is not None:
            for obj in vault_col.objects:
                psid = str(obj.get(OBJ_SESSION_ID_PROP, "") or "")
                if psid and psid != session_id and load_stored_session_by_id(psid) is not None:
                    is_child_pass = True
                    parent_s = load_stored_session_by_id(psid)
                    if parent_s is not None and parent_s.get_collections().get("final") is not None:
                        final_col = parent_s.get_collections()["final"]
                    break

    restore_target = final_col if (is_child_pass and final_col is not None) else scene.collection
    restored = restore_originals_from_vault(scene, cols.get("vault"), target_col=restore_target)
    if not is_child_pass:
        for obj in restored:
            if OBJ_SESSION_ID_PROP in obj:
                del obj[OBJ_SESSION_ID_PROP]
    if restore_target != scene.collection:
        set_collection_excluded(context.view_layer, restore_target, False)

    keep_set = set(restored)
    _cleanup_session_collections_and_strays(
        [session_id],
        {session_id: sess},
        keep_set,
        remove_final_collections=not is_child_pass,
    )

    rust_bridge.destroy_session(session_id)
    live_sync.reset_sync_cache(session_id)
    context.view_layer.update()
    safe_select_objects(context, restored)
    return True, f"ย้อนกลับงานตัด '{session_id}' และคืนชิ้นงาน {len(restored)} ชิ้นแล้ว", restored


def freeze_family(
    context: bpy.types.Context,
    session_id: str,
) -> tuple[bool, str, int]:
    """Permanently delete _FDT_History backups & cutters for a building while keeping all Final meshes intact."""
    scene = context.scene
    root_ids, family_ids = collect_related_session_family(scene, session_id)
    if not family_ids:
        return False, f"ไม่พบงานตัดที่เกี่ยวข้องกับ '{session_id}'", 0

    all_sessions = load_all_stored_sessions(scene)
    active_sess = load_session(scene)
    if active_sess is not None and active_sess.session_id in family_ids:
        return False, "กรุณา Apply หรือ Pause งานตัดที่เปิดอยู่ก่อนกด Freeze", 0

    # 1. Collect all baked objects in the family's Final collection(s) to preserve them
    kept_finals: set[bpy.types.Object] = set()
    final_cols: set[bpy.types.Collection] = set()
    for fid in family_ids:
        sess = all_sessions.get(fid)
        if sess is None:
            continue
        fcol = sess.get_collections().get("final")
        if fcol is not None:
            final_cols.add(fcol)
            for obj in fcol.objects:
                kept_finals.add(obj)
                if OBJ_SESSION_ID_PROP in obj:
                    del obj[OBJ_SESSION_ID_PROP]

    # 2. Remove all history/vault/cutter/pass collections without touching Final collections
    root_id_set = set(root_ids)
    for fid in family_ids:
        sess = all_sessions.get(fid)
        if sess is not None:
            root_id_set.add(sess.effective_root_id)
            cols = sess.get_collections()
            for key in ("results", "pieces", "cutters", "vault", "root"):
                col = cols.get(key)
                if col is None:
                    continue
                for obj in list(col.objects):
                    if obj not in kept_finals:
                        _remove_object_and_orphan_mesh(obj)
                try:
                    bpy.data.collections.remove(col)
                except ReferenceError:
                    pass
        rust_bridge.destroy_session(fid)
        live_sync.reset_sync_cache(fid)

    _prune_empty_fdt_containers(root_id_set)

    # Ensure preserved Final collection(s) stay visible
    for fcol in final_cols:
        set_collection_excluded(context.view_layer, fcol, False)

    context.view_layer.update()
    return True, f"Freeze เสร็จแล้ว: ลบประวัติ {len(family_ids)} รอบ (เก็บชิ้นงาน Final ไว้ {len(kept_finals)} ชิ้น)", len(kept_finals)


def migrate_legacy_sessions(context: bpy.types.Context) -> tuple[bool, str, int]:
    """Reorganize legacy FDT_Bite_* and scattered FDT_Final_* collections into _FDT_History + unified FDT_Final_<Root>."""
    scene = context.scene
    if load_session(scene) is not None:
        return False, "กรุณา Apply หรือ Pause งานตัดที่เปิดอยู่ก่อนจัดระเบียบไฟล์เก่า", 0

    all_sessions = load_all_stored_sessions(scene)
    legacy_sids = [sid for sid, sess in all_sessions.items() if sess.is_legacy]
    if not legacy_sids:
        return True, "ไม่พบ Collection แบบเก่าที่ต้องจัดระเบียบ", 0

    parents_map, children_map = _build_family_graph(all_sessions)
    visited_families: set[str] = set()
    migrated_count = 0

    for sid in sorted(legacy_sids):
        if sid in visited_families:
            continue
        root_ids, family_ids = collect_related_session_family(scene, sid)
        if not family_ids:
            continue
        visited_families.update(family_ids)

        primary_root = root_ids[0]
        target_final_col = get_or_create_collection(
            f"{FINAL_ROOT_PREFIX}{primary_root}",
            parent=scene.collection,
            color_tag="COLOR_04",
        )
        history_root = get_or_create_collection(HISTORY_ROOT_NAME, parent=scene.collection, color_tag="COLOR_01")
        hist_group = get_or_create_collection(
            f"{HISTORY_GROUP_PREFIX}{primary_root}",
            parent=history_root,
            color_tag="COLOR_02",
        )

        # Topological BFS order from root(s) so pass_index = 1, 2, 3...
        ordered_fids: list[str] = []
        q = list(root_ids)
        seen_order: set[str] = set()
        while q:
            cur = q.pop(0)
            if cur in seen_order or cur not in all_sessions:
                continue
            seen_order.add(cur)
            ordered_fids.append(cur)
            for ch in sorted(children_map.get(cur, ())):
                if ch not in seen_order:
                    q.append(ch)
        for fid in family_ids:
            if fid not in seen_order:
                ordered_fids.append(fid)

        for idx, fid in enumerate(ordered_fids, start=1):
            sess = all_sessions.get(fid)
            if sess is None:
                continue
            cols = sess.get_collections()
            old_root_col = cols.get("root")
            vault_col = cols.get("vault")
            cutters_col = cols.get("cutters")
            old_final_col = cols.get("final")

            # Create new FDT_Pass_<fid> under _FDT_History / FDT_Hist_<Root>
            pass_col = get_or_create_collection(
                f"{PASS_COL_PREFIX}{fid}",
                parent=hist_group,
                color_tag="COLOR_02",
            )
            if vault_col is not None:
                relink_collection(vault_col, pass_col)
                set_collection_hidden(context.view_layer, vault_col, True)
            if cutters_col is not None:
                relink_collection(cutters_col, pass_col)
                set_collection_hidden(context.view_layer, cutters_col, True)

            # Remove ephemeral Results & Pieces left over from legacy sessions
            for ephem_key in ("results", "pieces"):
                ecol = cols.get(ephem_key)
                if ecol is not None:
                    _remove_objects_in_collection(ecol)
                    try:
                        bpy.data.collections.remove(ecol)
                    except ReferenceError:
                        pass

            # Consolidate baked Final meshes into the single FDT_Final_<Root>
            if old_final_col is not None and old_final_col != target_final_col:
                for obj in list(old_final_col.objects):
                    if OBJ_SESSION_ID_PROP not in obj:
                        obj[OBJ_SESSION_ID_PROP] = fid
                    move_object_to_collection(obj, target_final_col)
                remove_collection_if_empty(old_final_col)
            elif old_final_col == target_final_col:
                for obj in list(target_final_col.objects):
                    if OBJ_SESSION_ID_PROP not in obj:
                        obj[OBJ_SESSION_ID_PROP] = fid

            # Remove old FDT_Bite_<fid> container
            if old_root_col is not None and old_root_col != pass_col:
                try:
                    bpy.data.collections.remove(old_root_col)
                except ReferenceError:
                    pass

            # Persist updated session metadata on pass_col
            p_set = sorted(parents_map.get(fid, ()))
            sess.root_col_name = pass_col.name
            sess.final_col_name = target_final_col.name
            sess.root_session_id = primary_root
            sess.parent_session_id = p_set[0] if p_set else ""
            sess.pass_index = idx
            sess.is_legacy = False
            import json as _json

            pass_col[SESSION_COL_META_PROP] = _json.dumps(sess.to_dict())
            migrated_count += 1

        set_collection_excluded(context.view_layer, history_root, True)
        set_collection_excluded(context.view_layer, target_final_col, False)

    context.view_layer.update()
    return True, f"จัดระเบียบ Collection เก่าทั้งหมด {migrated_count} รอบเข้าโครงสร้างใหม่แล้ว", migrated_count


def get_reset_preview_info(scene: bpy.types.Scene | None, session_id: str) -> dict:
    """Return preview details for resetting an entire Apple Bite cut chain back to its root original(s)."""
    root_ids, family_ids = collect_related_session_family(scene, session_id)
    all_sessions = load_all_stored_sessions(scene)
    original_names: list[str] = []
    for rsid in root_ids:
        sess = all_sessions.get(rsid)
        if sess is None:
            continue
        vault_col = sess.get_collections().get("vault")
        if vault_col is not None and len(vault_col.objects) > 0:
            for obj in vault_col.objects:
                if obj.name not in original_names:
                    original_names.append(obj.name)
        else:
            for name in sess.target_names:
                if name not in original_names:
                    original_names.append(name)
    return {
        "root_ids": root_ids,
        "family_ids": family_ids,
        "original_names": original_names,
    }


def reset_to_original(
    context: bpy.types.Context,
    session_id: str,
) -> tuple[bool, str, list[bpy.types.Object]]:
    """Delete all related cuts (including Cut Further chains & baked Finals) and restore root original(s)."""
    scene = context.scene
    root_ids, family_ids = collect_related_session_family(scene, session_id)
    if not family_ids:
        return False, f"No cut job related to '{session_id}' found", []

    all_sessions = load_all_stored_sessions(scene)

    # Restore any non-session objects temporarily hidden while re-editing any session in this family
    for fid in family_ids:
        _restore_reedit_hidden_objects(all_sessions.get(fid))

    # 1. Restore true root original(s) from root vault(s) back to the main scene collection
    restored: list[bpy.types.Object] = []
    restored_set: set[bpy.types.Object] = set()
    for rsid in root_ids:
        sess = all_sessions.get(rsid)
        if sess is None:
            continue
        cols = sess.get_collections()
        objs = restore_originals_from_vault(scene, cols.get("vault"))
        for obj in objs:
            if OBJ_SESSION_ID_PROP in obj:
                del obj[OBJ_SESSION_ID_PROP]
            if obj not in restored_set:
                restored_set.add(obj)
                restored.append(obj)

    # 2. Delete all cut pieces, cutters, working results, baked finals, intermediate vaults, strays, and collections
    _cleanup_session_collections_and_strays(family_ids, all_sessions, restored_set)

    # 3. Clear active session if it belonged to this family
    for fid in family_ids:
        rust_bridge.destroy_session(fid)
        live_sync.reset_sync_cache(fid)
    active_sess = load_session(scene)
    if active_sess is not None and active_sess.session_id in family_ids:
        _restore_reedit_hidden_objects(active_sess)
        save_session(scene, None)

    context.view_layer.update()
    safe_select_objects(context, restored)
    return (
        True,
        f"Deleted all cut jobs ({len(family_ids)} round(s)) and restored {len(restored)} original(s)",
        restored,
    )
