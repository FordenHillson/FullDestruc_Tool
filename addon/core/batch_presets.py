"""User presets for the Batch pipeline's advanced settings.

Presets are stored as one JSON file inside the addon's user config folder.
Project-specific values (input name, custom names and paths) are never stored
so a preset can be shared without overwriting a scene's naming or output paths.
"""

from __future__ import annotations

import json
import os
import time

import bpy

NONE_ID = "__NONE__"
PRESET_FORMAT_VERSION = 1
PRESET_FILE_NAME = "advanced_presets.json"

# Step sub-groups that make up the advanced settings surface.
ADVANCED_SUBS: tuple[str, ...] = (
    "clean_scene",
    "fix_name",
    "fix_geometry",
    "gen_convex",
    "lod",
    "mesh_cleanup",
    "bake_mlod",
    "rebake",
    "export",
    "meta_file",
)

# Project- or run-specific fields that must stay with the scene.
PRESET_SKIP_FIELDS: frozenset[str] = frozenset(
    {
        "fix_name.input_name",
        "bake_mlod.use_custom_name",
        "bake_mlod.custom_name",
        "bake_mlod.use_custom_bake_path",
        "bake_mlod.custom_bake_path",
        "export.export_path",
    }
)

# Tests may point this at a temporary folder.
preset_dir_override: str | None = None

_presets: list[dict] = []
_loaded = False
_enum_items: list[tuple] = []


# ---------------------------------------------------------------------------
# Paths and file IO
# ---------------------------------------------------------------------------


def presets_dir(*, create: bool = False) -> str:
    if preset_dir_override:
        folder = preset_dir_override
    else:
        try:
            base = bpy.utils.user_resource("CONFIG")
        except (AttributeError, RuntimeError):
            base = ""
        base = base or os.path.join(os.path.expanduser("~"), ".config")
        folder = os.path.join(base, "full_destruc_tool", "batch_presets")
    if create:
        os.makedirs(folder, exist_ok=True)
    return folder


def preset_path(path: str | None = None, *, create_dir: bool = False) -> str:
    if path:
        return path
    return os.path.join(presets_dir(create=create_dir), PRESET_FILE_NAME)


def _normalize_entries(raw) -> list[dict]:
    if not isinstance(raw, list):
        print("[FDT Batch] Preset file ignored: expected a JSON list")
        return []
    entries: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            print("[FDT Batch] Skipped malformed preset entry (not an object)")
            continue
        name = str(item.get("name", "")).strip()
        data = item.get("data")
        if not name or not isinstance(data, dict):
            print("[FDT Batch] Skipped preset entry without a name or data object")
            continue
        if name in seen:
            print(f"[FDT Batch] Skipped duplicate preset name: {name}")
            continue
        seen.add(name)
        entries.append(
            {
                "name": name,
                "description": str(item.get("description", "") or ""),
                "version": int(item.get("version", PRESET_FORMAT_VERSION) or PRESET_FORMAT_VERSION),
                "created_at": float(item.get("created_at", 0.0) or 0.0),
                "updated_at": float(item.get("updated_at", 0.0) or 0.0),
                "data": dict(data),
            }
        )
    return entries


def read_presets(path: str | None = None) -> list[dict]:
    target = preset_path(path)
    try:
        with open(target, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except FileNotFoundError:
        return []
    except json.JSONDecodeError as exc:
        print(f"[FDT Batch] Could not parse preset file '{target}': {exc}")
        return []
    except OSError as exc:
        print(f"[FDT Batch] Could not read preset file '{target}': {exc}")
        return []
    return _normalize_entries(raw)


def _write_presets(entries: list[dict], path: str | None = None) -> None:
    target = preset_path(path, create_dir=True)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    temp = f"{target}.tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(entries, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    os.replace(temp, target)


# ---------------------------------------------------------------------------
# Cache and enum items
# ---------------------------------------------------------------------------


def reload_presets() -> list[dict]:
    global _loaded
    _presets[:] = read_presets()
    _loaded = True
    return list(_presets)


def presets() -> list[dict]:
    if not _loaded:
        reload_presets()
    return list(_presets)


def invalidate_cache() -> None:
    global _loaded
    _loaded = False


def find_preset(name: str) -> dict | None:
    wanted = str(name or "").strip()
    if not wanted:
        return None
    return next((entry for entry in presets() if entry.get("name") == wanted), None)


def enum_items(_self=None, _context=None) -> list[tuple]:
    items: list[tuple] = [(NONE_ID, "— Select Preset —", "No preset selected", "INFO", 0)]
    for index, entry in enumerate(presets(), start=1):
        description = entry.get("description", "") or "User preset for advanced settings"
        items.append((entry["name"], entry["name"], description, "BOOKMARKS", index))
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
    if all(isinstance(item, (bool, int, float, str)) for item in seq):
        return seq
    return None


def collect_advanced(props) -> dict:
    """Snapshot advanced step settings as ``{"sub.attr": value}``."""
    data: dict = {}
    for sub_name in ADVANCED_SUBS:
        sub = getattr(props, sub_name, None)
        if sub is None:
            continue
        rna = getattr(sub, "bl_rna", None)
        if rna is None:
            continue
        for attr, prop in rna.properties.items():
            if attr in ("rna_type", "name") or attr.startswith("ui_"):
                continue
            if prop.type in ("POINTER", "COLLECTION"):
                continue
            key = f"{sub_name}.{attr}"
            if key in PRESET_SKIP_FIELDS:
                continue
            value = _jsonable(getattr(sub, attr))
            if value is not None:
                data[key] = value
    return data


def apply_data(props, data: dict) -> tuple[int, list[str]]:
    """Apply preset data and return ``(applied_count, issue_messages)``."""
    applied = 0
    issues: list[str] = []
    if not isinstance(data, dict):
        return 0, ["Preset data is not a dictionary"]
    for key, value in data.items():
        if not isinstance(key, str):
            issues.append(f"Invalid preset key type: {type(key).__name__}")
            continue
        if key in PRESET_SKIP_FIELDS:
            issues.append(f"Skipped project-specific field: {key}")
            continue
        if "." in key:
            sub_name, attr = key.split(".", 1)
            target = getattr(props, sub_name, None)
        elif key in ("active_preset", "preset_name", "preset_description", "preset_status"):
            continue
        else:
            target, attr = props, key
        if target is None or not hasattr(target, attr):
            issues.append(f"Unknown preset field: {key}")
            continue
        if attr in ("rna_type", "name") or attr.startswith("ui_"):
            issues.append(f"Protected field cannot be preset: {key}")
            continue
        try:
            setattr(target, attr, value)
        except (AttributeError, TypeError, ValueError) as exc:
            issues.append(f"Could not set {key}: {exc}")
            continue
        applied += 1
    return applied, issues


def apply_preset(props, name: str) -> tuple[bool, str]:
    entry = find_preset(name)
    if entry is None:
        return False, f"Preset not found: {name}"
    applied, issues = apply_data(props, entry.get("data", {}))
    detail = f"Applied {applied} setting(s) from '{entry['name']}'"
    if issues:
        detail += f" · {len(issues)} issue(s): " + "; ".join(issues[:4])
    return applied > 0 and not issues, detail


# ---------------------------------------------------------------------------
# Save / update / delete
# ---------------------------------------------------------------------------


def save_user_preset(props, name: str, description: str = "") -> dict:
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("Preset name is empty")
    now = time.time()
    entries = read_presets()
    data = collect_advanced(props)
    for entry in entries:
        if entry["name"] == clean_name:
            entry["data"] = data
            entry["description"] = str(description or entry.get("description", "") or "")
            entry["updated_at"] = now
            entry["version"] = PRESET_FORMAT_VERSION
            saved = entry
            break
    else:
        saved = {
            "name": clean_name,
            "description": str(description or ""),
            "version": PRESET_FORMAT_VERSION,
            "created_at": now,
            "updated_at": now,
            "data": data,
        }
        entries.append(saved)
    _write_presets(entries)
    reload_presets()
    return dict(saved)


def preset_exists(name: str) -> bool:
    target = str(name or "").strip()
    return any(entry.get("name") == target for entry in read_presets())


def delete_user_preset(name: str) -> bool:
    target = str(name or "").strip()
    if not target:
        return False
    entries = read_presets()
    kept = [entry for entry in entries if entry.get("name") != target]
    if len(kept) == len(entries):
        return False
    _write_presets(kept)
    reload_presets()
    return True
