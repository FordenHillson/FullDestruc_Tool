"""Pure naming builders for the Batch rename step (DEFAULT / FDST / DST).

The FDST rule keeps the legacy scheme (``<Input>_FDST..._dbr_NN_LODn``) while
DST names components with ordered ``<Input>_dst_NN`` and
``<Input>_dst_NN_dbr_NN`` suffixes. Nothing here touches Blender data, so the
builders are reusable and straightforward to test.
"""

from __future__ import annotations

import re

DEFAULT_BASE = "Object"
FDST_MAX_LENGTH = 50
COLLIDER_PREFIXES = ("UCX_", "COM_", "UBX_", "USP_", "UCS_", "UCL_", "UTM_")

_LOD_SUFFIX_RE = re.compile(r"_LOD\d+$", re.IGNORECASE)
_COLLIDER_PREFIX_RE = re.compile(r"^(UCX|UBX|USP|UCS|UCL|UTM|COM)_", re.IGNORECASE)
_LEGACY_COLLIDER_RE = re.compile(r"^(_ucx|_com)_?", re.IGNORECASE)
_LOD_INDEX_RE = re.compile(r"_LOD(\d+)$", re.IGNORECASE)
_FDST_ID_RE = re.compile(r"ID[-_]([a-zA-Z0-9#]+)", re.IGNORECASE)
_FDST_VIS_RE = re.compile(r"VIS[-_]([^_\s]+)", re.IGNORECASE)
_LOD_TOKEN_RE = re.compile(r"(LOD\d+)", re.IGNORECASE)
_NUMERIC_SUFFIX_RE = re.compile(r"\.\d+$")
_DBR_COUNTER_RE = re.compile(r"_dbr_(\d+)", re.IGNORECASE)


def clean_base(value) -> str:
    """Return a non-empty naming base."""
    return str(value or "").strip() or DEFAULT_BASE


def build_fdst_name(obj_name: str, base_input: str, counter: int) -> str:
    """Legacy FDST name: ``<base>[_FDST][_ID-x][_VIS-x]_dbr_NN_LODn``."""
    clean = re.sub(r"\.\d+(?=_LOD\d+|[._ ]|$)", "", str(obj_name or ""), flags=re.IGNORECASE)
    base = clean_base(base_input)
    pre_tags: list[str] = []
    if "FDST" in clean.upper():
        pre_tags.append("FDST")
    id_match = _FDST_ID_RE.search(clean)
    if id_match:
        pre_tags.append(f"ID-{id_match.group(1)}")
    post_tags: list[str] = []
    vis_match = _FDST_VIS_RE.search(clean)
    if vis_match:
        post_tags.append(f"VIS-{vis_match.group(1)}")
    lod_match = _LOD_TOKEN_RE.search(clean)
    lod_part = lod_match.group(1) if lod_match else "LOD0"
    parts = [base] + pre_tags + post_tags + [f"dbr_{int(counter):02d}", lod_part]
    return "_".join(parts)


def shorten_input_for_fdst(input_name: str, names: list[str]) -> str:
    """Drop ``_`` segments from the base until every FDST name fits 50 chars."""
    shortened = str(input_name or "").strip()
    while shortened and "_" in shortened:
        longest = max((len(build_fdst_name(name, shortened, 1)) for name in names), default=0)
        if longest <= FDST_MAX_LENGTH:
            break
        shortened = shortened.rsplit("_", 1)[0]
    return shortened


def has_lod_suffix(name: str) -> bool:
    return bool(_LOD_SUFFIX_RE.search(str(name or "")))


def dbr_counter_from_name(name: str) -> int | None:
    match = _DBR_COUNTER_RE.search(str(name or ""))
    return int(match.group(1)) if match else None


def is_fdst_name_ready(name: str, input_name: str) -> bool:
    """True when ``name`` already carries the expected FDST shape."""
    text = str(name or "")
    if not has_lod_suffix(text):
        return False
    intended = clean_base(input_name)
    return text.startswith(intended) and "_dbr_" in text.lower()


def default_rename_target(name: str) -> str:
    """DEFAULT mode: strip one numeric suffix and add ``_LOD0``."""
    return f"{_NUMERIC_SUFFIX_RE.sub('', str(name or ''))}_LOD0"


def build_dst_name(base_input: str, dst_index: int, dbr_number: int | None = None) -> str:
    """DST name: ``<base>_dst_NN`` or ``<base>_dst_NN_dbr_NN``."""
    base = clean_base(base_input)
    name = f"{base}_dst_{int(dst_index):02d}"
    if dbr_number is not None:
        name = f"{name}_dbr_{int(dbr_number):02d}"
    return name


def build_dst_part_name(base_input: str, dst_index: int, part_number: int) -> str:
    """Extra dst objects inside one component keep the component index unique."""
    return f"{build_dst_name(base_input, dst_index)}_part_{int(part_number):02d}"


# ---------------------------------------------------------------------------
# Collider / LOD name helpers shared by S4, S5 and S6
# ---------------------------------------------------------------------------


def get_base_name(name: str) -> str:
    """Strip collider prefixes, one LOD suffix and numeric duplicate suffixes."""
    text = str(name or "")
    text = _COLLIDER_PREFIX_RE.sub("", text)
    text = _LEGACY_COLLIDER_RE.sub("", text)
    text = _LOD_SUFFIX_RE.sub("", text)
    text = _NUMERIC_SUFFIX_RE.sub("", text)
    text = _LOD_SUFFIX_RE.sub("", text)
    return text


def is_collider_name(name: str) -> bool:
    return bool(_COLLIDER_PREFIX_RE.match(str(name or "")))


def get_lod_index(name: str) -> int | None:
    match = _LOD_INDEX_RE.search(str(name or ""))
    return int(match.group(1)) if match else None


def lod_strip(name: str) -> str:
    """``X_LOD0`` / ``X_LOD0.001`` -> ``X``; names without a LOD suffix stay."""
    text = str(name or "")
    for index in range(8):
        suffix = f"_LOD{index}"
        if text.endswith(suffix):
            return text[: -len(suffix)]
    match = re.match(r"^(.*?)(\.\d+)$", text)
    if match:
        clean = match.group(1)
        for index in range(8):
            suffix = f"_LOD{index}"
            if clean.endswith(suffix):
                return clean[: -len(suffix)]
    return text
