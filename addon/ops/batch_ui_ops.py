"""UI helper operators for the Batch N-Panel (Prep, Game MAT, Presets, DST)."""

from __future__ import annotations

import bpy

from ..core import batch_common, batch_gamemat, batch_presets
from ..ui import batch_size_overlay


def _settings(context):
    return context.scene.fdt_batch


def _tag_redraw(context) -> None:
    window_manager = getattr(context, "window_manager", None)
    if window_manager is None:
        return
    for window in getattr(window_manager, "windows", []) or []:
        for area in window.screen.areas:
            area.tag_redraw()


class FDT_OT_batch_select_object(bpy.types.Operator):
    bl_idname = "fdt.batch_select_object"
    bl_label = "Select Object"
    bl_description = "Select and focus this object from the Batch Size Inspector"

    object_name: bpy.props.StringProperty(name="Object Name", default="")

    def execute(self, context):
        obj = bpy.data.objects.get(self.object_name)
        if obj is None:
            self.report({"WARNING"}, f"Object not found: {self.object_name}")
            return {"CANCELLED"}
        for existing in context.view_layer.objects:
            existing.select_set(False)
        obj.hide_set(False)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        _tag_redraw(context)
        return {"FINISHED"}


class FDT_OT_batch_toggle_size_overlay(bpy.types.Operator):
    bl_idname = "fdt.batch_toggle_size_overlay"
    bl_label = "Toggle Size Overlay"
    bl_description = "Show or hide temporary viewport bounding-box colors without editing Object.color"

    def execute(self, context):
        props = _settings(context)
        next_state = not bool(props.prep.size_overlay_enabled)
        props.prep.size_overlay_enabled = next_state
        if next_state:
            batch_size_overlay.enable_overlay()
        else:
            batch_size_overlay.disable_overlay()
        _tag_redraw(context)
        return {"FINISHED"}


class FDT_OT_batch_assign_pre_gamemat(bpy.types.Operator):
    bl_idname = "fdt.batch_assign_pre_gamemat"
    bl_label = "Assign Pre-game MAT"
    bl_description = "Store the chosen Game MAT override on selected meshes and bind its Blender material"

    @classmethod
    def poll(cls, context):
        selected = [obj for obj in getattr(context, "selected_objects", []) if obj.type == "MESH"]
        if not selected:
            cls.poll_message_set("Select at least one mesh object")
            return False
        return True

    def execute(self, context):
        props = _settings(context)
        key = props.prep.pre_gamemat.strip()
        if not key:
            self.report({"ERROR"}, "Enter a Game MAT name or GUID first")
            return {"CANCELLED"}
        entry = batch_gamemat.find_entry(key)
        if entry is None:
            self.report({"WARNING"}, f"Game MAT not found in database: {key}")
            return {"CANCELLED"}
        count = 0
        for obj in context.selected_objects:
            if obj.type != "MESH":
                continue
            obj[batch_common.PRE_GAMEMAT_PROP] = entry.material_name
            batch_gamemat.assign_game_material(obj, entry, replace_all=False)
            count += 1
        self.report({"INFO"}, f"Assigned {entry.material_name} to {count} object(s)")
        _tag_redraw(context)
        return {"FINISHED"}


class FDT_OT_batch_gamemat_scan(bpy.types.Operator):
    bl_idname = "fdt.batch_gamemat_scan"
    bl_label = "Scan / Update Game MAT"
    bl_description = "Scan the configured folder recursively for *.gamemat.meta files"

    def execute(self, context):
        props = _settings(context)
        summary = batch_gamemat.scan_and_update(props.game_mat)
        level = "INFO" if summary.get("ok") else "ERROR"
        self.report({level}, summary.get("message", "Scan finished"))
        _tag_redraw(context)
        return {"FINISHED"} if summary.get("ok") else {"CANCELLED"}


class FDT_OT_batch_preset_save(bpy.types.Operator):
    bl_idname = "fdt.batch_preset_save"
    bl_label = "Save Preset"
    bl_description = "Save current Advanced Batch settings as a user preset JSON"

    def execute(self, context):
        props = _settings(context)
        name = props.preset_name.strip()
        if not name:
            self.report({"ERROR"}, "Enter a Preset Name first")
            return {"CANCELLED"}
        ok, message = batch_presets.save_user_preset(props, name, props.preset_description.strip())
        props.preset_status = message
        self.report({"INFO"} if ok else {"ERROR"}, message)
        _tag_redraw(context)
        return {"FINISHED"} if ok else {"CANCELLED"}


class FDT_OT_batch_preset_delete(bpy.types.Operator):
    bl_idname = "fdt.batch_preset_delete"
    bl_label = "Delete Preset"
    bl_description = "Delete the currently selected user Batch preset"

    @classmethod
    def poll(cls, context):
        props = getattr(context.scene, "fdt_batch", None)
        if props is None or props.active_preset == batch_presets.NONE_ID:
            cls.poll_message_set("Select a saved preset first")
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        props = _settings(context)
        target = props.active_preset
        ok, message = batch_presets.delete_user_preset(target)
        props.preset_status = message
        if ok:
            props.active_preset = batch_presets.NONE_ID
        self.report({"INFO"} if ok else {"ERROR"}, message)
        _tag_redraw(context)
        return {"FINISHED"} if ok else {"CANCELLED"}


class FDT_OT_batch_dst_add_component(bpy.types.Operator):
    bl_idname = "fdt.batch_dst_add_component"
    bl_label = "Add DST Component"
    bl_description = "Add an ordered DST component slot for S2 Rename"

    def execute(self, context):
        props = _settings(context)
        comp = props.fix_name.dst_components.add()
        idx = len(props.fix_name.dst_components)
        comp.label = f"dst_{idx:02d}"
        props.fix_name.dst_component_index = idx - 1
        _tag_redraw(context)
        return {"FINISHED"}


class FDT_OT_batch_dst_remove_component(bpy.types.Operator):
    bl_idname = "fdt.batch_dst_remove_component"
    bl_label = "Remove DST Component"
    bl_description = "Remove the selected DST component slot"

    @classmethod
    def poll(cls, context):
        props = getattr(context.scene, "fdt_batch", None)
        if props is None or len(props.fix_name.dst_components) == 0:
            cls.poll_message_set("No DST component to remove")
            return False
        return True

    def execute(self, context):
        fix = _settings(context).fix_name
        idx = max(0, min(int(fix.dst_component_index), len(fix.dst_components) - 1))
        fix.dst_components.remove(idx)
        fix.dst_component_index = max(0, idx - 1)
        _tag_redraw(context)
        return {"FINISHED"}


class FDT_OT_batch_dst_assign_objects(bpy.types.Operator):
    bl_idname = "fdt.batch_dst_assign_objects"
    bl_label = "Assign Selected to DST"
    bl_description = "Assign selected mesh objects to the active DST component list"

    role: bpy.props.EnumProperty(
        name="Role",
        items=(("DST", "DST", "Assign as dst_NN"), ("DBR", "DBR", "Assign as dst_NN_dbr_NN")),
        default="DST",
    )

    @classmethod
    def poll(cls, context):
        props = getattr(context.scene, "fdt_batch", None)
        if props is None or len(props.fix_name.dst_components) == 0:
            cls.poll_message_set("Add a DST component first")
            return False
        if not any(obj.type == "MESH" for obj in getattr(context, "selected_objects", [])):
            cls.poll_message_set("Select at least one mesh object")
            return False
        return True

    def execute(self, context):
        fix = _settings(context).fix_name
        idx = max(0, min(int(fix.dst_component_index), len(fix.dst_components) - 1))
        comp = fix.dst_components[idx]
        target_list = comp.dst_objects if self.role == "DST" else comp.dbr_objects
        existing = {item.object_name for item in target_list}
        added = 0
        for obj in context.selected_objects:
            if obj.type != "MESH" or obj.name in existing:
                continue
            item = target_list.add()
            item.object_name = obj.name
            existing.add(obj.name)
            added += 1
        self.report({"INFO"}, f"Added {added} object(s) to {comp.label or f'dst_{idx + 1:02d}'} ({self.role})")
        _tag_redraw(context)
        return {"FINISHED"}


CLASSES = (
    FDT_OT_batch_select_object,
    FDT_OT_batch_toggle_size_overlay,
    FDT_OT_batch_assign_pre_gamemat,
    FDT_OT_batch_gamemat_scan,
    FDT_OT_batch_preset_save,
    FDT_OT_batch_preset_delete,
    FDT_OT_batch_dst_add_component,
    FDT_OT_batch_dst_remove_component,
    FDT_OT_batch_dst_assign_objects,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
