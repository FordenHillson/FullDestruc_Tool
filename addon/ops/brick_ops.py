"""Brick Generator operators (ported from Red Panda) + Red Panda settings import."""

from __future__ import annotations

import os
import shutil

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, StringProperty
from bpy_extras import view3d_utils

from ..core import brick, cleanup


def _prefs(context):
    addon = context.preferences.addons.get(__package__.rsplit(".", 1)[0])
    return getattr(addon, "preferences", None) if addon else None


def _check_textures(op, context, obj) -> None:
    """Relink missing Brick_Ruin textures with the SVN path from Preferences."""
    mat = brick.brick_material()
    prefs = _prefs(context)
    root = str(getattr(prefs, "svn_texture_path", "") or "")
    rep = brick.relink_material_textures(mat, root)
    if rep is None:
        missing = mat is not None and any(
            img.filepath and not os.path.isfile(bpy.path.abspath(img.filepath))
            for img in cleanup.collect_images([mat])
        )
        if missing:
            op.report({"WARNING"}, "Brick_Ruin textures missing — set the SVN Texture Folder in Preferences, then press Find Texture")
    elif rep.missing:
        op.report({"WARNING"}, f"Brick_Ruin: relinked {len(rep.relinked)} · still missing {len(rep.missing)}")


def _select_only(context, obj) -> None:
    for o in context.view_layer.objects:
        o.select_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj


def _ensure_object_mode(context) -> None:
    if context.mode != "OBJECT" and context.active_object is not None:
        bpy.ops.object.mode_set(mode="OBJECT")


class FDT_OT_brick_create(bpy.types.Operator):
    bl_idname = "fdt.brick_create"
    bl_label = "Create Brick"
    bl_description = "Create an RP_Brick_Cut line at the 3D cursor with a Bricks_Node (moved into RP_GN_Cutter)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        _ensure_object_mode(context)
        try:
            obj = brick.create_edge_brick(context, lod=context.scene.fdt_brick.lods)
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        _select_only(context, obj)
        _check_textures(self, context, obj)
        return {"FINISHED"}


class FDT_OT_brick_draw_path(bpy.types.Operator):
    bl_idname = "fdt.brick_draw_path"
    bl_label = "Draw Brick Path"
    bl_description = "Ctrl+RMB on a surface to place points along the brick line · F = snap selected points onto the surface · Enter/Esc = finish"
    bl_options = {"REGISTER", "UNDO"}

    target: StringProperty(options={"SKIP_SAVE"})

    def _raycast(self, context, event):
        region, rv3d = context.region, getattr(context.space_data, "region_3d", None)
        if region is None or rv3d is None:
            return None
        coord = (event.mouse_region_x, event.mouse_region_y)
        origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, coord)
        direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, coord)
        depsgraph = context.evaluated_depsgraph_get()
        for _ in range(10):
            hit, loc, _n, _i, obj, _m = context.scene.ray_cast(depsgraph, origin, direction, distance=100000.0)
            if not hit or obj is None:
                return None
            if obj.name != self.target:
                return loc
            origin = loc + direction * 0.01
        return None

    def invoke(self, context, event):
        if context.area is None or context.area.type != "VIEW_3D":
            self.report({"WARNING"}, "Use this from the 3D Viewport")
            return {"CANCELLED"}
        _ensure_object_mode(context)
        active = context.active_object
        if active is not None and active.name.startswith("RP_Brick_Cut") and active.type == "MESH":
            obj = active
        else:
            obj = brick.create_empty_path(context, lod=context.scene.fdt_brick.lods)
            _check_textures(self, context, obj)
        self.target = obj.name
        _select_only(context, obj)
        context.window_manager.modal_handler_add(self)
        context.workspace.status_text_set("Brick Path: Ctrl+RMB place point · F snap selected point (Edit Mode) · Enter/Esc finish")
        return {"RUNNING_MODAL"}

    def _finish(self, context):
        context.workspace.status_text_set(None)
        return {"FINISHED"}

    def modal(self, context, event):
        obj = bpy.data.objects.get(self.target)
        if obj is None:
            return self._finish(context)
        if event.type in {"ESC", "RET", "NUMPAD_ENTER"} and event.value == "PRESS":
            return self._finish(context)
        if event.type == "RIGHTMOUSE" and event.ctrl and event.value == "PRESS":
            loc = self._raycast(context, event)
            if loc is None:
                self.report({"WARNING"}, "No surface under the cursor")
                return {"RUNNING_MODAL"}
            was_edit = obj.mode == "EDIT"
            if was_edit:
                bpy.ops.object.mode_set(mode="OBJECT")
            brick.append_path_point(obj, loc)
            if was_edit:
                bpy.ops.object.mode_set(mode="EDIT")
            return {"RUNNING_MODAL"}
        if event.type == "F" and event.value == "PRESS" and obj.mode == "EDIT":
            loc = self._raycast(context, event)
            if loc is not None:
                bm = bmesh.from_edit_mesh(obj.data)
                local = obj.matrix_world.inverted() @ loc
                for v in bm.verts:
                    if v.select:
                        v.co = local
                bmesh.update_edit_mesh(obj.data)
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}


class FDT_OT_brick_from_faces(bpy.types.Operator):
    bl_idname = "fdt.brick_from_faces"
    bl_label = "Add by Selected Faces"
    bl_description = "Build a center line for each selected face (Edit Mode) and attach a Bricks_Node"
    bl_options = {"REGISTER", "UNDO"}

    axis_mode: EnumProperty(
        name="Axis",
        items=(("LONGEST", "Longest", ""), ("SHORTEST", "Shortest", ""), ("U", "U", ""), ("V", "V", "")),
        default="LONGEST",
    )
    length_scale: FloatProperty(name="Length Scale", default=1.0, min=0.0, precision=3)
    normal_offset: FloatProperty(name="Normal Offset", default=0.0, precision=4, subtype="DISTANCE")

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return obj is not None and obj.type == "MESH" and context.mode == "EDIT_MESH"

    def execute(self, context):
        obj = context.active_object
        bm = bmesh.from_edit_mesh(obj.data)
        faces = [f for f in bm.faces if f.select]
        if not faces:
            self.report({"WARNING"}, "Select at least 1 face")
            return {"CANCELLED"}
        segs = brick.face_midline_segments(obj, faces, self.axis_mode, self.length_scale, self.normal_offset)
        bpy.ops.object.mode_set(mode="OBJECT")
        new = brick.create_from_segments(context, segs, lod=context.scene.fdt_brick.lods)
        _select_only(context, new)
        _check_textures(self, context, new)
        self.report({"INFO"}, f"Created {new.name} ({len(segs)} line(s))")
        return {"FINISHED"}


class FDT_OT_brick_add_to_selected(bpy.types.Operator):
    bl_idname = "fdt.brick_add_to_selected"
    bl_label = "Add to Selected Objects"
    bl_description = "Move the selected pieces into RP_GN_Cutter and attach a Bricks_Node"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        _ensure_object_mode(context)
        targets = [o for o in context.selected_editable_objects if o.type in {"MESH", "CURVE"}]
        if not targets:
            self.report({"WARNING"}, "Select at least 1 mesh")
            return {"CANCELLED"}
        n = brick.add_to_objects(context, targets, lod=context.scene.fdt_brick.lods)
        _check_textures(self, context, targets[0])
        self.report({"INFO"}, f"Attached Bricks_Node to {n} object(s)")
        return {"FINISHED"}


class FDT_OT_brick_repair(bpy.types.Operator):
    bl_idname = "fdt.brick_repair"
    bl_label = "Append New Node / Repair"
    bl_description = "Load a fresh Bricks_Node from the bundled add-on file and point every brick modifier at it"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        try:
            fresh, replaced = brick.repair_nodes()
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, f"{fresh.name}: replaced {replaced} modifier(s)")
        return {"FINISHED"}


class FDT_OT_brick_apply_lods(bpy.types.Operator):
    bl_idname = "fdt.brick_apply_lods"
    bl_label = "Apply Bricks LOD"
    bl_description = "Bake all bricks in RP_GN_Cutter / RP_Bricks into a single mesh, Apply_Brick_LOD#, inside RP_Apply_brick"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        _ensure_object_mode(context)
        lod = context.scene.fdt_brick.lods
        out = brick.apply_lods(context, lod)
        if out is None:
            self.report({"WARNING"}, "No brick objects found in RP_GN_Cutter / RP_Bricks")
            return {"CANCELLED"}
        _select_only(context, out)
        self.report({"INFO"}, f"Created {out.name} ({len(out.data.polygons)} faces)")
        return {"FINISHED"}


class FDT_OT_brick_box_tube(bpy.types.Operator):
    bl_idname = "fdt.brick_box_tube"
    bl_label = "Generate Box Tube Cover"
    bl_description = "Build a square tube along the center line of each island of the active object, with Shrinkwrap"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        src = context.active_object
        if src is None or src.type != "MESH":
            self.report({"WARNING"}, "Select 1 mesh first")
            return {"CANCELLED"}
        _ensure_object_mode(context)
        obj = brick.build_box_tube_cover(context, src, context.scene.fdt_brick)
        if obj is None:
            self.report({"WARNING"}, "Could not build the tube — check the object's shape")
            return {"CANCELLED"}
        _select_only(context, obj)
        self.report({"INFO"}, f"Created {obj.name}")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Import Red Panda settings
# ---------------------------------------------------------------------------


RP_PROFILE = os.path.join(os.path.expanduser("~"), "Documents", "RP_Addon_UserProfile", "Setting")


def import_red_panda_settings(context) -> list[str]:
    """Copy settings Red Panda stored outside the .blend into FullDestruc. Returns log lines."""
    log: list[str] = []
    prefs = _prefs(context)
    rp = None
    for key in ("Red_Panda", "bl_ext.user_default.Red_Panda"):
        addon = context.preferences.addons.get(key)
        if addon is not None and getattr(addon, "preferences", None) is not None:
            rp = addon.preferences
            break
    svn = str(getattr(rp, "material_library_path", "") or "") if rp is not None else ""
    if svn and prefs is not None:
        prefs.svn_texture_path = svn
        log.append(f"SVN Texture Folder ← {svn}")
    elif rp is None:
        log.append("Red Panda is not loaded — skipping the SVN path")

    preset_dir = os.path.join(RP_PROFILE, "Fracture_Noise_Preset")
    if os.path.isdir(preset_dir):
        n = len([f for f in os.listdir(preset_dir) if f.lower().endswith(".json")])
        log.append(f"Fracture presets: sharing the same folder as Red Panda ({n} file(s))")

    patterns = os.path.join(RP_PROFILE, "naming_patterns.json")
    if os.path.isfile(patterns):
        import json

        try:
            with open(patterns, encoding="utf-8") as fh:
                zones = [str(z) for z in json.load(fh).get("zones", [])]
        except Exception:
            zones = []
        from ..core import zone_registry

        created = []
        for z in zones:
            if zone_registry.find_zone_by_token(z, context.scene) is None:
                ok, _msg, _key = zone_registry.create_zone(z, base=z[:1].upper() if z[:1].isalpha() else "A",
                                                           scene=context.scene)
                if ok:
                    created.append(z)
        log.append(f"Naming zones {zones or '-'} → created zone(s) {created or 'none (all present already)'}")
    if prefs is not None and svn and not bpy.app.background:
        try:
            bpy.ops.wm.save_userpref()
        except Exception:
            pass
    return log


class FDT_OT_import_red_panda_settings(bpy.types.Operator):
    bl_idname = "fdt.import_red_panda_settings"
    bl_label = "Import Red Panda Settings"
    bl_description = "Import Red Panda's settings (SVN path, Fracture presets, Naming zones) for use in FullDestruc"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        log = import_red_panda_settings(context)
        for line in log:
            print(f"[FullDestruc] {line}")
        self.report({"INFO"}, " | ".join(log) if log else "No Red Panda settings found")
        return {"FINISHED"}


CLASSES = (
    FDT_OT_brick_create,
    FDT_OT_brick_draw_path,
    FDT_OT_brick_from_faces,
    FDT_OT_brick_add_to_selected,
    FDT_OT_brick_repair,
    FDT_OT_brick_apply_lods,
    FDT_OT_brick_box_tube,
    FDT_OT_import_red_panda_settings,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
