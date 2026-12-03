"""Operators for the Fracture tool (ported from Red Panda ``RP_Fracture/Fracture_Ops.py``).

Thin wrappers around ``core.fracture`` so the N-Panel, Qt window and tests share the
same behaviour. Settings live in ``Scene.fdt_fracture``.
"""

from __future__ import annotations

import bpy
from bpy.props import EnumProperty, StringProperty

from ..core import fracture


def _settings(context):
    return getattr(context.scene, "fdt_fracture", None)


def _redraw(context) -> None:
    wm = getattr(context, "window_manager", None)
    for window in getattr(wm, "windows", []):
        for area in window.screen.areas:
            area.tag_redraw()


def _invalidate_presets() -> None:
    from .. import props_fracture

    props_fracture.invalidate_damage_preset_items()


# ---------------------------------------------------------------------------
# Step 1 / Step 2 / Cancel
# ---------------------------------------------------------------------------


class FDT_OT_fracture_generate(bpy.types.Operator):
    bl_idname = "fdt.fracture_generate"
    bl_label = "Step 1: Generate Cutters"
    bl_description = "Generate cutters with Voronoi and Geometry Nodes (preview — not applied yet)"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _settings(context) is not None and context.active_object is not None

    def execute(self, context):
        settings = _settings(context)
        rep = fracture.generate(context, settings)
        for msg in rep.warnings:
            self.report({"WARNING"}, msg)
        if rep.errors:
            self.report({"ERROR"}, rep.errors[0])
            if not rep.cells:
                return {"CANCELLED"}
        method = "Cell Fracture" if rep.method == "CELL_FRACTURE" else "Built-in Voronoi"
        self.report({"INFO"}, f"Preview built: {rep.cells} cells from {rep.targets} object(s) ({method})")
        _redraw(context)
        return {"FINISHED"}


class FDT_OT_fracture_apply(bpy.types.Operator):
    bl_idname = "fdt.fracture_apply"
    bl_label = "Step 2: Apply Cutters & UVs"
    bl_description = "Apply all modifiers, fix UVs on the cut faces and separate the pieces"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        settings = _settings(context)
        if settings is None:
            return False
        if settings.apply_target:
            return True
        return context.active_object is not None and len(context.selected_objects) > 0

    def execute(self, context):
        settings = _settings(context)
        targets = fracture.apply_targets(context, settings)
        if not targets:
            self.report({"WARNING"}, "No pieces found to apply")
            return {"CANCELLED"}
        rep = fracture.apply(context, settings, targets)
        for msg in rep.warnings[:3]:
            self.report({"WARNING"}, msg)
        extra = f" · deleted {rep.deleted_debris} debris" if rep.deleted_debris else ""
        self.report({"INFO"}, f"Applied: {len(rep.pieces)} piece(s){extra}")
        _redraw(context)
        return {"FINISHED"}


class FDT_OT_fracture_cancel(bpy.types.Operator):
    bl_idname = "fdt.fracture_cancel"
    bl_label = "Cancel Fracture?"
    bl_description = "Cancel the entire fracture, delete the preview pieces and restore the originals"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _settings(context) is not None

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        restored = fracture.cancel(context, _settings(context))
        self.report({"INFO"}, f"Cancelled — restored {restored} original(s)")
        _redraw(context)
        return {"FINISHED"}


class FDT_OT_fracture_reset_advanced(bpy.types.Operator):
    bl_idname = "fdt.fracture_reset_advanced"
    bl_label = "Reset Advanced Settings"
    bl_description = "Reset the Advanced Settings parameters to their defaults"
    bl_options = {"REGISTER", "UNDO"}

    mode: StringProperty(default="EXPLODE", options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return _settings(context) is not None

    def execute(self, context):
        fracture.reset_advanced_settings(_settings(context))
        self.report({"INFO"}, "Advanced Settings reset to defaults")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Damage presets
# ---------------------------------------------------------------------------


class FDT_OT_fracture_preset_save(bpy.types.Operator):
    bl_idname = "fdt.fracture_preset_save"
    bl_label = "Save Damage Preset"
    bl_description = "Save the current Damage/Fracture values to the preset folder (shared with Red Panda)"
    bl_options = {"REGISTER"}

    preset_name: StringProperty(name="Preset Name", default="", options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return _settings(context) is not None

    def invoke(self, context, event):
        self.preset_name = _settings(context).damage_preset_name
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        settings = _settings(context)
        ok, msg = fracture.save_damage_preset(settings, self.preset_name)
        if not ok:
            self.report({"ERROR"}, msg)
            return {"CANCELLED"}
        _invalidate_presets()
        try:
            settings.damage_preset = msg
        except (TypeError, ValueError):
            pass
        self.report({"INFO"}, f"Preset saved: {msg}")
        return {"FINISHED"}


class FDT_OT_fracture_preset_load(bpy.types.Operator):
    bl_idname = "fdt.fracture_preset_load"
    bl_label = "Load Damage Preset"
    bl_description = "Load the selected damage preset"
    bl_options = {"REGISTER", "UNDO"}

    preset_name: StringProperty(name="Preset Name", default="", options={"SKIP_SAVE"},
                                 description="Leave empty to use the preset selected in the menu")

    @classmethod
    def poll(cls, context):
        return _settings(context) is not None

    def execute(self, context):
        settings = _settings(context)
        name = self.preset_name or settings.damage_preset
        ok, msg = fracture.load_damage_preset_from_name(settings, name)
        if not ok:
            self.report({"ERROR"}, msg)
            return {"CANCELLED"}
        self.report({"INFO"}, f"Preset loaded: {msg}")
        return {"FINISHED"}


def _reset_preset_selection(settings) -> None:
    _invalidate_presets()
    try:
        settings.damage_preset = fracture.PRESET_NONE
        return
    except (TypeError, ValueError):
        pass

    def _deferred():
        try:
            settings.damage_preset = fracture.PRESET_NONE
        except (TypeError, ValueError, ReferenceError):
            pass
        return None

    bpy.app.timers.register(_deferred, first_interval=0.01)


class FDT_OT_fracture_preset_delete(bpy.types.Operator):
    bl_idname = "fdt.fracture_preset_delete"
    bl_label = "Delete Damage Preset"
    bl_description = "Delete the selected damage preset file (also from the folder shared with Red Panda)"
    bl_options = {"REGISTER"}

    preset_name: StringProperty(name="Preset Name", default="", options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        settings = _settings(context)
        return settings is not None and settings.damage_preset != fracture.PRESET_NONE

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        settings = _settings(context)
        name = self.preset_name or settings.damage_preset
        ok, msg = fracture.delete_damage_preset(name)
        if not ok:
            self.report({"ERROR"}, msg)
            return {"CANCELLED"}
        if settings.damage_preset_name == name:
            settings.damage_preset_name = ""
        _reset_preset_selection(settings)
        _redraw(context)
        self.report({"INFO"}, f"Preset deleted: {msg}")
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Physics
# ---------------------------------------------------------------------------


class FDT_OT_fracture_add_rigid_body(bpy.types.Operator):
    bl_idname = "fdt.fracture_add_rigid_body"
    bl_label = "Add Rigid Body"
    bl_description = "Add a Rigid Body (Convex Hull, mass based on concrete volume) to the selected objects"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _settings(context) is not None and bool(context.selected_objects)

    def execute(self, context):
        objs = fracture.add_rigid_body(context, _settings(context), list(context.selected_objects))
        if not objs:
            self.report({"WARNING"}, "No mesh to add a Rigid Body to")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Added Rigid Body to {len(objs)} object(s)")
        return {"FINISHED"}


class FDT_OT_fracture_add_collision(bpy.types.Operator):
    bl_idname = "fdt.fracture_add_collision"
    bl_label = "Add Collision"
    bl_description = "Add a passive Rigid Body collision to the selected objects"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        if not context.selected_objects:
            self.report({"WARNING"}, "No objects selected")
            return {"CANCELLED"}
        objs = fracture.add_collision(context, list(context.selected_objects))
        self.report({"INFO"}, f"Added Collision to {len(objs)} object(s)")
        return {"FINISHED"}


class FDT_OT_fracture_play_animation(bpy.types.Operator):
    bl_idname = "fdt.fracture_play_animation"
    bl_label = "Play Animation"
    bl_description = "Control animation playback according to the Animated Cascade settings"
    bl_options = {"REGISTER"}

    action: EnumProperty(items=[("START", "Start", ""), ("PLAY", "Play", ""), ("END", "End", "")], default="PLAY")

    @classmethod
    def poll(cls, context):
        return _settings(context) is not None

    def execute(self, context):
        settings = _settings(context)
        scene = context.scene
        start, end = fracture.playback_range(context, settings)
        playing = bool(getattr(context.screen, "is_animation_playing", False)) if context.screen else False
        if self.action in {"START", "END"}:
            if playing:
                bpy.ops.screen.animation_cancel(restore_frame=False)
            scene.frame_set(start if self.action == "START" else end)
            return {"FINISHED"}
        if settings.phys_cascade:
            objs = [o for o in context.selected_objects if getattr(o, "rigid_body", None) and o.rigid_body.type == "ACTIVE"]
            if not objs:
                objs = [o for o in scene.objects if getattr(o, "rigid_body", None) and o.rigid_body.type == "ACTIVE"]
            fracture.apply_cascade(settings, objs)
            scene.frame_start = start
            scene.frame_end = end
            if not start <= scene.frame_current <= end:
                scene.frame_set(start)
        if context.screen is not None:
            bpy.ops.screen.animation_play()
        return {"FINISHED"}


class FDT_OT_fracture_clean_rigid_body(bpy.types.Operator):
    bl_idname = "fdt.fracture_clean_rigid_body"
    bl_label = "Clean Rigid Body"
    bl_description = "Remove Rigid Bodies from the objects"
    bl_options = {"REGISTER", "UNDO"}

    scope: EnumProperty(items=[("SELECTED", "Selected", ""), ("SCENE", "Scene", "")])

    def execute(self, context):
        objs = list(context.selected_objects) if self.scope == "SELECTED" else list(context.scene.objects)
        n = fracture.clean_rigid_body(context, objs)
        self.report({"INFO"}, f"Removed Rigid Body from {n} object(s)")
        return {"FINISHED"}


CLASSES = (
    FDT_OT_fracture_generate,
    FDT_OT_fracture_apply,
    FDT_OT_fracture_cancel,
    FDT_OT_fracture_reset_advanced,
    FDT_OT_fracture_preset_save,
    FDT_OT_fracture_preset_load,
    FDT_OT_fracture_preset_delete,
    FDT_OT_fracture_add_rigid_body,
    FDT_OT_fracture_add_collision,
    FDT_OT_fracture_play_animation,
    FDT_OT_fracture_clean_rigid_body,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
