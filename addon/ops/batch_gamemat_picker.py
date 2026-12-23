"""Poka-Yoke Game MAT Picker Popup Modal (``fdt.batch_gamemat_picker``) for Blender 5.2+.

Reusable across both the GPU N-Panel (``FDT UI POC``) and the native ``panel_batch.py``
for ``Prep -> Pre-game MAT`` (``target="PREP"``) and ``S4 Convex -> Game MAT`` (``target="CONVEX"``).
"""

from __future__ import annotations

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, IntProperty, StringProperty

from ..core import batch_common, batch_gamemat

_CATEGORY_ITEMS = (
    ("ALL", "All", "Show all Game MAT entries"),
    ("CONCRETE", "Concrete", "Concrete & plaster materials"),
    ("BRICK", "Brick", "Brick & masonry materials"),
    ("METAL", "Metal", "Metal & steel materials"),
    ("WOOD", "Wood", "Wood & timber materials"),
)

_TARGET_ITEMS = (
    ("PREP", "Pre-game MAT", "Assign to Batch Prep Pre-game MAT"),
    ("CONVEX", "S4 Convex Game MAT", "Assign to S4 Generate Convex Game MAT"),
)


def _match_category(entry: batch_gamemat.GameMatEntry, category: str) -> bool:
    if category == "ALL":
        return True
    hay = f"{entry.name} {entry.resource_path}".lower()
    if category == "CONCRETE":
        return any(k in hay for k in ("concrete", "plaster", "cement", "stucco", "stone"))
    if category == "BRICK":
        return any(k in hay for k in ("brick", "masonry", "tile", "block"))
    if category == "METAL":
        return any(k in hay for k in ("metal", "steel", "iron", "rebar", "alu", "tin"))
    if category == "WOOD":
        return any(k in hay for k in ("wood", "timber", "plank", "board", "ply"))
    return True


def filter_gamemat_entries(
    entries: list[batch_gamemat.GameMatEntry],
    query: str = "",
    category: str = "ALL",
) -> list[batch_gamemat.GameMatEntry]:
    """Filter Game MAT DB entries by category chip and search query (name / path / GUID)."""
    q = str(query or "").strip().lower()
    out: list[batch_gamemat.GameMatEntry] = []
    for entry in entries:
        if not _match_category(entry, category):
            continue
        if q:
            hay = f"{entry.name} {entry.resource_path} {entry.guid}".lower()
            if q not in hay:
                continue
        out.append(entry)
    return out


class FDT_BatchGameMatPickerItem(bpy.types.PropertyGroup):
    name: StringProperty(name="Name", default="")
    guid: StringProperty(name="GUID", default="")
    resource_path: StringProperty(name="Path", default="")
    material_name: StringProperty(name="Material Key", default="")


class FDT_UL_batch_gamemat_picker(bpy.types.UIList):
    """Scrollable Game MAT list showing name, resource folder, and GUID."""

    def draw_item(
        self,
        context,
        layout,
        data,
        item,
        icon,
        active_data,
        active_propname,
        index,
    ) -> None:
        row = layout.row(align=True)
        row.label(text=item.name or item.material_name, icon="MATERIAL")
        sub = row.row(align=True)
        sub.alignment = "RIGHT"
        short_guid = (item.guid[:8] + "…") if len(item.guid) > 8 else item.guid
        path_hint = item.resource_path.rsplit("/", 1)[-1] if item.resource_path else ""
        meta = f"{path_hint} · {short_guid}" if path_hint else short_guid
        sub.label(text=meta)


def _sync_picker_items(op, context) -> None:
    entries = batch_gamemat.load_database()
    filtered = filter_gamemat_entries(entries, query=op.search_query, category=op.category)
    op.total_db_count = len(entries)
    op.items.clear()
    for entry in filtered:
        it = op.items.add()
        it.name = entry.name
        it.guid = entry.guid
        it.resource_path = entry.resource_path
        it.material_name = entry.material_name
    if op.active_index >= len(op.items):
        op.active_index = max(0, len(op.items) - 1)


def _on_filter_changed(self, context) -> None:
    _sync_picker_items(self, context)


class FDT_OT_batch_gamemat_picker(bpy.types.Operator):
    """Browse, search, and pick a Game Material directly from the local Game MAT DB."""

    bl_idname = "fdt.batch_gamemat_picker"
    bl_label = "Select Game Material"
    bl_description = "Search and pick a Game Material from the scanned Game MAT database"
    bl_options = {"REGISTER", "UNDO"}

    target: EnumProperty(name="Target", items=_TARGET_ITEMS, default="PREP")
    search_query: StringProperty(
        name="Search",
        description="Filter by material name, folder path, or GUID",
        default="",
        update=_on_filter_changed,
    )
    category: EnumProperty(
        name="Category",
        items=_CATEGORY_ITEMS,
        default="ALL",
        update=_on_filter_changed,
    )
    assign_immediately: BoolProperty(
        name="Assign to Selected Meshes",
        description="Immediately bind the selected Game MAT to selected mesh objects (Prep mode)",
        default=True,
    )
    items: CollectionProperty(type=FDT_BatchGameMatPickerItem)
    active_index: IntProperty(name="Active Index", default=0, min=0)
    total_db_count: IntProperty(name="Total DB Count", default=0, min=0)

    def invoke(self, context, event):
        self.search_query = ""
        self.category = "ALL"
        _sync_picker_items(self, context)
        # Pre-select currently configured material if present
        props = getattr(context.scene, "fdt_batch", None)
        current_key = ""
        if props is not None:
            current_key = props.prep.pre_gamemat if self.target == "PREP" else props.gen_convex.gamemat
        if current_key:
            for idx, it in enumerate(self.items):
                if it.material_name == current_key or it.name == current_key:
                    self.active_index = idx
                    break
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context) -> None:
        layout = self.layout
        props = getattr(context.scene, "fdt_batch", None)

        # Folder selector + Scan DB right inside the modal (Poka-Yoke: no dead end when empty)
        if props is not None:
            f_row = layout.row(align=True)
            f_row.prop(props.game_mat, "scan_folder", text="DB Folder")
            f_row.operator("fdt.batch_gamemat_scan", text="Scan DB", icon="FILE_REFRESH")

        # Refresh displayed items if DB count changed after pressing Scan DB
        live_count = len(batch_gamemat.load_database())
        if live_count != self.total_db_count:
            _sync_picker_items(self, context)

        # Header summary
        hdr = layout.row(align=True)
        hdr.label(text=f"Game MAT DB ({self.total_db_count} entries)", icon="MATERIAL")

        # Empty DB Poka-Yoke state
        if self.total_db_count == 0:
            box = layout.box()
            box.alert = True
            box.label(text="No Game MATs loaded yet", icon="ERROR")
            box.label(text="Choose a DB Folder above (e.g. tests/fixtures/dummy_gamemat_db), then click Scan DB.")
            return

        # Search input + Category filter chips
        s_row = layout.row(align=True)
        s_row.prop(self, "search_query", text="", icon="VIEWZOOM", placeholder="Search by name, folder, or GUID...")

        cat_row = layout.row(align=True)
        cat_row.prop(self, "category", expand=True)

        # Scrollable list or zero-match state
        if len(self.items) == 0:
            box = layout.box()
            box.label(text="No materials match your filter", icon="INFO")
            return

        layout.template_list(
            "FDT_UL_batch_gamemat_picker",
            "",
            self,
            "items",
            self,
            "active_index",
            rows=8,
            maxrows=10,
        )

        # Full assigned name preview strip (prevents truncation)
        if 0 <= self.active_index < len(self.items):
            sel = self.items[self.active_index]
            prev = layout.box()
            prev.label(text=f"Assigned: {sel.material_name}", icon="CHECKMARK")
            if sel.resource_path:
                sub = prev.row()
                sub.enabled = False
                sub.label(text=sel.resource_path)

        if self.target == "PREP":
            layout.prop(self, "assign_immediately")

    def execute(self, context):
        props = getattr(context.scene, "fdt_batch", None)
        if props is None:
            self.report({"ERROR"}, "Batch settings not registered")
            return {"CANCELLED"}
        if not (0 <= self.active_index < len(self.items)):
            self.report({"WARNING"}, "No Game Material selected")
            return {"CANCELLED"}

        chosen = self.items[self.active_index]
        if self.target == "CONVEX":
            props.gen_convex.gamemat = chosen.material_name
            self.report({"INFO"}, f"S4 Convex Game MAT set: {chosen.material_name}")
            return {"FINISHED"}

        props.prep.pre_gamemat = chosen.material_name
        assigned = 0
        if self.assign_immediately:
            entry = batch_gamemat.find_entry(chosen.material_name)
            if entry is not None:
                for obj in getattr(context, "selected_objects", []) or []:
                    if obj.type != "MESH":
                        continue
                    obj[batch_common.PRE_GAMEMAT_PROP] = entry.material_name
                    batch_gamemat.assign_game_material(obj, entry, replace_all=False)
                    assigned += 1
        if assigned > 0:
            self.report({"INFO"}, f"Selected & assigned {chosen.material_name} to {assigned} mesh(es)")
        else:
            self.report({"INFO"}, f"Pre-game MAT set: {chosen.material_name}")
        return {"FINISHED"}


class FDT_OT_batch_pick_folder(bpy.types.Operator):
    """Native Blender folder browser for Game MAT DB, S7 Bake Path, or S8 Export Path."""

    bl_idname = "fdt.batch_pick_folder"
    bl_label = "Select Folder"
    bl_description = "Browse for a folder path"

    target: EnumProperty(
        name="Target",
        items=(
            ("GAMEMAT", "Game MAT DB Folder", "Set Game MAT DB scan folder and scan"),
            ("EXPORT", "Export Folder", "Set S8 Export output folder"),
            ("BAKE", "Bake Folder", "Set S7 Custom Bake output folder"),
        ),
        default="GAMEMAT",
    )
    reopen_modal_target: StringProperty(name="Reopen Modal Target", default="")
    directory: StringProperty(name="Directory", subtype="DIR_PATH", default="")

    def invoke(self, context, event):
        props = getattr(context.scene, "fdt_batch", None)
        if props is not None:
            if self.target == "EXPORT":
                self.directory = props.export.export_path
            elif self.target == "BAKE":
                self.directory = props.bake_mlod.custom_bake_path
            else:
                self.directory = props.game_mat.scan_folder
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        props = getattr(context.scene, "fdt_batch", None)
        if props is None:
            self.report({"ERROR"}, "Batch settings not registered")
            return {"CANCELLED"}
        chosen = self.directory.strip()
        if not chosen:
            return {"CANCELLED"}
        if self.target == "EXPORT":
            props.export.export_path = chosen
            self.report({"INFO"}, f"Export Path set: {chosen}")
            return {"FINISHED"}
        if self.target == "BAKE":
            props.bake_mlod.custom_bake_path = chosen
            self.report({"INFO"}, f"Bake Path set: {chosen}")
            return {"FINISHED"}
        props.game_mat.scan_folder = chosen
        summary = batch_gamemat.scan_and_update(props.game_mat)
        level = "INFO" if summary.get("ok") else "WARNING"
        self.report({level}, summary.get("message", f"DB Folder set: {chosen}"))
        if self.reopen_modal_target in {"PREP", "CONVEX"}:
            reopen_tgt = self.reopen_modal_target

            def _reopen() -> None:
                bpy.ops.fdt.gpu_gamemat_modal("INVOKE_DEFAULT", target=reopen_tgt)
                return None

            bpy.app.timers.register(_reopen, first_interval=0.05)
        return {"FINISHED"}


class FDT_OT_batch_edit_number(bpy.types.Operator):
    """Direct keyboard numeric input for Batch GPU UI number boxes (LOD, Stop, Min, Max)."""

    bl_idname = "fdt.batch_edit_number"
    bl_label = "Set Value"
    bl_description = "Type an exact numeric value"

    field: EnumProperty(
        name="Field",
        items=(
            ("LOD_COUNT", "LOD Count", ""),
            ("LOD_STOP", "LOD Face Stop", ""),
            ("SIZE_MIN", "Min Size (m)", ""),
            ("SIZE_MAX", "Max Size (m)", ""),
        ),
        default="LOD_COUNT",
    )
    int_value: IntProperty(name="Value", default=2, min=1, max=10000)
    float_value: bpy.props.FloatProperty(name="Value (m)", default=0.05, min=0.0, max=100.0, precision=3)

    def invoke(self, context, event):
        props = getattr(context.scene, "fdt_batch", None)
        if props is not None:
            if self.field == "LOD_COUNT":
                self.int_value = int(props.lod.lod_count)
            elif self.field == "LOD_STOP":
                self.int_value = int(props.lod.lod_face_stop)
            elif self.field == "SIZE_MIN":
                self.float_value = float(props.prep.size_min)
            else:
                self.float_value = float(props.prep.size_max)
        return context.window_manager.invoke_props_dialog(self, width=260)

    def draw(self, context) -> None:
        if self.field in {"LOD_COUNT", "LOD_STOP"}:
            lbl = "LOD Count (1-8)" if self.field == "LOD_COUNT" else "Face Stop"
            self.layout.prop(self, "int_value", text=lbl)
        else:
            lbl = "Min Size (m)" if self.field == "SIZE_MIN" else "Max Size (m)"
            self.layout.prop(self, "float_value", text=lbl)

    def execute(self, context):
        props = getattr(context.scene, "fdt_batch", None)
        if props is None:
            return {"CANCELLED"}
        if self.field == "LOD_COUNT":
            props.lod.lod_count = max(1, min(8, int(self.int_value)))
        elif self.field == "LOD_STOP":
            props.lod.lod_face_stop = max(10, int(self.int_value))
        elif self.field == "SIZE_MIN":
            props.prep.size_min = max(0.0, float(self.float_value))
        else:
            props.prep.size_max = max(float(props.prep.size_min), float(self.float_value))
        return {"FINISHED"}


class FDT_OT_batch_edit_text(bpy.types.Operator):
    """Quick native text-input dialog for S2 Input Name or Preset Name from the GPU N-Panel."""

    bl_idname = "fdt.batch_edit_text"
    bl_label = "Edit Text"
    bl_description = "Edit Batch text property"

    field: EnumProperty(
        name="Field",
        items=(
            ("INPUT_NAME", "S2 Input Name", "Edit S2 Rename Input Name"),
            ("PRESET_NAME", "Preset Name", "Edit Batch Preset Name"),
        ),
        default="INPUT_NAME",
    )
    value: StringProperty(name="Value", default="")

    def invoke(self, context, event):
        props = getattr(context.scene, "fdt_batch", None)
        if props is not None:
            self.value = props.fix_name.input_name if self.field == "INPUT_NAME" else props.preset_name
        return context.window_manager.invoke_props_dialog(self, width=320)

    def draw(self, context) -> None:
        lbl = "S2 Input Name" if self.field == "INPUT_NAME" else "Preset Name"
        self.layout.prop(self, "value", text=lbl)

    def execute(self, context):
        props = getattr(context.scene, "fdt_batch", None)
        if props is None:
            return {"CANCELLED"}
        if self.field == "INPUT_NAME":
            props.fix_name.input_name = self.value.strip()
        else:
            props.preset_name = self.value.strip()
        return {"FINISHED"}


CLASSES = (
    FDT_BatchGameMatPickerItem,
    FDT_UL_batch_gamemat_picker,
    FDT_OT_batch_gamemat_picker,
    FDT_OT_batch_pick_folder,
    FDT_OT_batch_edit_number,
    FDT_OT_batch_edit_text,
)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
