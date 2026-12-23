"""Game material database for the Batch pipeline.

Scans ``*.gamemat.meta`` files, extracts the material name and GUID, stores
them in a user JSON database and assigns Blender materials named
``<material name>_<GUID>``.
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass

import bpy

META_SUFFIX = ".gamemat.meta"
MATERIAL_SUFFIX = ".gamemat"
DATABASE_FILE_NAME = "batch_gamemat_db.json"
DATABASE_VERSION = 1
GUID_RE = re.compile(r'Name\s+"\{([0-9A-Fa-f]+)\}([^"]*)"')

AUTO_UPDATE_ITEMS = (
    ("OFF", "Off", "Update the game material database only when you press Scan", "CANCEL", 0),
    ("STARTUP", "Startup", "Scan once per Blender session when the Batch is opened", "PLAY", 1),
    ("3H", "Every 3 Hours", "Rescan every three hours", "TIME", 2),
    ("1D", "Daily", "Rescan once every 24 hours", "TIME", 3),
)
AUTO_UPDATE_SECONDS = {"3H": 3.0 * 3600.0, "1D": 24.0 * 3600.0}

# Tests may point these at temporary files/folders.
database_path_override: str | None = None

_session_startup_done: set[str] = set()


@dataclass(frozen=True)
class GameMatEntry:
    name: str
    guid: str
    resource_path: str = ""
    source_file: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", str(self.name or "").strip())
        object.__setattr__(self, "guid", str(self.guid or "").strip().upper())
        object.__setattr__(self, "resource_path", str(self.resource_path or "").strip())
        object.__setattr__(self, "source_file", str(self.source_file or "").strip())

    @property
    def key(self) -> str:
        return material_name_for(self.name, self.guid)

    @property
    def material_name(self) -> str:
        return self.key

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "guid": self.guid,
            "resource_path": self.resource_path,
            "source_file": self.source_file,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "GameMatEntry | None":
        if not isinstance(data, dict):
            return None
        name = str(data.get("name", "") or "").strip()
        guid = str(data.get("guid", "") or "").strip().upper()
        if not name or not guid:
            return None
        return cls(
            name=name,
            guid=guid,
            resource_path=str(data.get("resource_path", "") or ""),
            source_file=str(data.get("source_file", "") or ""),
        )


# ---------------------------------------------------------------------------
# Paths and database IO
# ---------------------------------------------------------------------------


def database_path(path: str | None = None, *, create_dir: bool = False) -> str:
    if path:
        return path
    if database_path_override:
        target = database_path_override
    else:
        try:
            base = bpy.utils.user_resource("CONFIG")
        except (AttributeError, RuntimeError):
            base = ""
        base = base or os.path.join(os.path.expanduser("~"), ".config")
        target = os.path.join(base, "full_destruc_tool", DATABASE_FILE_NAME)
    if create_dir:
        os.makedirs(os.path.dirname(target), exist_ok=True)
    return target


def _empty_database() -> dict:
    return {
        "version": DATABASE_VERSION,
        "scan_folder": "",
        "scanned_at": 0.0,
        "entries": [],
    }


def read_database(path: str | None = None) -> dict:
    target = database_path(path)
    try:
        with open(target, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except FileNotFoundError:
        return _empty_database()
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[FDT Batch] Could not read game material database '{target}': {exc}")
        return _empty_database()
    if not isinstance(raw, dict):
        print(f"[FDT Batch] Invalid game material database format: {target}")
        return _empty_database()
    entries = raw.get("entries", [])
    if not isinstance(entries, list):
        entries = []
    return {
        "version": int(raw.get("version", DATABASE_VERSION) or DATABASE_VERSION),
        "scan_folder": str(raw.get("scan_folder", "") or ""),
        "scanned_at": float(raw.get("scanned_at", 0.0) or 0.0),
        "entries": entries,
    }


def write_database(
    entries: list[GameMatEntry],
    scan_folder: str = "",
    scanned_at: float | None = None,
    path: str | None = None,
) -> dict:
    timestamp = time.time() if scanned_at is None else float(scanned_at)
    payload = {
        "version": DATABASE_VERSION,
        "scan_folder": str(scan_folder or ""),
        "scanned_at": timestamp,
        "entries": [entry.to_dict() for entry in entries],
    }
    target = database_path(path, create_dir=True)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    temp = f"{target}.tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    os.replace(temp, target)
    return payload


def load_database(path: str | None = None) -> list[GameMatEntry]:
    raw = read_database(path)
    result: list[GameMatEntry] = []
    seen: set[tuple[str, str]] = set()
    for item in raw.get("entries", []):
        entry = GameMatEntry.from_dict(item)
        if entry is None:
            print("[FDT Batch] Skipped invalid game material entry in database")
            continue
        identity = (entry.name.lower(), entry.guid)
        if identity in seen:
            continue
        seen.add(identity)
        result.append(entry)
    return result


def database_info(path: str | None = None) -> dict:
    raw = read_database(path)
    return {
        "scan_folder": raw.get("scan_folder", ""),
        "scanned_at": raw.get("scanned_at", 0.0),
        "count": len(load_database(path)),
    }


# ---------------------------------------------------------------------------
# Meta parsing and scanning
# ---------------------------------------------------------------------------


def _name_from_file(filename: str) -> str:
    base = os.path.basename(str(filename or ""))
    lower = base.lower()
    if lower.endswith(META_SUFFIX):
        return base[: -len(META_SUFFIX)]
    if lower.endswith(MATERIAL_SUFFIX):
        return base[: -len(MATERIAL_SUFFIX)]
    stem, _ext = os.path.splitext(base)
    return stem


def parse_meta_text(text: str, source_file: str = "") -> GameMatEntry | None:
    match = GUID_RE.search(str(text or ""))
    if match is None:
        return None
    guid = match.group(1).upper()
    resource_path = match.group(2).strip()
    name = _name_from_file(source_file)
    if not name and resource_path:
        name = _name_from_file(resource_path)
    if not name or not guid:
        return None
    return GameMatEntry(
        name=name,
        guid=guid,
        resource_path=resource_path,
        source_file=str(source_file or ""),
    )


def parse_meta_file(path: str) -> GameMatEntry | None:
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        text = handle.read(65536)
    return parse_meta_text(text, source_file=path)


def _collect_meta_files(folder: str, recursive: bool) -> list[str]:
    targets: list[str] = []
    if recursive:
        for root, dirs, files in os.walk(folder):
            dirs.sort()
            for filename in sorted(files):
                if filename.lower().endswith(META_SUFFIX):
                    targets.append(os.path.join(root, filename))
    else:
        try:
            names = sorted(os.listdir(folder))
        except OSError as exc:
            print(f"[FDT Batch] Could not list game material folder '{folder}': {exc}")
            return []
        for filename in names:
            full = os.path.join(folder, filename)
            if os.path.isfile(full) and filename.lower().endswith(META_SUFFIX):
                targets.append(full)
    return targets


def scan_folder(
    directory: str,
    *,
    path: str | None = None,
    save: bool = True,
    recursive: bool = True,
) -> dict:
    """Scan ``directory`` for ``*.gamemat.meta`` and update the JSON database."""
    folder = bpy.path.abspath(str(directory or "").strip()) if directory else ""
    scanned_at = time.time()
    if not folder or not os.path.isdir(folder):
        message = f"Game material folder not found: {folder or '(empty path)'}"
        return {
            "ok": False,
            "folder": folder,
            "scanned": 0,
            "parsed": 0,
            "skipped": 0,
            "errors": [message],
            "entries": [],
            "saved": False,
            "scanned_at": scanned_at,
            "message": message,
        }

    targets = _collect_meta_files(folder, recursive)
    entries: list[GameMatEntry] = []
    seen: set[tuple[str, str]] = set()
    errors: list[str] = []
    skipped = 0
    for file_path in targets:
        try:
            entry = parse_meta_file(file_path)
        except OSError as exc:
            skipped += 1
            errors.append(f"{os.path.basename(file_path)}: {exc}")
            continue
        if entry is None:
            skipped += 1
            errors.append(f"{os.path.basename(file_path)}: Name/GUID entry not found")
            continue
        identity = (entry.name.lower(), entry.guid)
        if identity in seen:
            skipped += 1
            continue
        seen.add(identity)
        entries.append(entry)

    saved = False
    if save:
        write_database(entries, scan_folder=folder, scanned_at=scanned_at, path=path)
        saved = True
    message = (
        f"Scanned {len(targets)} file(s) · {len(entries)} game material(s)"
        + (f" · {skipped} skipped" if skipped else "")
    )
    return {
        "ok": True,
        "folder": folder,
        "scanned": len(targets),
        "parsed": len(entries),
        "skipped": skipped,
        "errors": errors,
        "entries": entries,
        "saved": saved,
        "scanned_at": scanned_at,
        "message": message,
    }


def scan_and_update(settings, directory: str | None = None) -> dict:
    """Run a scan and mirror its summary into the Scene game material settings."""
    folder = directory if directory is not None else str(getattr(settings, "scan_folder", "") or "")
    result = scan_folder(folder)
    if settings is not None:
        settings.last_scan_time = float(result.get("scanned_at", 0.0) or 0.0)
        settings.entry_count = int(result.get("parsed", 0) if result.get("ok") else 0)
        settings.last_status = str(result.get("message", ""))
        if result.get("ok") and folder:
            settings.scan_folder = result.get("folder", folder)
    return result


# ---------------------------------------------------------------------------
# Auto update scheduling
# ---------------------------------------------------------------------------


def reset_session_flags() -> None:
    _session_startup_done.clear()


def is_auto_update_due(
    mode: str,
    last_scan_time: float,
    now: float,
    folder: str,
    *,
    session_scanned: bool = False,
) -> bool:
    key = str(mode or "OFF").upper()
    if key == "OFF" or not str(folder or "").strip():
        return False
    if key == "STARTUP":
        return not session_scanned
    interval = AUTO_UPDATE_SECONDS.get(key)
    if interval is None:
        return False
    return float(last_scan_time or 0.0) <= 0.0 or (float(now) - float(last_scan_time)) >= interval


def maybe_auto_update(settings, now: float | None = None, *, force: bool = False) -> dict | None:
    """Scan when the configured auto-update interval is due; returns the scan result."""
    if settings is None:
        return None
    folder = str(getattr(settings, "scan_folder", "") or "").strip()
    mode = str(getattr(settings, "auto_update", "OFF") or "OFF").upper()
    if not folder:
        return None
    if not force and mode == "OFF":
        return None
    timestamp = time.time() if now is None else float(now)
    last_scan = float(getattr(settings, "last_scan_time", 0.0) or 0.0)
    if last_scan <= 0.0:
        last_scan = float(database_info().get("scanned_at", 0.0) or 0.0)
    session_scanned = folder in _session_startup_done
    if not force and not is_auto_update_due(
        mode,
        last_scan,
        timestamp,
        folder,
        session_scanned=session_scanned,
    ):
        return None
    result = scan_and_update(settings, folder)
    _session_startup_done.add(folder)
    return result


# ---------------------------------------------------------------------------
# Material naming and assignment
# ---------------------------------------------------------------------------


def material_name_for(name: str, guid: str, max_length: int = 63) -> str:
    clean_name = str(name or "").strip()
    clean_guid = str(guid or "").strip().upper()
    if not clean_name and not clean_guid:
        raise ValueError("Game material requires a name or GUID")
    if not clean_guid:
        return clean_name[:max_length]
    if not clean_name:
        return clean_guid[:max_length]
    suffix = f"_{clean_guid}"
    room = max_length - len(suffix)
    if room <= 0:
        return suffix.lstrip("_")[:max_length]
    return f"{clean_name[:room]}{suffix}"


def _ensure_principled(mat) -> None:
    if not mat.use_nodes or mat.node_tree is None:
        mat.use_nodes = True
    tree = mat.node_tree
    if tree is None:
        return
    if any(node.type == "BSDF_PRINCIPLED" for node in tree.nodes):
        return
    bsdf = tree.nodes.new("ShaderNodeBsdfPrincipled")
    output = next((node for node in tree.nodes if node.type == "OUTPUT_MATERIAL"), None)
    if output is None:
        output = tree.nodes.new("ShaderNodeOutputMaterial")
    bsdf.location = (0, 0)
    output.location = (300, 0)
    tree.links.new(bsdf.outputs["BSDF"], output.inputs["Surface"])


def get_or_create_material(entry: GameMatEntry, *, create: bool = True):
    """Return (or create) the Blender material named ``<name>_<GUID>``."""
    mat_name = entry.material_name
    mat = bpy.data.materials.get(mat_name)
    if mat is None:
        if not create:
            return None
        mat = bpy.data.materials.new(mat_name)
        _ensure_principled(mat)
    mat["fdt_gamemat_name"] = entry.name
    mat["fdt_gamemat_guid"] = entry.guid
    mat["fdt_gamemat_resource"] = entry.resource_path
    mat["fdt_gamemat_key"] = entry.material_name
    return mat


def assign_game_material(
    obj,
    entry: GameMatEntry,
    *,
    create: bool = True,
    replace_all: bool = True,
):
    """Assign ``entry``'s material to ``obj`` and tag the object with name/GUID."""
    if obj is None or getattr(obj, "type", "") != "MESH":
        raise ValueError("Game material can only be assigned to a mesh object")
    mat = get_or_create_material(entry, create=create)
    if mat is None:
        return None
    if obj.data.users > 1:
        obj.data = obj.data.copy()
    materials = obj.data.materials
    if replace_all:
        materials.clear()
        materials.append(mat)
    elif len(materials):
        materials[0] = mat
    else:
        materials.append(mat)
    obj["fdt_gamemat_name"] = entry.name
    obj["fdt_gamemat_guid"] = entry.guid
    obj["fdt_gamemat_key"] = entry.material_name
    return mat


def find_entry(key_or_name: str, guid: str | None = None, *, path: str | None = None) -> GameMatEntry | None:
    wanted = str(key_or_name or "").strip()
    if not wanted:
        return None
    wanted_lower = wanted.lower()
    wanted_guid = str(guid or "").strip().upper()
    for entry in load_database(path):
        if wanted_guid:
            if entry.name.lower() == wanted_lower and entry.guid == wanted_guid:
                return entry
            continue
        if entry.material_name.lower() == wanted_lower:
            return entry
        if entry.name.lower() == wanted_lower:
            return entry
    return None
