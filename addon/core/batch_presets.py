"""Batch presets — same JSON format and user file as Red Panda ``RP_Batching_V2/props/preset_props.py``.

Each preset is ``{"name", "icon", "data", "user"}`` where ``data`` is a JSON
string of ``{"sub.attr": value, "scope": ..., "abort_on_error": ...}`` — a Red
Panda preset file loads here unchanged and the other way round (keys FullDestruc
adds, e.g. ``fix_mat_slots.enabled``, are ignored by Red Panda).

Load order (later wins on a name clash):

1. ``addon/resources/Batching_V2_Presets.json`` (bundled: Convex, Export, Fracture)
2. Red Panda's own ``RP_Batching_V2/presets/*.json`` when the folder exists, so
   presets saved or updated inside Red Panda show up here too
3. ``~/Documents/RP_Addon_UserProfile/Setting/Batching_V2_UserPresets.json`` —
   the user file shared with Red Panda (``user = True``)

FullDestruc only *writes* the user file; bundled files are never modified.
"""

from __future__ import annotations

import json
import os
import pathlib

from . import batch_integrations

PRESET_FILE = "Batching_V2_Presets.json"
USER_PRESET_FILE = "Batching_V2_UserPresets.json"
NONE_ID = "__NONE__"

# Sub-groups Red Panda stores in a preset (same order), plus FullDestruc's extras.
RP_PRESET_SUBS = ("clean_scene", "fix_name", "fix_geometry", "gen_convex",
                  "simplygon", "mesh_cleanup", "bake_mlod", "ebt_export", "meta_file")
FDT_PRESET_SUBS = ("fix_mat_slots", "find_texture", "cleanup_checklist", "validate_name")
PRESET_SUBS = RP_PRESET_SUBS + FDT_PRESET_SUBS

# Project/run-specific fields never stored in a preset (Red Panda ``_PRESET_SKIP_FIELDS``).
_PRESET_SKIP_FIELDS: frozenset[str] = frozenset({
    "fix_name.input_name",
    "bake_mlod.custom_name",
    "bake_mlod.custom_bake_path",
    "ebt_export.export_path",
})

PRESET_ICONS = (
    ("BOOKMARKS", "Bookmark", "", "BOOKMARKS", 0),
    ("PARTICLES", "Particles", "", "PARTICLES", 1),
    ("MESH_CUBE", "Cube", "", "MESH_CUBE", 2),
    ("RENDER_ANIMATION", "Render", "", "RENDER_ANIMATION", 3),
    ("EXPORT", "Export", "", "EXPORT", 4),
    ("SETTINGS", "Settings", "", "SETTINGS", 5),
    ("MODIFIER", "Modifier", "", "MODIFIER", 6),
    ("SCENE_DATA", "Scene", "", "SCENE_DATA", 7),
    ("OBJECT_DATA", "Object", "", "OBJECT_DATA", 8),
    ("TOOL_SETTINGS", "Tools", "", "TOOL_SETTINGS", 9),
    ("HEART", "Favourite", "", "HEART", 10),
    ("SOLO_ON", "Solo", "", "SOLO_ON", 11),
    ("NODE_COMPOSITING", "Node", "", "NODE_COMPOSITING", 12),
    ("SHADERFX", "Shader", "", "SHADERFX", 13),
)

# Tests point this at a temp file; ``None`` = the shared Documents file.
user_preset_path_override: str | None = None

_presets: list[dict] = []
_loaded = False
_enum_items: list = []  # keeps dynamic enum strings alive for Blender


# ---------------------------------------------------------------------------
# Paths + file IO
# ---------------------------------------------------------------------------


def bundled_preset_path() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources", PRESET_FILE)


def red_panda_presets_dir() -> str | None:
    rp = batch_integrations.red_panda_dir()
    if not rp:
        return None
    path = os.path.join(rp, "RP_Batching_V2", "presets")
    return path if os.path.isdir(path) else None


def user_preset_path(create_dir: bool = False) -> str:
    """``~/Documents/RP_Addon_UserProfile/Setting/Batching_V2_UserPresets.json`` (Red Panda's file)."""
    if user_preset_path_override:
        return user_preset_path_override
    folder = pathlib.Path.home() / "Documents" / "RP_Addon_UserProfile" / "Setting"
    if create_dir:
        folder.mkdir(parents=True, exist_ok=True)
    return str(folder / USER_PRESET_FILE)


def _normalize(raw) -> list[dict]:
    if isinstance(raw, list):
        return [e for e in raw if isinstance(e, dict) and e.get("name")]
    if isinstance(raw, dict) and raw.get("name"):
        return [raw]
    return []


def read_preset_file(path: str) -> list[dict]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return _normalize(json.load(handle))
    except FileNotFoundError:
        return []
    except Exception as exc:
        print(f"[FDT Batch] Could not read preset file '{path}': {exc}")
        return []


def _write_user_file(entries: list[dict]) -> None:
    path = user_preset_path(create_dir=True)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(entries, handle, indent=4)


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------


def reload_presets() -> list[dict]:
    global _loaded
    merged: dict[str, dict] = {}
    for entry in read_preset_file(bundled_preset_path()):
        merged[entry["name"]] = dict(entry, user=False)
    rp_dir = red_panda_presets_dir()
    if rp_dir:
        main = os.path.join(rp_dir, PRESET_FILE)
        files = ([main] if os.path.isfile(main) else []) + sorted(
            os.path.join(rp_dir, f) for f in os.listdir(rp_dir)
            if f.lower().endswith(".json") and f != PRESET_FILE)
        for path in files:
            for entry in read_preset_file(path):
                merged[entry["name"]] = dict(entry, user=bool(entry.get("user", False)))
    for entry in read_preset_file(user_preset_path()):
        merged[entry["name"]] = dict(entry, user=True)
    _presets[:] = list(merged.values())
    _loaded = True
    return list(_presets)


def presets() -> list[dict]:
    if not _loaded:
        reload_presets()
    return list(_presets)


def find_preset(name: str) -> dict | None:
    return next((p for p in presets() if p.get("name") == name), None)


def enum_items(_self=None, _context=None):
    items = [(NONE_ID, "— Select Preset —", "", "INFO", 0)]
    for i, p in enumerate(presets()):
        user = bool(p.get("user"))
        icon = "HOME" if user else (p.get("icon") or "BOOKMARKS")
        label = f"[U] {p['name']}" if user else p["name"]
        items.append((p["name"], label, "", icon, i + 1))
    _enum_items[:] = items
    return _enum_items


# ---------------------------------------------------------------------------
# Collect / apply
# ---------------------------------------------------------------------------


def _jsonable(value):
    if isinstance(value, (bool, int, float, str)):
        return value
    try:
        seq = list(value)
    except TypeError:
        return None
    if all(isinstance(v, (bool, int, float)) for v in seq):
        return seq
    return None


def collect(props) -> dict:
    """Current settings as Red Panda preset data (``{"sub.attr": value, ...}``)."""
    data: dict = {}
    for sub_name in PRESET_SUBS:
        sub = getattr(props, sub_name, None)
        if sub is None:
            continue
        for attr, rna in sub.bl_rna.properties.items():
            if attr in ("rna_type", "name") or rna.type in ("POINTER", "COLLECTION"):
                continue
            key = f"{sub_name}.{attr}"
            if key in _PRESET_SKIP_FIELDS:
                continue
            value = _jsonable(getattr(sub, attr))
            if value is not None:
                data[key] = value
    data["scope"] = props.scope
    data["abort_on_error"] = props.abort_on_error
    return data


def apply_data(props, data: dict) -> int:
    """Apply preset data; unknown / invalid keys are skipped like Red Panda. Returns values set."""
    applied = 0
    for key, value in data.items():
        if key in _PRESET_SKIP_FIELDS:
            continue
        if "." in key:
            sub_name, attr = key.split(".", 1)
            target = getattr(props, sub_name, None)
        elif key not in ("active_preset_name",):
            target, attr = props, key
        else:
            continue
        if target is None or not hasattr(target, attr):
            continue
        try:
            setattr(target, attr, value)
            applied += 1
        except Exception:
            pass
    return applied


def apply_preset(props, name: str) -> bool:
    entry = find_preset(name)
    if entry is None:
        return False
    try:
        data = json.loads(entry.get("data") or "{}")
    except Exception as exc:
        print(f"[FDT Batch] Preset apply error: {exc}")
        return False
    apply_data(props, data)
    return True


# ---------------------------------------------------------------------------
# Save / delete (user file)
# ---------------------------------------------------------------------------


def save_user_preset(props, name: str, icon: str = "BOOKMARKS") -> dict:
    name = (name or "").strip()
    if not name:
        raise ValueError("Preset name is empty")
    entry = {"name": name, "icon": icon or "BOOKMARKS", "data": json.dumps(collect(props)), "user": True}
    user = read_preset_file(user_preset_path())
    for e in user:
        if e.get("name") == name:
            e.update(entry)
            break
    else:
        user.append(entry)
    _write_user_file(user)
    reload_presets()
    return entry


def is_user_preset(name: str) -> bool:
    return any(e.get("name") == name for e in read_preset_file(user_preset_path()))


def delete_user_preset(name: str) -> bool:
    user = read_preset_file(user_preset_path())
    kept = [e for e in user if e.get("name") != name]
    if len(kept) == len(user):
        return False
    _write_user_file(kept)
    reload_presets()
    return True
