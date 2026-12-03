"""Operators for the Red Panda tools ported into FullDestruc (Naming / Cleanup / Type View).

Every operator is a thin wrapper around ``core.cleanup`` / ``core.naming`` /
``core.type_visibility`` so the N-Panel, Qt window and tests
share the same behavior.
"""

from __future__ import annotations

import bpy
from bpy.props import EnumProperty, StringProperty

from ..core import cleanup, naming, type_visibility


def _ensure_object_mode(context) -> None:
    if context.mode != "OBJECT" and context.active_object is not None:
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
        except RuntimeError:
            pass


def _redraw(context) -> None:
    wm = getattr(context, "window_manager", None)
    for window in getattr(wm, "windows", []):
        for area in window.screen.areas:
            area.tag_redraw()


def _svn_root(context) -> str:
    addon = context.preferences.addons.get(__package__.rsplit(".", 1)[0])
    prefs = getattr(addon, "preferences", None) if addon else None
    return str(getattr(prefs, "svn_texture_path", "") or "")


# ---------------------------------------------------------------------------
# Cleanup (Phase 4)
# ---------------------------------------------------------------------------


def _cleanup_targets(context):
    opts = context.scene.fdt_cleanup
    return cleanup.resolve_scope_objects(context, opts.scope, suffix=opts.suffix)


class FDT_OT_find_texture(bpy.types.Operator):
    bl_idname = "fdt.find_texture"
    bl_label = "Find Texture"
    bl_description = "Find missing texture files in the SVN folder (indexed once) and relink them per Scope"
    bl_options = {"REGISTER", "UNDO"}

    rebuild_index: bpy.props.BoolProperty(name="Rebuild Index", default=False, options={"SKIP_SAVE"})

    def execute(self, context):
        root = _svn_root(context)
        if not root:
            self.report({"WARNING"}, "Set the SVN Texture Folder first (FullDestruc Preferences)")
            return {"CANCELLED"}
        if self.rebuild_index:
            cleanup.build_texture_index(root, force=True)
        objs = _cleanup_targets(context)
        rep = cleanup.relink_missing_textures(cleanup.collect_materials(objs), root)
        context.scene.fdt_cleanup.last_report = rep.summary()
        level = {"WARNING"} if rep.missing else {"INFO"}
        msg = rep.summary()
        if rep.missing:
            msg += " — " + ", ".join(rep.missing[:4]) + (" …" if len(rep.missing) > 4 else "")
        self.report(level, msg)
        return {"FINISHED"}


class FDT_OT_delete_faces_by_material(bpy.types.Operator):
    bl_idname = "fdt.delete_faces_by_material"
    bl_label = "Delete Faces by Material"
    bl_description = "Delete every face using the selected material per Scope (Object / Collection / Suffix / Scene), then remove the emptied slots"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        opts = context.scene.fdt_cleanup
        if opts.delete_material is None:
            self.report({"WARNING"}, "Select a material first")
            return {"CANCELLED"}
        _ensure_object_mode(context)
        faces, meshes = cleanup.delete_faces_by_material(
            _cleanup_targets(context), opts.delete_material, match_numbered=opts.delete_match_numbered
        )
        opts.last_report = f"Deleted {faces} face(s) in {meshes} mesh(es)"
        self.report({"INFO"}, opts.last_report)
        return {"FINISHED"}


class FDT_OT_replace_material(bpy.types.Operator):
    bl_idname = "fdt.replace_material"
    bl_label = "Replace Material"
    bl_description = "Replace the old material with the new one per Scope and merge duplicate slots"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        opts = context.scene.fdt_cleanup
        if opts.replace_source is None or opts.replace_target is None:
            self.report({"WARNING"}, "Select Old and New first")
            return {"CANCELLED"}
        if opts.replace_source == opts.replace_target:
            self.report({"WARNING"}, "Old and New are the same material")
            return {"CANCELLED"}
        slots, meshes = cleanup.replace_material(
            _cleanup_targets(context),
            opts.replace_source,
            opts.replace_target,
            match_numbered=opts.replace_match_numbered,
            merge_slots=opts.replace_merge_slots,
        )
        opts.last_report = f"Replaced {slots} slot(s) in {meshes} mesh(es)"
        self.report({"INFO"} if slots else {"WARNING"}, opts.last_report)
        return {"FINISHED"}


class FDT_OT_fix_material_slots(bpy.types.Operator):
    bl_idname = "fdt.fix_material_slots"
    bl_label = "Fix Material Slots"
    bl_description = "Fix only pieces with faces pointing at empty/out-of-range slots, and delete None slots (does not pad extra slots)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        opts = context.scene.fdt_cleanup
        _ensure_object_mode(context)
        rep = cleanup.fix_material_slots(_cleanup_targets(context), opts.fix_fallback)
        opts.last_report = (
            f"Fixed {rep.meshes_fixed} mesh(es) · {rep.faces_fixed} face(s) · removed {rep.empty_slots_removed} empty slot(s)"
            f" · already clean {rep.skipped_clean}"
        )
        self.report({"INFO"}, opts.last_report)
        return {"FINISHED"}


class FDT_OT_cleanup_checklist(bpy.types.Operator):
    bl_idname = "fdt.cleanup_checklist"
    bl_label = "Run Cleanup"
    bl_description = "Run the ticked cleanup items (Enfusion Blender Tools style) per Scope"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        opts = context.scene.fdt_cleanup
        _ensure_object_mode(context)
        res = cleanup.run_checklist(_cleanup_targets(context), opts)
        if not res:
            self.report({"WARNING"}, "No checklist items are ticked yet")
            return {"CANCELLED"}
        opts.last_report = ", ".join(f"{k} {v}" for k, v in res.items())
        self.report({"INFO"}, opts.last_report)
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Naming (Phase 2)
# ---------------------------------------------------------------------------


class FDT_OT_set_name_id(bpy.types.Operator):
    bl_idname = "fdt.set_name_id"
    bl_label = "Set Name ID"
    bl_description = "Attach _FDST_ID- / _VIS- / _LOD# to the selected pieces (names stay under 63 chars and never collide)"
    bl_options = {"REGISTER", "UNDO"}

    action: EnumProperty(
        items=(
            ("SET", "Set", "Set ID and VIS from the fields (empty = keep the existing value)"),
            ("ID_ONLY", "ID", "Set ID only"),
            ("VIS_ONLY", "VIS", "Set VIS only"),
            ("CLEAR_VIS", "Clear VIS", "Remove VIS, keep ID"),
            ("LOD_ONLY", "LOD", "Set LOD only"),
        ),
        default="SET",
        options={"SKIP_SAVE"},
    )

    def execute(self, context):
        opts = context.scene.fdt_naming
        sel = [o for o in context.selected_objects if o is not None]
        if not sel:
            self.report({"WARNING"}, "Select at least 1 piece")
            return {"CANCELLED"}
        id_tok = naming.sanitize_condition(opts.id_text)
        vis_tok = naming.sanitize_condition(opts.vis_text)
        if opts.vis_text.strip() and not naming.is_valid_vis(opts.vis_text.strip()):
            self.report({"ERROR"}, "VIS may only contain letters, digits and ! ^ @ #")
            return {"CANCELLED"}
        if self.action == "LOD_ONLY":
            n = naming.apply_lod_suffix(sel, opts.set_lod)
        else:
            kwargs = {"lod_choice": opts.set_lod}
            if self.action in {"SET", "ID_ONLY"} and id_tok:
                kwargs["id_token"] = id_tok
            if self.action in {"SET", "VIS_ONLY"} and vis_tok:
                kwargs["vis_token"] = vis_tok
            if self.action == "CLEAR_VIS":
                kwargs["clear_vis"] = True
            if len(kwargs) == 1 and self.action != "SET":
                self.report({"WARNING"}, "The ID / VIS fields are empty")
                return {"CANCELLED"}
            n = naming.set_name_condition(sel, **kwargs)
        opts.last_report = f"Renamed {n} piece(s)"
        self.report({"INFO"}, opts.last_report)
        return {"FINISHED"}


class FDT_OT_validate_name(bpy.types.Operator):
    bl_idname = "fdt.validate_name"
    bl_label = "Validate Name"
    bl_description = (
        "FDST Validate Name: Fix socket (before every step) → Name Base → LOD → delete faceless pieces → Clean .### → Merge "
        "— works in every mode and keeps names under 63 chars while syncing EBT_SocketName"
    )
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        opts = context.scene.fdt_naming
        if not any((opts.use_fix_socket, opts.use_rename_base, opts.use_lod_suffix, opts.use_delete_no_polygon,
                    opts.use_clean_duplicate, opts.use_merge)):
            self.report({"WARNING"}, "Tick at least 1 option")
            return {"CANCELLED"}
        if opts.use_rename_base and not opts.base_name.strip():
            self.report({"WARNING"}, "Enter a Base name first")
            return {"CANCELLED"}
        objs = naming.resolve_scope(context, opts.scope)
        if not objs:
            self.report({"WARNING"}, "No objects found in this Scope")
            return {"CANCELLED"}
        _ensure_object_mode(context)
        rep = naming.run_validate(context, objs, opts)
        opts.last_report = " · ".join(rep.lines())
        self.report({"INFO"}, opts.last_report)
        return {"FINISHED"}


class FDT_OT_merge_same_condition(bpy.types.Operator):
    bl_idname = "fdt.merge_same_condition"
    bl_label = "Merge Same Condition"
    bl_description = "Merge meshes with matching LOD / ID / VIS (hidden pieces can be merged too; never touches originals in the Vault)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        opts = context.scene.fdt_naming
        objs = naming.resolve_scope(context, opts.scope)
        if not objs:
            self.report({"WARNING"}, "No objects found in this Scope")
            return {"CANCELLED"}
        _ensure_object_mode(context)
        rep = naming.merge_same_condition(context, objs, opts.merge_prefix)
        if rep.merged:
            naming.enforce_name_limit([bpy.data.objects[n] for n in rep.merged if n in bpy.data.objects])
            opts.last_report = "Merged: " + ", ".join(rep.merged[:6]) + (" …" if len(rep.merged) > 6 else "")
        else:
            opts.last_report = "No groups to merge"
        self.report({"INFO"}, opts.last_report)
        return {"FINISHED"}


# ---------------------------------------------------------------------------
# Type view filter
# ---------------------------------------------------------------------------


class FDT_OT_type_view_refresh(bpy.types.Operator):
    bl_idname = "fdt.type_view_refresh"
    bl_label = "Refresh Type View"
    bl_description = "Scan for new zones (ID-) and apply the visibility filter again"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        settings = context.scene.fdt_type_view
        type_visibility.sync_zone_items(settings, context.scene)
        hidden, shown = type_visibility.apply(context, settings) if settings.enabled else (0, 0)
        self.report({"INFO"}, f"{len(settings.zones)} zone(s) · {hidden} hidden · {shown} shown")
        _redraw(context)
        return {"FINISHED"}


class FDT_OT_type_view_zone_solo(bpy.types.Operator):
    bl_idname = "fdt.type_view_zone_solo"
    bl_label = "Solo Zone"
    bl_description = "Show only this zone (press again = show all zones)"
    bl_options = {"REGISTER", "UNDO"}

    token: StringProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        settings = context.scene.fdt_type_view
        solo_now = all((z.visible == (z.token == self.token)) for z in settings.zones)
        for z in settings.zones:
            z["visible"] = True if solo_now else (z.token == self.token)
        if settings.enabled:
            type_visibility.apply(context, settings)
        _redraw(context)
        return {"FINISHED"}


CLASSES = (
    FDT_OT_find_texture,
    FDT_OT_delete_faces_by_material,
    FDT_OT_replace_material,
    FDT_OT_fix_material_slots,
    FDT_OT_cleanup_checklist,
    FDT_OT_set_name_id,
    FDT_OT_validate_name,
    FDT_OT_merge_same_condition,
    FDT_OT_type_view_refresh,
    FDT_OT_type_view_zone_solo,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
