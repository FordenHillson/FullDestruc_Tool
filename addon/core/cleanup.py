"""Cleanup tools (Phase 4) — ported from Red Panda ``Addon_CleanUp_and_validate``.

Zero UI code. Every function takes explicit objects so the N-Panel, Batch
pipeline and headless tests share one implementation.

Tools:
1. **Find Texture** — index the SVN folder *once* (case-insensitive file name →
   path) and relink missing image paths instantly. Red Panda walked the whole
   tree again for every missing file.
2. **Delete by Material** — 4 scopes: ``OBJECT`` / ``COLLECTION`` / ``SUFFIX`` /
   ``SCENE``. Deletes the faces and drops the now-unused slot.
3. **Replace Material** — optional ``.001`` matching, then merges slots that
   end up holding the same material.
4. **Fix Material Slots** — only touches meshes that really have a broken face
   index or an empty (``None``) slot; never appends extra slots and removes
   empty slots.

Plus the Enfusion-style cleanup checklist (unify UV names, dedupe ``.001``
materials, merge duplicate slots, strip vertex colors, weighted normal, strip
extra LOD tokens).

Blender 5.2 notes: ``Material.use_nodes`` is deprecated (always on) so we only
check ``node_tree``; material slots are rebuilt through ``mesh.materials`` and
``polygons.foreach_set`` instead of ``bpy.ops.object.material_slot_remove``
so nothing depends on the active object or the current mode.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Iterable, Sequence

import bmesh
import bpy

from . import zone_shield

SCOPE_ITEMS = (
    ("OBJECT", "Object", "Only the selected pieces"),
    ("COLLECTION", "Collection", "Every piece in the active collection (including sub-collections)"),
    ("SUFFIX", "Suffix", "Only pieces whose name ends with the given suffix (ignoring .001)"),
    ("SCENE", "Scene", "The whole scene"),
)

_NUM_SUFFIX_RE = re.compile(r"\.\d{3,}$")


# ---------------------------------------------------------------------------
# Scope resolution
# ---------------------------------------------------------------------------


def strip_numeric_suffix(name: str) -> str:
    """``bricks.001`` → ``bricks`` (repeated suffixes are removed too)."""
    text = str(name or "")
    while _NUM_SUFFIX_RE.search(text):
        text = _NUM_SUFFIX_RE.sub("", text)
    return text


def _active_collection(context) -> bpy.types.Collection | None:
    view_layer = getattr(context, "view_layer", None)
    lc = getattr(view_layer, "active_layer_collection", None) if view_layer else None
    if lc is not None:
        return lc.collection
    return getattr(context, "collection", None)


def resolve_scope_objects(
    context,
    scope: str,
    *,
    suffix: str = "",
    mesh_only: bool = True,
) -> list[bpy.types.Object]:
    """Return the objects a tool should touch for ``scope``.

    Protected vault objects (``fdt_protected``) are always excluded so a
    cleanup never edits the Apple Bite originals.
    """
    scope = str(scope or "OBJECT").upper()
    scene = context.scene
    if scope == "OBJECT":
        objs = list(getattr(context, "selected_objects", []) or [])
        active = getattr(context, "active_object", None)
        if not objs and active is not None:
            objs = [active]
    elif scope == "COLLECTION":
        col = _active_collection(context)
        objs = list(col.all_objects) if col is not None else []
    elif scope == "SUFFIX":
        key = str(suffix or "").strip().lower()
        if not key:
            return []
        objs = [o for o in scene.objects if strip_numeric_suffix(o.name).lower().endswith(key)]
    else:  # SCENE
        objs = list(scene.objects)

    seen: set[str] = set()
    out: list[bpy.types.Object] = []
    for obj in objs:
        if obj is None or obj.name in seen:
            continue
        if mesh_only and obj.type != "MESH":
            continue
        if zone_shield.is_protected_object(obj):
            continue
        seen.add(obj.name)
        out.append(obj)
    return out


def unique_meshes(objects: Iterable[bpy.types.Object]) -> list[tuple[bpy.types.Object, bpy.types.Mesh]]:
    """One (owner, mesh) pair per mesh datablock so shared meshes are edited once."""
    seen: set[int] = set()
    out = []
    for obj in objects:
        if obj is None or obj.type != "MESH" or obj.data is None:
            continue
        key = obj.data.as_pointer()
        if key in seen:
            continue
        seen.add(key)
        out.append((obj, obj.data))
    return out


# ---------------------------------------------------------------------------
# Material-slot primitives
# ---------------------------------------------------------------------------


def _face_indices(mesh: bpy.types.Mesh) -> list[int]:
    count = len(mesh.polygons)
    buf = [0] * count
    if count:
        mesh.polygons.foreach_get("material_index", buf)
    return buf


def rebuild_slots(mesh: bpy.types.Mesh, new_materials: Sequence, face_indices: Sequence[int]) -> None:
    """Replace the mesh slot list and face indices in one step (mode-independent)."""
    mesh.materials.clear()
    for mat in new_materials:
        mesh.materials.append(mat)
    if len(face_indices) == len(mesh.polygons) and face_indices:
        mesh.polygons.foreach_set("material_index", list(face_indices))
    mesh.update()


def materials_match(slot_mat, source_mat, match_numbered: bool = True) -> bool:
    if slot_mat is None or source_mat is None:
        return False
    if slot_mat == source_mat:
        return True
    if not match_numbered:
        return False
    return strip_numeric_suffix(slot_mat.name) == strip_numeric_suffix(source_mat.name)


def merge_duplicate_slots(mesh: bpy.types.Mesh) -> int:
    """Collapse slots that hold the same material; returns removed slot count."""
    mats = list(mesh.materials)
    if len(mats) <= 1:
        return 0
    first: dict[object, int] = {}
    new_mats = []
    remap: dict[int, int] = {}
    for i, mat in enumerate(mats):
        key = mat.name if mat is not None else None
        if key in first:
            remap[i] = first[key]
            continue
        first[key] = len(new_mats)
        remap[i] = len(new_mats)
        new_mats.append(mat)
    removed = len(mats) - len(new_mats)
    if removed == 0:
        return 0
    idx = [remap.get(i, 0) for i in _face_indices(mesh)]
    rebuild_slots(mesh, new_mats, idx)
    return removed


# ---------------------------------------------------------------------------
# 1. Find Texture (indexed once)
# ---------------------------------------------------------------------------


_TEXTURE_INDEX: dict[str, dict[str, str]] = {}


def build_texture_index(root: str, *, force: bool = False) -> dict[str, str]:
    """Walk ``root`` once and cache ``lower(file name) → absolute path``."""
    root_n = os.path.normcase(os.path.abspath(str(root or "")))
    if not force and root_n in _TEXTURE_INDEX:
        return _TEXTURE_INDEX[root_n]
    index: dict[str, str] = {}
    if os.path.isdir(root_n):
        for dirpath, _dirs, files in os.walk(root_n):
            for fname in files:
                index.setdefault(fname.lower(), os.path.join(dirpath, fname))
    _TEXTURE_INDEX[root_n] = index
    return index


def clear_texture_index() -> None:
    _TEXTURE_INDEX.clear()


def _iter_image_nodes(node_tree, visited: set[int]):
    if node_tree is None:
        return
    key = node_tree.as_pointer()
    if key in visited:
        return
    visited.add(key)
    for node in node_tree.nodes:
        if node.type == "TEX_IMAGE" and getattr(node, "image", None) is not None:
            yield node.image
        elif node.type == "GROUP" and getattr(node, "node_tree", None) is not None:
            yield from _iter_image_nodes(node.node_tree, visited)


def collect_images(materials: Iterable) -> list[bpy.types.Image]:
    seen: set[str] = set()
    out = []
    visited: set[int] = set()
    for mat in materials:
        if mat is None or getattr(mat, "node_tree", None) is None:
            continue
        for img in _iter_image_nodes(mat.node_tree, visited):
            if img.name not in seen:
                seen.add(img.name)
                out.append(img)
    return out


def collect_materials(objects: Iterable[bpy.types.Object]) -> list[bpy.types.Material]:
    seen: set[str] = set()
    out = []
    for obj in objects:
        for slot in getattr(obj, "material_slots", []):
            mat = slot.material
            if mat is not None and mat.name not in seen:
                seen.add(mat.name)
                out.append(mat)
    return out


@dataclass
class TextureReport:
    checked: int = 0
    relinked: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return f"Checked {self.checked} image(s) · relinked {len(self.relinked)} · still missing {len(self.missing)}"


def relink_missing_textures(materials: Iterable, root: str, *, reload: bool = True) -> TextureReport:
    """Relink every image whose file is missing using the cached SVN index."""
    report = TextureReport()
    index = build_texture_index(root)
    for img in collect_images(materials):
        if img.source not in {"FILE", "SEQUENCE", "TILED"} or not img.filepath:
            continue
        report.checked += 1
        current = bpy.path.abspath(img.filepath)
        if os.path.isfile(current):
            continue
        # bpy.path.basename understands Blender's "//" prefix; os.path.basename on
        # Windows reads "//dir/file.png" as a UNC share and returns "".
        fname = bpy.path.basename(img.filepath.replace("\\", "/"))
        found = index.get(fname.lower())
        if found:
            img.filepath = found
            if reload and not bpy.app.background:
                try:
                    img.reload()
                except Exception:
                    pass
            report.relinked.append(img.name)
        else:
            report.missing.append(fname)
    return report


# ---------------------------------------------------------------------------
# 2. Delete faces by material
# ---------------------------------------------------------------------------


def delete_faces_by_material(
    objects: Iterable[bpy.types.Object],
    material: bpy.types.Material,
    *,
    match_numbered: bool = False,
) -> tuple[int, int]:
    """Delete faces using ``material`` and drop its slots. Returns (faces, meshes)."""
    if material is None:
        return 0, 0
    total_faces = 0
    touched = 0
    for obj, mesh in unique_meshes(objects):
        if obj.mode == "EDIT":
            continue  # edit-mode mesh data is stale; caller should switch to Object Mode
        mats = list(mesh.materials)
        hit = {i for i, m in enumerate(mats) if materials_match(m, material, match_numbered)}
        if not hit:
            continue
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            doomed = [f for f in bm.faces if f.material_index in hit]
            if doomed:
                bmesh.ops.delete(bm, geom=doomed, context="FACES")
                bm.to_mesh(mesh)
            n_del = len(doomed)
        finally:
            bm.free()
        keep = [m for i, m in enumerate(mats) if i not in hit]
        remap: dict[int, int] = {}
        k = 0
        for i in range(len(mats)):
            if i in hit:
                continue
            remap[i] = k
            k += 1
        idx = [remap.get(i, 0) for i in _face_indices(mesh)]
        rebuild_slots(mesh, keep, idx)
        total_faces += n_del
        touched += 1
    return total_faces, touched


# ---------------------------------------------------------------------------
# 3. Replace material
# ---------------------------------------------------------------------------


def replace_material(
    objects: Iterable[bpy.types.Object],
    source: bpy.types.Material,
    target: bpy.types.Material,
    *,
    match_numbered: bool = True,
    merge_slots: bool = True,
) -> tuple[int, int]:
    """Swap ``source`` → ``target`` on every slot. Returns (slots, meshes)."""
    if source is None or target is None or source == target:
        return 0, 0
    slots = 0
    touched = 0
    for obj, mesh in unique_meshes(objects):
        changed = False
        for i, mat in enumerate(mesh.materials):
            if materials_match(mat, source, match_numbered):
                mesh.materials[i] = target
                slots += 1
                changed = True
        # Object-linked slots override mesh data; keep them consistent too.
        for slot in obj.material_slots:
            if slot.link == "OBJECT" and materials_match(slot.material, source, match_numbered):
                slot.material = target
                slots += 1
                changed = True
        if changed:
            touched += 1
            if merge_slots:
                merge_duplicate_slots(mesh)
    return slots, touched


# ---------------------------------------------------------------------------
# 4. Fix material slots
# ---------------------------------------------------------------------------


@dataclass
class SlotFixReport:
    meshes_fixed: int = 0
    faces_fixed: int = 0
    empty_slots_removed: int = 0
    skipped_clean: int = 0


def mesh_slot_problems(mesh: bpy.types.Mesh) -> tuple[int, int]:
    """Return (broken face count, empty slot count) without modifying anything."""
    mats = list(mesh.materials)
    n = len(mats)
    empty = sum(1 for m in mats if m is None)
    broken = 0
    for i in _face_indices(mesh):
        if n == 0:
            break
        if i < 0 or i >= n or mats[i] is None:
            broken += 1
    return broken, empty


def fix_material_slots(
    objects: Iterable[bpy.types.Object],
    fallback: bpy.types.Material | None = None,
) -> SlotFixReport:
    """Repair only meshes with broken face indices or ``None`` slots.

    Faces pointing at an empty/out-of-range slot move to ``fallback`` (added
    once if missing) or, without a fallback, to the first valid slot. Empty
    slots are removed. Clean meshes are left untouched.
    """
    report = SlotFixReport()
    for _obj, mesh in unique_meshes(objects):
        broken, empty = mesh_slot_problems(mesh)
        if broken == 0 and empty == 0:
            report.skipped_clean += 1
            continue
        mats = list(mesh.materials)
        new_mats = []
        remap: dict[int, int] = {}
        for i, mat in enumerate(mats):
            if mat is None:
                continue
            remap[i] = len(new_mats)
            new_mats.append(mat)
        fallback_idx = -1
        if broken:
            if fallback is not None:
                fallback_idx = next((j for j, m in enumerate(new_mats) if m == fallback), -1)
                if fallback_idx < 0:
                    new_mats.append(fallback)
                    fallback_idx = len(new_mats) - 1
            elif new_mats:
                fallback_idx = 0
            else:
                fallback_idx = 0
        idx = []
        for i in _face_indices(mesh):
            if i in remap:
                idx.append(remap[i])
            else:
                idx.append(max(0, fallback_idx))
        rebuild_slots(mesh, new_mats, idx)
        report.meshes_fixed += 1
        report.faces_fixed += broken
        report.empty_slots_removed += empty
    return report


# ---------------------------------------------------------------------------
# Enfusion-style cleanup checklist
# ---------------------------------------------------------------------------


def unify_uv_names(objects: Iterable[bpy.types.Object]) -> int:
    changed = 0
    for _obj, mesh in unique_meshes(objects):
        layers = list(mesh.uv_layers)
        # Two passes so ``UVMap1`` → ``UVMap0`` swaps never collide.
        for i, uv in enumerate(layers):
            if uv.name != f"UVMap{i}":
                uv.name = f"__fdt_tmp_uv_{i}"
        for i, uv in enumerate(layers):
            target = f"UVMap{i}"
            if uv.name != target:
                uv.name = target
                changed += 1
    return changed


def fix_duplicated_materials(objects: Iterable[bpy.types.Object]) -> int:
    """``bricks.001`` → ``bricks`` when the base material exists."""
    changed = 0
    for obj, mesh in unique_meshes(objects):
        for i, mat in enumerate(mesh.materials):
            if mat is None:
                continue
            base = strip_numeric_suffix(mat.name)
            if base == mat.name:
                continue
            base_mat = bpy.data.materials.get(base)
            if base_mat is not None:
                mesh.materials[i] = base_mat
                changed += 1
    return changed


def remove_vertex_colors(objects: Iterable[bpy.types.Object]) -> int:
    removed = 0
    for _obj, mesh in unique_meshes(objects):
        while len(mesh.color_attributes):
            mesh.color_attributes.remove(mesh.color_attributes[0])
            removed += 1
    return removed


def add_weighted_normal(objects: Iterable[bpy.types.Object]) -> int:
    added = 0
    for obj in objects:
        if obj.type != "MESH":
            continue
        if any(m.type == "WEIGHTED_NORMAL" for m in obj.modifiers):
            continue
        mod = obj.modifiers.new(name="WeightedNormal", type="WEIGHTED_NORMAL")
        mod.weight = 100
        mod.keep_sharp = True
        added += 1
    return added


def remove_extra_lods(name: str) -> str:
    """``Obj_LOD0_House_LOD1`` → ``Obj_House_LOD1`` (keeps only the last LOD token)."""
    lods = re.findall(r"LOD\d+", name)
    if len(lods) <= 1:
        return name
    out = name
    for lod in lods[:-1]:
        out = re.sub(lod + r"[^_]*(?=_|$)", "", out, count=1)
    out = re.sub(r"_+", "_", out).strip("_")
    return out


def remove_extra_lods_from_names(objects: Iterable[bpy.types.Object]) -> int:
    changed = 0
    for obj in objects:
        new = remove_extra_lods(obj.name)
        if new != obj.name:
            obj.name = new
            changed += 1
    return changed


def run_checklist(objects: Sequence[bpy.types.Object], opts) -> dict[str, int]:
    """Run every enabled checklist item; ``opts`` is ``Scene.fdt_cleanup``."""
    result: dict[str, int] = {}
    if getattr(opts, "unify_uv_sets", False):
        result["uv_renamed"] = unify_uv_names(objects)
    if getattr(opts, "remove_duplicated_materials", False):
        result["dup_materials"] = fix_duplicated_materials(objects)
    if getattr(opts, "merge_duplicate_slots", False):
        result["slots_merged"] = sum(merge_duplicate_slots(m) for _o, m in unique_meshes(objects))
    if getattr(opts, "remove_vertex_color", False):
        result["vcol_removed"] = remove_vertex_colors(objects)
    if getattr(opts, "add_weighted_normal", False):
        result["weighted_normal"] = add_weighted_normal(objects)
    if getattr(opts, "remove_extra_lods", False):
        result["lod_names"] = remove_extra_lods_from_names(objects)
    return result
