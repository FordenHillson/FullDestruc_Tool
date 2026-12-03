"""Operators for the Batch tab (Red Panda ``RP_Batching_V2`` port).

``fdt.batch_run`` runs the whole pipeline synchronously as one undo step —
no modal operator is left running. Presets, Pre-GameMat, GAMEMAT / Layer
Preset search, Re-Bake and the Quality Gate override are thin wrappers around
``core.batch*``.
"""

from __future__ import annotations

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty

from ..core import batch, batch_bake, batch_integrations, batch_presets
from ..core.batch_common import ensure_object_mode, tag_redraw


def _settings(context):
    return context.scene.fdt_batch


def _report_run(op, rep: batch.BatchReport) -> None:
    if rep.blocked:
        op.report({"ERROR"}, rep.blocked)
        return
    c = rep.counts()
    text = (f"Batch {'cancelled' if rep.cancelled else 'done'} · {c['SUCCESS']} OK · {c['WARNING']} warning(s) · "
            f"{c['FAILED']} failed · {rep.total_ms:.0f} ms")
    failed = [s for s in rep.steps if s.status == "FAILED"]
    if failed:
        op.report({"WARNING"}, f"{text} — {failed[0].step_label}: {failed[0].summary()}")
    else:
        op.report({"INFO"}, text)


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------


class FDT_OT_batch_run(bpy.types.Operator):
    bl_idname = "fdt.batch_run"
    bl_label = "Run Batch"
    bl_description = "Run Batching V2 for the enabled steps (S1 → S10) on the selected Scope, as a single Undo step"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = _settings(context)
        if not batch.enabled_steps(props):
            self.report({"WARNING"}, "Enable at least 1 step")
            return {"CANCELLED"}
        if not batch.resolve_targets(context, props.scope):
            self.report({"WARNING"}, "No meshes found in this Scope")
            return {"CANCELLED"}
        rep = batch.run(context, props)
        props.show_results = True
        _report_run(self, rep)
        tag_redraw(context)
        return {"CANCELLED"} if rep.blocked else {"FINISHED"}


class FDT_OT_batch_export_anyway(bpy.types.Operator):
    bl_idname = "fdt.batch_export_anyway"
    bl_label = "Export Anyway"
    bl_description = "Skip the Quality Gate and run the export (S8) again"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        rep = batch.run(context, _settings(context), only_steps=("s08",), override_quality_gate=True,
                        check_preflight=False)
        _report_run(self, rep)
        tag_redraw(context)
        return {"FINISHED"}


class FDT_OT_batch_clear_report(bpy.types.Operator):
    bl_idname = "fdt.batch_clear_report"
    bl_label = "Clear Report"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        if batch.REPORT_PROP in context.scene:
            del context.scene[batch.REPORT_PROP]
        return {"FINISHED"}


class FDT_OT_batch_preflight(bpy.types.Operator):
    bl_idname = "fdt.batch_preflight"
    bl_label = "Test Pre-flight"
    bl_description = "Run the pre-flight checks again (including the Workbench connection)"

    def execute(self, context):
        res = batch_integrations.run_all(context, _settings(context), force=True)
        passed = sum(1 for v in res.values() if v["passed"])
        level = "WARNING" if batch_integrations.has_blocking_errors(res) else "INFO"
        self.report({level}, f"Pre-flight: {passed}/{len(res)} passed")
        tag_redraw(context)
        return {"FINISHED"}


class FDT_OT_batch_rebake(bpy.types.Operator):
    bl_idname = "fdt.batch_rebake"
    bl_label = "Re-Bake MLOD"
    bl_description = ("TEXTURE: bake again using the existing Source Bake (skips UV)\n"
                      "RE_MAKE: delete the last LOD + regenerate it + bake everything again")
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        ensure_object_mode(context)
        res = batch_bake.rebake(context, _settings(context))
        rep = batch.BatchReport(scope="REBAKE", objects=len(res.object_results), steps=[res.finish()])
        batch.store_report(context.scene, rep)
        if res.status == "FAILED":
            self.report({"ERROR"}, f"Re-Bake failed: {res.summary()}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Re-Bake ({_settings(context).rebake.rebake_mode}) finished")
        tag_redraw(context)
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Presets
# ---------------------------------------------------------------------------


class FDT_OT_batch_preset_save(bpy.types.Operator):
    bl_idname = "fdt.batch_preset_save"
    bl_label = "Save Preset"
    bl_description = ("Save the current settings as a User Preset (same file as Red Panda: "
                      "Documents/RP_Addon_UserProfile/Setting/Batching_V2_UserPresets.json)")

    name: StringProperty(name="Name", default="New Preset", options={"SKIP_SAVE"})
    icon_name: EnumProperty(name="Icon", items=batch_presets.PRESET_ICONS, default="BOOKMARKS", options={"SKIP_SAVE"})

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=300)

    def draw(self, context):
        col = self.layout.column(align=True)
        col.prop(self, "name")
        col.prop(self, "icon_name")

    def execute(self, context):
        props = _settings(context)
        try:
            entry = batch_presets.save_user_preset(props, self.name, self.icon_name)
        except Exception as exc:
            self.report({"ERROR"}, f"Could not save preset: {exc}")
            return {"CANCELLED"}
        props["active_preset_name"] = 0  # avoid re-applying while the enum list changes
        try:
            props.active_preset_name = entry["name"]
        except TypeError:
            pass
        self.report({"INFO"}, f"User Preset '{entry['name']}' saved.")
        return {"FINISHED"}


class FDT_OT_batch_preset_update(bpy.types.Operator):
    bl_idname = "fdt.batch_preset_update"
    bl_label = "Update Preset"
    bl_description = "Update the selected preset with the current values (add-on presets get saved as a User Preset with the same name)"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        props = getattr(context.scene, "fdt_batch", None)
        return props is not None and not props.active_preset_name.startswith("__")

    def execute(self, context):
        props = _settings(context)
        name = props.active_preset_name
        entry = batch_presets.find_preset(name) or {}
        batch_presets.save_user_preset(props, name, entry.get("icon") or "BOOKMARKS")
        self.report({"INFO"}, f"Preset '{name}' updated.")
        return {"FINISHED"}


class FDT_OT_batch_preset_delete(bpy.types.Operator):
    bl_idname = "fdt.batch_preset_delete"
    bl_label = "Remove Preset"
    bl_description = "Delete the selected User Preset (add-on presets cannot be deleted)"

    def execute(self, context):
        props = _settings(context)
        name = props.active_preset_name
        if name.startswith("__"):
            return {"CANCELLED"}
        if not batch_presets.is_user_preset(name):
            self.report({"WARNING"}, f"'{name}' is an add-on preset — cannot be deleted")
            return {"CANCELLED"}
        batch_presets.delete_user_preset(name)
        props["active_preset_name"] = 0
        self.report({"INFO"}, f"Preset '{name}' removed.")
        return {"FINISHED"}


class FDT_OT_batch_preset_reload(bpy.types.Operator):
    bl_idname = "fdt.batch_preset_reload"
    bl_label = "Reload Presets"
    bl_description = "Reload the preset list (add-on + Red Panda + user)"

    def execute(self, context):
        n = len(batch_presets.reload_presets())
        self.report({"INFO"}, f"Loaded {n} preset(s)")
        return {"FINISHED"}


class FDT_OT_batch_preset_apply(bpy.types.Operator):
    bl_idname = "fdt.batch_preset_apply"
    bl_label = "Apply Preset"
    bl_options = {"REGISTER", "UNDO"}

    name: StringProperty(name="Preset", options={"SKIP_SAVE"})

    def execute(self, context):
        if not batch_presets.apply_preset(_settings(context), self.name):
            self.report({"WARNING"}, f"Preset not found: {self.name}")
            return {"CANCELLED"}
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# GAMEMAT / Layer Preset search + Pre-GameMat
# ---------------------------------------------------------------------------

_SEARCH_TARGETS = {
    "PRE_GAMEMAT": ("", "pre_gamemat", "GAMEMAT"),
    "CONVEX_GAMEMAT": ("gen_convex", "gamemat", "GAMEMAT"),
    "CONVEX_LAYER": ("gen_convex", "layer_preset", "LAYER"),
}
_search_items: list = []


def _search_value_items(self, context):
    _sub, _attr, source = _SEARCH_TARGETS.get(self.target, ("", "", "GAMEMAT"))
    names = batch_integrations.gamemat_names(context) if source == "GAMEMAT" \
        else batch_integrations.layer_preset_names(context)
    items = [(n, n, "") for n in names] or [("NONE", "No items found (open Red Panda or provide the JSON file)", "")]
    _search_items[:] = items
    return _search_items


class FDT_OT_batch_enum_search(bpy.types.Operator):
    bl_idname = "fdt.batch_enum_search"
    bl_label = "Search"
    bl_description = "Search for a GAMEMAT / Layer Preset"
    bl_property = "value"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    target: StringProperty(options={"SKIP_SAVE", "HIDDEN"})
    value: EnumProperty(items=_search_value_items, options={"SKIP_SAVE"})

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if self.value == "NONE" or self.target not in _SEARCH_TARGETS:
            return {"CANCELLED"}
        sub, attr, _src = _SEARCH_TARGETS[self.target]
        owner = getattr(_settings(context), sub) if sub else _settings(context)
        setattr(owner, attr, self.value)
        tag_redraw(context)
        return {"FINISHED"}


class FDT_OT_batch_pre_gamemat_apply(bpy.types.Operator):
    bl_idname = "fdt.batch_pre_gamemat_apply"
    bl_label = "Set Pre-GameMat"
    bl_description = 'Add the "Pre-gamemat" custom property to the selected objects to override the GAMEMAT in S4'
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        props = _settings(context)
        gm = props.pre_gamemat.strip()
        if not gm:
            self.report({"WARNING"}, "No GameMat selected yet")
            return {"CANCELLED"}
        targets = [o for o in context.selected_objects if o.type == "MESH"]
        if not targets:
            self.report({"WARNING"}, "No mesh selected")
            return {"CANCELLED"}
        for obj in targets:
            obj["Pre-gamemat"] = gm
        entry = next((e for e in props.pre_gamemat_list if e.gamemat == gm), None)
        if entry is None:
            entry = props.pre_gamemat_list.add()
            entry.gamemat = gm
        names = {n.strip() for n in entry.object_names.split(",") if n.strip()}
        names.update(o.name for o in targets)
        entry.object_names = ",".join(sorted(names))
        self.report({"INFO"}, f'Set Pre-gamemat="{gm}" on {len(targets)} object(s)')
        return {"FINISHED"}


class FDT_OT_batch_pre_gamemat_select(bpy.types.Operator):
    bl_idname = "fdt.batch_pre_gamemat_select"
    bl_label = "Select Pre-GameMat Objects"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    gamemat: StringProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        entry = next((e for e in _settings(context).pre_gamemat_list if e.gamemat == self.gamemat), None)
        if entry is None:
            return {"CANCELLED"}
        names = [n.strip() for n in entry.object_names.split(",") if n.strip()]
        return bpy.ops.fdt.batch_select_objects(names=",".join(names))


class FDT_OT_batch_pre_gamemat_clear(bpy.types.Operator):
    bl_idname = "fdt.batch_pre_gamemat_clear"
    bl_label = "Clear Pre-GameMat"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    gamemat: StringProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        lst = _settings(context).pre_gamemat_list
        for i, e in enumerate(lst):
            if e.gamemat == self.gamemat:
                for n in e.object_names.split(","):
                    obj = bpy.data.objects.get(n.strip())
                    if obj is not None and obj.get("Pre-gamemat") == self.gamemat:
                        del obj["Pre-gamemat"]
                lst.remove(i)
                return {"FINISHED"}
        return {"CANCELLED"}


# ---------------------------------------------------------------------------
# Results helpers
# ---------------------------------------------------------------------------


class FDT_OT_batch_select_objects(bpy.types.Operator):
    bl_idname = "fdt.batch_select_objects"
    bl_label = "Select"
    bl_description = "Select objects from the results list"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    names: StringProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        ensure_object_mode(context)
        objs = [bpy.data.objects.get(n.strip()) for n in self.names.split(",")]
        objs = [o for o in objs if o is not None and o.name in context.view_layer.objects]
        if not objs:
            self.report({"WARNING"}, "Object not found (it may have been deleted or renamed)")
            return {"CANCELLED"}
        for o in context.view_layer.objects:
            o.select_set(False)
        for o in objs:
            o.hide_set(False)
            o.select_set(True)
        context.view_layer.objects.active = objs[0]
        return {"FINISHED"}


class FDT_OT_batch_copy_errors(bpy.types.Operator):
    bl_idname = "fdt.batch_copy_errors"
    bl_label = "Copy All Errors & Warnings"
    bl_description = "Copy all errors and warnings (including object-level ones) to the clipboard"

    def execute(self, context):
        data = batch.load_report(context.scene) or {}
        lines = ["=== FDT Batch Error Report ==="]
        if data.get("blocked"):
            lines.append(data["blocked"])
        for st in data.get("steps", []):
            if st.get("status") not in ("FAILED", "WARNING"):
                continue
            lines.append(f"\n[{st['status']}] {st['label']}")
            if st.get("error"):
                lines.append(f"  Step Error: {st['error']}")
            for o in st.get("objects", []):
                if o["status"] in ("FAILED", "WARNING"):
                    lines.append(f"  [{o['status']}] {o['name']}: {o['message']}")
        context.window_manager.clipboard = "\n".join(lines)
        self.report({"INFO"}, f"Copied {sum(1 for l in lines if l.startswith('  ['))} item(s) to clipboard")
        return {"FINISHED"}


CLASSES = (
    FDT_OT_batch_run,
    FDT_OT_batch_export_anyway,
    FDT_OT_batch_clear_report,
    FDT_OT_batch_preflight,
    FDT_OT_batch_rebake,
    FDT_OT_batch_preset_save,
    FDT_OT_batch_preset_update,
    FDT_OT_batch_preset_delete,
    FDT_OT_batch_preset_reload,
    FDT_OT_batch_preset_apply,
    FDT_OT_batch_enum_search,
    FDT_OT_batch_pre_gamemat_apply,
    FDT_OT_batch_pre_gamemat_select,
    FDT_OT_batch_pre_gamemat_clear,
    FDT_OT_batch_select_objects,
    FDT_OT_batch_copy_errors,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
