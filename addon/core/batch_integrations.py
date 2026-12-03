"""External add-on bridges, Pre-flight and Quality Gate for the Batch pipeline.

Ported from Red Panda ``RP_Batching_V2/integrations/*``, ``core/preflight.py``
and ``core/quality_gate.py``.

Dependency policy (nothing here is required for FullDestruc to load):

* **Red Panda** — used when it is enabled: Collider Maker (``obj.create_convex``),
  GAMEMAT / Layer Preset lists on the Scene, ``RP_Generate_LOD`` (Simplygon /
  PyMeshLab engines) and ``RP_X_Enfusion`` (EBT collection export).
  When Red Panda is *not* enabled the GAMEMAT / Layer Preset names are read
  straight from its JSON resource files (if the folder exists on disk).
* **EnfusionBlenderTools** — EBT Export / Enfusion material registration only.
* **Simplygon 10 SDK / PyMeshLab** — LOD engines; without them LOD falls back to
  Blender Decimate (same as Red Panda's own fallback chain).
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import re
import sys

import bpy

from .batch_common import COLLIDER_PREFIXES, ObjectResult, get_base_name, get_lod_index

RP_MODULE_NAMES = ("Red_Panda", "bl_ext.user_default.Red_Panda")
EBT_MODULE_NAMES = ("EnfusionBlenderTools", "bl_ext.user_default.EnfusionBlenderTools")


class IntegrationError(Exception):
    def __init__(self, integration_id: str, message: str, recoverable: bool = True):
        super().__init__(message)
        self.integration_id = integration_id
        self.recoverable = recoverable


# ---------------------------------------------------------------------------
# Red Panda
# ---------------------------------------------------------------------------


def red_panda_module_name() -> str | None:
    """Enabled Red Panda add-on module name, else ``None``."""
    try:
        addons = bpy.context.preferences.addons
    except Exception:
        return None
    for key in RP_MODULE_NAMES:
        if key in addons:
            return key
    return None


def red_panda_enabled() -> bool:
    return red_panda_module_name() is not None


def red_panda_dir() -> str | None:
    """Red Panda folder on disk (enabled or not) — used to read its JSON resources."""
    mod_name = red_panda_module_name()
    if mod_name and mod_name in sys.modules:
        path = getattr(sys.modules[mod_name], "__file__", None)
        if path:
            return os.path.dirname(path)
    candidates = []
    try:
        for base in bpy.utils.script_paths(subdir="addons"):
            candidates.append(os.path.join(base, "Red_Panda"))
    except Exception:
        pass
    try:
        candidates.append(os.path.join(bpy.utils.user_resource("SCRIPTS"), "addons", "Red_Panda"))
    except Exception:
        pass
    appdata = os.environ.get("APPDATA")
    if appdata:
        ver = "%d.%d" % bpy.app.version[:2]
        candidates.append(os.path.join(appdata, "Blender Foundation", "Blender", ver, "scripts", "addons", "Red_Panda"))
    for c in candidates:
        if os.path.isdir(c):
            return c
    return None


def rp_import(rel: str):
    """Import ``Red_Panda.<rel>`` when Red Panda is enabled, else ``None``."""
    mod_name = red_panda_module_name()
    if not mod_name:
        return None
    try:
        return importlib.import_module(f"{mod_name}.{rel}")
    except Exception:
        return None


# ---------------------------------------------------------------------------
# EnfusionBlenderTools (integrations/ebt_wrapper.py)
# ---------------------------------------------------------------------------


def ebt_available() -> bool:
    try:
        addons = bpy.context.preferences.addons
    except Exception:
        return False
    return any(k in addons for k in EBT_MODULE_NAMES)


def ebt_modules_importable() -> bool:
    try:
        importlib.import_module("EnfusionBlenderTools.core.materials.material_io")
        return True
    except Exception:
        return False


def ebt_update_material_callable() -> bool:
    return hasattr(bpy.ops, "ebt") and hasattr(bpy.ops.ebt, "update_blender_material")


def _workbench_status_is_connected(status) -> bool:
    if status is None or status is False:
        return False
    if status is True:
        return True
    for attr in ("connected", "is_connected", "running", "is_running", "ok"):
        value = getattr(status, attr, None)
        if isinstance(value, bool):
            return value
        if callable(value):
            try:
                result = value()
            except Exception:
                continue
            if isinstance(result, bool):
                return result
    text = str(getattr(status, "name", status)).strip().lower()
    if not text:
        return False
    for token in ("not connected", "not_connected", "disconnected", "offline", "not running",
                  "not_running", "stopped", "closed", "false", "none", "0"):
        if token in text:
            return False
    for token in ("connected", "running", "ready", "online", "ok", "active", "true", "1"):
        if token in text:
            return True
    return bool(status)


def ebt_workbench_connected() -> bool:
    if not ebt_available():
        return False
    try:
        get_status = None
        try:
            from enfusion.workbench import netapi  # type: ignore

            get_status = getattr(netapi, "get_status", None)
        except ImportError:
            try:
                from enfusion import workbench  # type: ignore

                get_status = getattr(workbench, "get_status", None)
            except ImportError:
                get_status = None
        conn = None
        try:
            from EnfusionBlenderTools.ebt import ebt_workbench_connection as wc  # type: ignore

            if hasattr(wc, "get_connection"):
                conn = wc.get_connection()
        except ImportError:
            from EnfusionBlenderTools.ebt import ebt_utils  # type: ignore

            fn = getattr(ebt_utils, "get_workbench_connection_info", None)
            conn = fn() if callable(fn) else None
        if get_status is None or conn is None:
            return False
        return _workbench_status_is_connected(get_status(conn))
    except Exception as exc:
        print(f"[FDT Batch] Workbench check failed: {type(exc).__name__}: {exc}")
        return False


def ebt_call(module: str, attr: str, *args):
    try:
        mod = importlib.import_module(module)
        return getattr(mod, attr)(*args)
    except Exception as exc:
        raise IntegrationError("ebt", f"{attr} failed: {type(exc).__name__}: {exc}") from exc


# ---------------------------------------------------------------------------
# LOD engines (Simplygon SDK / PyMeshLab / Red Panda RP_Generate_LOD)
# ---------------------------------------------------------------------------


def simplygon_sdk_available() -> bool:
    """Filesystem check for the Simplygon 10 Python bindings (Red Panda ``SimplygonWrapper``)."""
    ver = f"{sys.version_info.major}.{sys.version_info.minor}"
    for base in (r"C:\Program Files\Simplygon\10", r"C:\Program Files (x86)\Simplygon\10"):
        if os.path.isdir(os.path.join(base, "Python", f"Python-{ver}")):
            return True
    return False


def pymeshlab_available() -> bool:
    try:
        return importlib.util.find_spec("pymeshlab") is not None
    except Exception:
        return False


def rp_lod_available(context=None) -> bool:
    """Red Panda's ``RP_Generate_LOD`` (needed for the Simplygon / PyMeshLab engines)."""
    ctx = context or bpy.context
    if getattr(getattr(ctx, "scene", None), "lod_settings", None) is None:
        return False
    return rp_import("RP_Generate_LOD.lod_operators") is not None


# ---------------------------------------------------------------------------
# Collider Maker (integrations/collider_maker_wrapper.py)
# ---------------------------------------------------------------------------


def collider_maker_available() -> bool:
    return red_panda_enabled() and hasattr(bpy.ops, "obj") and hasattr(bpy.ops.obj, "create_convex")


def rp_create_convex(context, obj, angle: float, ratio: float, smart_mode: bool) -> None:
    if not collider_maker_available():
        raise IntegrationError("collider_maker", "obj.create_convex not available", recoverable=False)
    try:
        for o in context.view_layer.objects:
            if o.select_get():
                o.select_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        bpy.ops.obj.create_convex(ucx_angle_limit=angle, ucx_collapse_ratio=ratio,
                                  use_smart_mode=smart_mode, is_batching=True)
    except Exception as exc:
        raise IntegrationError("collider_maker", f"create_convex failed for {obj.name}: {exc}") from exc


# ---------------------------------------------------------------------------
# GAMEMAT / Layer Preset lists
# ---------------------------------------------------------------------------

_GAMEMAT_JSON = "MAT_GAMEMAT.json"
_LIST_CACHE: dict[str, tuple[float, list[str]]] = {}


def _read_json_cached(path: str, parse) -> list[str]:
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return []
    hit = _LIST_CACHE.get(path)
    if hit and hit[0] == mtime:
        return list(hit[1])
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        names = parse(data)
    except Exception as exc:
        print(f"[FDT Batch] Could not read {path}: {exc}")
        names = []
    _LIST_CACHE[path] = (mtime, names)
    return list(names)


def _parse_gamemat(data) -> list[str]:
    items = data.get("items", []) if isinstance(data, dict) else data
    out = []
    for s in items or []:
        parts = [p.strip() for p in str(s).split("|", 3)]
        name = parts[1] if len(parts) >= 2 else parts[0]
        if name and name not in out:
            out.append(name)
    return out


def _parse_layer(data) -> list[str]:
    if isinstance(data, dict):
        data = data.get("usage_list") or data.get("presets") or []
    return [str(x) for x in data or [] if str(x)]


def gamemat_json_paths() -> list[str]:
    paths = [os.path.join(os.path.expanduser("~"), "Documents", "RP_Addon_UserProfile", "GAMEMAT", _GAMEMAT_JSON)]
    rp = red_panda_dir()
    if rp:
        paths.append(os.path.join(rp, "RP_Geometry", "resource", "GAMEMAT_Data", _GAMEMAT_JSON))
    return paths


def gamemat_names(context=None) -> list[str]:
    """GAMEMAT names — Red Panda's Scene list when enabled, else its JSON file."""
    ctx = context or bpy.context
    settings = getattr(getattr(ctx, "scene", None), "rp_gamemat_settings", None)
    if settings is not None and len(settings.files):
        return [it.name for it in settings.files if it.name]
    for path in gamemat_json_paths():
        if os.path.isfile(path):
            names = _read_json_cached(path, _parse_gamemat)
            if names:
                return names
    return []


def layer_preset_names(context=None) -> list[str]:
    """Layer Preset (``usage``) names — Red Panda's Scene list when enabled, else ``LayerPreset.json``."""
    ctx = context or bpy.context
    items = getattr(getattr(ctx, "scene", None), "layerpreset", None)
    if items is not None and len(items):
        return [it.name for it in items if it.name]
    rp = red_panda_dir()
    if rp:
        for rel in (("RP_Geometry", "resource", "LayerPreset.json"), ("RP_Geometry", "LayerPreset.json")):
            path = os.path.join(rp, *rel)
            if os.path.isfile(path):
                return _read_json_cached(path, _parse_layer)
    return []


# -- Layer preset (Addon_LayerPreset.apply_usage, self-contained) ----------


def acronym_from_value(s: str) -> str:
    s_norm = s.replace("NoNavmesh", "Nonavmesh")
    letters = [ch for ch in s_norm if ch.isupper()]
    return "".join(letters) if letters else s_norm[:3].upper()


def rename_object_with_code(obj, code: str, all_codes: list[str]) -> None:
    name = obj.name
    if "_" in name:
        head, tail = name.split("_", 1)
        for old in all_codes:
            if tail.startswith(old + "_"):
                tail = tail[len(old) + 1:]
                break
        new_name = f"{head}_{code}_{tail}" if tail else f"{head}_{code}"
    else:
        new_name = f"{name}_{code}"
    final = new_name
    i = 1
    while final in bpy.data.objects and bpy.data.objects.get(final) is not obj:
        i += 1
        final = f"{new_name}.{str(i).zfill(3)}"
    obj.name = final


def apply_layer_preset(context, obj, preset_name: str) -> None:
    """Set ``usage`` + insert its acronym after the first ``_`` (``UCX_base`` → ``UCX_D_base``)."""
    if not preset_name:
        return
    codes = sorted({acronym_from_value(n) for n in layer_preset_names(context)} | {acronym_from_value(preset_name)},
                   key=len, reverse=True)
    if "usage" in obj.keys():
        del obj["usage"]
    obj["usage"] = preset_name
    rename_object_with_code(obj, acronym_from_value(preset_name), codes)


# -- GAMEMAT ----------------------------------------------------------------


def apply_gamemat(context, obj, name: str) -> tuple[bool, str]:
    """Assign GAMEMAT through Red Panda + EBT when possible, else record the name only."""
    if not name:
        return False, "No GAMEMAT selected yet"
    settings = getattr(context.scene, "rp_gamemat_settings", None)
    if settings is not None and hasattr(bpy.ops, "rp_gamemat") and ebt_available():
        for i, item in enumerate(settings.files):
            if item.name == name:
                settings.files_index = i
                try:
                    for o in context.view_layer.objects:
                        if o.select_get():
                            o.select_set(False)
                    obj.select_set(True)
                    context.view_layer.objects.active = obj
                    bpy.ops.rp_gamemat.apply_mat(file_index=i)
                    return True, f"GAMEMAT {name}"
                except Exception as exc:
                    obj["RP_GameMat"] = name
                    return False, f"Could not apply GAMEMAT ({exc}) — name stored in RP_GameMat"
        obj["RP_GameMat"] = name
        return False, f"GAMEMAT '{name}' not found in Red Panda's list — name stored in RP_GameMat"
    obj["RP_GameMat"] = name
    return False, f"Could not apply a real GAMEMAT (Red Panda + EnfusionBlenderTools required) — name '{name}' stored in RP_GameMat"


# ---------------------------------------------------------------------------
# Pre-flight (core/preflight.py)
# ---------------------------------------------------------------------------

CHECK_LABELS = {
    "input_name": "Input Name",
    "ebt_addon": "EBT Addon",
    "ebt_workbench": "Workbench",
    "ebt_folder": "EBT Modules",
    "ebt_update_material_callable": "EBT Material Op",
    "simplygon_sdk": "Simplygon SDK",
    "pymeshlab": "PyMeshLab",
    "collider_maker": "Collider Maker",
    "output_path": "Path Set",
    "output_path_exists": "Path Exists",
    "bake_path": "Bake Path",
    "svn_texture": "SVN Texture",
}

_CACHE: dict[str, dict] = {}


def _enabled(props, sub: str) -> bool:
    return bool(getattr(getattr(props, sub, None), "enabled", False))


def required_checks(props) -> dict[str, str]:
    """``{check_key: level}`` for the steps that are switched on."""
    keys: dict[str, str] = {}

    def need(key: str, level: str) -> None:
        if keys.get(key) != "ERROR":
            keys[key] = level

    fix_name = getattr(props, "fix_name", None)
    if _enabled(props, "fix_name") and getattr(fix_name, "preset", "") == "FDST":
        need("input_name", "ERROR")
    if _enabled(props, "gen_convex"):
        need("collider_maker", "INFO")
    if _enabled(props, "simplygon"):
        engine = props.simplygon.engine
        if engine == "SIMPLYGON":
            need("simplygon_sdk", "WARNING")
        elif engine == "PYMESHLAB":
            need("pymeshlab", "WARNING")
    if _enabled(props, "bake_mlod"):
        need("bake_path", "WARNING")
        if props.bake_mlod.step_register_mat:
            for k in ("ebt_addon", "ebt_workbench", "ebt_folder", "ebt_update_material_callable"):
                need(k, "WARNING")
    if _enabled(props, "ebt_export"):
        for k in ("ebt_addon", "ebt_workbench", "ebt_folder", "output_path", "output_path_exists"):
            need(k, "ERROR")
        need("ebt_update_material_callable", "WARNING")
    if _enabled(props, "find_texture"):
        need("svn_texture", "WARNING")
    return keys


def _svn_root(context) -> str:
    pkg = __package__.rsplit(".", 1)[0]
    addon = context.preferences.addons.get(pkg)
    prefs = getattr(addon, "preferences", None) if addon else None
    return str(getattr(prefs, "svn_texture_path", "") or "")


def bake_output_path(props) -> str:
    bake = props.bake_mlod
    if bake.use_custom_bake_path and bake.custom_bake_path.strip():
        return bake.custom_bake_path.strip()
    return props.ebt_export.export_path.strip()


def _check(context, props, key: str, force: bool) -> tuple[bool, str]:
    if key == "input_name":
        name = props.fix_name.input_name.strip()
        return bool(name), (f"Input Name: {name}" if name else "FDST Fix Name requires an Input Name first")
    if key == "ebt_addon":
        ok = ebt_available()
        return ok, ("EnfusionBlenderTools enabled" if ok else "EnfusionBlenderTools not found — disable the EBT Export step or install/enable EBT first")
    if key == "ebt_workbench":
        if not ebt_available():
            return False, "EBT not available, so Workbench cannot be connected"
        ok = ebt_workbench_connected()
        return ok, ("Workbench connected" if ok else "Workbench not connected — open Workbench and press Refresh")
    if key == "ebt_folder":
        ok = ebt_modules_importable()
        return ok, ("EBT modules loaded" if ok else "EBT modules could not be loaded (not installed or incomplete install)")
    if key == "ebt_update_material_callable":
        ok = ebt_update_material_callable()
        return ok, ("ebt.update_blender_material available" if ok else "ebt.update_blender_material missing — Enfusion Material registration will be skipped")
    if key == "simplygon_sdk":
        sdk = simplygon_sdk_available()
        rp = rp_lod_available(context)
        if sdk and rp:
            return True, "Simplygon SDK + Red Panda LOD ready"
        why = "Simplygon 10 SDK not found" if not sdk else "Red Panda (RP_Generate_LOD) must be enabled to call Simplygon"
        return False, f"{why} — LOD will fall back to Blender Decimate"
    if key == "pymeshlab":
        ok = pymeshlab_available() and rp_lod_available(context)
        return ok, ("PyMeshLab ready" if ok else "PyMeshLab missing or Red Panda not enabled — LOD will fall back to Blender Decimate")
    if key == "collider_maker":
        if collider_maker_available():
            return True, "Using Red Panda's Collider Maker"
        return True, "Using FullDestruc's built-in convex builder (Red Panda not enabled)"
    if key == "output_path":
        path = props.ebt_export.export_path.strip()
        return bool(path), (f"Export Path: {path}" if path else "No Export Folder set yet")
    if key == "output_path_exists":
        path = props.ebt_export.export_path.strip()
        if not path:
            return False, "No Export Folder set yet"
        abs_path = bpy.path.abspath(path)
        ok = os.path.isdir(abs_path)
        return ok, (f"Folder found: {abs_path}" if ok else f"Folder not found: {abs_path}")
    if key == "bake_path":
        path = bake_output_path(props)
        return bool(path), (f"Bake Path: {path}" if path else "No Export/Bake Folder — nothing will be saved and BCR will not be merged")
    if key == "svn_texture":
        root = _svn_root(context)
        return bool(root), ("SVN Texture Folder set" if root else "No SVN Texture Folder set in Preferences — Find Texture will be skipped")
    return True, ""


_HEAVY_KEYS = {"ebt_folder", "ebt_workbench", "simplygon_sdk", "pymeshlab", "collider_maker"}
_CACHE_TTL = 10.0


def run_all(context, props, force: bool = False) -> dict[str, dict]:
    """``{key: {'passed', 'level', 'message', 'label'}}`` for the enabled steps.

    Slow probes (module imports, Workbench) are cached for the N-Panel; ``force``
    re-checks everything (Run Batch / Refresh).
    """
    import time as _time

    now = _time.monotonic()
    results = {}
    for key, level in required_checks(props).items():
        hit = _CACHE.get(key)
        if not force and hit and (key == "ebt_workbench" or now - hit["_t"] < _CACHE_TTL):
            passed, msg = hit["passed"], hit["message"]
        elif not force and key == "ebt_workbench" and ebt_available():
            passed, msg = True, "Workbench not checked yet — press Refresh or Run"
        else:
            passed, msg = _check(context, props, key, force)
            if key in _HEAVY_KEYS:
                _CACHE[key] = {"passed": bool(passed), "message": msg, "_t": now}
        results[key] = {"passed": bool(passed), "level": level, "message": msg, "label": CHECK_LABELS.get(key, key)}
    return results


def has_blocking_errors(results: dict) -> bool:
    return any(not v["passed"] and v["level"] == "ERROR" for v in results.values())


# ---------------------------------------------------------------------------
# Quality Gate (core/quality_gate.py)
# ---------------------------------------------------------------------------

UV_SPACE_HALF_SIZE = 100.0
UV_SPACE_TOLERANCE = 0.01


class QualityIssue:
    def __init__(self, obj_name: str, check_id: str, level: str, message: str, auto_fixed: bool = False):
        self.obj_name = obj_name
        self.check_id = check_id
        self.level = level
        self.message = message
        self.auto_fixed = auto_fixed


def _is_collider(obj) -> bool:
    return any(obj.name.upper().startswith(p) for p in COLLIDER_PREFIXES)


def run_quality_gate(context, object_names: list[str]) -> list[QualityIssue]:
    issues: list[QualityIssue] = []
    objects = [bpy.data.objects.get(n) for n in object_names]
    objects = [o for o in objects if o is not None and o.type == "MESH"]
    for obj in objects:
        if len(obj.data.polygons) == 0:
            issues.append(QualityIssue(obj.name, "zero_polygon", "ERROR", "zero polygons — will block export"))
        if re.search(r"\.\d{3}$", obj.name):
            issues.append(QualityIssue(obj.name, "duplicate_name", "ERROR",
                                       "name has .00# suffix — resolve duplicates before export"))
        for slot in obj.material_slots:
            if slot.material and re.search(r"\.\d{3}$", slot.material.name):
                issues.append(QualityIssue(obj.name, "duplicate_material", "ERROR",
                                           f'material "{slot.material.name}" has .00# suffix'))
        if re.match(r"^UCX_", obj.name, re.IGNORECASE) and re.search(r"_LOD\d+", obj.name, re.IGNORECASE):
            issues.append(QualityIssue(obj.name, "ucx_lod_suffix", "ERROR",
                                       "UCX object must not have _LOD# suffix (should be UCX_BaseName)"))
        if not _is_collider(obj) and len(obj.data.uv_layers) == 0:
            issues.append(QualityIssue(obj.name, "uv_missing", "WARNING", "no UV map found"))
        if not any(c.get("Folder Path") or c.get("RP_Export") for c in obj.users_collection):
            issues.append(QualityIssue(obj.name, "collection_path", "WARNING", "no collection export path set"))
        if not _is_collider(obj):
            lo = -UV_SPACE_HALF_SIZE - UV_SPACE_TOLERANCE
            hi = UV_SPACE_HALF_SIZE + UV_SPACE_TOLERANCE
            out = False
            for uv_layer in obj.data.uv_layers:
                for d in uv_layer.data:
                    if not (lo <= d.uv.x <= hi and lo <= d.uv.y <= hi):
                        out = True
                        break
                if out:
                    break
            if out:
                issues.append(QualityIssue(obj.name, "uv_out_of_bounds", "WARNING",
                                           "UV island(s) outside -100 to 100 space"))
            for slot in obj.material_slots:
                mat = slot.material
                if not mat or not mat.use_nodes or getattr(mat, "ebt_resource_name", ""):
                    continue
                if not any(n.type == "BSDF_PRINCIPLED" for n in mat.node_tree.nodes):
                    issues.append(QualityIssue(obj.name, "unsupported_shader", "WARNING",
                                               f'material "{mat.name}" has no Principled BSDF — EBT may fail'))
    _repair_lod_gaps(objects, issues)
    return issues


def _repair_lod_gaps(objects: list, issues: list) -> None:
    from collections import defaultdict

    groups: dict[str, list] = defaultdict(list)
    for obj in objects:
        idx = get_lod_index(obj.name)
        if idx is not None:
            groups[get_base_name(obj.name)].append((idx, obj))
    for _base, lods in groups.items():
        lods.sort(key=lambda x: x[0])
        if [i for i, _ in lods] == list(range(len(lods))):
            continue
        for new_idx, (old_idx, obj) in enumerate(lods):
            if old_idx == new_idx:
                continue
            old_name = obj.name
            obj.name = re.sub(r"_LOD\d+$", f"_LOD{new_idx}", old_name, flags=re.IGNORECASE)
            if obj.data:
                obj.data.name = re.sub(r"_LOD\d+$", f"_LOD{new_idx}", obj.data.name, flags=re.IGNORECASE)
            issues.append(QualityIssue(obj.name, "lod_gap_repaired", "WARNING",
                                       f'LOD gap repaired: "{old_name}" → "{obj.name}"', auto_fixed=True))


def quality_blocking(issues: list[QualityIssue]) -> bool:
    return any(i.level == "ERROR" and not i.auto_fixed for i in issues)


def object_result_from_issues(obj_name: str, issues: list[QualityIssue], step_id: str = "s08") -> ObjectResult:
    mine = [i for i in issues if i.obj_name == obj_name]
    if any(i.level == "ERROR" and not i.auto_fixed for i in mine):
        status, cont = "FAILED", False
    elif mine:
        status, cont = "WARNING", True
    else:
        status, cont = "SUCCESS", True
    msg = "; ".join(i.message for i in mine) if mine else "OK"
    return ObjectResult(obj_name, step_id, status, msg, cont)
