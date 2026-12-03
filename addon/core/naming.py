"""FDST naming (Phase 2) — Set Name ID, Validate Name and Merge Same Condition.

Ported from Red Panda ``Addon_FDST_Name_Code`` + ``Addon_merge_meshes_same_condition``
with the bugs recorded in ``docs/FullDestruc/03_Lessons_Learned`` fixed:

* **Fix socket works in every scope** (``SMART`` / ``COLLECTION`` / ``OBJECT``);
  Red Panda only ran it in Object mode.
* **Sockets are split out first.** ``socket_*`` empties are fixed *before* any
  base rename and are never fed to the base renamer, so the ``socket_`` prefix
  can no longer be lost.
* **63-character limit** is enforced on every generated name and
  ``EBT_SocketName`` is re-synced to the real Blender name afterwards
  (Blender 5.x allows longer names, Enfusion does not).
* **Merge never breaks on hidden pieces.** Hidden members are revealed only for
  the join and the merged result keeps the group's visibility; protected vault
  objects are never merged.

Zero UI code; operators live in ``ops/naming_ops.py``.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable, Sequence

import bpy

from . import zone_shield

MAX_NAME_LEN = 63

_SPLIT_WITH_DELIMS_RE = re.compile(r"([_\s\-\.\*]+)")
_FDST_ANY_TOKEN_RE = re.compile(r"(?:^|_)(_FDST_[^_]+)(?=_|$)", re.IGNORECASE)
_ID_VIS_TOKEN_RE = re.compile(r"(_?(?:_FDST_)?(?:ID-[^_]+|VIS-[^_]+))")
_MALFORMED_FDST_RE = re.compile(r"(_FDST-[^_]+)")
_LOD_TOKEN_RE = re.compile(r"(?:_)?LOD[0-9]+", re.IGNORECASE)
_ID_RE = re.compile(r"(?:^|_)(?:FDST_)?ID-([^_]+)", re.IGNORECASE)
_VIS_RE = re.compile(r"(?:^|_)(?:FDST_)?VIS-([^_]+)", re.IGNORECASE)
_LOD_SUFFIX_RE = re.compile(r"(_LOD[0-9]+)(?:\.\d{3})?(?=_|$)", re.IGNORECASE)
_VIS_ALLOWED_RE = re.compile(r"^[A-Za-z0-9!^@#]+$")

COLLIDER_PRIMS = ("UTM", "UCX", "UBX", "UCL", "UCS", "USP")
SOCKET_PROP = "EBT_SocketName"

SCOPE_ITEMS = (
    ("SMART", "Smart", "Every piece in a collection whose name has a LOD# or a collider"),
    ("COLLECTION", "Collection", "Every piece in the active collection (including sub-collections)"),
    ("OBJECT", "Object", "Only the selected pieces"),
)
LOD_ITEMS = (("KEEP", "Keep", "Keep the current LOD (from name or collection)"), ("NULL", "None", "Remove _LOD#")) + tuple(
    (str(i), f"LOD{i}", f"Set to _LOD{i}") for i in range(7)
)


# ---------------------------------------------------------------------------
# Token helpers
# ---------------------------------------------------------------------------


def normalize_fdstish_tokens(name: str) -> str:
    """Repair common typos (``_FST_``, ``_1D-``, ``_V1S-``…) before parsing."""
    s = str(name or "")
    s = re.sub(r"_(?:FST|FDTS|DFST|FDSTT)_", "_FDST_", s, flags=re.IGNORECASE)
    s = re.sub(r"_FDST-(?=(?:ID|VIS)-)", "_FDST_", s, flags=re.IGNORECASE)
    s = re.sub(r"_FDST(?=[A-Z])", "_FDST_", s)
    s = re.sub(r"_(?:1D|lD|Id|iD)-", "_ID-", s)
    s = re.sub(r"_(?:VID|ViD|V1S|VI5|Vis|ViS|vIS|vis)-", "_VIS-", s)
    return s


def clean_base_name(name: str) -> str:
    """Strip ``.###``, ``Mlod``, FDST/ID/VIS tokens and LOD tokens."""
    base = normalize_fdstish_tokens(name)
    base = re.sub(r"(?:\.\d{3})+$", "", base)
    base = re.sub(r"(?i)(?:^|_)Mlod(?=_|$)", "", base)
    base = _FDST_ANY_TOKEN_RE.sub("", base)
    base = re.sub(r"(?i)(?:^|_)Base\d*(?=_|$)", "", base)
    base = _ID_VIS_TOKEN_RE.sub("", base)
    base = _MALFORMED_FDST_RE.sub("", base)
    base = _LOD_TOKEN_RE.sub("", base)
    base = re.sub(r"(?:\.\d{3})+", "", base)
    base = re.sub(r"_+", "_", base).strip("_")
    return base.strip()


def trim_base_to_budget(base: str, budget: int) -> str:
    """Trim ``base`` on delimiter boundaries so ``len(base) <= budget``."""
    if budget <= 0:
        return ""
    if len(base) <= budget:
        return base
    parts = [p for p in _SPLIT_WITH_DELIMS_RE.split(base) if p]
    if len(parts) > 1:
        while parts and len("".join(parts)) > budget:
            parts.pop()
            while parts and _SPLIT_WITH_DELIMS_RE.fullmatch(parts[-1]):
                parts.pop()
        trimmed = "".join(parts)
        if trimmed:
            return re.sub(r"^[_\s\-\.\*]+|[_\s\-\.\*]+$", "", trimmed)[:budget]
    return base[:budget]


def fit_name(head: str, tail: str) -> str:
    """Join ``head + tail`` and trim the head so the result stays ≤ 63 chars."""
    tail = tail[:MAX_NAME_LEN]
    head_fit = trim_base_to_budget(head, MAX_NAME_LEN - len(tail))
    name = re.sub(r"_+", "_", f"{head_fit}{tail}").strip("_")
    return name[:MAX_NAME_LEN]


def parse_tokens(name: str) -> tuple[str, str, str]:
    """Return ``(id, vis, lod_suffix)`` found in ``name`` (empty when absent)."""
    text = normalize_fdstish_tokens(name)
    m_id = _ID_RE.search(text)
    m_vis = _VIS_RE.search(text)
    m_lod = _LOD_SUFFIX_RE.search(text)
    return (
        m_id.group(1) if m_id else "",
        m_vis.group(1) if m_vis else "",
        m_lod.group(1) if m_lod else "",
    )


def parse_zone_token(token: str) -> tuple[str, str]:
    """Split a Zone Registry token into ``(id, vis)``.

    ``A`` → ``("A", "")``, ``ID-A#B`` → ``("A#B", "")``, ``VIS-A#B`` →
    ``("", "A#B")``, ``ID-A_VIS-!B#A`` → ``("A", "!B#A")``.
    """
    text = str(token or "").strip()
    if not text:
        return "", ""
    m_id = _ID_RE.search(text)
    m_vis = _VIS_RE.search(text)
    if m_id or m_vis:
        return (m_id.group(1) if m_id else ""), (m_vis.group(1) if m_vis else "")
    return sanitize_condition(text), ""


def sanitize_condition(text: str) -> str:
    """Keep Enfusion condition characters only (``A-Z0-9 ! ^ @ #``)."""
    return re.sub(r"[^A-Za-z0-9!^@#]", "", str(text or ""))


def is_valid_vis(text: str) -> bool:
    return bool(_VIS_ALLOWED_RE.match(str(text or "")))


def existing_lod_suffix(obj, name: str | None = None) -> str:
    m = _LOD_SUFFIX_RE.search(name if name is not None else obj.name)
    if m:
        return m.group(1)
    for col in getattr(obj, "users_collection", ()):
        m_col = re.search(r"LOD([0-9]+)", col.name, re.IGNORECASE)
        if m_col:
            return f"_LOD{m_col.group(1)}"
    return ""


def resolve_lod(obj, lod_choice: str) -> str:
    if is_collider_object(obj) or is_socket_object(obj):
        return ""
    if lod_choice == "KEEP":
        return existing_lod_suffix(obj)
    if lod_choice == "NULL":
        return ""
    return f"_LOD{lod_choice}"


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def is_socket_object(obj) -> bool:
    return obj is not None and obj.type == "EMPTY" and obj.name.lower().startswith("socket")


def is_collider_object(obj) -> bool:
    if obj is None:
        return False
    if obj.name.split("_")[0].upper() in COLLIDER_PRIMS:
        return True
    return any("colliders" in col.name.lower() for col in getattr(obj, "users_collection", ()))


def usage_acronym(value) -> str:
    text = str(value or "").replace("NoNavmesh", "Nonavmesh")
    letters = "".join(ch for ch in text if ch.isupper())
    return letters or text[:3].upper() or "BFV"


def collider_prefix(obj) -> str:
    parts = obj.name.split("_")
    prim = parts[0].upper() if parts and parts[0].upper() in COLLIDER_PRIMS else "UTM"
    usage = obj.get("usage") if hasattr(obj, "get") else None
    if usage:
        code = usage_acronym(usage)
    elif len(parts) >= 2 and parts[1].isupper() and len(parts[1]) <= 6:
        code = parts[1]
    else:
        code = "BFV"
    return f"{prim}_{code}"


# ---------------------------------------------------------------------------
# Name allocation
# ---------------------------------------------------------------------------


class NameBook:
    """Tracks names taken during one batch so two objects never collide."""

    def __init__(self) -> None:
        self.used: set[str] = set()

    def taken(self, name: str, owner) -> bool:
        if name in self.used:
            return True
        other = bpy.data.objects.get(name)
        return other is not None and other != owner

    def claim(self, obj, name: str) -> bool:
        """Rename ``obj`` to ``name`` (already collision-free). Returns changed."""
        changed = obj.name != name
        if changed:
            obj.name = name
        self.used.add(obj.name)
        sync_socket_name(obj)
        return changed

    def allocate(self, obj, head: str, tail: str, *, force_seq: bool = False) -> str:
        """Return a free name ``head[.###]tail`` (≤ 63) for ``obj``."""
        if not force_seq:
            cand = fit_name(head, tail)
            if not self.taken(cand, obj):
                return cand
        m_base = re.match(r"^((?:_Mlod)?_FDST_Base)(_LOD\d+)?$", tail, re.IGNORECASE)
        if m_base:
            seq = 1
            while True:
                cand = fit_name(head, f"{m_base.group(1)}{seq:02d}{m_base.group(2) or ''}")
                if not self.taken(cand, obj):
                    return cand
                seq += 1
        seq = 1
        while True:
            cand = fit_name(head, f".{seq:03d}{tail}")
            if not self.taken(cand, obj):
                return cand
            seq += 1


def sync_socket_name(obj) -> bool:
    """Keep ``EBT_SocketName`` equal to the real Blender name."""
    if obj is not None and SOCKET_PROP in obj.keys() and obj[SOCKET_PROP] != obj.name:
        obj[SOCKET_PROP] = obj.name
        return True
    return False


def _mlod(tail: str, has_mlod: bool) -> str:
    if not has_mlod:
        return tail
    return re.sub(r"(?i)(?<!_Mlod)_FDST_", "_Mlod_FDST_", tail, count=1)


# ---------------------------------------------------------------------------
# Set Name ID / VIS / LOD
# ---------------------------------------------------------------------------


def build_tail(id_tok: str, vis_tok: str, lod: str, *, base: bool = False) -> str:
    tail = ""
    if id_tok:
        tail += f"_FDST_ID-{id_tok}"
        if vis_tok:
            tail += f"_VIS-{vis_tok}"
    elif vis_tok:
        tail += f"_FDST_VIS-{vis_tok}"
    elif base:
        tail += "_FDST_Base"
    return tail + lod


def set_name_condition(
    objects: Sequence[bpy.types.Object],
    *,
    id_token: str | None = None,
    vis_token: str | None = None,
    lod_choice: str = "KEEP",
    clear_vis: bool = False,
) -> int:
    """FDST Set Name ID: write ``_FDST_ID-<id>[_VIS-<vis>]_LOD#`` onto each object.

    ``None`` keeps the existing token, ``""`` removes it. Returns renamed count.
    """
    book = NameBook()
    changed = 0
    for obj in sorted(objects, key=lambda o: o.name):
        if zone_shield.is_protected_object(obj):
            continue
        name0 = obj.name
        cur_id, cur_vis, _lod = parse_tokens(name0)
        new_id = cur_id if id_token is None else sanitize_condition(id_token)
        new_vis = "" if clear_vis else (cur_vis if vis_token is None else sanitize_condition(vis_token))
        lod = resolve_lod(obj, lod_choice)
        is_base = bool(re.search(r"(?i)_FDST_Base", name0)) and not new_id and not new_vis
        tail = _mlod(build_tail(new_id, new_vis, lod, base=is_base), "mlod" in name0.lower())
        if is_socket_object(obj):
            head = _socket_head(name0)
        else:
            head = clean_base_name(name0) or "Obj"
            if is_collider_object(obj) and not head.split("_")[0].upper() in COLLIDER_PRIMS:
                head = f"{collider_prefix(obj)}_{head}"
        cand = book.allocate(obj, head, tail)
        if book.claim(obj, cand):
            changed += 1
    return changed


def _socket_head(name: str) -> str:
    """Everything before the first ID-/VIS- condition, keeping ``socket_``."""
    m = re.search(r"_+(?:FDST_)?(?:ID-|VIS-)", name, re.IGNORECASE)
    head = name[: m.start()] if m else name
    head = re.sub(r"(?:\.\d{3})+$", "", head)
    head = _LOD_TOKEN_RE.sub("", head)
    return re.sub(r"_+", "_", head).strip("_") or "socket"


def apply_lod_suffix(objects: Sequence[bpy.types.Object], lod_choice: str) -> int:
    """Force ``_LOD#`` (or remove with ``NULL``); colliders and sockets never get one."""
    book = NameBook()
    done = 0
    for obj in objects:
        if is_socket_object(obj) or is_collider_object(obj):
            continue
        name_no_lod = re.sub(r"_LOD[0-9]+(?:\.\d{3})?(?=_|$)", "", obj.name, flags=re.IGNORECASE)
        name_no_lod = re.sub(r"_+", "_", name_no_lod).strip("_")
        lod = "" if lod_choice == "NULL" else (existing_lod_suffix(obj) if lod_choice == "KEEP" else f"_LOD{lod_choice}")
        m = re.search(r"_FDST_.*$", name_no_lod, re.IGNORECASE)
        if m:
            head, tail = name_no_lod[: m.start()], m.group(0) + lod
        else:
            head, tail = name_no_lod, lod
        cand = book.allocate(obj, head, tail)
        if book.claim(obj, cand):
            done += 1
    return done


# ---------------------------------------------------------------------------
# Validate Name pipeline pieces
# ---------------------------------------------------------------------------


def fix_socket_name(obj) -> str:
    """``socket_<guid>_<middle>_FDST_ID-…`` from ``ebt_resource_reference``; "" if n/a."""
    if not is_socket_object(obj):
        return ""
    ref = str(obj.get("ebt_resource_reference", "") or "")
    m_guid = re.search(r"\{([A-Za-z0-9]+)\}", ref)
    name = normalize_fdstish_tokens(obj.name)
    cond_m = re.search(r"(_+(?:FDST_)?(?:ID-|VIS-).*)", name, re.IGNORECASE)
    before = name[: cond_m.start()] if cond_m else name
    cond = cond_m.group(1) if cond_m else ""

    guid_m = re.search(r"_([0-9a-fA-F]{16})(?=_|$)", before)
    if guid_m:
        prefix, guid, middle = before[: guid_m.start()], guid_m.group(1), before[guid_m.end():]
        if m_guid:
            guid = m_guid.group(1)
    else:
        pm = re.match(r"^(socket)", before, re.IGNORECASE)
        prefix = pm.group(1) if pm else "socket"
        middle = before[pm.end():] if pm else ""
        guid = m_guid.group(1) if m_guid else ""
    if not guid:
        return ""  # nothing to anchor the socket name on
    prefix = prefix.strip("_") or "socket"
    middle = re.sub(r"(?:\.\d{3})+$", "", middle.strip("_"))

    tokens = []
    for part in cond.split("_"):
        p = re.sub(r"^(?:FDST-|FDST)", "", part.strip(), flags=re.IGNORECASE).strip("-_")
        if p.upper().startswith(("ID-", "VIS-")):
            tokens.append(p)
    cond_part = ("_FDST_" + "_".join(tokens)) if tokens else ""

    def _compose(mid: str) -> str:
        parts = [prefix, guid] + ([mid] if mid else [])
        return "_".join(parts) + cond_part

    new_name = _compose(middle)
    if len(new_name) > MAX_NAME_LEN and middle:
        num = re.search(r"(\d+)", middle)
        new_name = _compose(num.group(1) if num else "")
    return new_name[:MAX_NAME_LEN]


def resolve_socket_collision(cand: str, book: NameBook, obj) -> str:
    if not book.taken(cand, obj):
        return cand
    m = re.match(r"^(socket_[0-9a-fA-F]+)(?:_(.*?))?(_FDST_.*)?$", cand, re.IGNORECASE)
    if not m:
        return book.allocate(obj, cand, "", force_seq=True)
    base, middle, cond = m.group(1), m.group(2) or "", m.group(3) or ""
    while True:
        num = re.search(r"(\d+)$", middle)
        if num:
            middle = f"{middle[: num.start()]}{int(num.group(1)) + 1:0{len(num.group(1))}d}"
        else:
            middle = f"{middle}_01" if middle else "01"
        new = ("_".join([base, middle]) + cond)[:MAX_NAME_LEN]
        if not book.taken(new, obj):
            return new


def rename_base(objects: Sequence[bpy.types.Object], base_raw: str, lod_choice: str = "KEEP") -> int:
    """Replace the head of every FDST name with ``base_raw`` (sockets excluded)."""
    base_raw = re.sub(r"\s+", "_", str(base_raw or "").strip())
    if not base_raw:
        return 0
    targets = [o for o in objects if not is_socket_object(o)]
    plans = []
    for obj in targets:
        name0 = normalize_fdstish_tokens(obj.name)
        m = re.search(r"(_FDST_.*)", name0, re.IGNORECASE)
        if m:
            tail = "_FDST_" + m.group(1)[6:]
        else:
            m2 = re.search(r"(_?(?:ID|VIS)-.*)", name0, re.IGNORECASE)
            if m2:
                tail = "_FDST_" + m2.group(1).lstrip("_")
            elif re.search(r"(?:^|[^a-zA-Z])base(?:[^a-zA-Z]|$)", name0, re.IGNORECASE):
                tail = "_FDST_Base"
            elif is_collider_object(obj):
                tail = ""
            else:
                continue
        tail_no_lod = re.sub(r"_LOD[0-9]+(?:\.\d{3})?(?=_|$)", "", tail, flags=re.IGNORECASE)
        tail_no_lod = re.sub(r"(?:\.\d{3})+$", "", tail_no_lod)
        tail_no_lod = re.sub(r"(?i)(_FDST_Base)\d+", r"\1", tail_no_lod)
        tail_no_lod = re.sub(r"_+", "_", tail_no_lod).strip("_")
        lod = resolve_lod(obj, lod_choice)
        has_mlod = "mlod" in name0.lower() and not is_collider_object(obj)
        tail_part = _mlod((("_" + tail_no_lod) if tail_no_lod else "") + lod, has_mlod)
        head = f"{collider_prefix(obj)}_{base_raw}" if is_collider_object(obj) else base_raw
        plans.append((obj, head, tail_part))

    groups: dict[tuple[str, str], int] = defaultdict(int)
    for _obj, head, tail in plans:
        groups[(head, tail)] += 1

    book = NameBook()
    changed = 0
    for obj, head, tail in sorted(plans, key=lambda p: p[0].name):
        force = groups[(head, tail)] > 1 and re.search(r"(?i)_FDST_Base", tail) is not None
        cand = book.allocate(obj, head, tail, force_seq=force)
        if book.claim(obj, cand):
            changed += 1
    return changed


def delete_empty_meshes(objects: Sequence[bpy.types.Object]) -> int:
    doomed = [o for o in objects if o.type == "MESH" and o.data is not None and len(o.data.polygons) == 0
              and not zone_shield.is_protected_object(o)]
    for obj in doomed:
        bpy.data.objects.remove(obj, do_unlink=True)
    return len(doomed)


def clean_numeric_suffixes(objects: Sequence[bpy.types.Object]) -> int:
    """Regroup ``.###`` / ``_N`` duplicates and renumber them compactly."""
    token_re = re.compile(r"^(.*?)((?:_Mlod)?_FDST_.*|_VIS.*|_ID-.*)$", re.IGNORECASE)
    core_re = re.compile(r"^(.*?)[\._](\d+)$")
    groups: dict[tuple[str, str, str], list] = defaultdict(list)
    for obj in objects:
        if is_socket_object(obj):
            continue
        m = token_re.match(obj.name)
        if not m:
            continue
        core, tail = m.group(1), m.group(2)
        if is_collider_object(obj):
            tail = re.sub(r"_LOD[0-9]+(?:\.\d{3})?(?=_|$)", "", tail, flags=re.IGNORECASE)
        number = None
        m_base = re.match(r"^((?:_Mlod)?_FDST_Base)(\d+)?(_LOD\d+)?$", tail, re.IGNORECASE)
        if m_base:
            style = "BASE"
            lod = m_base.group(3) or ("" if is_collider_object(obj) else existing_lod_suffix(obj, obj.name))
            tail = f"{m_base.group(1)}{lod}"
            number = int(m_base.group(2)) if m_base.group(2) else None
        else:
            style = "DOT" if "_FDST_" in tail.upper() else "UNDERSCORE"
            tail = re.sub(r"(?:\.\d{3})+$", "", tail)
            tail = re.sub(r"(_LOD\d+)\.\d{3}", r"\1", tail)
        while True:
            mc = core_re.match(core)
            if not mc:
                break
            core = mc.group(1)
            if number is None:
                number = int(mc.group(2))
        groups[(core, tail, style)].append((obj, number))

    book = NameBook()
    changed = 0
    for (core, tail, style), items in groups.items():
        items.sort(key=lambda it: it[0].name)
        if len(items) == 1:
            obj = items[0][0]
            cand = fit_name(core, tail)
            if book.taken(cand, obj):
                cand = book.allocate(obj, core, tail, force_seq=True)
            if book.claim(obj, cand):
                changed += 1
            continue
        numbers = [n for _o, n in items if n is not None]
        start = min(numbers) if numbers else 1
        # Two-phase rename so ``.002 → .001`` never collides inside the group.
        for i, (obj, _n) in enumerate(items):
            obj.name = f"__fdt_tmp_{i}_{obj.name}"[:MAX_NAME_LEN]
        for i, (obj, _n) in enumerate(items):
            if style == "BASE":
                m_parts = re.match(r"^((?:_Mlod)?_FDST_Base)(_LOD\d+)?$", tail, re.IGNORECASE)
                new_tail = f"{m_parts.group(1)}{i + 1:02d}{m_parts.group(2) or ''}"
                cand = fit_name(core, new_tail)
            else:
                seq = start + i
                cand = fit_name(core, (f".{seq:03d}" if style == "DOT" else f"_{seq}") + tail)
            if book.taken(cand, obj):
                cand = book.allocate(obj, core, tail, force_seq=True)
            book.claim(obj, cand)
            changed += 1
    return changed


def enforce_name_limit(objects: Sequence[bpy.types.Object]) -> int:
    """Trim any name longer than 63 chars while keeping its ``_FDST_…`` tail."""
    book = NameBook()
    fixed = 0
    for obj in objects:
        if len(obj.name) <= MAX_NAME_LEN:
            sync_socket_name(obj)
            continue
        m = re.search(r"_FDST_.*$", obj.name, re.IGNORECASE)
        head, tail = (obj.name[: m.start()], m.group(0)) if m else (obj.name, "")
        cand = book.allocate(obj, head, tail)
        book.claim(obj, cand)
        fixed += 1
    return fixed


# ---------------------------------------------------------------------------
# Merge same condition
# ---------------------------------------------------------------------------


_MERGE_LOD_RE = re.compile(r"_LOD(\d+)(?:\.\d+)?$", re.IGNORECASE)
_MERGE_ID_RE = re.compile(r"_(FDST_ID-[^_]+|ID-[^_]+)", re.IGNORECASE)
_MERGE_VIS_RE = re.compile(r"_(?:FDST_)?VIS-([^_]+?)(?=_(?:FDST_)?VIS-|_(?:FDST_)?ID-|_LOD|\.\d+$|$)", re.IGNORECASE)


def merge_tokens(name: str) -> tuple[str | None, list[str], list[str]]:
    m = _MERGE_LOD_RE.search(name)
    lod = f"LOD{m.group(1)}" if m else None
    ids = [("FDST_" + t) if t.upper().startswith("ID-") else t for t in _MERGE_ID_RE.findall(name)]
    return lod, ids, _MERGE_VIS_RE.findall(name)


def _join_group(context, objs: list[bpy.types.Object], new_name: str) -> bpy.types.Object | None:
    objs = [o for o in objs if o is not None and o.name in bpy.data.objects and o.type == "MESH"]
    view_layer = context.view_layer
    objs = [o for o in objs if view_layer.objects.get(o.name) is not None]
    if len(objs) < 2:
        return None
    # Hidden members must be revealed for the join; restore the group state after.
    was_hidden = all(o.hide_get(view_layer=view_layer) for o in objs)
    restore = []
    for o in objs:
        restore.append((o, o.hide_viewport, o.hide_select))
        o.hide_viewport = False
        o.hide_select = False
        o.hide_set(False, view_layer=view_layer)
    active = objs[0]
    try:
        with context.temp_override(
            active_object=active,
            object=active,
            selected_objects=objs,
            selected_editable_objects=objs,
        ):
            result = bpy.ops.object.join()
    except Exception as exc:
        print(f"[FullDestruc] merge join failed: {exc}")
        result = {"CANCELLED"}
    if "FINISHED" not in result:
        for o, hv, hs in restore:
            if o.name in bpy.data.objects:
                o.hide_viewport, o.hide_select = hv, hs
        return None
    merged = active
    merged.name = new_name[:MAX_NAME_LEN]
    sync_socket_name(merged)
    if was_hidden:
        merged.hide_set(True, view_layer=view_layer)
    return merged


@dataclass
class MergeReport:
    merged: list[str] = field(default_factory=list)
    skipped_protected: int = 0


def merge_same_condition(
    context,
    objects: Sequence[bpy.types.Object],
    prefix: str = "",
    *,
    fallback_basename: bool = True,
) -> MergeReport:
    """Join meshes that share LOD + ID + VIS (then LOD+ID, LOD+VIS, then ``.###``)."""
    prefix = re.sub(r"\s+", "_", str(prefix or "").strip()) or "merged_group"
    report = MergeReport()
    pool = []
    for o in objects:
        if o is None or o.type != "MESH":
            continue
        if zone_shield.is_protected_object(o):
            report.skipped_protected += 1
            continue
        pool.append(o)
    names = [o.name for o in pool]

    def _objs(nlist):
        return [bpy.data.objects[n] for n in nlist if n in bpy.data.objects]

    handled: set[str] = set()
    both: dict[tuple, list[str]] = defaultdict(list)
    id_only: dict[tuple, list[str]] = defaultdict(list)
    vis_only: dict[tuple, list[str]] = defaultdict(list)
    for n in names:
        lod, ids, viss = merge_tokens(n)
        if not lod:
            continue
        if ids and viss:
            both[(lod, ids[0], viss[0])].append(n)
        elif ids:
            id_only[(lod, ids[0])].append(n)
        elif viss:
            vis_only[(lod, viss[0])].append(n)

    def _run(groups, fmt):
        for key, members in groups.items():
            members = [m for m in members if m not in handled]
            handled.update(members)
            obj = _join_group(context, _objs(members), fmt(*key))
            if obj is not None:
                handled.add(obj.name)
                report.merged.append(obj.name)

    _run(both, lambda lod, idt, vis: f"{prefix}_{idt}_VIS-{vis}_{lod}")
    _run(id_only, lambda lod, idt: f"{prefix}_{idt}_{lod}")
    _run(vis_only, lambda lod, vis: f"{prefix}_FDST_VIS-{vis}_{lod}")

    if not report.merged and fallback_basename:
        by_base: dict[str, list[str]] = defaultdict(list)
        for n in names:
            if n in bpy.data.objects:
                by_base[re.sub(r"(?:\.\d+)+$", "", n)].append(n)
        for base, members in by_base.items():
            obj = _join_group(context, _objs(members), base)
            if obj is not None:
                report.merged.append(obj.name)
    return report


# ---------------------------------------------------------------------------
# Scope + pipeline
# ---------------------------------------------------------------------------


def resolve_scope(context, scope: str) -> list[bpy.types.Object]:
    scope = str(scope or "OBJECT").upper()
    if scope == "COLLECTION":
        lc = getattr(context.view_layer, "active_layer_collection", None)
        col = lc.collection if lc is not None else getattr(context, "collection", None)
        objs = list(col.all_objects) if col is not None else []
    elif scope == "SMART":
        objs = []
        for col in bpy.data.collections:
            if re.search(r"LOD\d+", col.name, re.IGNORECASE) or "colliders" in col.name.lower():
                objs.extend(col.objects)
    else:
        objs = list(getattr(context, "selected_objects", []) or [])
    seen: set[str] = set()
    out = []
    for o in objs:
        if o is None or o.name in seen or zone_shield.is_protected_object(o):
            continue
        seen.add(o.name)
        out.append(o)
    return out


@dataclass
class ValidateReport:
    sockets_fixed: int = 0
    renamed: int = 0
    lod_set: int = 0
    deleted: int = 0
    cleaned: int = 0
    merged: list[str] = field(default_factory=list)
    trimmed: int = 0

    def lines(self) -> list[str]:
        out = []
        if self.sockets_fixed:
            out.append(f"Fix socket: {self.sockets_fixed}")
        if self.renamed:
            out.append(f"Name Base: {self.renamed}")
        if self.lod_set:
            out.append(f"LOD: {self.lod_set}")
        if self.deleted:
            out.append(f"Deleted faceless pieces: {self.deleted}")
        if self.cleaned:
            out.append(f"Clean .###: {self.cleaned}")
        if self.merged:
            out.append(f"Merge: {len(self.merged)}")
        if self.trimmed:
            out.append(f"Trimmed names over 63: {self.trimmed}")
        return out or ["Nothing to fix"]


def run_validate(context, objects: Sequence[bpy.types.Object], opts) -> ValidateReport:
    """FDST Validate Name in the fixed safe order (``opts`` = ``Scene.fdt_naming``)."""
    report = ValidateReport()
    objects = [o for o in objects if o is not None and o.name in bpy.data.objects]

    # 1) Sockets first — before any base rename can touch them.
    sockets = [o for o in objects if is_socket_object(o)]
    others = [o for o in objects if not is_socket_object(o)]
    if getattr(opts, "use_fix_socket", False) and sockets:
        book = NameBook()
        for obj in sorted(sockets, key=lambda o: o.name):
            cand = fix_socket_name(obj)
            if not cand:
                book.used.add(obj.name)
                continue
            cand = resolve_socket_collision(cand, book, obj)
            if book.claim(obj, cand):
                report.sockets_fixed += 1

    lod_choice = str(getattr(opts, "validate_lod", "0")) if getattr(opts, "use_lod_suffix", False) else "KEEP"
    if getattr(opts, "use_rename_base", False):
        report.renamed = rename_base(others, getattr(opts, "base_name", ""), lod_choice)
    if getattr(opts, "use_lod_suffix", False):
        report.lod_set = apply_lod_suffix(others, lod_choice)
    if getattr(opts, "use_delete_no_polygon", False):
        report.deleted = delete_empty_meshes(others)
        others = [o for o in others if _alive(o)]
    if getattr(opts, "use_clean_duplicate", False):
        report.cleaned = clean_numeric_suffixes(others)
    if getattr(opts, "use_merge", False):
        prefix = getattr(opts, "base_name", "") if getattr(opts, "use_rename_base", False) else getattr(opts, "merge_prefix", "")
        report.merged = merge_same_condition(context, others, prefix).merged

    alive = [o for o in objects if _alive(o)]
    alive += [bpy.data.objects[n] for n in report.merged if n in bpy.data.objects]
    report.trimmed = enforce_name_limit(alive)
    return report


def _alive(obj) -> bool:
    try:
        return obj is not None and obj.name in bpy.data.objects
    except ReferenceError:
        return False
