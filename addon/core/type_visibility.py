"""Object-type visibility filter (Phase 2) — ported from Red Panda ``RP_Toggle_ Object_Type``.

Shows/hides game-pipeline object categories in the viewport:

* **LOD** ``_LOD0``…``_LOD7`` (from the object name, else from its collection)
* **Collider** ``usage`` property / ``UCX_``/``UBX_``… prefix / ``colliders`` collection,
  split into Collision · Fire · View
* **Socket** / **OCC** empties and occluders
* **Light** ``BSP`` · ``PRT`` · ``PRTVOL`` · ``BOXVOL`` · ``VL``
* **Zone** every ``ID-<token>`` found in object names

Red Panda bug fixed here: the old toggle also flipped *layer-collection*
visibility, which is how the ``Originals_*`` folder kept popping back over the
model. This version only calls ``Object.hide_set`` on individual objects, skips
every protected vault object/collection, and remembers which objects it hid
(``fdt_tv_hidden``) so turning the filter off restores exactly those.
"""

from __future__ import annotations

import re
from typing import Iterable

import bpy

from . import zone_shield

HIDDEN_TAG = "fdt_tv_hidden"

_LOD_RE = re.compile(r"_LOD(\d)", re.IGNORECASE)
_COL_LOD_RE = re.compile(r"LOD(\d)", re.IGNORECASE)
_ID_RE = re.compile(r"(?:^|_)(?:FDST_)?ID-([^_.]+)", re.IGNORECASE)
_COLLIDER_PRIMS = ("ubx", "usp", "ucx", "ucs", "ucl", "utm")
_LIGHT_PREFIXES = (("prtvol", "light_prtvol"), ("boxvol", "light_boxvol"), ("bsp", "light_bsp"),
                   ("prt", "light_prt"), ("vl", "light_vl"))


def lod_level(obj) -> int | None:
    m = _LOD_RE.search(obj.name)
    if m:
        return int(m.group(1))
    if obj.type == "MESH":
        for col in obj.users_collection:
            m = _COL_LOD_RE.search(col.name)
            if m:
                return int(m.group(1))
    return None


def collider_kinds(obj) -> set[str]:
    """Return a subset of {"collision", "fire", "view"}; empty when not a collider."""
    if obj.type != "MESH" or _LOD_RE.search(obj.name):
        return set()
    usage = obj.get("usage") if "usage" in obj.keys() else None
    if usage is not None:
        val = str(usage).lower()
        kinds = set()
        if any(w in val for w in ("prop", "item", "building", "glass", "door", "ladder", "vehicle", "character")):
            kinds.add("collision")
        if "fire" in val:
            kinds.add("fire")
        if "view" in val:
            kinds.add("view")
        return kinds or {"collision"}
    if obj.name.lower().startswith(_COLLIDER_PRIMS):
        return {"collision"}
    if any("colliders" in c.name.lower() for c in obj.users_collection):
        return {"collision"}
    return set()


def zone_token(obj) -> str:
    m = _ID_RE.search(obj.name)
    return m.group(1) if m else ""


def scan_zones(objects: Iterable) -> list[str]:
    found: set[str] = set()
    for obj in objects:
        if zone_shield.is_protected_object(obj):
            continue
        tok = zone_token(obj)
        if tok:
            found.add(tok)
    return sorted(found, key=lambda t: (t.lower() != "base", t.lower()))


def sync_zone_items(settings, scene) -> None:
    """Make ``settings.zones`` match the ID tokens present in the scene (keeps states)."""
    tokens = scan_zones(scene.objects)
    states = {item.token: item.visible for item in settings.zones}
    settings.zones.clear()
    for tok in tokens:
        item = settings.zones.add()
        item.token = tok
        item.name = tok
        item.visible = states.get(tok, True)


def should_hide(obj, settings) -> bool | None:
    """True = hide, False = show, None = not controlled by any enabled category."""
    votes: list[bool] = []
    name = obj.name.lower()

    lod = lod_level(obj)
    if lod is not None and settings.use_lods and 0 <= lod <= 7:
        votes.append(not settings.lods[lod])

    kinds = collider_kinds(obj)
    if kinds and settings.use_colliders:
        shows = [getattr(settings, f"collider_{k}") for k in kinds]
        votes.append(not any(shows))

    if settings.use_other:
        if obj.type == "EMPTY" and name.startswith("socket"):
            votes.append(not settings.other_socket)
        elif name.startswith("occ"):
            votes.append(not settings.other_occ)

    if settings.use_light:
        for prefix, attr in _LIGHT_PREFIXES:
            if name.startswith(prefix):
                votes.append(not getattr(settings, attr))
                break

    if settings.use_zones:
        tok = zone_token(obj)
        if tok:
            item = settings.zones.get(tok)
            if item is not None:
                votes.append(not item.visible)

    if not votes:
        return None
    return any(votes)


def apply(context, settings) -> tuple[int, int]:
    """Apply the filter to the view layer. Returns (hidden, shown)."""
    view_layer = context.view_layer
    hidden = shown = 0
    for obj in view_layer.objects:
        if zone_shield.is_protected_object(obj):
            continue
        verdict = should_hide(obj, settings) if settings.enabled else None
        if verdict is None:
            # Not controlled (anymore): only undo what this filter hid itself.
            if obj.get(HIDDEN_TAG):
                obj.hide_set(False, view_layer=view_layer)
                del obj[HIDDEN_TAG]
                shown += 1
            continue
        try:
            currently = obj.hide_get(view_layer=view_layer)
        except RuntimeError:
            continue
        if verdict and not currently:
            obj.hide_set(True, view_layer=view_layer)
            obj[HIDDEN_TAG] = True
            hidden += 1
        elif not verdict and currently and obj.get(HIDDEN_TAG):
            obj.hide_set(False, view_layer=view_layer)
            del obj[HIDDEN_TAG]
            shown += 1
    return hidden, shown


def restore_all(context) -> int:
    """Unhide every object this filter hid (used when the master switch turns off)."""
    view_layer = context.view_layer
    count = 0
    for obj in view_layer.objects:
        if obj.get(HIDDEN_TAG):
            obj.hide_set(False, view_layer=view_layer)
            del obj[HIDDEN_TAG]
            count += 1
    return count
