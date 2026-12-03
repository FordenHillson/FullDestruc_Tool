"""Scene/object state, protected original backups and presets for the Concrete Damage Tool.

Ownership invariant:
- Each damaged object carries a stable `fdt_damage_id` (`did = d_<8hex>`).
- Authoritative metadata lives in `Scene.fdt_damage_registry_json`, keyed by `did`.
- Original untouched meshes are stored inside `_FDT_Damage_Backup` (marked protected via
  `zone_shield` and excluded/hidden via `vault`) so Revert and live Re-evaluation are
  always 100% non-destructive.
- User Click-to-Stamp cutter helpers live in `_FDT_Damage_Stamps` and carry
  `fdt_damage_stamp_id` + `fdt_damage_target_did`.

Zero UI or operator code in this module.
"""

from __future__ import annotations

import json
import math
import uuid

import bmesh
import bpy
from mathutils import Vector

from . import vault, zone_shield

REGISTRY_PROP = "fdt_damage_registry_json"
DAMAGE_ID_PROP = "fdt_damage_id"
STAMP_ID_PROP = "fdt_damage_stamp_id"
STAMP_TARGET_PROP = "fdt_damage_target_did"
STAMP_TYPE_PROP = "fdt_damage_stamp_type"
STAMP_SEED_PROP = "fdt_damage_stamp_seed"
STAMP_DETAIL_PROP = "fdt_damage_stamp_detail"

EDGE_MASK_ATTR = "fdt_dmg_edge_mask"
FACE_MASK_ATTR = "fdt_dmg_face_mask"

COL_BACKUP = "FDT_Vault_Damage_Backup"
COL_STAMPS = "_FDT_Damage_Stamps"
BACKUP_PREFIX = "_FDT_DmgOrig_"

STAMP_TYPES = ("CRATER", "CHIP", "CRACK")
DETAIL_LEVELS = ("LOW", "MEDIUM", "HIGH")
TARGET_MODES = ("AUTO_SHARP", "TAGGED_ONLY", "STAMPS_ONLY")
SOLVER_TYPES = ("ROCKCUT", "DIRECT", "RUST", "MANIFOLD", "EXACT", "FLOAT")

# Metres / normalized factors for internal core evaluation
CONCRETE_PRESETS: dict[str, dict] = {
    "LIGHT": {
        "detail_level": "LOW",
        "enable_edge_chip": True,
        "edge_depth": 0.016,
        "edge_length": 0.14,
        "edge_coverage": 0.25,
        "edge_roughness": 0.45,
        "enable_corner_break": True,
        "corner_depth": 0.035,
        "corner_chance": 0.35,
        "enable_spalling": False,
        "spall_density": 0.12,
        "spall_radius": 0.065,
        "spall_depth": 0.010,
        "enable_cracks": False,
        "crack_count": 2,
        "crack_length": 0.22,
        "crack_width": 0.008,
        "crack_depth": 0.008,
        "simplify_strength": 0.60,
        "target_added_tris": 800,
    },
    "MEDIUM": {
        "detail_level": "MEDIUM",
        "enable_edge_chip": True,
        "edge_depth": 0.032,
        "edge_length": 0.18,
        "edge_coverage": 0.45,
        "edge_roughness": 0.55,
        "enable_corner_break": True,
        "corner_depth": 0.060,
        "corner_chance": 0.60,
        "enable_spalling": True,
        "spall_density": 0.18,
        "spall_radius": 0.085,
        "spall_depth": 0.013,
        "enable_cracks": False,
        "crack_count": 3,
        "crack_length": 0.30,
        "crack_width": 0.009,
        "crack_depth": 0.010,
        "simplify_strength": 0.45,
        "target_added_tris": 1500,
    },
    "HEAVY": {
        "detail_level": "MEDIUM",
        "enable_edge_chip": True,
        "edge_depth": 0.055,
        "edge_length": 0.22,
        "edge_coverage": 0.65,
        "edge_roughness": 0.68,
        "enable_corner_break": True,
        "corner_depth": 0.095,
        "corner_chance": 0.80,
        "enable_spalling": True,
        "spall_density": 0.32,
        "spall_radius": 0.105,
        "spall_depth": 0.016,
        "enable_cracks": True,
        "crack_count": 3,
        "crack_length": 0.36,
        "crack_width": 0.010,
        "crack_depth": 0.012,
        "simplify_strength": 0.40,
        "target_added_tris": 2200,
    },
}


def default_params() -> dict:
    """Return default concrete damage parameters (metres internally)."""
    base = {
        "preset": "MEDIUM",
        "detail_level": "MEDIUM",
        "target_mode": "AUTO_SHARP",
        "sharp_angle_deg": 45.0,
        "seed": 0,
        "enable_edge_chip": True,
        "edge_depth": 0.032,
        "edge_length": 0.18,
        "edge_coverage": 0.45,
        "edge_roughness": 0.55,
        "enable_corner_break": True,
        "corner_depth": 0.060,
        "corner_chance": 0.60,
        "enable_spalling": True,
        "spall_density": 0.18,
        "spall_radius": 0.085,
        "spall_depth": 0.013,
        "enable_cracks": False,
        "crack_count": 3,
        "crack_length": 0.30,
        "crack_width": 0.009,
        "crack_depth": 0.010,
        "simplify_strength": 0.45,
        "target_added_tris": 1500,
        "texel_per_meter": 512.0,
        "texture_size": 1024.0,
        "apply_weighted_normal": True,
        "keep_original_backup": False,
        "solver": "ROCKCUT",
        "target_material": "",
        "inner_material": "",
    }
    return base


_BOOL_KEYS = {
    "enable_edge_chip",
    "enable_corner_break",
    "enable_spalling",
    "enable_cracks",
    "apply_weighted_normal",
    "keep_original_backup",
}
_INT_KEYS = {"seed", "crack_count", "target_added_tris"}
_FLOAT_KEYS = {
    "sharp_angle_deg",
    "edge_depth",
    "edge_length",
    "edge_coverage",
    "edge_roughness",
    "corner_depth",
    "corner_chance",
    "spall_density",
    "spall_radius",
    "spall_depth",
    "crack_length",
    "crack_width",
    "crack_depth",
    "simplify_strength",
    "texel_per_meter",
    "texture_size",
}
_STR_KEYS = {"preset", "detail_level", "target_mode", "solver", "target_material", "inner_material"}


def normalize_params(raw) -> dict:
    """Coerce an arbitrary mapping into a complete, clamped damage params dict."""
    out = default_params()
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        if k in _BOOL_KEYS:
            out[k] = bool(v)
        elif k in _INT_KEYS:
            try:
                out[k] = int(v)
            except (TypeError, ValueError):
                pass
        elif k in _FLOAT_KEYS:
            try:
                f = float(v)
                if math.isfinite(f):
                    out[k] = f
            except (TypeError, ValueError):
                pass
        elif k in _STR_KEYS:
            out[k] = str(v or "")

    if out["detail_level"] not in DETAIL_LEVELS:
        out["detail_level"] = "MEDIUM"
    if out["target_mode"] not in TARGET_MODES:
        out["target_mode"] = "AUTO_SHARP"
    if out["solver"] not in SOLVER_TYPES:
        out["solver"] = "DIRECT"

    out["sharp_angle_deg"] = max(5.0, min(160.0, out["sharp_angle_deg"]))
    out["edge_depth"] = max(0.002, min(0.5, out["edge_depth"]))
    out["edge_length"] = max(0.012, min(2.0, out["edge_length"]))
    out["edge_coverage"] = max(0.0, min(1.0, out["edge_coverage"]))
    out["edge_roughness"] = max(0.0, min(1.0, out["edge_roughness"]))
    out["corner_depth"] = max(0.004, min(0.75, out["corner_depth"]))
    out["corner_chance"] = max(0.0, min(1.0, out["corner_chance"]))
    out["spall_density"] = max(0.0, min(1.0, out["spall_density"]))
    out["spall_radius"] = max(0.008, min(0.75, out["spall_radius"]))
    out["spall_depth"] = max(0.002, min(0.25, out["spall_depth"]))
    out["crack_count"] = max(1, min(32, out["crack_count"]))
    out["crack_length"] = max(0.03, min(3.0, out["crack_length"]))
    out["crack_width"] = max(0.002, min(0.12, out["crack_width"]))
    out["crack_depth"] = max(0.002, min(0.12, out["crack_depth"]))
    out["simplify_strength"] = max(0.0, min(0.90, out["simplify_strength"]))
    out["target_added_tris"] = max(0, min(20000, out["target_added_tris"]))
    out["texel_per_meter"] = max(16.0, min(8192.0, out["texel_per_meter"]))
    out["texture_size"] = max(32.0, min(16384.0, out["texture_size"]))
    return out


def new_damage_id() -> str:
    return f"d_{uuid.uuid4().hex[:8]}"


def new_stamp_id() -> str:
    return f"s_{uuid.uuid4().hex[:8]}"


# ---------------------------------------------------------------------------
# Registry persistence
# ---------------------------------------------------------------------------


def load_registry(scene) -> dict[str, dict]:
    """Read Scene.fdt_damage_registry_json safely."""
    if scene is None:
        return {}
    raw = scene.get(REGISTRY_PROP, "")
    if not raw:
        return {}
    try:
        data = json.loads(str(raw))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    cleaned: dict[str, dict] = {}
    for did, entry in data.items():
        if not isinstance(entry, dict):
            continue
        norm = dict(entry)
        norm["did"] = str(entry.get("did") or did)
        norm["target_name"] = str(entry.get("target_name") or "")
        norm["backup_name"] = str(entry.get("backup_name") or "")
        norm["seed_offset"] = int(entry.get("seed_offset", 0))
        norm["orig_tris"] = int(entry.get("orig_tris", 0))
        norm["cur_tris"] = int(entry.get("cur_tris", 0))
        norm["baked"] = bool(entry.get("baked", False))
        norm["has_backup"] = bool(entry.get("has_backup", False))
        norm["params"] = normalize_params(entry.get("params"))
        cleaned[str(did)] = norm
    return cleaned


def save_registry(scene, registry: dict[str, dict]) -> None:
    """Persist damage registry to Scene custom property."""
    if scene is None:
        return
    if not registry:
        if REGISTRY_PROP in scene:
            del scene[REGISTRY_PROP]
        return
    scene[REGISTRY_PROP] = json.dumps(registry, separators=(",", ":"))


# ---------------------------------------------------------------------------
# Object / Stamp / Backup Lookup
# ---------------------------------------------------------------------------


def is_stamp_object(obj: bpy.types.Object | None) -> bool:
    return obj is not None and bool(obj.get(STAMP_ID_PROP, ""))


def is_backup_object(obj: bpy.types.Object | None) -> bool:
    if obj is None:
        return False
    if obj.name.startswith(BACKUP_PREFIX):
        return True
    col = bpy.data.collections.get(COL_BACKUP)
    return col is not None and obj.name in col.objects


def get_object_did(obj: bpy.types.Object | None) -> str:
    if obj is None:
        return ""
    if is_stamp_object(obj):
        return str(obj.get(STAMP_TARGET_PROP, "") or "")
    return str(obj.get(DAMAGE_ID_PROP, "") or "")


def find_target_by_did(did: str) -> bpy.types.Object | None:
    if not did:
        return None
    for obj in bpy.data.objects:
        if obj.type != "MESH" or is_stamp_object(obj) or is_backup_object(obj):
            continue
        if str(obj.get(DAMAGE_ID_PROP, "") or "") == did:
            return obj
    return None


def find_backup_by_did(did: str) -> bpy.types.Object | None:
    if not did:
        return None
    col = bpy.data.collections.get(COL_BACKUP)
    candidates = list(col.objects) if col is not None else list(bpy.data.objects)
    for obj in candidates:
        if obj.type == "MESH" and is_backup_object(obj) and str(obj.get(DAMAGE_ID_PROP, "") or "") == did:
            return obj
    return None


def list_stamps_for_did(did: str) -> list[bpy.types.Object]:
    if not did:
        return []
    out = [
        obj
        for obj in bpy.data.objects
        if obj.type == "MESH"
        and is_stamp_object(obj)
        and str(obj.get(STAMP_TARGET_PROP, "") or "") == did
    ]
    out.sort(key=lambda o: str(o.get(STAMP_ID_PROP, o.name)))
    return out


def count_mesh_tris(mesh: bpy.types.Mesh | None) -> int:
    if mesh is None:
        return 0
    return sum(max(1, len(p.vertices) - 2) for p in mesh.polygons)


# ---------------------------------------------------------------------------
# Backup Vault & Cleanup
# ---------------------------------------------------------------------------


def ensure_backup_collection(context) -> bpy.types.Collection:
    col = vault.get_or_create_collection(COL_BACKUP, parent=context.scene.collection, color_tag="COLOR_01")
    zone_shield.mark_protected(col)
    vault.set_collection_excluded(context.view_layer, col, True)
    return col


def ensure_stamps_collection(context) -> bpy.types.Collection:
    return vault.get_or_create_collection(COL_STAMPS, parent=context.scene.collection, color_tag="COLOR_02")


def create_backup_for_object(context, obj: bpy.types.Object, did: str) -> bpy.types.Object:
    """Snapshot `obj.data` into a protected hidden backup mesh inside `FDT_Vault_Damage_Backup`."""
    existing = find_backup_by_did(did)
    if existing is not None:
        return existing

    bmesh_copy = obj.data.copy()
    bmesh_copy.name = f"{BACKUP_PREFIX}{did}"
    backup_obj = bpy.data.objects.new(f"{BACKUP_PREFIX}{did}", bmesh_copy)
    backup_obj.matrix_world = obj.matrix_world.copy()
    backup_obj[DAMAGE_ID_PROP] = did
    zone_shield.mark_protected(backup_obj)

    col = ensure_backup_collection(context)
    vault.move_object_to_collection(backup_obj, col)
    vault.set_collection_excluded(context.view_layer, col, True)
    return backup_obj


def _strip_internal_mask_attrs(mesh: bpy.types.Mesh) -> None:
    for attr_name in (EDGE_MASK_ATTR, FACE_MASK_ATTR):
        attr = mesh.attributes.get(attr_name)
        if attr is not None:
            mesh.attributes.remove(attr)


def restore_backup_to_object(obj: bpy.types.Object, backup_obj: bpy.types.Object) -> bool:
    """Replace `obj.data` with an independent copy of `backup_obj.data`."""
    if obj is None or backup_obj is None or obj.type != "MESH" or backup_obj.type != "MESH":
        return False
    old_mesh = obj.data
    restored = backup_obj.data.copy()
    _strip_internal_mask_attrs(restored)
    if old_mesh is not None:
        old_name = old_mesh.name
        obj.data = restored
        if old_mesh.users == 0:
            try:
                bpy.data.meshes.remove(old_mesh)
            except Exception:
                pass
        if old_name not in bpy.data.meshes:
            restored.name = old_name
    else:
        obj.data = restored
    return True


def remove_stamps_for_did(did: str) -> int:
    """Delete all Stamp helper objects/meshes belonging to `did`."""
    removed = 0
    for st_obj in list_stamps_for_did(did):
        mesh = st_obj.data
        try:
            bpy.data.objects.remove(st_obj, do_unlink=True)
            removed += 1
        except Exception:
            pass
        if isinstance(mesh, bpy.types.Mesh) and mesh.users == 0:
            try:
                bpy.data.meshes.remove(mesh)
            except Exception:
                pass
    prune_empty_collections()
    return removed


def remove_backup_for_did(did: str) -> bool:
    """Delete the backup object/mesh belonging to `did`."""
    b_obj = find_backup_by_did(did)
    if b_obj is None:
        return False
    mesh = b_obj.data
    try:
        bpy.data.objects.remove(b_obj, do_unlink=True)
    except Exception:
        pass
    if isinstance(mesh, bpy.types.Mesh) and mesh.users == 0:
        try:
            bpy.data.meshes.remove(mesh)
        except Exception:
            pass
    prune_empty_collections()
    return True


def prune_empty_collections() -> None:
    for cname in (COL_STAMPS, COL_BACKUP):
        col = bpy.data.collections.get(cname)
        if col is not None:
            vault.remove_collection_if_empty(col)


# ---------------------------------------------------------------------------
# Selection Mask (Edit Mode Edges / Faces -> Backup Mesh Attributes)
# ---------------------------------------------------------------------------


def _ensure_int_attr(mesh: bpy.types.Mesh, name: str, domain: str, length: int) -> bpy.types.Attribute:
    attr = mesh.attributes.get(name)
    if attr is not None and (attr.data_type != "INT" or attr.domain != domain):
        mesh.attributes.remove(attr)
        attr = None
    if attr is None:
        attr = mesh.attributes.new(name=name, type="INT", domain=domain)
    return attr


def _read_selected_edge_and_face_centers(obj: bpy.types.Object) -> tuple[list[Vector], list[Vector]]:
    """Read selected edge midpoints and face centroids in object local space."""
    edge_mids: list[Vector] = []
    face_centers: list[Vector] = []

    if obj.mode == "EDIT":
        bm = bmesh.from_edit_mesh(obj.data)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        for e in bm.edges:
            if e.select:
                edge_mids.append((e.verts[0].co + e.verts[1].co) * 0.5)
        for f in bm.faces:
            if f.select:
                face_centers.append(f.calc_center_median())
    else:
        mesh = obj.data
        verts = mesh.vertices
        for e in mesh.edges:
            if e.select:
                edge_mids.append((verts[e.vertices[0]].co + verts[e.vertices[1]].co) * 0.5)
        for p in mesh.polygons:
            if p.select:
                face_centers.append(Vector(p.center))

    return edge_mids, face_centers


def _match_backup_indices(backup_items: list[tuple[int, Vector]], query_pts: list[Vector], tol: float) -> list[int]:
    """Match selected midpoints/centroids onto backup edges/faces within `tol`."""
    if not backup_items or not query_pts:
        return []
    tol_sq = tol * tol
    matched: set[int] = set()
    for q in query_pts:
        best_idx = -1
        best_d2 = tol_sq
        for idx, pt in backup_items:
            d2 = (pt - q).length_squared
            if d2 <= best_d2:
                best_d2 = d2
                best_idx = idx
        if best_idx >= 0:
            matched.add(best_idx)
    return sorted(matched)


def capture_selection_mask_to_backup(obj: bpy.types.Object, backup_obj: bpy.types.Object) -> tuple[int, int]:
    """Capture selected edges & faces from `obj` into `backup_obj.data` attributes."""
    edge_mids, face_centers = _read_selected_edge_and_face_centers(obj)
    b_mesh = backup_obj.data
    b_verts = b_mesh.vertices

    n_edges = len(b_mesh.edges)
    n_faces = len(b_mesh.polygons)

    edge_vals = [0] * n_edges
    face_vals = [0] * n_faces

    # Tolerance scales gently with object dimensions so both small bricks & large walls match cleanly
    max_dim = max(max(obj.dimensions, default=1.0), 0.1)
    tol = max(0.005, max_dim * 0.025)

    if edge_mids and n_edges:
        b_edges = [(i, (b_verts[e.vertices[0]].co + b_verts[e.vertices[1]].co) * 0.5) for i, e in enumerate(b_mesh.edges)]
        for idx in _match_backup_indices(b_edges, edge_mids, tol):
            edge_vals[idx] = 1

    if face_centers and n_faces:
        b_faces = [(i, Vector(p.center)) for i, p in enumerate(b_mesh.polygons)]
        for idx in _match_backup_indices(b_faces, face_centers, tol):
            face_vals[idx] = 1

    e_attr = _ensure_int_attr(b_mesh, EDGE_MASK_ATTR, "EDGE", n_edges)
    if n_edges:
        e_attr.data.foreach_set("value", edge_vals)

    f_attr = _ensure_int_attr(b_mesh, FACE_MASK_ATTR, "FACE", n_faces)
    if n_faces:
        f_attr.data.foreach_set("value", face_vals)

    b_mesh.update()
    return sum(edge_vals), sum(face_vals)


def clear_selection_mask(backup_obj: bpy.types.Object | None) -> None:
    if backup_obj is None or backup_obj.data is None:
        return
    _strip_internal_mask_attrs(backup_obj.data)
    backup_obj.data.update()


def has_selection_mask(backup_obj: bpy.types.Object | None) -> tuple[int, int]:
    """Return `(tagged_edges, tagged_faces)` stored on `backup_obj.data`."""
    if backup_obj is None or backup_obj.data is None:
        return 0, 0
    mesh = backup_obj.data
    e_cnt = 0
    f_cnt = 0
    e_attr = mesh.attributes.get(EDGE_MASK_ATTR)
    if e_attr is not None and len(e_attr.data) == len(mesh.edges):
        buf = [0] * len(mesh.edges)
        if buf:
            e_attr.data.foreach_get("value", buf)
        e_cnt = sum(1 for v in buf if v > 0)
    f_attr = mesh.attributes.get(FACE_MASK_ATTR)
    if f_attr is not None and len(f_attr.data) == len(mesh.polygons):
        buf = [0] * len(mesh.polygons)
        if buf:
            f_attr.data.foreach_get("value", buf)
        f_cnt = sum(1 for v in buf if v > 0)
    return e_cnt, f_cnt
