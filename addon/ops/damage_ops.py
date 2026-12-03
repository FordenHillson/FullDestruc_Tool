"""Operators, Click-to-Stamp modal tool, and debounced live sync for Concrete Damage Tool."""

from __future__ import annotations

import math

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty, StringProperty
from bpy_extras import view3d_utils
from mathutils import Vector

from ..core import damage_concrete as dc
from ..core import damage_engine as de
from ..core import damage_finalize as df
from ..core import damage_state as ds
from ..core import zone_shield
from ..props_damage import apply_preset_to_settings, settings_to_params

DEBOUNCE_SEC = 0.06

_REBUILD_HANDLE = None
_PENDING_DIDS: set[str] | None = None  # None means "all active live entries"
_IS_REBUILDING: bool = False
_STAMP_COUNT_CACHE: dict[str, int] = {}


# ---------------------------------------------------------------------------
# Debounced Rebuild Scheduler & Selection Helpers
# ---------------------------------------------------------------------------


def _tag_view3d_redraw() -> None:
    wm = getattr(getattr(bpy, "context", None), "window_manager", None)
    if wm is None:
        return
    for win in wm.windows:
        if win.screen is None:
            continue
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _resolve_target_entries(context, registry: dict[str, dict], *, include_baked: bool = False) -> list[dict]:
    """Return registry entries corresponding to selected objects (or all active entries if none selected)."""
    selected = list(getattr(context, "selected_objects", []) or [])
    active = getattr(context, "active_object", None)
    if active is not None and active not in selected:
        selected.append(active)

    matched: list[dict] = []
    seen: set[str] = set()
    for obj in selected:
        did = ds.get_object_did(obj)
        if did and did in registry and did not in seen:
            entry = registry[did]
            if include_baked or not entry.get("baked", False):
                matched.append(entry)
                seen.add(did)

    if matched:
        return matched

    return [
        entry
        for entry in registry.values()
        if include_baked or not entry.get("baked", False)
    ]


def _eligible_selection_meshes(context) -> list[bpy.types.Object]:
    selected = list(getattr(context, "selected_objects", []) or [])
    active = getattr(context, "active_object", None)
    if not selected and active is not None:
        selected = [active]
    out: list[bpy.types.Object] = []
    seen: set[str] = set()
    for obj in selected:
        if obj is None or obj.name in seen:
            continue
        if obj.type != "MESH" or obj.data is None:
            continue
        if ds.is_stamp_object(obj) or ds.is_backup_object(obj):
            continue
        if zone_shield.is_protected_object(obj):
            continue
        seen.add(obj.name)
        out.append(obj)
    return out


def rebuild_entries_now(context, dids: list[str] | None = None, *, is_live: bool = True) -> int:
    """Synchronize current `Scene.fdt_damage` buffer to target entries and evaluate them."""
    global _IS_REBUILDING
    scene = getattr(context, "scene", None)
    if scene is None:
        return 0
    registry = ds.load_registry(scene)
    if not registry:
        return 0

    dmg_settings = getattr(scene, "fdt_damage", None)
    params = settings_to_params(dmg_settings) if dmg_settings is not None else None

    if dids is None:
        entries = _resolve_target_entries(context, registry, include_baked=False)
    else:
        entries = [registry[d] for d in dids if d in registry and not registry[d].get("baked", False)]

    if not entries:
        return 0

    _IS_REBUILDING = True
    evaluated = 0
    try:
        for entry in entries:
            if params is not None:
                entry["params"] = dict(params)
            res = de.evaluate_damage_entry(context, scene, entry, dmg_settings, is_live=is_live)
            if res.ok:
                evaluated += 1
            did = str(entry.get("did") or "")
            _STAMP_COUNT_CACHE[did] = len(ds.list_stamps_for_did(did))
        ds.save_registry(scene, registry)
        _tag_view3d_redraw()
    finally:
        _IS_REBUILDING = False
    return evaluated


def _timer_flush_rebuild() -> float | None:
    global _REBUILD_HANDLE, _PENDING_DIDS
    _REBUILD_HANDLE = None
    dids = list(_PENDING_DIDS) if _PENDING_DIDS is not None else None
    _PENDING_DIDS = set()
    ctx = getattr(bpy, "context", None)
    if ctx is not None and getattr(ctx, "scene", None) is not None:
        rebuild_entries_now(ctx, dids=dids, is_live=True)
    return None


def request_rebuild(delay: float = DEBOUNCE_SEC, dids: list[str] | None = None) -> None:
    """Schedule a debounced live rebuild on `bpy.app.timers`."""
    global _REBUILD_HANDLE, _PENDING_DIDS
    if _IS_REBUILDING:
        return
    if dids is None:
        _PENDING_DIDS = None
    elif _PENDING_DIDS is not None:
        _PENDING_DIDS.update(dids)

    if _REBUILD_HANDLE is not None:
        return
    _PENDING_DIDS = None if dids is None else set(dids)
    try:
        _REBUILD_HANDLE = bpy.app.timers.register(_timer_flush_rebuild, first_interval=max(0.01, float(delay)))
    except Exception:
        _REBUILD_HANDLE = None


# ---------------------------------------------------------------------------
# Core Initialization & Stamp Spawning Helpers
# ---------------------------------------------------------------------------


def ensure_object_has_damage_entry(
    context,
    obj: bpy.types.Object,
    seed_offset: int = 0,
    *,
    evaluate: bool = True,
) -> dict | None:
    """Ensure `obj` has a damage ID, protected backup, and registry entry."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        return None
    if ds.is_stamp_object(obj) or ds.is_backup_object(obj) or zone_shield.is_protected_object(obj):
        return None

    scene = context.scene
    registry = ds.load_registry(scene)
    dmg_settings = getattr(scene, "fdt_damage", None)
    params = settings_to_params(dmg_settings)

    did = ds.get_object_did(obj)
    if did and did in registry and ds.find_backup_by_did(did) is not None:
        entry = registry[did]
        entry["baked"] = False
        entry["params"] = params
        ds.save_registry(scene, registry)
        if evaluate:
            rebuild_entries_now(context, dids=[did], is_live=True)
        return registry.get(did)

    if not did:
        did = ds.new_damage_id()
    obj[ds.DAMAGE_ID_PROP] = did

    backup_obj = ds.create_backup_for_object(context, obj, did)
    orig_tris = ds.count_mesh_tris(backup_obj.data)
    entry = {
        "did": did,
        "target_name": obj.name,
        "backup_name": backup_obj.name,
        "seed_offset": int(seed_offset),
        "orig_tris": orig_tris,
        "cur_tris": orig_tris,
        "baked": False,
        "has_backup": True,
        "params": params,
    }
    registry[did] = entry
    ds.save_registry(scene, registry)
    _STAMP_COUNT_CACHE[did] = len(ds.list_stamps_for_did(did))

    if evaluate:
        rebuild_entries_now(context, dids=[did], is_live=True)
    return ds.load_registry(scene).get(did)


def spawn_stamp(
    context,
    target_obj: bpy.types.Object,
    did: str,
    *,
    stamp_type: str = "CRATER",
    location: Vector,
    normal: Vector,
    radius_m: float = 0.11,
    depth_m: float = 0.04,
    detail: str = "MEDIUM",
    seed: int = 0,
) -> bpy.types.Object:
    """Create a movable wireframe Stamp cutter object aligned to `normal` at `location`."""
    sid = ds.new_stamp_id()
    stype = str(stamp_type or "CRATER").upper()
    name = f"FDT_DmgStamp_{stype.title()}_{sid[2:6]}"
    mesh = dc.build_stamp_mesh(name, stype, radius_m, depth_m, detail=detail, seed=seed)

    st_obj = bpy.data.objects.new(name, mesh)
    n = Vector(normal)
    if n.length_squared < 1e-8:
        n = Vector((0.0, 0.0, 1.0))
    else:
        n.normalize()
    rot_q = n.to_track_quat("Z", "Y")
    st_obj.location = Vector(location)
    st_obj.rotation_mode = "QUATERNION"
    st_obj.rotation_quaternion = rot_q
    st_obj.display_type = "WIRE"
    st_obj.color = (0.96, 0.58, 0.12, 1.0)
    st_obj[ds.STAMP_ID_PROP] = sid
    st_obj[ds.STAMP_TARGET_PROP] = did
    st_obj[ds.STAMP_TYPE_PROP] = stype
    st_obj[ds.STAMP_SEED_PROP] = int(seed)
    st_obj[ds.STAMP_DETAIL_PROP] = str(detail)

    col = ds.ensure_stamps_collection(context)
    col.objects.link(st_obj)
    _STAMP_COUNT_CACHE[did] = len(ds.list_stamps_for_did(did))
    return st_obj


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------


class FDT_OT_damage_add(bpy.types.Operator):
    bl_idname = "fdt.damage_add"
    bl_label = "Add Concrete Damage"
    bl_description = "Initialize non-destructive Game-Ready concrete damage on selected mesh object(s)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        objs = _eligible_selection_meshes(context)
        if not objs:
            self.report({"WARNING"}, "Select at least one unprotected concrete mesh")
            return {"CANCELLED"}

        if context.mode != "OBJECT":
            try:
                bpy.ops.object.mode_set(mode="OBJECT")
            except RuntimeError:
                pass

        added = 0
        new_dids: list[str] = []
        for idx, obj in enumerate(objs):
            entry = ensure_object_has_damage_entry(context, obj, seed_offset=idx * 137, evaluate=False)
            if entry is not None:
                added += 1
                new_dids.append(entry["did"])

        if new_dids:
            rebuild_entries_now(context, dids=new_dids, is_live=True)
        self.report({"INFO"}, f"Concrete Damage active on {added} object(s)")
        return {"FINISHED"}


class FDT_OT_damage_rebuild(bpy.types.Operator):
    bl_idname = "fdt.damage_rebuild"
    bl_label = "Rebuild Concrete Damage"
    bl_description = "Force immediate re-evaluation of live concrete damage"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        count = rebuild_entries_now(context, dids=None, is_live=True)
        self.report({"INFO"}, f"Rebuilt {count} damaged object(s)")
        return {"FINISHED"}


class FDT_OT_damage_apply_preset(bpy.types.Operator):
    bl_idname = "fdt.damage_apply_preset"
    bl_label = "Apply Concrete Damage Preset"
    bl_description = "Apply a Concrete Damage intensity preset (Light / Medium / Heavy)"
    bl_options = {"REGISTER", "UNDO"}

    preset: EnumProperty(
        items=[("LIGHT", "Light", ""), ("MEDIUM", "Medium", ""), ("HEAVY", "Heavy", "")],
        default="MEDIUM",
    )

    def execute(self, context):
        dmg = getattr(context.scene, "fdt_damage", None)
        if dmg is None:
            return {"CANCELLED"}
        apply_preset_to_settings(dmg, self.preset)
        rebuild_entries_now(context, dids=None, is_live=True)
        self.report({"INFO"}, f"Applied {self.preset.title()} Concrete preset")
        return {"FINISHED"}


class FDT_OT_damage_randomize_seed(bpy.types.Operator):
    bl_idname = "fdt.damage_randomize_seed"
    bl_label = "Randomize Damage Seed"
    bl_description = "Pick the next seed and rebuild live concrete damage"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        dmg = getattr(context.scene, "fdt_damage", None)
        if dmg is None:
            return {"CANCELLED"}
        dmg.seed = int(dmg.seed) + 1
        rebuild_entries_now(context, dids=None, is_live=True)
        return {"FINISHED"}


class FDT_OT_damage_tag_selection(bpy.types.Operator):
    bl_idname = "fdt.damage_tag_selection"
    bl_label = "Use Selected Edges/Faces"
    bl_description = "Restrict concrete damage to currently selected edges and/or faces"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        objs = _eligible_selection_meshes(context)
        if not objs:
            self.report({"WARNING"}, "Select a concrete mesh (or edges/faces in Edit Mode)")
            return {"CANCELLED"}

        dmg = getattr(context.scene, "fdt_damage", None)
        total_e = 0
        total_f = 0
        dids: list[str] = []

        for idx, obj in enumerate(objs):
            entry = ensure_object_has_damage_entry(context, obj, seed_offset=idx * 137, evaluate=False)
            if entry is None:
                continue
            did = entry["did"]
            backup_obj = ds.find_backup_by_did(did)
            if backup_obj is None:
                continue
            ec, fc = ds.capture_selection_mask_to_backup(obj, backup_obj)
            total_e += ec
            total_f += fc
            dids.append(did)

        if context.mode != "OBJECT":
            try:
                bpy.ops.object.mode_set(mode="OBJECT")
            except RuntimeError:
                pass

        if total_e == 0 and total_f == 0:
            self.report({"WARNING"}, "No selected edges or faces matched on target mesh")
            return {"CANCELLED"}

        if dmg is not None:
            dmg.target_mode = "TAGGED_ONLY"
        if dids:
            rebuild_entries_now(context, dids=dids, is_live=True)
        self.report({"INFO"}, f"Masked {total_e} edge(s) and {total_f} face(s)")
        return {"FINISHED"}


class FDT_OT_damage_clear_mask(bpy.types.Operator):
    bl_idname = "fdt.damage_clear_mask"
    bl_label = "Clear Damage Mask"
    bl_description = "Clear tagged edge/face mask and return to Auto Sharp Edges"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        registry = ds.load_registry(context.scene)
        entries = _resolve_target_entries(context, registry, include_baked=False)
        dids: list[str] = []
        for entry in entries:
            did = entry["did"]
            ds.clear_selection_mask(ds.find_backup_by_did(did))
            dids.append(did)
        dmg = getattr(context.scene, "fdt_damage", None)
        if dmg is not None and dmg.target_mode == "TAGGED_ONLY":
            dmg.target_mode = "AUTO_SHARP"
        if dids:
            rebuild_entries_now(context, dids=dids, is_live=True)
        self.report({"INFO"}, "Cleared selection mask")
        return {"FINISHED"}


class FDT_OT_damage_add_stamp(bpy.types.Operator):
    bl_idname = "fdt.damage_add_stamp"
    bl_label = "Add Concrete Stamp"
    bl_description = "Spawn a concrete fracture stamp at a specified world location and normal"
    bl_options = {"REGISTER", "UNDO"}

    stamp_type: EnumProperty(
        items=[("CRATER", "Crater", ""), ("CHIP", "Chip", ""), ("CRACK", "Crack", "")],
        default="CRATER",
    )
    location: FloatVectorProperty(size=3, default=(0.0, 0.0, 0.0))
    normal: FloatVectorProperty(size=3, default=(0.0, 0.0, 1.0))
    radius_mm: FloatProperty(default=110.0, min=10.0, max=1000.0)
    depth_mm: FloatProperty(default=40.0, min=3.0, max=400.0)
    seed: IntProperty(default=0)

    def execute(self, context):
        objs = _eligible_selection_meshes(context)
        if not objs:
            self.report({"WARNING"}, "Select a concrete mesh first")
            return {"CANCELLED"}
        target_obj = objs[0]
        entry = ensure_object_has_damage_entry(context, target_obj, evaluate=False)
        if entry is None:
            return {"CANCELLED"}
        did = entry["did"]
        dmg = getattr(context.scene, "fdt_damage", None)
        detail = str(getattr(dmg, "detail_level", "MEDIUM") or "MEDIUM")
        spawn_stamp(
            context,
            target_obj,
            did,
            stamp_type=self.stamp_type,
            location=Vector(self.location),
            normal=Vector(self.normal),
            radius_m=float(self.radius_mm) * 0.001,
            depth_m=float(self.depth_mm) * 0.001,
            detail=detail,
            seed=int(self.seed),
        )
        rebuild_entries_now(context, dids=[did], is_live=True)
        return {"FINISHED"}


def _raycast_concrete_surface(context, coord: tuple[int, int]):
    """Raycast from 2D viewport mouse coords, skipping Damage Stamp helpers."""
    region = context.region
    rv3d = context.region_data
    if region is None or rv3d is None:
        return False, Vector(), Vector(), None
    origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, coord)
    direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, coord).normalized()
    depsgraph = context.evaluated_depsgraph_get()

    cur_origin = origin
    for _ in range(8):
        hit, loc, norm, _face_idx, hit_obj, _mat = context.scene.ray_cast(depsgraph, cur_origin, direction)
        if not hit or hit_obj is None:
            return False, Vector(), Vector(), None
        if ds.is_stamp_object(hit_obj) or ds.is_backup_object(hit_obj):
            cur_origin = loc + direction * 0.002
            continue
        if hit_obj.type != "MESH" or zone_shield.is_protected_object(hit_obj):
            return False, Vector(), Vector(), None
        return True, loc, norm, hit_obj
    return False, Vector(), Vector(), None


def _draw_stamp_preview_ring(self_op, context) -> None:
    """Lightweight GPU ring showing stamp radius on the hovered concrete surface."""
    if not getattr(self_op, "_hover_valid", False):
        return
    try:
        import gpu
        from gpu_extras.batch import batch_for_shader
    except Exception:
        return

    center: Vector = self_op._hover_loc
    normal: Vector = self_op._hover_norm
    dmg = getattr(context.scene, "fdt_damage", None)
    rad = float(getattr(dmg, "stamp_radius_mm", 110.0)) * 0.001

    u, v = dc._ortho_basis(normal)
    pts: list[tuple[float, float, float]] = []
    segs = 28
    offset = normal * 0.004
    for i in range(segs + 1):
        a = (math.tau * i) / float(segs)
        p = center + offset + (u * math.cos(a) + v * math.sin(a)) * rad
        pts.append((p.x, p.y, p.z))

    try:
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        batch = batch_for_shader(shader, "LINE_STRIP", {"pos": pts})
        gpu.state.blend_set("ALPHA")
        gpu.state.line_width_set(2.0)
        shader.bind()
        shader.uniform_float("color", (0.98, 0.62, 0.14, 0.95))
        batch.draw(shader)
        gpu.state.line_width_set(1.0)
        gpu.state.blend_set("NONE")
    except Exception:
        pass


class FDT_OT_damage_stamp_modal(bpy.types.Operator):
    bl_idname = "fdt.damage_stamp_modal"
    bl_label = "Click-to-Stamp Damage"
    bl_description = "Click concrete surfaces to stamp craters, chips or cracks (Wheel: Size, Shift+Wheel: Type, RMB/ESC: Done)"
    bl_options = {"REGISTER", "UNDO"}

    _draw_handle = None
    _hover_valid: bool = False
    _hover_loc: Vector = Vector()
    _hover_norm: Vector = Vector((0.0, 0.0, 1.0))
    _stamp_seq: int = 0

    def _cleanup(self, context) -> None:
        if self._draw_handle is not None:
            try:
                bpy.types.SpaceView3D.draw_handler_remove(self._draw_handle, "WINDOW")
            except Exception:
                pass
            self._draw_handle = None
        if context.window is not None:
            context.window.cursor_modal_restore()
        if context.area is not None:
            context.area.header_text_set(None)
            context.area.tag_redraw()

    def _update_header(self, context) -> None:
        if context.area is None:
            return
        dmg = getattr(context.scene, "fdt_damage", None)
        stype = str(getattr(dmg, "stamp_type", "CRATER"))
        rad = float(getattr(dmg, "stamp_radius_mm", 110.0))
        context.area.header_text_set(
            f"Damage Stamp: LMB Place | Wheel Size ({rad:.0f} mm) | Shift+Wheel Type ({stype}) | RMB/ESC Done"
        )

    def invoke(self, context, event):
        if context.area is None or context.area.type != "VIEW_3D":
            self.report({"WARNING"}, "Click-to-Stamp requires a 3D Viewport")
            return {"CANCELLED"}
        if context.mode != "OBJECT":
            try:
                bpy.ops.object.mode_set(mode="OBJECT")
            except RuntimeError:
                pass
        self._hover_valid = False
        self._stamp_seq = 0
        self._draw_handle = bpy.types.SpaceView3D.draw_handler_add(
            _draw_stamp_preview_ring, (self, context), "WINDOW", "POST_VIEW"
        )
        context.window.cursor_modal_set("CROSSHAIR")
        context.window_manager.modal_handler_add(self)
        self._update_header(context)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if event.type in {"ESC", "RIGHTMOUSE"}:
            self._cleanup(context)
            return {"FINISHED"}

        dmg = getattr(context.scene, "fdt_damage", None)

        if event.type == "MOUSEMOVE":
            hit, loc, norm, _obj = _raycast_concrete_surface(context, (event.mouse_region_x, event.mouse_region_y))
            self._hover_valid = hit
            if hit:
                self._hover_loc = loc
                self._hover_norm = norm
            if context.area is not None:
                context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        # Adjust stamp size or cycle stamp type with Wheel / [ ]
        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE", "RIGHT_BRACKET", "LEFT_BRACKET"}:
            if event.type in {"RIGHT_BRACKET", "LEFT_BRACKET"} and event.value != "PRESS":
                return {"RUNNING_MODAL"}
            if event.ctrl or event.alt:
                return {"PASS_THROUGH"}
            up = event.type in {"WHEELUPMOUSE", "RIGHT_BRACKET"}
            if dmg is not None:
                if event.shift:
                    types = list(ds.STAMP_TYPES)
                    idx = types.index(dmg.stamp_type) if dmg.stamp_type in types else 0
                    dmg.stamp_type = types[(idx + (1 if up else -1)) % len(types)]
                else:
                    step = 15.0 if up else -15.0
                    dmg.stamp_radius_mm = max(10.0, min(1000.0, float(dmg.stamp_radius_mm) + step))
            self._update_header(context)
            if context.area is not None:
                context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if event.type == "MIDDLEMOUSE":
            return {"PASS_THROUGH"}

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            hit, loc, norm, hit_obj = _raycast_concrete_surface(context, (event.mouse_region_x, event.mouse_region_y))
            if hit and hit_obj is not None:
                entry = ensure_object_has_damage_entry(context, hit_obj, evaluate=False)
                if entry is not None:
                    did = entry["did"]
                    self._stamp_seq += 1
                    stype = str(getattr(dmg, "stamp_type", "CRATER"))
                    rad_m = float(getattr(dmg, "stamp_radius_mm", 110.0)) * 0.001
                    dep_m = float(getattr(dmg, "stamp_depth_mm", 40.0)) * 0.001
                    detail = str(getattr(dmg, "detail_level", "MEDIUM"))
                    seed = int(getattr(dmg, "seed", 0)) + self._stamp_seq * 79
                    spawn_stamp(
                        context,
                        hit_obj,
                        did,
                        stamp_type=stype,
                        location=loc,
                        normal=norm,
                        radius_m=rad_m,
                        depth_m=dep_m,
                        detail=detail,
                        seed=seed,
                    )
                    rebuild_entries_now(context, dids=[did], is_live=True)
            return {"RUNNING_MODAL"}

        return {"PASS_THROUGH"}


class FDT_OT_damage_clear_stamps(bpy.types.Operator):
    bl_idname = "fdt.damage_clear_stamps"
    bl_label = "Clear Stamps"
    bl_description = "Delete all Click-to-Stamp cutters on selected damaged object(s)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        registry = ds.load_registry(context.scene)
        entries = _resolve_target_entries(context, registry, include_baked=False)
        removed = 0
        dids: list[str] = []
        for entry in entries:
            did = entry["did"]
            removed += ds.remove_stamps_for_did(did)
            _STAMP_COUNT_CACHE[did] = 0
            dids.append(did)
        if dids:
            rebuild_entries_now(context, dids=dids, is_live=True)
        self.report({"INFO"}, f"Removed {removed} stamp(s)")
        return {"FINISHED"}


class FDT_OT_damage_bake(bpy.types.Operator):
    bl_idname = "fdt.damage_bake"
    bl_label = "Bake Game-Ready Damage"
    bl_description = "Finalize damage (micro-weld, planar simplify, triangulate, sharp rims, weighted normals, UVMap0) and clean helpers"
    bl_options = {"REGISTER", "UNDO"}

    keep_backup_override: BoolProperty(default=False, options={"HIDDEN", "SKIP_SAVE"})

    def execute(self, context):
        scene = context.scene
        registry = ds.load_registry(scene)
        entries = _resolve_target_entries(context, registry, include_baked=False)
        if not entries:
            self.report({"WARNING"}, "No active concrete damage to Bake")
            return {"CANCELLED"}

        if context.mode != "OBJECT":
            try:
                bpy.ops.object.mode_set(mode="OBJECT")
            except RuntimeError:
                pass

        dmg = getattr(scene, "fdt_damage", None)
        params = settings_to_params(dmg)
        keep_backup = bool(self.keep_backup_override or params.get("keep_original_backup", False))
        inner_mat = de.resolve_inner_material(scene, dmg, params)

        baked_count = 0
        total_tris = 0

        global _IS_REBUILDING
        _IS_REBUILDING = True
        try:
            for entry in list(entries):
                did = str(entry["did"])
                target_obj = ds.find_target_by_did(did)
                if target_obj is None:
                    continue

                entry["params"] = dict(params)
                # Final boolean pass with is_live=False so fdt_orig attribute is stamped cleanly
                de.evaluate_damage_entry(context, scene, entry, dmg, is_live=False)

                stats = df.finalize_game_ready(
                    context,
                    target_obj,
                    inner_material=inner_mat,
                    texel_per_meter=float(params["texel_per_meter"]),
                    texture_size=float(params["texture_size"]),
                    detail_level=str(params["detail_level"]),
                    apply_weighted_normal=bool(params["apply_weighted_normal"]),
                    simplify_strength=float(params["simplify_strength"]),
                    target_added_tris=int(params["target_added_tris"]),
                )

                ds.remove_stamps_for_did(did)
                _STAMP_COUNT_CACHE.pop(did, None)
                de.release_damage_rust_session(did)

                if keep_backup:
                    entry["baked"] = True
                    entry["has_backup"] = True
                    entry["cur_tris"] = stats.tris_after
                else:
                    ds.remove_backup_for_did(did)
                    if ds.DAMAGE_ID_PROP in target_obj:
                        del target_obj[ds.DAMAGE_ID_PROP]
                    registry.pop(did, None)

                baked_count += 1
                total_tris += stats.tris_after

            ds.save_registry(scene, registry)
            ds.prune_empty_collections()
            _tag_view3d_redraw()
        finally:
            _IS_REBUILDING = False

        self.report({"INFO"}, f"Baked {baked_count} Game-Ready concrete object(s) · {total_tris} tris")
        return {"FINISHED"}


class FDT_OT_damage_revert(bpy.types.Operator):
    bl_idname = "fdt.damage_revert"
    bl_label = "Revert Damage"
    bl_description = "Restore original untouched concrete mesh and delete temporary damage helpers"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        registry = ds.load_registry(scene)
        entries = _resolve_target_entries(context, registry, include_baked=True)
        if not entries:
            self.report({"WARNING"}, "No damaged object to revert")
            return {"CANCELLED"}

        if context.mode != "OBJECT":
            try:
                bpy.ops.object.mode_set(mode="OBJECT")
            except RuntimeError:
                pass

        reverted = 0
        global _IS_REBUILDING
        _IS_REBUILDING = True
        try:
            for entry in list(entries):
                did = str(entry["did"])
                target_obj = ds.find_target_by_did(did)
                backup_obj = ds.find_backup_by_did(did)
                if target_obj is not None and backup_obj is not None:
                    ds.restore_backup_to_object(target_obj, backup_obj)
                    if ds.DAMAGE_ID_PROP in target_obj:
                        del target_obj[ds.DAMAGE_ID_PROP]
                    reverted += 1
                ds.remove_stamps_for_did(did)
                ds.remove_backup_for_did(did)
                de.release_damage_rust_session(did)
                _STAMP_COUNT_CACHE.pop(did, None)
                registry.pop(did, None)

            ds.save_registry(scene, registry)
            ds.prune_empty_collections()
            _tag_view3d_redraw()
        finally:
            _IS_REBUILDING = False

        self.report({"INFO"}, f"Reverted {reverted} object(s) to original mesh")
        return {"FINISHED"}


class FDT_OT_damage_reedit(bpy.types.Operator):
    bl_idname = "fdt.damage_reedit"
    bl_label = "Re-edit Damage"
    bl_description = "Re-enter live concrete damage editing using the kept original backup"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        registry = ds.load_registry(scene)
        entries = _resolve_target_entries(context, registry, include_baked=True)
        dids: list[str] = []
        for entry in entries:
            did = str(entry["did"])
            if ds.find_backup_by_did(did) is None:
                continue
            entry["baked"] = False
            dids.append(did)
        if not dids:
            self.report({"WARNING"}, "No kept original backup found for selected object(s)")
            return {"CANCELLED"}
        ds.save_registry(scene, registry)
        rebuild_entries_now(context, dids=dids, is_live=True)
        self.report({"INFO"}, f"Re-opened live editing for {len(dids)} object(s)")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Live Stamp Transform / Deletion Sync Handler
# ---------------------------------------------------------------------------


@bpy.app.handlers.persistent
def _on_damage_depsgraph_update(scene, depsgraph) -> None:
    if _IS_REBUILDING or scene is None:
        return
    if not scene.get(ds.REGISTRY_PROP):
        return

    dirty_dids: set[str] = set()
    for update in getattr(depsgraph, "updates", ()):
        id_block = getattr(update, "id", None)
        if isinstance(id_block, bpy.types.Object) and ds.is_stamp_object(id_block):
            did = str(id_block.get(ds.STAMP_TARGET_PROP, "") or "")
            if did:
                dirty_dids.add(did)

    # Also detect manual deletion (`X`) of any stamp object
    if _STAMP_COUNT_CACHE:
        for did, prev_cnt in list(_STAMP_COUNT_CACHE.items()):
            cur_cnt = len(ds.list_stamps_for_did(did))
            if cur_cnt != prev_cnt:
                _STAMP_COUNT_CACHE[did] = cur_cnt
                dirty_dids.add(did)

    if dirty_dids:
        request_rebuild(delay=0.08, dids=list(dirty_dids))


CLASSES = (
    FDT_OT_damage_add,
    FDT_OT_damage_rebuild,
    FDT_OT_damage_apply_preset,
    FDT_OT_damage_randomize_seed,
    FDT_OT_damage_tag_selection,
    FDT_OT_damage_clear_mask,
    FDT_OT_damage_add_stamp,
    FDT_OT_damage_stamp_modal,
    FDT_OT_damage_clear_stamps,
    FDT_OT_damage_bake,
    FDT_OT_damage_revert,
    FDT_OT_damage_reedit,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    if handlers is not None and _on_damage_depsgraph_update not in handlers.depsgraph_update_post:
        handlers.depsgraph_update_post.append(_on_damage_depsgraph_update)


def unregister():
    global _REBUILD_HANDLE
    if _REBUILD_HANDLE is not None:
        try:
            bpy.app.timers.unregister(_REBUILD_HANDLE)
        except Exception:
            pass
        _REBUILD_HANDLE = None
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    if handlers is not None and _on_damage_depsgraph_update in handlers.depsgraph_update_post:
        handlers.depsgraph_update_post.remove(_on_damage_depsgraph_update)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
