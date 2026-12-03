"""Fracture tool — Voronoi cutters + roughness preview (Step 1) and bake (Step 2).

Ported from Red Panda ``RP_Extension/RP_Fracture`` (``Fracture_Ops.py`` +
``fracture_envelope_utils.py``). Logic only, no UI.

Workflow
--------
* **Step 1 — Generate** (:func:`generate`): every selected mesh gets its transforms
  applied, then is cut into Voronoi cells (Blender's *Cell Fracture* extension when
  installed, else FullDestruc's built-in Voronoi builder). Each cell gets the
  ``GeoNode_Roughness`` preview modifier and a ``RP_Target_Boolean`` ∩ original. The
  original moves to the hidden ``RP_Original Part`` collection as ``<name>_Original``.
* **Step 2 — Apply** (:func:`apply`): bakes the modifier stack, re-asserts the inner
  material from the ``RP_Is_Inner`` face attribute, fills/heals cut faces, UV-unwraps
  them at the target texel density, separates loose parts and removes tiny debris.
* **Cancel** (:func:`cancel`): deletes all cells and restores the originals.

Object / collection / modifier names are kept identical to Red Panda on purpose, so
a scene fractured with Red Panda can be applied or cancelled from FullDestruc and vice
versa. Protected vault objects (``zone_shield``) are never fractured, applied or moved.

Damage presets
--------------
Presets are JSON files in the **same folder Red Panda uses**
(``~/Documents/RP_Addon_UserProfile/Setting/Fracture_Noise_Preset`` with the same
fallback chain, minus ``RP_User_Memory``). The folder is shared, so every preset saved
in Red Panda shows up in FullDestruc and vice versa — no import step is needed.

Cell Fracture on Blender 5.2
----------------------------
Cell Fracture is no longer bundled: it is the extension
``bl_ext.blender_org.cell_fracture`` (extensions.blender.org). :func:`ensure_cell_fracture`
enables it when it is installed (legacy names are tried too). When it is missing, the
``AUTO`` method falls back to :func:`fracture_seeds.build_voronoi_cells`; the
``CELL_FRACTURE`` method reports a clear error instead.
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import string
from dataclasses import dataclass, field

import bmesh
import bpy
import mathutils
from mathutils import Vector

from . import fracture_geonodes, fracture_seeds, zone_shield

# ---------------------------------------------------------------------------
# Names (shared with Red Panda for scene compatibility)
# ---------------------------------------------------------------------------

FRACTURE_COLLECTION = "RP_Fracture Part"
ORIGINAL_COLLECTION = "RP_Original Part"
SUB_ORIGINAL_COLLECTION = "Fracture Original Part"
PREVIEW_COLLECTION = "RP_Preview Part"
ENVELOPE_COLLECTION = "RP_Fracture Envelope"
FINAL_ZONE_COLLECTION = "Final Zone"

MOD_GEONODE = "GeoNode_Roughness"
MOD_GEONODE_NOBOOL = "GeoNode_Roughness_NoBool"
MOD_TARGET_BOOL = "RP_Target_Boolean"
MOD_SHELL = "RP_Shell_Offset"
MOD_LATTICE = "RP_Cell_Lattice"
MOD_SEED_PARTICLES = "RP_Fracture_Source"
MANUAL_POINTS_PREFIX = "RP_Manual_Points"
LAST_INNER_MAT_KEY = "rp_last_inner_material_name"

CELL_FRACTURE_MODULES = ("bl_ext.blender_org.cell_fracture", "cell_fracture", "object_fracture_cell")

METHOD_ITEMS = (
    ("AUTO", "Auto", "Use Cell Fracture if installed, otherwise FullDestruc's built-in Voronoi cutter"),
    ("CELL_FRACTURE", "Cell Fracture", "Force the Cell Fracture extension (errors if not installed)"),
    ("BUILTIN", "Built-in", "Use FullDestruc's built-in Voronoi cutter (no Cell Fracture needed)"),
)

DAMAGE_PRESET_FIELDS = (
    "pieces",
    "fracture_layers",
    "solver",
    "separate_loose",
    "remove_debris",
    "debris_threshold",
    "uv_unwrap_step2",
    "uv_unwrap_method",
    "target_tpm",
    "cell_margin",
    "fracture_seed_mode",
    "shell_offset",
    "use_chipped_edge",
    "swell_amount",
    "noise_scale",
    "noise_amplitude",
    "voxel_amount",
    "merge_distance",
    "target_scale",
    "global_scale",
    "apply_target",
)

# Values restored by "Reset to Default" (Red Panda RP_OT_reset_advanced_settings)
ADVANCED_DEFAULTS = {
    "swell_amount": 0.0,
    "noise_scale": 1.0,
    "noise_amplitude": 1.0,
    "shell_offset": 0.01,
    "voxel_amount": 30,
    "merge_distance": 0.3,
    "cutter_scale": 1.05,
    "target_scale": 0.0,
    "global_scale": 1.0,
    "use_chipped_edge": True,
}

PRESET_NONE = "__NONE__"


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _rand_id(k: int = 4) -> str:
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=k))


def get_base_name(name: str) -> str:
    if "_Cell_" in name:
        return name.split("_Cell_")[0]
    if "_cell" in name:
        return name.rsplit("_cell", 1)[0]
    return name


def _ensure_object_mode(context) -> None:
    if context.mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except RuntimeError:
            pass


def _select_only(context, objs, active=None) -> None:
    for o in context.view_layer.objects:
        if o.select_get():
            o.select_set(False)
    for o in objs:
        try:
            o.select_set(True)
        except RuntimeError:
            pass
    if active is not None:
        context.view_layer.objects.active = active
    elif objs:
        context.view_layer.objects.active = objs[0]


def _apply_modifier(context, obj, mod_name: str) -> bool:
    try:
        with context.temp_override(object=obj, active_object=obj, selected_objects=[obj],
                                   selected_editable_objects=[obj]):
            bpy.ops.object.modifier_apply(modifier=mod_name)
        return True
    except RuntimeError as exc:
        print(f"[FDT Fracture] apply {mod_name} on {obj.name} failed: {exc}")
        return False


def _hide_layer_collection(layer_collection, name: str) -> bool:
    if layer_collection.collection.name == name:
        layer_collection.hide_viewport = True
        return True
    return any(_hide_layer_collection(child, name) for child in layer_collection.children)


def _ensure_collection(context, name: str, parent=None, color: str | None = None):
    coll = bpy.data.collections.get(name)
    if coll is None:
        coll = bpy.data.collections.new(name)
        (parent or context.scene.collection).children.link(coll)
    if color:
        coll.color_tag = color
    return coll


def is_fracture_cell(obj) -> bool:
    return bool(obj and obj.type == "MESH" and (obj.modifiers.get(MOD_GEONODE) or obj.modifiers.get(MOD_TARGET_BOOL)))


def _is_fracture_obj(obj) -> bool:
    if obj.modifiers.get(MOD_GEONODE) or obj.modifiers.get(MOD_GEONODE_NOBOOL):
        return True
    return any(c.name in (FRACTURE_COLLECTION, FINAL_ZONE_COLLECTION) for c in obj.users_collection)


# ---------------------------------------------------------------------------
# Damage presets (shared folder with Red Panda)
# ---------------------------------------------------------------------------


def sanitize_preset_name(name: str) -> str:
    name = (name or "").strip()
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:80]


def _preset_dir_candidates() -> list[str]:
    home = os.path.expanduser("~")
    tail = ("RP_Addon_UserProfile", "Setting", "Fracture_Noise_Preset")
    candidates = []
    docs = os.path.join(home, "Documents")
    if os.path.isdir(docs):
        candidates.append(os.path.join(docs, *tail))
    candidates.append(os.path.join(home, *tail))
    try:
        candidates.append(os.path.join(bpy.utils.user_resource("CONFIG"), *tail))
    except Exception:
        pass
    addon_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidates.append(os.path.join(addon_root, "UserProfile", "Fracture_Noise_Preset"))
    return candidates


def get_damage_preset_dir() -> str:
    """First writable folder of the Red Panda chain (Documents → home → CONFIG → add-on)."""
    candidates = _preset_dir_candidates()
    for path in candidates:
        try:
            os.makedirs(path, exist_ok=True)
            test_path = os.path.join(path, "._rp_write_test")
            with open(test_path, "w", encoding="utf-8") as handle:
                handle.write("ok")
            os.remove(test_path)
            return path
        except Exception:
            continue
    fallback = candidates[0]
    os.makedirs(fallback, exist_ok=True)
    return fallback


def damage_preset_path(name: str) -> str | None:
    safe = sanitize_preset_name(name)
    if not safe:
        return None
    return os.path.join(get_damage_preset_dir(), f"{safe}.json")


def list_damage_presets() -> list[str]:
    try:
        preset_dir = get_damage_preset_dir()
        if not os.path.isdir(preset_dir):
            return []
        return [
            os.path.splitext(f)[0]
            for f in sorted(os.listdir(preset_dir), key=str.lower)
            if f.lower().endswith(".json")
        ]
    except Exception:
        return []


def collect_damage_preset(settings) -> dict:
    data = {f: getattr(settings, f) for f in DAMAGE_PRESET_FIELDS}
    data["inner_material"] = settings.inner_material.name if settings.inner_material else ""
    return data


def apply_damage_preset(settings, data: dict) -> None:
    for f in DAMAGE_PRESET_FIELDS:
        if f in data and hasattr(settings, f):
            try:
                setattr(settings, f, data[f])
            except Exception:
                pass
    mat_name = data.get("inner_material", "")
    settings.inner_material = bpy.data.materials.get(mat_name) if mat_name else None


def save_damage_preset(settings, name: str) -> tuple[bool, str]:
    preset_name = sanitize_preset_name(name)
    if not preset_name:
        return False, "Please enter a preset name"
    path = damage_preset_path(preset_name)
    try:
        data = collect_damage_preset(settings)
        data["preset_name"] = preset_name
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
    except Exception as exc:
        return False, f"Could not save preset: {exc}"
    settings.damage_preset_name = preset_name
    return True, preset_name


def load_damage_preset_from_name(settings, preset_name: str) -> tuple[bool, str]:
    if not preset_name or preset_name == PRESET_NONE:
        return False, "No preset selected"
    path = damage_preset_path(preset_name)
    if not path or not os.path.exists(path):
        return False, f"Preset not found: {preset_name}"
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        apply_damage_preset(settings, data)
    except Exception as exc:
        return False, f"Could not load preset: {exc}"
    settings.damage_preset_name = data.get("preset_name", preset_name)
    return True, preset_name


def delete_damage_preset(preset_name: str) -> tuple[bool, str]:
    if not preset_name or preset_name == PRESET_NONE:
        return False, "No preset selected"
    path = damage_preset_path(preset_name)
    if not path or not os.path.exists(path):
        return False, f"Preset not found: {preset_name}"
    try:
        os.remove(path)
    except Exception as exc:
        return False, f"Could not delete preset: {exc}"
    return True, preset_name


def reset_advanced_settings(settings) -> None:
    for key, value in ADVANCED_DEFAULTS.items():
        setattr(settings, key, value)


# ---------------------------------------------------------------------------
# Live property updates (called from props_fracture update callbacks)
# ---------------------------------------------------------------------------


def update_shell_offset(settings) -> None:
    thickness = max(0.0, settings.shell_offset)
    for obj in bpy.data.objects:
        if obj.type != "MESH" or zone_shield.is_protected_object(obj):
            continue
        mod = obj.modifiers.get(MOD_SHELL)
        if mod:
            mod.thickness = thickness
            mod.offset = 1.0


def update_inner_material(settings) -> None:
    """Swap the inner material on every fracture cell + inside the roughness groups."""
    mat = settings.inner_material
    old_name = settings.get(LAST_INNER_MAT_KEY, "")
    old_mat = bpy.data.materials.get(old_name) if old_name else None

    fracture_geonodes.sync_inner_material(settings)

    for obj in bpy.data.objects:
        if obj.type != "MESH" or zone_shield.is_protected_object(obj):
            continue
        if _is_fracture_obj(obj) and mat is not None:
            if mat not in list(obj.data.materials):
                obj.data.materials.append(mat)
            if old_mat is not None and old_mat != mat:
                for slot in obj.material_slots:
                    if slot.material == old_mat:
                        slot.material = mat
        for mod in obj.modifiers:
            if mod.type != "NODES" or mod.name not in (MOD_GEONODE, MOD_GEONODE_NOBOOL):
                continue
            if fracture_geonodes.set_modifier_input(mod, "Inner Material", mat):
                obj.update_tag()
    # No depsgraph/view-layer update here: forcing it inside an update callback can
    # crash EEVEE while it compiles heavy shaders (Red Panda note).
    settings[LAST_INNER_MAT_KEY] = mat.name if mat else ""


def update_solver(settings) -> None:
    fracture_geonodes.sync_solver(settings)
    coll = bpy.data.collections.get(FRACTURE_COLLECTION)
    if coll is None:
        return
    for obj in coll.objects:
        if obj.type != "MESH":
            continue
        for name in (MOD_TARGET_BOOL, "Boolean"):
            mod = obj.modifiers.get(name)
            if mod and mod.type == "BOOLEAN":
                fracture_geonodes.apply_solver(mod, settings.solver)


def update_manual_points(settings, context=None) -> None:
    """Red Panda manual-point visualiser (only affects scenes that already have one)."""
    viz = bpy.data.node_groups.get("RP_Point_Visualizer")
    if viz is not None:
        for node in viz.nodes:
            if node.bl_idname == "GeometryNodeMeshIcoSphere" and "Radius" in node.inputs:
                node.inputs["Radius"].default_value = settings.manual_point_size
    mat = bpy.data.materials.get("RP_Point_Material")
    if mat is not None:
        mat.diffuse_color = settings.manual_point_color
        if mat.node_tree is not None:
            bsdf = mat.node_tree.nodes.get("Principled BSDF")
            base = bsdf.inputs.get("Base Color") if bsdf else None
            if base is not None:
                base.default_value = settings.manual_point_color
    for obj in bpy.data.objects:
        if obj.modifiers.get("RP_Point_Visualizer"):
            obj.update_tag(refresh={"OBJECT", "DATA"})


# ---------------------------------------------------------------------------
# Cell Fracture availability (Blender 5.2: extension, not bundled)
# ---------------------------------------------------------------------------


def cell_fracture_available() -> bool:
    return hasattr(bpy.types, "OBJECT_OT_add_fracture_cell_objects")


def ensure_cell_fracture() -> tuple[bool, str]:
    """Enable Cell Fracture if installed. Returns ``(ok, module_or_message)``."""
    if cell_fracture_available():
        return True, "already enabled"
    import importlib.util

    for module_name in CELL_FRACTURE_MODULES:
        try:
            if importlib.util.find_spec(module_name) is None:
                continue  # not installed: skip quietly (addon_enable would print a traceback)
        except (ImportError, ValueError):
            continue
        try:
            bpy.ops.preferences.addon_enable(module=module_name)
        except Exception:
            continue
        if cell_fracture_available():
            return True, module_name
    return False, ("Cell Fracture extension not found — install it from Edit > Preferences > Get Extensions "
                   "(search 'Cell Fracture') or switch Method to Built-in")


# ---------------------------------------------------------------------------
# Envelope shell (Red Panda fracture_envelope_utils)
# ---------------------------------------------------------------------------


def _bounds_world_center(obj) -> Vector:
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    return sum(corners, Vector()) / 8.0


def parent_object_keep_world(child, parent) -> None:
    if not child or not parent:
        return
    world = child.matrix_world.copy()
    child.parent = parent
    child.matrix_world = world


def build_fracture_envelope_object(context, source_obj, octree_depth: int = 6, offset_factor: float = 1.75):
    """Watertight envelope around ``source_obj``: Remesh SHARP → Solidify out → Remesh VOXEL."""
    source_world = source_obj.matrix_world.copy()
    env_obj = bpy.data.objects.new("RP_Fracture_Envelope_Temp", source_obj.data.copy())
    env_obj.matrix_world = source_world
    context.scene.collection.objects.link(env_obj)

    diag = max(source_obj.dimensions.length, 1e-4)
    depth = max(4, min(8, int(octree_depth)))
    voxel_size = diag / (2 ** depth)
    offset_dist = max(voxel_size * 0.5, voxel_size * float(offset_factor))

    remesh_sharp = env_obj.modifiers.new("RP_Env_RemeshSharp", "REMESH")
    remesh_sharp.mode = "SHARP"
    remesh_sharp.octree_depth = depth
    solidify = env_obj.modifiers.new("RP_Env_Offset", "SOLIDIFY")
    solidify.thickness = offset_dist
    solidify.offset = 1.0
    remesh_voxel = env_obj.modifiers.new("RP_Env_RemeshVoxel", "REMESH")
    remesh_voxel.mode = "VOXEL"
    remesh_voxel.voxel_size = voxel_size

    depsgraph = context.evaluated_depsgraph_get()
    baked = bpy.data.meshes.new_from_object(env_obj.evaluated_get(depsgraph))
    old_mesh = env_obj.data
    env_obj.data = baked
    if old_mesh and old_mesh.users == 0:
        bpy.data.meshes.remove(old_mesh)
    env_obj.modifiers.clear()

    env_obj.matrix_world = source_world
    env_obj.matrix_world.translation += _bounds_world_center(source_obj) - _bounds_world_center(env_obj)

    if len(baked.vertices) < 4:
        remove_fracture_envelope_object(env_obj)
        raise ValueError("Envelope remesh produced an empty mesh — increase Octree depth or check the original shape")
    return env_obj


def prepare_fracture_envelope_for_cell_fracture(env_obj) -> None:
    if not env_obj:
        return
    env_obj.hide_viewport = False
    env_obj.hide_render = False
    try:
        env_obj.hide_set(False)
    except Exception:
        pass


def finalize_fracture_envelope_object(context, env_obj, source_name: str, source_obj):
    if not env_obj:
        return env_obj
    base = bpy.path.clean_name(source_name).replace("_Original", "")
    if not env_obj.name.endswith("_Fracture_Envelope"):
        env_obj.name = f"{base}_Fracture_Envelope"
    env_obj.data.name = env_obj.name
    env_obj.hide_viewport = True
    env_obj.hide_render = True
    env_obj.display_type = "WIRE"
    coll = bpy.data.collections.get(ENVELOPE_COLLECTION)
    if coll is None:
        coll = bpy.data.collections.new(ENVELOPE_COLLECTION)
        context.scene.collection.children.link(coll)
        coll.hide_viewport = True
        coll.hide_render = True
    if env_obj.name not in coll.objects:
        coll.objects.link(env_obj)
    for user_coll in list(env_obj.users_collection):
        if user_coll != coll:
            user_coll.objects.unlink(env_obj)
    parent_object_keep_world(env_obj, source_obj)
    return env_obj


def remove_fracture_envelope_object(env_obj) -> None:
    if not env_obj:
        return
    mesh = env_obj.data
    try:
        bpy.data.objects.remove(env_obj, do_unlink=True)
    except ReferenceError:
        return
    if mesh and mesh.users == 0:
        bpy.data.meshes.remove(mesh)


# ---------------------------------------------------------------------------
# Step 1 — Generate
# ---------------------------------------------------------------------------


@dataclass
class FractureReport:
    cells: int = 0
    targets: int = 0
    applied_transforms: int = 0
    method: str = ""
    warnings: list = field(default_factory=list)
    errors: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.cells > 0 and not self.errors


def has_unapplied_transform(obj, eps: float = 1e-6) -> bool:
    if not obj or obj.type != "MESH":
        return False
    m = obj.matrix_basis
    return any(abs(m[r][c] - (1.0 if r == c else 0.0)) > eps for r in range(4) for c in range(4))


def apply_transforms_and_center_origin(context, obj) -> bool:
    if not has_unapplied_transform(obj):
        return False
    with context.temp_override(object=obj, active_object=obj, selected_objects=[obj],
                               selected_editable_objects=[obj]):
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True, properties=True)
        bpy.ops.object.origin_set(type="ORIGIN_GEOMETRY", center="MEDIAN")
    return True


def _configure_boolean_mod(mod, target_obj, settings) -> None:
    mod.operation = "INTERSECT"
    mod.object = target_obj
    mod.show_viewport = True
    mod.show_in_editmode = True
    fracture_geonodes.apply_solver(mod, settings.solver)
    if hasattr(mod, "use_hole_tolerant"):
        mod.use_hole_tolerant = True
    if hasattr(mod, "material_mode"):
        mod.material_mode = "TRANSFER"


def _strip_boolean_modifiers(obj) -> None:
    for mod in list(obj.modifiers):
        if mod.type == "BOOLEAN":
            obj.modifiers.remove(mod)


def setup_cell_modifiers(p_obj, geo_group, settings, target_obj) -> None:
    """Preview stack top→bottom: ``GeoNode_Roughness`` → ``RP_Target_Boolean`` ∩ original."""
    _strip_boolean_modifiers(p_obj)
    old_solid = p_obj.modifiers.get(MOD_SHELL)
    if old_solid:
        p_obj.modifiers.remove(old_solid)

    geo_mod = p_obj.modifiers.get(MOD_GEONODE) or p_obj.modifiers.new(MOD_GEONODE, "NODES")
    geo_mod.show_in_editmode = True
    geo_mod.node_group = geo_group
    if settings.inner_material is not None:
        fracture_geonodes.set_modifier_input(geo_mod, "Inner Material", settings.inner_material)
        if settings.inner_material not in list(p_obj.data.materials):
            p_obj.data.materials.append(settings.inner_material)
    if target_obj is not None:
        fracture_geonodes.set_modifier_input(geo_mod, "Target Object", target_obj)
    geo_mod.show_viewport = True

    target_bool = p_obj.modifiers.get(MOD_TARGET_BOOL) or p_obj.modifiers.new(MOD_TARGET_BOOL, "BOOLEAN")
    _configure_boolean_mod(target_bool, target_obj, settings)

    for idx, name in enumerate((MOD_GEONODE, MOD_TARGET_BOOL)):
        cur = p_obj.modifiers.find(name)
        if cur >= 0 and cur != idx:
            p_obj.modifiers.move(cur, idx)


def _expand_bbox_with_loose_verts(obj, factor: float):
    """Cell Fracture bounds = mesh bbox; add 8 loose verts so cutters overshoot the model."""
    clean = obj.data.copy()
    bbox = [Vector(v) for v in obj.bound_box]
    center = sum(bbox, Vector()) / 8.0
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    for v in bbox:
        bm.verts.new(center + (v - center) * factor)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    return clean


def _restore_mesh(obj, clean_mesh) -> None:
    old = obj.data
    obj.data = clean_mesh
    if old.users == 0:
        bpy.data.meshes.remove(old)


def _setup_cell_fracture_seeds(context, obj, settings):
    """Cell Fracture seed source. Returns ``(source, particle_mod, temp_points_obj)``."""
    mode = getattr(settings, "fracture_seed_mode", "CLASSIC")
    if mode == "CLASSIC" and settings.fracture_layers <= 1:
        mod = obj.modifiers.new(name=MOD_SEED_PARTICLES, type="PARTICLE_SYSTEM")
        ps = obj.particle_systems[-1]
        ps.settings.count = settings.pieces
        ps.seed = random.randint(0, 10000)
        ps.settings.frame_start = 1
        ps.settings.frame_end = 1
        ps.settings.emit_from = "VOLUME"
        ps.settings.distribution = "RAND"
        return {"PARTICLE_OWN"}, mod, None

    if mode == "CLASSIC":
        verts = fracture_seeds.build_classic_bvh_seeds(obj, settings.pieces, settings.fracture_layers)
    else:
        verts = fracture_seeds.build_occupancy_fracture_seeds(
            obj, settings.pieces, settings.fracture_layers, cell_margin=settings.cell_margin)
    mesh = bpy.data.meshes.new("Temp_Points_Mesh")
    mesh.from_pydata(verts, [], [])
    temp_obj = bpy.data.objects.new("Temp_Points", mesh)
    context.scene.collection.objects.link(temp_obj)
    temp_obj.parent = obj  # verts are parent-local → identity local transform
    return {"VERT_CHILD"}, None, temp_obj


def _cleanup_seed_temps(obj, mod, temp_obj) -> None:
    if mod is not None:
        try:
            settings_block = obj.particle_systems[-1].settings if obj.particle_systems else None
            obj.modifiers.remove(mod)
            if settings_block is not None and settings_block.users == 0:
                bpy.data.particles.remove(settings_block)
        except Exception:
            pass
    if temp_obj is not None:
        mesh = temp_obj.data
        try:
            bpy.data.objects.remove(temp_obj, do_unlink=True)
        except ReferenceError:
            pass
        if mesh is not None and mesh.users == 0:
            bpy.data.meshes.remove(mesh)


def _run_cell_fracture(context, obj, settings, mat_index: int):
    source, mod, temp_obj = _setup_cell_fracture_seeds(context, obj, settings)
    _select_only(context, [obj], obj)
    context.view_layer.update()
    try:
        bpy.ops.object.add_fracture_cell_objects(
            source=source,
            source_limit=settings.pieces,
            use_interior_vgroup=True,
            material_index=mat_index,
            margin=max(0.0, settings.cell_margin),
            use_remove_original=False,
            collection_name=FRACTURE_COLLECTION,
            use_debug_bool=True,
        )
    finally:
        _cleanup_seed_temps(obj, mod, temp_obj)


def _run_builtin_voronoi(context, obj, settings, mat_index: int, frac_coll) -> int:
    """FullDestruc fallback: same cell layout idea as Cell Fracture, no extension needed."""
    mw = obj.matrix_world
    seeds_local = fracture_seeds.build_fracture_seeds(obj, settings)
    seeds_world = [mw @ Vector(s) for s in seeds_local]
    bounds_world = [mw @ v.co for v in obj.data.vertices]
    cells = fracture_seeds.build_voronoi_cells(bounds_world, seeds_world, margin=max(0.0, settings.cell_margin))
    made = 0
    for center, points in cells:
        bm = bmesh.new()
        for co in points:
            bm.verts.new(co)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)
        try:
            bmesh.ops.convex_hull(bm, input=bm.verts)
        except RuntimeError:
            bm.free()
            continue
        loose = [v for v in bm.verts if not v.link_faces]
        if loose:
            bmesh.ops.delete(bm, geom=loose, context="VERTS")
        if not bm.faces:
            bm.free()
            continue
        bm.normal_update()
        try:
            bmesh.ops.dissolve_limit(bm, verts=bm.verts, edges=bm.edges, angle_limit=0.001)
        except RuntimeError:
            pass
        if mat_index:
            for f in bm.faces:
                f.material_index = mat_index
        mesh = bpy.data.meshes.new(f"{obj.name}_cell")
        bm.to_mesh(mesh)
        bm.free()
        cell = bpy.data.objects.new(f"{obj.name}_cell", mesh)
        frac_coll.objects.link(cell)
        cell.location = center
        made += 1
    return made


def _move_original_to_hidden(context, obj) -> None:
    is_sub = any(c.name == FRACTURE_COLLECTION for c in obj.users_collection)
    orig_coll = _ensure_collection(context, ORIGINAL_COLLECTION, color="COLOR_05")
    orig_coll.hide_viewport = True
    orig_coll.hide_render = True
    _hide_layer_collection(context.view_layer.layer_collection, ORIGINAL_COLLECTION)
    target_coll = orig_coll
    if is_sub:
        sub = bpy.data.collections.get(SUB_ORIGINAL_COLLECTION)
        if sub is None:
            sub = bpy.data.collections.new(SUB_ORIGINAL_COLLECTION)
            orig_coll.children.link(sub)
        sub.color_tag = "COLOR_05"
        sub.hide_viewport = True
        sub.hide_render = True
        _hide_layer_collection(context.view_layer.layer_collection, SUB_ORIGINAL_COLLECTION)
        target_coll = sub
    if obj.name not in target_coll.objects:
        target_coll.objects.link(obj)
    for coll in list(obj.users_collection):
        if coll != target_coll:
            coll.objects.unlink(obj)
    if not obj.name.endswith("_Original"):
        obj.name = f"{obj.name}_Original"


def _inner_material_index(obj, settings) -> int:
    mat = settings.inner_material
    if mat is None:
        return 0
    settings[LAST_INNER_MAT_KEY] = mat.name
    for i, slot in enumerate(obj.material_slots):
        if slot.material == mat:
            return i
    obj.data.materials.append(mat)
    return len(obj.material_slots) - 1


def resolve_method(method: str) -> tuple[str, str]:
    """Return ``(effective_method, error)``; effective is ``CELL_FRACTURE`` or ``BUILTIN``."""
    if method == "BUILTIN":
        return "BUILTIN", ""
    ok, msg = ensure_cell_fracture()
    if ok:
        return "CELL_FRACTURE", ""
    if method == "CELL_FRACTURE":
        return "", msg
    return "BUILTIN", ""


def generate(context, settings, targets=None, method: str | None = None) -> FractureReport:
    """Step 1: cut ``targets`` (default: selected meshes) into preview cells."""
    rep = FractureReport()
    _ensure_object_mode(context)
    if settings.point_mode != "AUTO":
        settings.point_mode = "AUTO"
    context.view_layer.update()

    # Auto-apply selected cells still in preview state (Red Panda behaviour)
    pending = [o for o in context.selected_objects if is_fracture_cell(o) and not zone_shield.is_protected_object(o)]
    if pending:
        try:
            apply(context, settings, pending)
            context.view_layer.update()
        except Exception as exc:
            rep.warnings.append(f"Auto-apply failed: {exc}")

    if targets is None:
        targets = [o for o in context.selected_objects if o.type == "MESH"]
    skipped = [o for o in targets if zone_shield.is_protected_object(o)]
    targets = [o for o in targets if o.type == "MESH" and not zone_shield.is_protected_object(o)]
    if skipped:
        rep.warnings.append(f"Skipped {len(skipped)} piece(s) in the protected source folder")
    if not targets:
        rep.errors.append("Select at least 1 mesh")
        return rep

    effective, err = resolve_method(method or getattr(settings, "fracture_method", "AUTO"))
    if err:
        rep.errors.append(err)
        return rep
    rep.method = effective

    for target in targets:
        if apply_transforms_and_center_origin(context, target):
            rep.applied_transforms += 1

    frac_coll = _ensure_collection(context, FRACTURE_COLLECTION, color="COLOR_01")
    geo_group = fracture_geonodes.create_roughness_geonode(settings, include_boolean=False)
    new_cells: list[tuple[bpy.types.Object, bpy.types.Object]] = []

    for obj in targets:
        before = set(frac_coll.objects)
        mat_index = _inner_material_index(obj, settings)

        if settings.pieces == 1:
            cell = bpy.data.objects.new(f"{obj.name}_cell", obj.data.copy())
            frac_coll.objects.link(cell)
            cell.matrix_world = obj.matrix_world.copy()
        else:
            clean_mesh = _expand_bbox_with_loose_verts(obj, getattr(settings, "cutter_scale", 1.05))
            try:
                if effective == "CELL_FRACTURE":
                    _run_cell_fracture(context, obj, settings, mat_index)
                else:
                    _run_builtin_voronoi(context, obj, settings, mat_index, frac_coll)
            except Exception as exc:
                rep.errors.append(f"Fracture of {obj.name} failed: {exc}")
                _restore_mesh(obj, clean_mesh)
                continue
            _restore_mesh(obj, clean_mesh)

        made = [o for o in frac_coll.objects if o not in before and o.type == "MESH"]
        if not made:
            rep.warnings.append(f"No cell was created for {obj.name}")

        if "rp_old_display_type" in obj:
            obj.display_type = obj.get("rp_old_display_type", "TEXTURED")
            del obj["rp_old_display_type"]

        _move_original_to_hidden(context, obj)
        new_cells.extend((cell, obj) for cell in made)
        rep.targets += 1

    for p_obj, orig in new_cells:
        shell_base = get_base_name(orig.name).replace("_Original", "")
        p_obj.name = f"{shell_base}_Cell_{_rand_id()}"
        p_obj.data.name = p_obj.name
        if not p_obj.data.uv_layers:
            p_obj.data.uv_layers.new()
        _strip_boolean_modifiers(p_obj)  # Cell Fracture leaves a debug Boolean on each cell
        dec = p_obj.modifiers.new(name="Decimate_Planar", type="DECIMATE")
        dec.decimate_type = "DISSOLVE"
        dec.angle_limit = math.radians(30.0)
        _apply_modifier(context, p_obj, dec.name)
        setup_cell_modifiers(p_obj, geo_group, settings, orig)
        rep.cells += 1

    _select_only(context, [c for c, _o in new_cells])
    settings.use_advanced_edge = True
    return rep


# ---------------------------------------------------------------------------
# Step 2 — Apply
# ---------------------------------------------------------------------------


@dataclass
class ApplyReport:
    pieces: list = field(default_factory=list)
    deleted_debris: int = 0
    warnings: list = field(default_factory=list)


def _uv_center(faces, uv_lay):
    acc = Vector((0.0, 0.0))
    n = 0
    for f in faces:
        for loop in f.loops:
            acc += Vector(loop[uv_lay].uv)
            n += 1
    return acc / n if n else Vector((0.0, 0.0))


def _compute_density(faces, uv_lay, width: float, height: float) -> float:
    """Texel density (px per unit) of ``faces`` for a ``width``×``height`` texture."""
    area3d = 0.0
    area_uv = 0.0
    for f in faces:
        loops = f.loops
        if len(loops) < 3:
            continue
        vs = [lp.vert.co for lp in loops]
        uvs = [Vector(lp[uv_lay].uv) for lp in loops]
        for i in range(1, len(vs) - 1):
            area3d += mathutils.geometry.area_tri(vs[0], vs[i], vs[i + 1])
            a, b, c = uvs[0], uvs[i], uvs[i + 1]
            area_uv += abs((b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y)) * 0.5
    if area3d <= 0.0 or area_uv <= 0.0:
        return 0.0
    return math.sqrt((area_uv * width * height) / area3d)


def _scale_uv(faces, uv_lay, k: float) -> None:
    if abs(k - 1.0) < 1e-12:
        return
    pivot = _uv_center(faces, uv_lay)
    for f in faces:
        for lp in f.loops:
            uv = Vector(lp[uv_lay].uv)
            lp[uv_lay].uv = pivot + (uv - pivot) * k


def heal_and_process_inner_faces(context, obj, mat_idx: int, settings) -> int:
    """Merge collapsed verts, fill boundary holes as inner faces, unwrap cut faces.

    Returns the number of inner faces that were UV-unwrapped.
    """
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.001)
    bm.faces.ensure_lookup_table()

    seen = {}
    for f in list(bm.faces):
        if not f.is_valid:
            continue
        key = tuple(sorted(v.index for v in f.verts))
        if key in seen:
            bm.faces.remove(f)
        else:
            seen[key] = f
    try:
        bmesh.ops.dissolve_degenerate(bm, dist=0.001, edges=bm.edges)
    except Exception:
        pass

    filled = []
    edges_to_fill = [e for e in bm.edges if e.is_boundary]
    if edges_to_fill:
        try:
            geom = bmesh.ops.holes_fill(bm, edges=edges_to_fill, sides=100)
            new_faces = geom.get("faces", [])
            new_set = set(new_faces)
            interior_verts = [v for f in new_faces for v in f.verts if all(lf in new_set for lf in v.link_faces)]
            if interior_verts:
                bmesh.ops.remove_doubles(bm, verts=list(set(interior_verts)), dist=0.0001)
            interior_edges = [e for f in new_faces if f.is_valid for e in f.edges
                              if e.is_valid and all(lf in new_set for lf in e.link_faces)]
            if interior_edges:
                bmesh.ops.dissolve_degenerate(bm, dist=0.0001, edges=list(set(interior_edges)))
            for f in new_faces:
                if f.is_valid:
                    f.material_index = mat_idx
                    f.smooth = False
                    filled.append(f)
        except Exception:
            pass

    inner = list(filled)
    inner_layer = bm.faces.layers.float.get(fracture_geonodes.INNER_ATTR)
    if settings.uv_unwrap_method == "CUT_FACES" and inner_layer is not None:
        inner.extend(f for f in bm.faces if f[inner_layer] > 0.9)
    else:
        inner.extend(f for f in bm.faces if f.material_index == mat_idx)
    inner = [f for f in set(inner) if f.is_valid]

    if not (inner and settings.uv_unwrap_step2):
        bm.to_mesh(obj.data)
        bm.free()
        return 0

    inner_set = set(inner)
    for f in bm.faces:
        f.select = f in inner_set
    bm.select_flush_mode()
    for f in bm.faces:
        f.select = f in inner_set
    bm.to_mesh(obj.data)
    bm.free()

    _select_only(context, [obj], obj)
    try:
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_mode(type="FACE")
        bpy.ops.uv.smart_project(angle_limit=1.15)
    except Exception as exc:
        print(f"[FDT Fracture] smart_project on {obj.name}: {exc}")
    finally:
        _ensure_object_mode(context)

    if settings.target_tpm > 0.0:
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        uv_lay = bm.loops.layers.uv.active or bm.loops.layers.uv.verify()
        sel = [f for f in bm.faces if f.select]
        if sel:
            cur = _compute_density(sel, uv_lay, 1024, 1024)
            if cur > 0.0:
                _scale_uv(sel, uv_lay, settings.target_tpm / cur)
        for f in bm.faces:
            f.select = False
        bm.to_mesh(obj.data)
        bm.free()
    return len(inner)


def _bake_lattice_cells(context) -> None:
    depsgraph = context.evaluated_depsgraph_get()
    for obj in list(bpy.data.objects):
        if obj.type != "MESH" or zone_shield.is_protected_object(obj):
            continue
        lat_mod = obj.modifiers.get(MOD_LATTICE)
        if lat_mod is None:
            continue
        lat_obj = lat_mod.object
        geo = obj.modifiers.get(MOD_GEONODE)
        try:
            obj.hide_set(False)
            if lat_obj:
                lat_obj.hide_set(False)
            if geo:
                geo.show_viewport = True
            depsgraph.update()
            baked = bpy.data.meshes.new_from_object(obj.evaluated_get(depsgraph))
            old = obj.data
            obj.modifiers.clear()
            obj.data = baked
            if old.users == 0:
                bpy.data.meshes.remove(old)
        except Exception as exc:
            print(f"[FDT Fracture] lattice bake {obj.name}: {exc}")
            if obj.modifiers.get(MOD_LATTICE):
                obj.modifiers.remove(obj.modifiers[MOD_LATTICE])
        if lat_obj:
            bpy.data.objects.remove(lat_obj, do_unlink=True)


def _convert_to_mesh(context, obj) -> None:
    geo = obj.modifiers.get(MOD_GEONODE)
    if geo:
        geo.show_viewport = True
    _select_only(context, [obj], obj)
    try:
        bpy.ops.object.convert(target="MESH")
        return
    except Exception as exc:
        print(f"[FDT Fracture] convert {obj.name}: {exc} — baking via depsgraph")
    dg = context.evaluated_depsgraph_get()
    baked = bpy.data.meshes.new_from_object(obj.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
    old = obj.data
    obj.modifiers.clear()
    obj.data = baked
    if old.users == 0:
        bpy.data.meshes.remove(old)


def apply_targets(context, settings) -> list:
    if settings.apply_target:
        objs = [o for o in bpy.data.objects if o.type == "MESH" and o.modifiers.get(MOD_GEONODE)]
    else:
        objs = [o for o in context.selected_objects if o.type == "MESH"]
    return [o for o in objs if not zone_shield.is_protected_object(o)]


def apply(context, settings, objects=None) -> ApplyReport:
    """Step 2: bake preview cells (``objects`` default: :func:`apply_targets`)."""
    rep = ApplyReport()
    _ensure_object_mode(context)
    _bake_lattice_cells(context)
    objects = [o for o in (objects if objects is not None else apply_targets(context, settings))
               if o.name in bpy.data.objects and not zone_shield.is_protected_object(o)]
    if not objects:
        return rep

    processed_bases = set()
    final_pieces = []
    for obj in objects:
        base_n = get_base_name(obj.name)
        if base_n not in processed_bases:
            processed_bases.add(base_n)
            for suff in ("_Original", ""):
                orig = bpy.data.objects.get(base_n + suff)
                if orig is not None:
                    for child in [c for c in orig.children if c.name.startswith(MANUAL_POINTS_PREFIX)]:
                        bpy.data.objects.remove(child, do_unlink=True)

        _convert_to_mesh(context, obj)

        inner_idx = -1
        mat = settings.inner_material
        if mat is not None:
            for i, slot in enumerate(obj.material_slots):
                if slot.material == mat:
                    inner_idx = i
                    break
            if inner_idx == -1:
                obj.data.materials.append(mat)
                inner_idx = len(obj.data.materials) - 1
            attr = obj.data.attributes.get(fracture_geonodes.INNER_ATTR)
            if attr is not None and attr.domain == "FACE" and len(obj.data.polygons):
                vals = [0.0] * len(obj.data.polygons)
                attr.data.foreach_get("value", vals)
                idxs = [inner_idx if v > 0.9 else p.material_index for v, p in zip(vals, obj.data.polygons)]
                obj.data.polygons.foreach_set("material_index", idxs)
                obj.data.update()
        if inner_idx != -1:
            heal_and_process_inner_faces(context, obj, inner_idx, settings)

        if settings.separate_loose:
            _select_only(context, [obj], obj)
            try:
                bpy.ops.object.mode_set(mode="EDIT")
                bpy.ops.mesh.select_all(action="SELECT")
                bpy.ops.mesh.separate(type="LOOSE")
            except Exception as exc:
                rep.warnings.append(f"Could not separate {obj.name}: {exc}")
            finally:
                _ensure_object_mode(context)
            for sep in context.selected_objects:
                if sep not in final_pieces:
                    final_pieces.append(sep)
            if obj not in final_pieces:
                final_pieces.append(obj)
        else:
            final_pieces.append(obj)

    if settings.separate_loose and settings.remove_debris:
        keep = []
        for piece in final_pieces:
            dims = piece.dimensions
            if (len(piece.data.vertices) < 10 or len(piece.data.polygons) == 0
                    or max(dims.x, dims.y, dims.z) < settings.debris_threshold):
                mesh = piece.data
                bpy.data.objects.remove(piece, do_unlink=True)
                if mesh.users == 0:
                    bpy.data.meshes.remove(mesh)
                rep.deleted_debris += 1
            else:
                keep.append(piece)
        final_pieces = keep

    for piece in final_pieces:
        piece.name = f"{get_base_name(piece.name)}_Cell_{_rand_id()}"
        piece.data.name = piece.name

    if settings.separate_loose and final_pieces:
        with context.temp_override(active_object=final_pieces[0], object=final_pieces[0],
                                   selected_objects=final_pieces, selected_editable_objects=final_pieces):
            try:
                bpy.ops.object.origin_set(type="ORIGIN_GEOMETRY", center="MEDIAN")
            except RuntimeError as exc:
                rep.warnings.append(f"Could not set origin: {exc}")
    _select_only(context, final_pieces)

    settings.use_advanced_edge = False
    rep.pieces = final_pieces
    return rep


# ---------------------------------------------------------------------------
# Cancel
# ---------------------------------------------------------------------------


def cancel(context, settings) -> int:
    """Delete every cell / preview piece and restore the originals. Returns restored count."""
    _ensure_object_mode(context)
    settings.use_advanced_edge = False
    for name in (FRACTURE_COLLECTION, PREVIEW_COLLECTION):
        coll = bpy.data.collections.get(name)
        if coll is None:
            continue
        for obj in list(coll.objects):
            if zone_shield.is_protected_object(obj):
                continue
            mesh = obj.data if obj.type == "MESH" else None
            bpy.data.objects.remove(obj, do_unlink=True)
            if mesh is not None and mesh.users == 0:
                bpy.data.meshes.remove(mesh)

    restored = 0
    for name in (ORIGINAL_COLLECTION, SUB_ORIGINAL_COLLECTION):
        coll = bpy.data.collections.get(name)
        if coll is None:
            continue
        for obj in list(coll.objects):
            if obj.get(zone_shield.PROTECTED_PROP):
                continue
            if obj.name not in context.scene.collection.objects:
                context.scene.collection.objects.link(obj)
            coll.objects.unlink(obj)
            if obj.name.endswith("_Original"):
                obj.name = obj.name.rsplit("_Original", 1)[0]
            try:
                obj.hide_set(False)
            except RuntimeError:
                pass
            obj.hide_render = False
            obj.display_type = "TEXTURED"
            restored += 1

    for obj in list(bpy.data.objects):
        if obj.type != "MESH":
            continue
        mod = obj.modifiers.get(MOD_LATTICE)
        if mod is None:
            continue
        lat = mod.object
        obj.modifiers.remove(mod)
        if lat is not None:
            bpy.data.objects.remove(lat, do_unlink=True)
    return restored


# ---------------------------------------------------------------------------
# Physics helpers
# ---------------------------------------------------------------------------


def _rigid_body_add(context, objs, rb_type: str) -> list:
    objs = [o for o in objs if o.type == "MESH" and not zone_shield.is_protected_object(o)]
    if not objs:
        return []
    with context.temp_override(active_object=objs[0], object=objs[0],
                               selected_objects=objs, selected_editable_objects=objs):
        bpy.ops.rigidbody.objects_add(type=rb_type)
    return objs


def add_rigid_body(context, settings, objs) -> list:
    objs = _rigid_body_add(context, objs, "ACTIVE")
    for obj in objs:
        rb = obj.rigid_body
        if rb is None:
            continue
        rb.collision_shape = "CONVEX_HULL"
        rb.collision_margin = 0.0
        volume = obj.dimensions[0] * obj.dimensions[1] * obj.dimensions[2] * 0.52
        rb.mass = max(0.001, volume * 2600.0)
    if settings.phys_cascade and objs:
        apply_cascade(settings, objs)
    return objs


def add_collision(context, objs) -> list:
    objs = _rigid_body_add(context, objs, "PASSIVE")
    for obj in objs:
        if obj.rigid_body is not None:
            obj.rigid_body.collision_shape = "MESH"
            obj.rigid_body.collision_margin = 0.0
    return objs


def _remove_kinematic_fcurves(obj) -> None:
    ad = obj.animation_data
    action = ad.action if ad else None
    if action is None:
        return
    # Blender 5.x: layered actions → channelbag fcurves; legacy: action.fcurves
    fcurve_sets = []
    if hasattr(action, "fcurves"):
        fcurve_sets.append(action.fcurves)
    try:
        from bpy_extras import anim_utils

        slot = getattr(ad, "action_slot", None)
        cb = anim_utils.action_get_channelbag_for_slot(action, slot) if slot else None
        if cb is not None:
            fcurve_sets.append(cb.fcurves)
    except Exception:
        pass
    for fcurves in fcurve_sets:
        for fc in list(fcurves):
            if fc.data_path == "rigid_body.kinematic":
                fcurves.remove(fc)


def apply_cascade(settings, objs) -> int:
    """Key ``rigid_body.kinematic`` so pieces fall in order along the chosen axis."""
    axis = settings.phys_cascade_axis
    start = settings.phys_start_frame
    duration = settings.phys_duration

    def _key(obj):
        coords = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
        i = 0 if "X" in axis else 1 if "Y" in axis else 2
        return sum(c[i] for c in coords) / len(coords)

    rb_objs = [o for o in objs if getattr(o, "rigid_body", None) and o.rigid_body.type == "ACTIVE"]
    ordered = sorted(rb_objs, key=_key, reverse=axis.startswith("-"))
    fall_count = int(len(ordered) * (settings.phys_cascade_percent / 100.0))
    for i, obj in enumerate(ordered):
        _remove_kinematic_fcurves(obj)
        obj.rigid_body.kinematic = True
        obj.keyframe_insert(data_path="rigid_body.kinematic", frame=start)
        if i < fall_count:
            frame = start + int((i / max(1, fall_count - 1)) * duration)
            if frame > start:
                obj.keyframe_insert(data_path="rigid_body.kinematic", frame=frame - 1)
            obj.rigid_body.kinematic = False
            obj.keyframe_insert(data_path="rigid_body.kinematic", frame=frame)
    return fall_count


def clean_rigid_body(context, objs) -> int:
    rb_objs = [o for o in objs if getattr(o, "rigid_body", None) and not zone_shield.is_protected_object(o)]
    if rb_objs:
        with context.temp_override(active_object=rb_objs[0], object=rb_objs[0],
                                   selected_objects=rb_objs, selected_editable_objects=rb_objs):
            bpy.ops.rigidbody.objects_remove()
    return len(rb_objs)


def playback_range(context, settings) -> tuple[int, int]:
    if settings.phys_cascade:
        return settings.phys_start_frame, settings.phys_start_frame + settings.phys_duration
    return context.scene.frame_start, context.scene.frame_end
