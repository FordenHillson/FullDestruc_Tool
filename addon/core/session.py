"""Clean session state machine for Apple Bite v2.1 (multi-object, re-editable, muteable cutters)."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field

import bpy

SESSION_SCENE_PROP = "fdt_applebite_session_json"
SESSION_COL_META_PROP = "fdt_session_meta_json"
OBJ_SESSION_ID_PROP = "fdt_session_id"
CUTTER_ID_PROP = "fdt_cutter_id"
CUTTER_COLOR_PROP = "fdt_cutter_color"
CUTTER_LABEL_PROP = "fdt_cutter_label"

HISTORY_ROOT_NAME = "_FDT_History"
ACTIVE_ROOT_NAME = "_FDT_Active"
HISTORY_GROUP_PREFIX = "FDT_Hist_"
PASS_COL_PREFIX = "FDT_Pass_"
LEGACY_BITE_PREFIX = "FDT_Bite_"
PARKED_CUTTER_PREFIX = "_FDT_Cutter_"

# 8-color painting palette (also used as fallback for legacy A-Z zone files)
CUTTER_COLOR_PALETTE: tuple[tuple[str, tuple[float, float, float, float]], ...] = (
    ("Orange", (1.00, 0.50, 0.12, 1.0)),
    ("Sky Blue", (0.20, 0.65, 1.00, 1.0)),
    ("Green", (0.25, 0.88, 0.42, 1.0)),
    ("Purple", (0.76, 0.36, 1.00, 1.0)),
    ("Yellow", (1.00, 0.86, 0.20, 1.0)),
    ("Cyan", (0.18, 0.90, 0.88, 1.0)),
    ("Pink", (1.00, 0.36, 0.68, 1.0)),
    ("Red", (1.00, 0.26, 0.26, 1.0)),
)
DEFAULT_CUTTER_COLOR: tuple[float, float, float, float] = CUTTER_COLOR_PALETTE[0][1]


def new_cutter_id() -> str:
    """Return a short stable cutter identity so Outliner F2 renames never detach cutters."""
    return f"c_{uuid.uuid4().hex[:8]}"


def normalize_rgba(
    raw,
    fallback: tuple[float, float, float, float] = DEFAULT_CUTTER_COLOR,
) -> tuple[float, float, float, float]:
    """Coerce any 3- or 4-element color sequence into a clamped RGBA tuple."""
    if raw is None:
        return fallback
    try:
        vals = [float(x) for x in raw]
        if len(vals) >= 4:
            return (
                max(0.0, min(1.0, vals[0])),
                max(0.0, min(1.0, vals[1])),
                max(0.0, min(1.0, vals[2])),
                max(0.0, min(1.0, vals[3])),
            )
        if len(vals) == 3:
            return (
                max(0.0, min(1.0, vals[0])),
                max(0.0, min(1.0, vals[1])),
                max(0.0, min(1.0, vals[2])),
                1.0,
            )
    except Exception:
        pass
    return fallback


def legacy_zone_to_color(zone_value) -> tuple[float, float, float, float]:
    """Map legacy A-Z zone strings from older .blend files onto a deterministic palette color."""
    text = str(zone_value or "").strip().upper()
    if not text:
        return DEFAULT_CUTTER_COLOR
    letter = next((ch for ch in text if "A" <= ch <= "Z"), "A")
    idx = (ord(letter) - ord("A")) % len(CUTTER_COLOR_PALETTE)
    return CUTTER_COLOR_PALETTE[idx][1]


def _read_obj_cutter_color(
    obj: bpy.types.Object | None,
    fallback: tuple[float, float, float, float] = DEFAULT_CUTTER_COLOR,
) -> tuple[float, float, float, float]:
    if obj is None:
        return fallback
    raw = obj.get(CUTTER_COLOR_PROP)
    if raw is not None:
        return normalize_rgba(raw, fallback=fallback)
    legacy_z = obj.get("fdt_cutter_zone")
    if legacy_z is not None:
        return legacy_zone_to_color(legacy_z)
    return fallback


@dataclass
class CutterEntry:
    name: str
    cid: str = ""
    color: tuple[float, float, float, float] = DEFAULT_CUTTER_COLOR
    label: str = ""
    muted: bool = False
    rough: bool = False

    @property
    def display_name(self) -> str:
        return self.label or self.name


@dataclass
class AppleBiteSession:
    session_id: str
    root_col_name: str
    vault_col_name: str
    cutters_col_name: str
    results_col_name: str
    pieces_col_name: str
    final_col_name: str = ""
    target_names: list[str] = field(default_factory=list)
    cutters: list[CutterEntry] = field(default_factory=list)
    reedit_hidden_names: list[str] = field(default_factory=list)
    root_session_id: str = ""
    parent_session_id: str = ""
    pass_index: int = 1
    is_legacy: bool = False
    editing_source: bool = False
    edit_source_cutter_select: dict[str, bool] = field(default_factory=dict)

    @property
    def effective_root_id(self) -> str:
        return self.root_session_id or self.session_id

    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "root_col_name": self.root_col_name,
            "vault_col_name": self.vault_col_name,
            "cutters_col_name": self.cutters_col_name,
            "results_col_name": self.results_col_name,
            "pieces_col_name": self.pieces_col_name,
            "final_col_name": self.final_col_name,
            "target_names": list(self.target_names),
            "cutters": [
                {
                    "name": c.name,
                    "cid": c.cid,
                    "color": list(normalize_rgba(c.color)),
                    "label": c.label or c.name,
                    "muted": bool(c.muted),
                    "rough": bool(c.rough),
                }
                for c in self.cutters
            ],
            "reedit_hidden_names": list(self.reedit_hidden_names),
            "root_session_id": self.root_session_id or self.session_id,
            "parent_session_id": self.parent_session_id or "",
            "pass_index": int(self.pass_index or 1),
            "is_legacy": bool(self.is_legacy),
            "editing_source": bool(self.editing_source),
            "edit_source_cutter_select": {
                str(k): bool(v) for k, v in (self.edit_source_cutter_select or {}).items()
            },
        }

    @classmethod
    def from_dict(cls, data: dict) -> "AppleBiteSession":
        cutters: list[CutterEntry] = []
        for item in data.get("cutters", []):
            if not isinstance(item, dict) or "name" not in item:
                continue
            cname = str(item["name"])
            raw_col = item.get("color")
            if raw_col is not None:
                rgba = normalize_rgba(raw_col)
            else:
                rgba = legacy_zone_to_color(item.get("zone"))
            cid = str(item.get("cid") or "")
            label = str(item.get("label") or "")
            if not label and not cname.startswith(PARKED_CUTTER_PREFIX):
                label = cname
            cutters.append(
                CutterEntry(
                    name=cname,
                    cid=cid,
                    color=rgba,
                    label=label,
                    muted=bool(item.get("muted", False)),
                    rough=bool(item.get("rough", False)),
                )
            )
        sid = data["session_id"]
        root_col_name = data["root_col_name"]
        root_sid = str(data.get("root_session_id") or sid)
        parent_sid = str(data.get("parent_session_id") or "")
        pass_idx = max(1, int(data.get("pass_index") or 1))
        is_legacy = bool(data.get("is_legacy", root_col_name.startswith(LEGACY_BITE_PREFIX)))
        raw_sel = data.get("edit_source_cutter_select")
        sel_map = {str(k): bool(v) for k, v in raw_sel.items()} if isinstance(raw_sel, dict) else {}
        return cls(
            session_id=sid,
            root_col_name=root_col_name,
            vault_col_name=data["vault_col_name"],
            cutters_col_name=data["cutters_col_name"],
            results_col_name=data["results_col_name"],
            pieces_col_name=data["pieces_col_name"],
            final_col_name=data.get("final_col_name") or f"FDT_Final_{root_sid}",
            target_names=list(data.get("target_names", [])),
            cutters=cutters,
            reedit_hidden_names=list(data.get("reedit_hidden_names", [])),
            root_session_id=root_sid,
            parent_session_id=parent_sid,
            pass_index=pass_idx,
            is_legacy=is_legacy,
            editing_source=bool(data.get("editing_source", False)),
            edit_source_cutter_select=sel_map,
        )

    def get_collections(self) -> dict[str, bpy.types.Collection | None]:
        cols = bpy.data.collections
        return {
            "root": cols.get(self.root_col_name),
            "vault": cols.get(self.vault_col_name),
            "cutters": cols.get(self.cutters_col_name),
            "results": cols.get(self.results_col_name),
            "pieces": cols.get(self.pieces_col_name),
            "final": cols.get(self.final_col_name) if self.final_col_name else None,
        }

    def get_target_objects(self) -> list[bpy.types.Object]:
        return [
            bpy.data.objects[name]
            for name in self.target_names
            if name in bpy.data.objects
        ]

    def reconcile_cutter_names(self) -> dict[str, str]:
        """Reconcile cutter entries with Outliner F2 renames via stable ``fdt_cutter_id``.

        Returns ``{old_name: new_name}`` for any cutters whose Blender object was renamed.
        """
        renamed_map: dict[str, str] = {}
        objs = bpy.data.objects
        by_cid: dict[str, bpy.types.Object] | None = None

        for entry in self.cutters:
            obj = objs.get(entry.name)
            if obj is None and entry.cid:
                if by_cid is None:
                    by_cid = {}
                    cutters_col = bpy.data.collections.get(self.cutters_col_name)
                    if cutters_col is not None:
                        for c_obj in cutters_col.objects:
                            c_cid = str(c_obj.get(CUTTER_ID_PROP, "") or "")
                            if c_cid:
                                by_cid[c_cid] = c_obj
                    for c_obj in objs:
                        c_cid = str(c_obj.get(CUTTER_ID_PROP, "") or "")
                        if c_cid and c_cid not in by_cid:
                            by_cid[c_cid] = c_obj
                found = by_cid.get(entry.cid)
                if found is not None and found.type == "MESH":
                    old_name = entry.name
                    entry.name = found.name
                    if not found.name.startswith(PARKED_CUTTER_PREFIX):
                        entry.label = found.name
                        try:
                            found[CUTTER_LABEL_PROP] = found.name
                        except Exception:
                            pass
                    renamed_map[old_name] = found.name
                    obj = found

            if obj is not None:
                if not entry.cid:
                    existing_cid = str(obj.get(CUTTER_ID_PROP, "") or "")
                    entry.cid = existing_cid or new_cutter_id()
                if str(obj.get(CUTTER_ID_PROP, "") or "") != entry.cid:
                    try:
                        obj[CUTTER_ID_PROP] = entry.cid
                    except Exception:
                        pass
                if not obj.name.startswith(PARKED_CUTTER_PREFIX):
                    entry.label = obj.name

        if renamed_map:
            pieces_col = bpy.data.collections.get(self.pieces_col_name)
            if pieces_col is not None:
                for p_obj in pieces_col.objects:
                    old_c = str(p_obj.get("fdt_piece_cutter", "") or "")
                    if old_c in renamed_map:
                        try:
                            p_obj["fdt_piece_cutter"] = renamed_map[old_c]
                        except Exception:
                            pass

        return renamed_map

    def get_valid_cutters(
        self, include_muted: bool = False
    ) -> list[tuple[bpy.types.Object, tuple[float, float, float, float]]]:
        valid: list[tuple[bpy.types.Object, tuple[float, float, float, float]]] = []
        for entry in self.cutters:
            obj = bpy.data.objects.get(entry.name)
            if obj is not None and obj.type == "MESH":
                rgba = _read_obj_cutter_color(obj, fallback=normalize_rgba(entry.color))
                entry.color = rgba
                if include_muted or not entry.muted:
                    valid.append((obj, rgba))
        return valid

    def prune_missing(self) -> None:
        self.reconcile_cutter_names()
        existing_names = set(bpy.data.objects.keys())
        self.target_names = [n for n in self.target_names if n in existing_names]
        self.cutters = [c for c in self.cutters if c.name in existing_names]
        if self.reedit_hidden_names:
            self.reedit_hidden_names = [n for n in self.reedit_hidden_names if n in existing_names]

    def is_valid(self) -> bool:
        self.prune_missing()
        return bool(self.target_names) and (self.vault_col_name in bpy.data.collections)


# In-memory cache: (scene_key, raw_json_str) -> parsed dict (immutable blueprint)
# Eliminates 6-10x redundant json.loads() per viewport frame / depsgraph tick.
_SESSION_JSON_CACHE: dict[int, tuple[str, dict]] = {}
_READONLY_SESSION_CACHE: dict[int, tuple[str, int, AppleBiteSession]] = {}


def _scene_cache_key(scene: bpy.types.Scene) -> int:
    try:
        return int(scene.as_pointer())
    except Exception:
        return id(scene)


def invalidate_session_cache(scene: bpy.types.Scene | None = None) -> None:
    if scene is None:
        _SESSION_JSON_CACHE.clear()
        _READONLY_SESSION_CACHE.clear()
    else:
        key = _scene_cache_key(scene)
        _SESSION_JSON_CACHE.pop(key, None)
        _READONLY_SESSION_CACHE.pop(key, None)


def save_session(scene: bpy.types.Scene, session: AppleBiteSession | None, persist_meta: bool = True) -> None:
    """Persist active session JSON on the Scene and optionally on its root collection."""
    invalidate_session_cache(scene)
    if session is None:
        if SESSION_SCENE_PROP in scene:
            del scene[SESSION_SCENE_PROP]
    else:
        data_dict = session.to_dict()
        payload = json.dumps(data_dict)
        scene[SESSION_SCENE_PROP] = payload
        _SESSION_JSON_CACHE[_scene_cache_key(scene)] = (payload, data_dict)
        if persist_meta:
            root_col = bpy.data.collections.get(session.root_col_name)
            if root_col is not None:
                root_col[SESSION_COL_META_PROP] = payload
    try:
        from ..props import sync_cutter_layer_items

        sync_cutter_layer_items(scene, session=session)
    except Exception:
        pass


def _parse_session_json_cached(scene: bpy.types.Scene, raw: str) -> dict | None:
    skey = _scene_cache_key(scene)
    cached = _SESSION_JSON_CACHE.get(skey)
    if cached is not None and cached[0] == raw:
        return cached[1]
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            return None
        _SESSION_JSON_CACHE[skey] = (raw, data)
        return data
    except Exception:
        _SESSION_JSON_CACHE.pop(skey, None)
        return None


def load_session(scene: bpy.types.Scene | None) -> AppleBiteSession | None:
    """Load active session from Scene, auto-clearing if stale/corrupted."""
    if scene is None:
        return None
    raw = scene.get(SESSION_SCENE_PROP)
    if not raw:
        return None
    data = _parse_session_json_cached(scene, raw)
    if data is None:
        save_session(scene, None)
        return None
    try:
        session = AppleBiteSession.from_dict(data)
    except Exception:
        save_session(scene, None)
        return None
    if not session.is_valid():
        save_session(scene, None)
        return None
    return session


def load_session_readonly(scene: bpy.types.Scene | None) -> AppleBiteSession | None:
    """Ultra-fast read-only session accessor for hot paths (viewport draw / depsgraph).

    Reuses the constructed AppleBiteSession when the raw JSON and Blender object count
    have not changed, avoiding both json.loads() and O(N) CutterEntry list rebuilds.
    Callers MUST NOT mutate the returned object.
    """
    if scene is None:
        return None
    raw = scene.get(SESSION_SCENE_PROP)
    if not raw:
        return None
    skey = _scene_cache_key(scene)
    obj_count = len(bpy.data.objects)
    cached = _READONLY_SESSION_CACHE.get(skey)
    if cached is not None and cached[0] == raw and cached[1] == obj_count:
        sess = cached[2]
        if sess.vault_col_name in bpy.data.collections:
            return sess
    sess = load_session(scene)
    if sess is None:
        _READONLY_SESSION_CACHE.pop(skey, None)
        return None
    _READONLY_SESSION_CACHE[skey] = (raw, obj_count, sess)
    return sess


def _find_session_root_collection(session_id: str) -> bpy.types.Collection | None:
    """Locate the pass/root collection for session_id (new FDT_Pass_* first, then legacy FDT_Bite_*)."""
    cols = bpy.data.collections
    col = cols.get(f"{PASS_COL_PREFIX}{session_id}")
    if col is not None:
        return col
    col = cols.get(f"{LEGACY_BITE_PREFIX}{session_id}")
    if col is not None:
        return col
    for cand in cols:
        raw = cand.get(SESSION_COL_META_PROP)
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        if isinstance(data, dict) and data.get("session_id") == session_id:
            return cand
    return None


def load_stored_session_by_id(session_id: str) -> AppleBiteSession | None:
    """Load a previously saved session from FDT_Pass_<id> or legacy FDT_Bite_<id>."""
    root_col = _find_session_root_collection(session_id)
    if root_col is None:
        return None

    is_legacy = root_col.name.startswith(LEGACY_BITE_PREFIX)
    vault_name = f"FDT_Vault_{session_id}"
    cutters_name = f"FDT_Cutters_{session_id}"
    results_name = f"FDT_Results_{session_id}"
    pieces_name = f"FDT_Pieces_{session_id}"
    final_name = f"FDT_Final_{session_id}"

    sess: AppleBiteSession | None = None
    raw = root_col.get(SESSION_COL_META_PROP)
    if raw:
        try:
            sess = AppleBiteSession.from_dict(json.loads(raw))
        except Exception:
            sess = None

    if sess is None:
        sess = AppleBiteSession(
            session_id=session_id,
            root_col_name=root_col.name,
            vault_col_name=vault_name,
            cutters_col_name=cutters_name,
            results_col_name=results_name,
            pieces_col_name=pieces_name,
            final_col_name=final_name,
            target_names=[],
            cutters=[],
            root_session_id=session_id,
            parent_session_id="",
            pass_index=1,
            is_legacy=is_legacy,
        )
    else:
        sess.root_col_name = root_col.name
        sess.is_legacy = is_legacy

    # Self-heal target_names from FDT_Vault_<id> if missing/renamed
    sess.prune_missing()
    vault_col = bpy.data.collections.get(sess.vault_col_name)
    if vault_col is None:
        return None
    if not sess.target_names:
        sess.target_names = [o.name for o in vault_col.objects if o.type == "MESH"]

    # Self-heal cutters from FDT_Cutters_<id> if missing
    cutters_col = bpy.data.collections.get(sess.cutters_col_name)
    if cutters_col is not None and not sess.cutters:
        for obj in cutters_col.objects:
            if obj.type == "MESH":
                cid = str(obj.get(CUTTER_ID_PROP, "") or "") or new_cutter_id()
                obj[CUTTER_ID_PROP] = cid
                label = str(obj.get(CUTTER_LABEL_PROP, "") or "") or obj.name
                sess.cutters.append(
                    CutterEntry(
                        name=obj.name,
                        cid=cid,
                        color=_read_obj_cutter_color(obj),
                        label=label,
                        muted=False,
                        rough=bool(obj.get("fdt_cutter_rough", False)),
                    )
                )

    return sess if sess.is_valid() else None


def find_session_id_for_object(obj: bpy.types.Object | None) -> str | None:
    """Return session_id if obj belongs to any existing/baked Apple Bite session."""
    if obj is None:
        return None
    sid = obj.get(OBJ_SESSION_ID_PROP)
    if sid and load_stored_session_by_id(str(sid)) is not None:
        return str(sid)
    for col in obj.users_collection:
        for prefix in (
            PASS_COL_PREFIX,
            "FDT_Final_",
            LEGACY_BITE_PREFIX,
            "FDT_Results_",
            "FDT_Pieces_",
            "FDT_Cutters_",
            "FDT_Vault_",
        ):
            if col.name.startswith(prefix):
                cand = col.name[len(prefix):]
                if load_stored_session_by_id(cand) is not None:
                    return cand
    return None


def has_active_session(scene: bpy.types.Scene | None) -> bool:
    return load_session_readonly(scene) is not None


def has_legacy_sessions(scene: bpy.types.Scene | None = None) -> bool:
    """Return True if any legacy top-level FDT_Bite_* session collection exists."""
    for col in bpy.data.collections:
        if col.name.startswith(LEGACY_BITE_PREFIX):
            sid = col.name[len(LEGACY_BITE_PREFIX):]
            if sid and load_stored_session_by_id(sid) is not None:
                return True
    return False


def load_all_stored_sessions(scene: bpy.types.Scene | None = None) -> dict[str, AppleBiteSession]:
    """Return a mapping of session_id -> AppleBiteSession for all valid sessions in the blend file."""
    sessions: dict[str, AppleBiteSession] = {}
    for col in list(bpy.data.collections):
        sid = ""
        if col.name.startswith(PASS_COL_PREFIX):
            sid = col.name[len(PASS_COL_PREFIX):]
        elif col.name.startswith(LEGACY_BITE_PREFIX):
            sid = col.name[len(LEGACY_BITE_PREFIX):]
        elif SESSION_COL_META_PROP in col:
            try:
                data = json.loads(col[SESSION_COL_META_PROP])
                if isinstance(data, dict):
                    sid = str(data.get("session_id") or "")
            except Exception:
                sid = ""
        if not sid or sid in sessions:
            continue
        sess = load_stored_session_by_id(sid)
        if sess is not None:
            sessions[sess.session_id] = sess

    active = load_session(scene)
    if active is not None and active.session_id not in sessions:
        sessions[active.session_id] = active
    return sessions


def _build_family_graph(
    all_sessions: dict[str, AppleBiteSession],
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Build (parents, children) adjacency maps across all stored sessions."""
    parents: dict[str, set[str]] = {sid: set() for sid in all_sessions}
    children: dict[str, set[str]] = {sid: set() for sid in all_sessions}

    for sid, sess in all_sessions.items():
        # 1. Explicit parent_session_id stored in new sessions
        if sess.parent_session_id and sess.parent_session_id in all_sessions and sess.parent_session_id != sid:
            parents[sid].add(sess.parent_session_id)
            children[sess.parent_session_id].add(sid)

        # 2. Infer from vaulted/target objects' OBJ_SESSION_ID_PROP (supports legacy & multi-parent)
        candidate_objs = list(sess.get_target_objects())
        vault_col = sess.get_collections().get("vault")
        if vault_col is not None:
            for obj in vault_col.objects:
                if obj not in candidate_objs:
                    candidate_objs.append(obj)

        for obj in candidate_objs:
            parent_sid = obj.get(OBJ_SESSION_ID_PROP)
            if parent_sid:
                psid = str(parent_sid)
                if psid in all_sessions and psid != sid:
                    parents[sid].add(psid)
                    children[psid].add(sid)

    return parents, children


def collect_related_session_family(
    scene: bpy.types.Scene | None,
    start_session_id: str,
) -> tuple[list[str], list[str]]:
    """Trace all ancestor (root) and descendant (Cut Further) sessions related to start_session_id.

    Returns (root_ids, all_family_ids) in deterministic order.
    """
    all_sessions = load_all_stored_sessions(scene)
    if start_session_id not in all_sessions:
        return [], []

    parents, children = _build_family_graph(all_sessions)

    # Walk UP from start_session_id to find all root sessions (sessions with no parent session)
    visited_up: set[str] = {start_session_id}
    queue: list[str] = [start_session_id]
    root_set: set[str] = set()
    while queue:
        cur = queue.pop(0)
        if not parents[cur]:
            root_set.add(cur)
        else:
            for p in parents[cur]:
                if p not in visited_up:
                    visited_up.add(p)
                    queue.append(p)

    # Fallback in case of an unexpected cycle
    if not root_set:
        root_set.add(start_session_id)

    # Walk DOWN from all roots to collect every descendant & sibling Cut Further branch
    family_set: set[str] = set(root_set)
    down_queue: list[str] = sorted(root_set)
    while down_queue:
        cur = down_queue.pop(0)
        for ch in sorted(children[cur]):
            if ch not in family_set:
                family_set.add(ch)
                down_queue.append(ch)

    return sorted(root_set), sorted(family_set)


def get_descendant_sessions(
    scene: bpy.types.Scene | None,
    session_id: str,
) -> list[str]:
    """Return all Cut Further descendant session IDs of session_id in bottom-up (leaves-first) order."""
    all_sessions = load_all_stored_sessions(scene)
    if session_id not in all_sessions:
        return []

    _parents, children = _build_family_graph(all_sessions)
    visited: set[str] = {session_id}
    postorder: list[str] = []

    def _dfs(cur: str) -> None:
        for ch in sorted(children.get(cur, ())):
            if ch not in visited:
                visited.add(ch)
                _dfs(ch)
                postorder.append(ch)

    _dfs(session_id)
    return postorder


def _count_baked_objects_for_session(sess: AppleBiteSession) -> int:
    final_col = sess.get_collections().get("final")
    if final_col is None:
        return 0
    return sum(1 for o in final_col.objects if str(o.get(OBJ_SESSION_ID_PROP, "")) == sess.session_id)


def _format_pass_source_label(sess: AppleBiteSession, depth: int) -> str:
    """Return a short human-readable description of what this pass cut (e.g. 'Base', 'Main', 'Cut_01')."""
    if depth == 0:
        return "Base"
    if not sess.target_names:
        return "Piece"
    import re

    first = sess.target_names[0]
    if re.search(r"_Cut(?:\.\d+)?$", first):
        return "Main"
    clean = re.sub(r"\.\d+$", "", first)
    return clean[:12]


def _format_pass_cutters_label(sess: AppleBiteSession, scene: bpy.types.Scene | None = None) -> str:
    """Return a concise cutter-name summary for this pass, e.g. '[Cut_01]' or '[ID-A, ID-B]'."""
    names: list[str] = []
    seen: set[str] = set()
    active_entries = [c for c in sess.cutters if not c.muted]
    source_entries = active_entries if active_entries else list(sess.cutters)
    for entry in source_entries:
        lbl = (entry.label or entry.name)[:14]
        if lbl and lbl not in seen:
            seen.add(lbl)
            names.append(lbl)
    if not names:
        return "(0c)"
    if len(names) <= 2:
        return "[" + ",".join(names) + "]"
    return f"[{names[0]},{names[1]}+{len(names) - 2}]"


def get_cut_history_tree(
    scene: bpy.types.Scene | None,
    start_session_id: str,
) -> dict:
    """Return a DFS-ordered cut history tree for the family containing start_session_id."""
    all_sessions = load_all_stored_sessions(scene)
    root_ids, family_ids = collect_related_session_family(scene, start_session_id)
    if not family_ids:
        return {"root_id": "", "final_col_name": "", "nodes": []}

    _parents, children = _build_family_graph(all_sessions)
    primary_root = root_ids[0]
    root_sess = all_sessions.get(primary_root)
    final_col_name = (
        root_sess.final_col_name
        if root_sess is not None and root_sess.final_col_name
        else f"FDT_Final_{primary_root}"
    )

    nodes: list[dict] = []
    visited: set[str] = set()

    def _visit(sid: str, parent_id: str, depth: int, prefix_parts: list[str], is_last: bool) -> None:
        if sid in visited or sid not in all_sessions:
            return
        visited.add(sid)
        sess = all_sessions[sid]
        cutter_count = len(sess.get_valid_cutters(include_muted=True))
        baked_count = _count_baked_objects_for_session(sess)
        p_idx = sess.pass_index if sess.pass_index > 1 or depth == 0 else (depth + 1)
        src_lbl = _format_pass_source_label(sess, depth)
        cutters_lbl = _format_pass_cutters_label(sess, scene)

        if depth == 0:
            tree_prefix = ""
            display_label = f"P{p_idx} {src_lbl} → {cutters_lbl}"
        else:
            branch = "└ " if is_last else "├ "
            tree_prefix = "".join(prefix_parts) + branch
            display_label = f"P{p_idx} {src_lbl} → {cutters_lbl}"

        nodes.append(
            {
                "session_id": sid,
                "parent_id": parent_id,
                "root_id": primary_root,
                "pass_index": p_idx,
                "depth": depth,
                "label": sid,
                "source_label": src_lbl,
                "cutters_label": cutters_lbl,
                "display_label": display_label,
                "tree_prefix": tree_prefix,
                "cutter_count": cutter_count,
                "baked_count": baked_count,
                "is_legacy": sess.is_legacy,
                "is_selected": sid == start_session_id,
            }
        )
        child_list = sorted(
            children.get(sid, ()),
            key=lambda c: (all_sessions[c].pass_index if c in all_sessions else 999, c),
        )
        next_prefix = prefix_parts + ([] if depth == 0 else (["  "] if is_last else ["│ "]))
        for idx, ch in enumerate(child_list):
            _visit(ch, sid, depth + 1, next_prefix, idx == len(child_list) - 1)

    for idx, rid in enumerate(root_ids):
        _visit(rid, "", 0, [], idx == len(root_ids) - 1)

    return {
        "root_id": primary_root,
        "final_col_name": final_col_name,
        "nodes": nodes,
    }


def list_cut_families(scene: bpy.types.Scene | None) -> list[dict]:
    """Return a summary entry for every cut building family stored in the scene."""
    all_sessions = load_all_stored_sessions(scene)
    if not all_sessions:
        return []

    seen: set[str] = set()
    families: list[dict] = []

    for sid in sorted(all_sessions.keys()):
        if sid in seen:
            continue
        root_ids, family_ids = collect_related_session_family(scene, sid)
        if not family_ids:
            continue
        seen.update(family_ids)
        primary_root = root_ids[0]
        root_sess = all_sessions.get(primary_root)
        final_col_name = (
            root_sess.final_col_name
            if root_sess is not None and root_sess.final_col_name
            else f"FDT_Final_{primary_root}"
        )
        # Count unique baked objects across the family's Final collection(s)
        baked_objs: set[str] = set()
        has_legacy = False
        for fid in family_ids:
            fsess = all_sessions.get(fid)
            if fsess is None:
                continue
            if fsess.is_legacy:
                has_legacy = True
            fcol = fsess.get_collections().get("final")
            if fcol is not None:
                for obj in fcol.objects:
                    if str(obj.get(OBJ_SESSION_ID_PROP, "")) in family_ids or fcol.name == final_col_name:
                        baked_objs.add(obj.name)

        families.append(
            {
                "root_id": primary_root,
                "final_col_name": final_col_name,
                "pass_count": len(family_ids),
                "baked_count": len(baked_objs),
                "has_legacy": has_legacy,
                "session_ids": family_ids,
            }
        )

    families.sort(key=lambda item: item["root_id"])
    return families
