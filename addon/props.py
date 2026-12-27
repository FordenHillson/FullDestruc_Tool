"""Scene properties for FullDestruc_Tool."""

from __future__ import annotations

import bpy
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)

from .core import apple_bite, rebar_state
from .core.session import DEFAULT_CUTTER_COLOR, normalize_rgba

_BAR_SIZE_ITEMS = [
    ("RB6", "RB6", "6 mm bar diameter"),
    ("RB9", "RB9", "9 mm bar diameter"),
    ("DB10", "DB10", "10 mm bar diameter"),
    ("DB12", "DB12", "12 mm bar diameter — most common size"),
    ("DB16", "DB16", "16 mm bar diameter"),
    ("DB20", "DB20", "20 mm bar diameter"),
    ("DB25", "DB25", "25 mm bar diameter"),
    ("CUSTOM", "Custom", "Type your own diameter in millimetres — default 40 mm (same as Red Panda)"),
]

# One friendly control replaces the three per-axis spacing fields for normal use.
DENSITY_SPACING_MM = {
    "FINE": 75.0,
    "STANDARD": 150.0,
    "COARSE": 250.0,
    "SPARSE": 400.0,
}
_DENSITY_ITEMS = [
    ("FINE", "Fine · 75 mm", "Dense spacing — good for small surfaces"),
    ("STANDARD", "Standard · 150 mm", "General-purpose spacing"),
    ("COARSE", "Coarse · 250 mm", "Wide spacing — bars look sparse"),
    ("SPARSE", "Sparse · 400 mm", "Very wide spacing — few bars"),
    ("CUSTOM", "Custom", "Set your own spacing in the Advanced section"),
]
_LOADING_DENSITY = False
_SYNCING_ACTIVE_COLOR = False


def set_active_color_silent(settings, rgba: tuple[float, float, float, float]) -> None:
    """Update ``settings.active_cutter_color`` without triggering selected-cutter repaint."""
    global _SYNCING_ACTIVE_COLOR
    if settings is None:
        return
    col = normalize_rgba(rgba)
    _SYNCING_ACTIVE_COLOR = True
    try:
        settings.active_cutter_color = (col[0], col[1], col[2], 1.0)
    finally:
        _SYNCING_ACTIVE_COLOR = False


def _on_active_color_changed(self, context):
    """Apply explicit brush-color changes to any currently selected Apple Bite cutters."""
    if _SYNCING_ACTIVE_COLOR:
        return
    if context is None or getattr(context, "scene", None) is None:
        return
    selected = apple_bite.get_selected_session_cutters(context)
    if not selected:
        return
    apple_bite.set_cutters_color(context, selected, tuple(self.active_cutter_color), update_brush=False)


def _get_selected_cutter_name(self) -> str:
    ctx = getattr(bpy, "context", None)
    cutter = apple_bite.get_active_session_cutter(ctx)
    return cutter.name if cutter is not None else ""


def _set_selected_cutter_name(self, value: str) -> None:
    ctx = getattr(bpy, "context", None)
    cutter = apple_bite.get_active_session_cutter(ctx)
    if cutter is None:
        return
    desired = str(value or "").strip()
    if desired and desired != cutter.name:
        apple_bite.rename_cutter(ctx, cutter, desired)


def _get_selected_cutter_color(self):
    ctx = getattr(bpy, "context", None)
    cutter = apple_bite.get_active_session_cutter(ctx)
    if cutter is not None:
        rgba = apple_bite.get_cutter_color(cutter)
        return (rgba[0], rgba[1], rgba[2], 1.0)
    rgba = normalize_rgba(getattr(self, "active_cutter_color", DEFAULT_CUTTER_COLOR))
    return (rgba[0], rgba[1], rgba[2], 1.0)


def _set_selected_cutter_color(self, value) -> None:
    rgba = normalize_rgba(value)
    set_active_color_silent(self, rgba)
    ctx = getattr(bpy, "context", None)
    selected = apple_bite.get_selected_session_cutters(ctx)
    if selected:
        apple_bite.set_cutters_color(ctx, selected, rgba, update_brush=False)


def _on_live_setting_changed(self, context):
    if context is not None and context.scene is not None:
        apple_bite.rebuild_session(context)


def _on_global_rough_changed(self, context):
    if context is not None and context.scene is not None:
        apple_bite.set_all_cutters_rough(context, bool(self.enable_rough))


def _on_rebar_setting_changed(self, context):
    """Schedule a rebar preview — never build geometry inside a callback."""
    from .ops import rebar_ops

    rebar_ops.request_rebuild()


def _on_rebar_bar_size_changed(self, context):
    """Preset diameters stay in sync with the manual diameter field."""
    size = str(getattr(self, "bar_size", "CUSTOM") or "CUSTOM")
    if size in rebar_state.BAR_SIZES:
        try:
            self.diameter_mm = rebar_state.BAR_SIZES[size]
        except Exception:
            pass
    _on_rebar_setting_changed(self, context)


def _on_rebar_density_changed(self, context):
    """One dropdown fills all three spacing fields; no geometry work here."""
    global _LOADING_DENSITY
    preset = str(getattr(self, "density_preset", "SPARSE") or "SPARSE")
    spacing = DENSITY_SPACING_MM.get(preset)
    if spacing is None:
        _on_rebar_setting_changed(self, context)
        return
    _LOADING_DENSITY = True
    try:
        self.spacing_x = spacing
        self.spacing_y = spacing
        self.spacing_z = spacing
    finally:
        _LOADING_DENSITY = False
    _on_rebar_setting_changed(self, context)


def _on_rebar_spacing_changed(self, context):
    """Editing the detailed fields switches the friendly dropdown to Custom."""
    if not _LOADING_DENSITY:
        try:
            if str(getattr(self, "density_preset", "")) != "CUSTOM":
                self.density_preset = "CUSTOM"
        except Exception:
            pass
    _on_rebar_setting_changed(self, context)


def sync_direct_mesh_display(scene, disp_mode: str | None = None) -> None:
    """Sync Direct Mesh piece visibility and display_type for the selected cutter(s)."""
    from .core import gpu_preview
    from .core.session import load_session

    if scene is None:
        return
    if disp_mode is None:
        settings = getattr(scene, "fdt_settings", None)
        disp_mode = str(getattr(settings, "preview_display_mode", "ALL") or "ALL")
    mode_u = str(disp_mode or "ALL").upper()

    session = load_session(scene)
    cols = session.get_collections() if session is not None else {}
    res_col = cols.get("results")
    pcs_col = cols.get("pieces")

    is_per_cutter = mode_u in ("PIECES", "MAIN", "MAIN_WIRE")
    sel_cutters = gpu_preview.get_selected_cutter_names() if is_per_cutter else set()

    # MAIN_WIRE: only the selected cut piece(s) become wireframe (or all if none selected).
    if pcs_col is not None:
        for o in pcs_col.objects:
            if o.type != "MESH":
                continue
            pc = str(o.get("fdt_piece_cutter", "") or "")
            is_target = (not sel_cutters) or (pc in sel_cutters)
            want_disp = "WIRE" if (mode_u == "MAIN_WIRE" and is_target) else "TEXTURED"
            if o.display_type != want_disp:
                try:
                    o.display_type = want_disp
                except Exception:
                    pass

    if not gpu_preview.is_active():
        hide_res = mode_u == "PIECES"
        if res_col is not None:
            for o in res_col.objects:
                if o.type == "MESH" and bool(o.hide_get()) != hide_res:
                    try:
                        o.hide_set(hide_res)
                    except Exception:
                        pass
        if pcs_col is not None:
            for o in pcs_col.objects:
                if o.type != "MESH":
                    continue
                pc = str(o.get("fdt_piece_cutter", "") or "")
                if mode_u == "PIECES":
                    want_hide = bool(sel_cutters) and (pc not in sel_cutters)
                elif mode_u == "MAIN":
                    want_hide = (not sel_cutters) or (pc in sel_cutters)
                else:
                    want_hide = False
                if bool(o.hide_get()) != want_hide:
                    try:
                        o.hide_set(want_hide)
                    except Exception:
                        pass


def _on_preview_display_changed(self, context):
    """Instant 0ms display-mode & Zone Grid update (zero Rust/Boolean recompute)."""
    from .core import gpu_preview

    disp_mode = str(getattr(self, "preview_display_mode", "ALL") or "ALL")
    show_grid = bool(getattr(self, "show_zone_grid", True))
    grid_size = float(getattr(self, "zone_grid_size", 0.35) or 0.35)
    gpu_preview.set_display_options(
        display_mode=disp_mode,
        show_grid=show_grid,
        grid_size=grid_size,
    )

    if context is None or context.scene is None:
        return

    sync_direct_mesh_display(context.scene, disp_mode=disp_mode)

    if not gpu_preview.is_active():
        # Tag viewport redraw for direct-mesh Zone Grid overlay
        wm = getattr(bpy.context, "window_manager", None)
        if wm is not None:
            for win in wm.windows:
                if win.screen is None:
                    continue
                for area in win.screen.areas:
                    if area.type == "VIEW_3D":
                        area.tag_redraw()


_SYNCING_CUTTER_LIST = False


def _on_cutter_layer_index_changed(self, context):
    """Select the corresponding cutter in the 3D Viewport when clicking a UIList row."""
    if _SYNCING_CUTTER_LIST:
        return
    if context is None or getattr(context, "scene", None) is None:
        return
    idx = int(getattr(self, "cutter_layer_index", -1))
    items = getattr(self, "cutter_layer_items", None)
    if items is None or idx < 0 or idx >= len(items):
        return
    cname = str(items[idx].name or "")
    if not cname:
        return
    active = getattr(context, "active_object", None)
    if active is not None and active.name == cname:
        return
    apple_bite.select_cutter(context, cname)


def _on_layer_item_name_changed(self, context) -> None:
    """Rename the linked cutter object when the user edits its name inline in Cutter Layers."""
    if _SYNCING_CUTTER_LIST:
        return
    cid = str(getattr(self, "cid", "") or "")
    new_name = str(getattr(self, "name", "") or "").strip()
    if not new_name:
        return
    target_obj = None
    if cid:
        for obj in bpy.data.objects:
            if str(obj.get("fdt_cutter_id", "") or "") == cid:
                target_obj = obj
                break
    if target_obj is not None and target_obj.name != new_name:
        apple_bite.rename_cutter(context, target_obj, new_name)


def sync_cutter_layer_items(scene, session=None, active_name: str | None = None) -> None:
    """Keep ``scene.fdt_settings.cutter_layer_items`` mirrored to ``session.cutters``."""
    global _SYNCING_CUTTER_LIST
    if scene is None:
        return
    settings = getattr(scene, "fdt_settings", None)
    items = getattr(settings, "cutter_layer_items", None) if settings is not None else None
    if settings is None or items is None:
        return

    if session is None:
        from .core.session import load_session

        session = load_session(scene)

    _SYNCING_CUTTER_LIST = True
    try:
        if session is None or not session.cutters:
            if len(items):
                items.clear()
            settings.cutter_layer_index = 0
            return

        desired = [
            (
                str(c.name),
                str(c.cid),
                tuple(round(float(x), 3) for x in normalize_rgba(c.color)),
                bool(c.muted),
                bool(c.rough),
            )
            for c in session.cutters
        ]
        current = [
            (
                str(it.name),
                str(it.cid),
                tuple(round(float(x), 3) for x in it.color),
                bool(it.muted),
                bool(it.rough),
            )
            for it in items
        ]
        if current != desired:
            items.clear()
            for cname, ccid, ccol, cmuted, crough in desired:
                it = items.add()
                it.cid = ccid
                it.name = cname
                it.color = ccol
                it.muted = cmuted
                it.rough = crough

        target_name = active_name
        if target_name is None:
            ctx_active = getattr(getattr(bpy, "context", None), "active_object", None)
            if ctx_active is not None:
                target_name = ctx_active.name
        if target_name:
            match_idx = next((i for i, row in enumerate(desired) if row[0] == target_name), -1)
            if match_idx >= 0:
                settings.cutter_layer_index = match_idx
                return
        cur_idx = int(getattr(settings, "cutter_layer_index", 0))
        if cur_idx < 0 or cur_idx >= len(desired):
            settings.cutter_layer_index = max(0, min(cur_idx, len(desired) - 1))
    except AttributeError:
        pass
    finally:
        _SYNCING_CUTTER_LIST = False


class FDT_CutterLayerItem(bpy.types.PropertyGroup):
    """Mirrored cutter layer row for the scrollable N-Panel UIList."""

    name: StringProperty(name="Cutter Name", default="", maxlen=63, update=_on_layer_item_name_changed)
    cid: StringProperty(name="Cutter ID", default="")
    color: FloatVectorProperty(
        name="Color",
        size=4,
        min=0.0,
        max=1.0,
        subtype="COLOR_GAMMA",
        default=DEFAULT_CUTTER_COLOR,
    )
    muted: BoolProperty(name="Muted", default=False)
    rough: BoolProperty(name="Rough", default=False)


class FDT_SceneSettings(bpy.types.PropertyGroup):
    # Painting-style Active Color + Live Selected Cutter Name/Color
    active_cutter_color: FloatVectorProperty(
        name="Active Color",
        description="Painting brush color applied to newly created cutters (and selected cutters when changed)",
        size=4,
        min=0.0,
        max=1.0,
        subtype="COLOR_GAMMA",
        default=DEFAULT_CUTTER_COLOR,
        update=_on_active_color_changed,
    )
    selected_cutter_color: FloatVectorProperty(
        name="Cutter Color",
        description="Color of the selected cutter (or Active Brush Color when none selected); editing paints selected cutters and sets brush color",
        size=4,
        min=0.0,
        max=1.0,
        subtype="COLOR_GAMMA",
        default=DEFAULT_CUTTER_COLOR,
        get=_get_selected_cutter_color,
        set=_set_selected_cutter_color,
    )
    selected_cutter_name: StringProperty(
        name="Cutter Name",
        description="Free-form name of the selected cutter (also used as the baked cut piece name on Apply)",
        default="",
        maxlen=63,
        get=_get_selected_cutter_name,
        set=_set_selected_cutter_name,
    )

    # Cutter sizing
    cutter_size: FloatProperty(
        name="Cutter Size",
        description="Default size (meters) of newly spawned box cutters",
        default=2.0,
        min=0.05,
        max=50.0,
    )

    # Rough edge (Edge-band inward Geometry Nodes displacement)
    enable_rough: BoolProperty(
        name="Rough Edge (All)",
        description="Toggle rough noise edge on all cutters (each cutter can also be toggled individually)",
        default=False,
        update=_on_global_rough_changed,
    )
    rough_inward_ratio: FloatProperty(
        name="Inward Depth",
        description="Default inward scale-down depth for new rough cutters (0% = full size, 100% = shrunk to core)",
        subtype="FACTOR",
        default=0.0,
        min=0.0,
        max=1.0,
        update=_on_live_setting_changed,
    )
    rough_jaggedness: FloatProperty(
        name="Jaggedness",
        description="Default jagged fracture amplitude for new rough cutters (0% = smooth, 100% = deep jagged)",
        subtype="FACTOR",
        default=0.45,
        min=0.0,
        max=1.0,
        update=_on_live_setting_changed,
    )
    rough_carve_amount: FloatProperty(
        name="Carve Amount",
        description="Deprecated legacy carve threshold kept for backward compatibility",
        subtype="FACTOR",
        default=0.50,
        min=0.0,
        max=1.0,
        update=_on_live_setting_changed,
    )
    rough_strength: FloatProperty(
        name="Rough Strength",
        description="Deprecated legacy displacement depth kept for backward compatibility",
        default=0.08,
        min=0.0,
        max=2.0,
        update=_on_live_setting_changed,
    )
    rough_scale: FloatProperty(
        name="Noise Scale",
        description="Number of fracture chunks across the cutter (lower = huge chunks, higher = finer)",
        default=2.5,
        min=0.5,
        max=10.0,
        update=_on_live_setting_changed,
    )
    rough_detail: FloatProperty(
        name="Noise Detail",
        description="Deprecated legacy noise detail kept for backward compatibility",
        subtype="FACTOR",
        default=0.5,
        min=0.0,
        max=1.0,
        update=_on_live_setting_changed,
    )
    rough_subdiv: IntProperty(
        name="Detail",
        description="Default low-poly mesh detail level for new rough cutters (1-3)",
        default=2,
        min=1,
        max=3,
        update=_on_live_setting_changed,
    )
    rough_voxel_size: FloatProperty(
        name="Voxel Size",
        description="Deprecated legacy resolution parameter kept for backward compatibility",
        default=0.06,
        min=0.01,
        max=0.5,
        update=_on_live_setting_changed,
    )
    rough_seed: FloatProperty(
        name="Seed",
        description="Random seed for rough cut variation",
        default=0.0,
        update=_on_live_setting_changed,
    )

    # Cut face Material & Texel UV
    cut_material: PointerProperty(
        name="Cut Material",
        description="Material automatically assigned to cut faces",
        type=bpy.types.Material,
        update=_on_live_setting_changed,
    )
    texel_per_meter: FloatProperty(
        name="Texel / Meter",
        description="Target texel density for cut-face UV mapping",
        default=512.0,
        min=16.0,
        max=4096.0,
        update=_on_live_setting_changed,
    )
    texture_size: FloatProperty(
        name="Texture Size",
        description="Texture resolution in pixels for UV scaling",
        default=1024.0,
        min=64.0,
        max=8192.0,
        update=_on_live_setting_changed,
    )

    # Boolean solver & Apply options
    boolean_solver: EnumProperty(
        name="Boolean Engine",
        description="Boolean solver used during live preview and Apply",
        items=[
            ("RUST", "Rust Engine", "Ultra-fast multi-threaded Rust Boolean engine (preserves UVs & Quads)"),
            ("EXACT", "Blender Exact", "Blender built-in Exact boolean solver"),
            ("FLOAT", "Blender Float (Fast)", "Blender built-in Fast boolean solver"),
        ],
        default="RUST",
        update=_on_live_setting_changed,
    )
    gpu_fast_drag: BoolProperty(
        name="GPU Fast Drag (60+ FPS)",
        description="Render multi-material Textured GPU preview continuously at 60-144+ FPS with zero switching (commits real mesh on Apply/Exit)",
        default=True,
        update=_on_live_setting_changed,
    )
    imposter_drag_mode: EnumProperty(
        name="Imposter Drag Mode",
        description="Use On-Demand Single-View G-Buffer Imposter while dragging cutters (0 ms Rust, 144+ FPS on 1M-10M+ tris) and auto-sync Rust ~180ms after mouse release",
        items=[
            ("AUTO", "Auto (100K+)", "Automatically activate Imposter Drag on high-poly meshes (>= 100K polys) or >= 50 cutters"),
            ("ON", "Always On", "Always use G-Buffer Imposter during cutter dragging"),
            ("OFF", "Off", "Disable Imposter Drag and run Rust Delta directly while dragging"),
        ],
        default="AUTO",
    )
    imposter_poly_threshold: IntProperty(
        name="Imposter Auto Threshold",
        description="Minimum total target polygons to automatically activate Imposter Drag in Auto mode",
        default=100_000,
        min=0,
        max=10_000_000,
    )
    apply_keep_result: BoolProperty(
        name="Keep Cut Main Mesh",
        description="Keep the main mesh with holes cut out on Apply",
        default=True,
    )
    apply_keep_pieces: BoolProperty(
        name="Keep Cut Pieces",
        description="Keep separated cut pieces named after each cutter on Apply",
        default=True,
    )
    apply_auto_fill_caps: BoolProperty(
        name="Auto-Fill Cut Gaps",
        description="Automatically seal remaining unfilled solid cavities strictly on cut planes during Apply (never closes windows or hollow rooms)",
        default=True,
    )
    apply_clean_debris_shell: BoolProperty(
        name="Clean Debris Shell",
        description="Remove hidden internal faces (non-manifold / overlapping sub-meshes) and merge close vertices on cut Debris Pieces during Apply",
        default=True,
    )
    apply_debris_merge_distance: FloatProperty(
        name="Merge Distance",
        description="Merge vertices closer than this distance on cut Debris Pieces during Apply (meters)",
        default=0.001,
        min=0.0,
        max=0.05,
        step=0.01,
        precision=4,
        unit="LENGTH",
    )

    # UI Section toggles
    ui_show_full_dst: BoolProperty(name="Full dst", default=True)
    ui_show_cleanup: BoolProperty(name="Cleanup", default=False)

    # Zen UV-style tool rail: which tool's detail is shown on the right.
    ui_active_tool: EnumProperty(
        name="Active Tool",
        description="Tool whose detail is shown on the right — e.g. Apple Bite for cutting surfaces, Rebar for embedding bars",
        items=[
            ("APPLE_BITE", "Apple Bite", "Cut surfaces and assign zones", "MOD_BOOLEAN", 0),
            ("REBAR", "Rebar", "Embed rebars protruding from concrete surfaces", "MOD_CURVE", 1),
            ("CLEANUP", "Cleanup", "Manage materials and finish the asset", "BRUSH_DATA", 2),
            ("NAMING", "Naming", "Set ID/VIS names, validate names, merge pieces and filter visibility", "SORTALPHA", 3),
            ("BRICK", "Brick", "Generate bricks with Bricks_Node", "MOD_BUILD", 4),
            ("FRACTURE", "Fracture", "Break into pieces with Cell Fracture + Roughness", "MOD_EXPLODE", 5),
            ("DAMAGE", "Damage", "Add game-ready concrete edge chipping, corner breaks, spalling and cracks", "MOD_DECIM", 6),
            ("BATCH", "Batch", "Batch pipeline S1-S9, Prep, Game MAT & Presets", "EXPORT", 7),
        ],
        default="APPLE_BITE",
    )

    # Live Cut Grid GPU Overlay & Zero-Lag Preview View Filter
    show_zone_grid: BoolProperty(
        name="Cut Grid",
        description="Project a cutter-colored grid overlay onto mesh areas overlapped by active cutters",
        default=True,
        update=_on_preview_display_changed,
    )
    zone_grid_size: FloatProperty(
        name="Grid Size",
        description="World-space cell size (meters) of the projected Cut Grid overlay",
        default=0.35,
        min=0.05,
        max=5.0,
        update=_on_preview_display_changed,
    )
    preview_display_mode: EnumProperty(
        name="Preview View",
        description="Choose what to show in the 3D Viewport while moving/editing cutters (zero lag)",
        items=[
            ("ALL", "All", "Show main building + cut piece(s) + cutters"),
            ("PIECES", "Piece Only", "Show ONLY the cut piece(s) of the selected cutter(s) + cutters"),
            ("MAIN", "Hole Only", "Hide only the cut piece(s) of the selected cutter(s); others stay solid"),
            ("MAIN_WIRE", "Hole + Wire", "Show selected cutter(s) piece as wireframe in cutter color; others stay solid"),
        ],
        default="ALL",
        update=_on_preview_display_changed,
    )

    # Scrollable Cutter Layers UIList state (collapsed by default for minimal single-screen N-Panel)
    ui_show_cutter_layers: BoolProperty(
        name="Cutter Layers",
        description="Show or collapse the Cutter Layers list",
        default=False,
    )
    ui_show_cut_history: BoolProperty(
        name="Cut History",
        description="เปิดหรือยุบรายการประวัติการตัด (Cut History)",
        default=True,
    )
    show_viewport_dock: BoolProperty(
        name="Viewport Action Dock",
        description="Show a minimal floating toolbar along the bottom edge of the 3D Viewport while working",
        default=True,
    )
    cutter_layer_items: CollectionProperty(type=FDT_CutterLayerItem)
    cutter_layer_index: IntProperty(
        name="Active Cutter Layer",
        description="Currently selected Cutter Layer row",
        default=0,
        update=_on_cutter_layer_index_changed,
    )

    # Reserved status message
    last_status: StringProperty(name="Status", default="Ready")


class FDT_RebarSettings(bpy.types.PropertyGroup):
    """Concrete Rebars live buffer.

    RNA values are kept in **millimetres** so the N-Panel shows the numbers the
    artist expects.  Conversion to metres happens once, in
    ``ops.rebar_ops.settings_to_params()``.

    Every ``description`` below is written for a person, not a programmer:
    everyday words, one short sentence, then a concrete example.
    """

    # --- Section headers (these only open/close parts of the panel) ---
    ui_show_rebar: BoolProperty(
        name="Concrete Rebars",
        description="Show or collapse the entire Rebar panel",
        default=False,
    )
    ui_show_basics: BoolProperty(
        name="Basics",
        description="Always set these first: the surface to rebar, bar thickness and spacing",
        default=True,
    )
    ui_show_look: BoolProperty(
        name="Bar Look",
        description="Shape of the bars — bending, length and how far they protrude",
        default=True,
    )
    ui_show_advanced: BoolProperty(
        name="Advanced",
        description="Fine-grained values for people who want full control — optional",
        default=False,
    )
    ui_show_system: BoolProperty(
        name="System & Saved Sets",
        description="Rebar material, maximum bar count and previously created sets",
        default=False,
    )

    # --- Basics ---
    target_material: PointerProperty(
        name="Target Mat",
        description=(
            "Which surface the rebars should stick out of — only faces using this material are targeted. "
            "If no faces are selected, every face of this material is used"
        ),
        type=bpy.types.Material,
        update=_on_rebar_setting_changed,
    )
    rebar_label: StringProperty(
        name="Label",
        description=(
            "Display name of this set in the saved-sets list, e.g. ID-A_VIS-!B#A. "
            "Renaming it does not lose the rebars — the set is tracked by its own ID"
        ),
        default="",
        maxlen=120,
    )
    density_preset: EnumProperty(
        name="Density",
        description=(
            "How densely the bars are placed on the surface, in millimetres — "
            "compare nails driven 40 cm apart vs 7.5 cm apart: "
            "the latter gives roughly four times as many nails"
        ),
        items=_DENSITY_ITEMS,
        default="SPARSE",
        update=_on_rebar_density_changed,
    )
    bar_size: EnumProperty(
        name="Bar",
        description="Common bar diameters — this selection updates the diameter automatically. Default 40 mm (same as Red Panda)",
        items=_BAR_SIZE_ITEMS,
        default="CUSTOM",
        update=_on_rebar_bar_size_changed,
    )

    # --- Look ---
    sink_depth: FloatProperty(
        name="Sink (mm)",
        description=(
            "How far the bar sinks into the surface before protruding, in millimetres — "
            "50 means 5 cm embedded; 0 starts right at the surface"
        ),
        default=50.0,
        min=0.0,
        update=_on_rebar_setting_changed,
    )
    min_length: FloatProperty(
        name="Min (mm)",
        description=(
            "Shortest bar length in millimetres; the system randomizes within the range — "
            "100 means no shorter than 10 cm"
        ),
        default=100.0,
        min=0.0,
        update=_on_rebar_setting_changed,
    )
    max_length: FloatProperty(
        name="Max (mm)",
        description=(
            "Longest bar length in millimetres; the system randomizes within the range — "
            "500 means no longer than 50 cm"
        ),
        default=500.0,
        min=0.0,
        update=_on_rebar_setting_changed,
    )
    bending_strength: FloatProperty(
        name="Bend (mm)",
        description=(
            "How far the bar bends sideways, in millimetres — 0 is straight; 30 gives a slight curve, "
            "like a bar bent by concrete debris. The more it bends, the more the tip twists"
        ),
        default=30.0,
        min=0.0,
        update=_on_rebar_setting_changed,
    )
    bend_scale_mm: FloatProperty(
        name="Bend Scale (mm)",
        description=(
            "Distance between small bend waves — smaller means a tighter wobble, larger means one clean curve. "
            "400 is a smooth curve for bars 10-50 cm long"
        ),
        default=400.0,
        min=50.0,
        max=1000.0,
        update=_on_rebar_setting_changed,
    )
    random_seed: IntProperty(
        name="Seed",
        description=(
            "Random seed — the same number gives the same pattern; "
            "change it for a new pattern with everything else identical"
        ),
        default=0,
        update=_on_rebar_setting_changed,
    )

    # --- Concrete debris (RP-style, off by default) ---
    enable_debris: BoolProperty(
        name="Concrete Debris",
        description=(
            "Attach small concrete chunks to the protruding rebars — "
            "on: broken fragments stick to the bars (e.g. concrete clinging to the bar tips); "
            "off: bare bars"
        ),
        default=False,
        update=_on_rebar_setting_changed,
    )
    debris_density: FloatProperty(
        name="Debris Amount",
        description=(
            "Density of debris chunks along the bars — "
            "0.5 is the balanced Red Panda default; 1 is maximum (about 15 chunks per metre of bar)"
        ),
        default=0.5,
        min=0.0,
        max=1.0,
        update=_on_rebar_setting_changed,
    )
    debris_min_size: FloatProperty(
        name="Debris Min (mm)",
        description=(
            "Smallest debris chunk size in millimetres — "
            "5 gives tiny specks; 20 gives visibly larger chunks"
        ),
        default=5.0,
        min=0.1,
        max=200.0,
        update=_on_rebar_setting_changed,
    )
    debris_max_size: FloatProperty(
        name="Debris Max (mm)",
        description=(
            "Largest debris chunk size in millimetres — "
            "40 gives chunks around 4 cm that can cling to bar tips"
        ),
        default=40.0,
        min=0.1,
        max=200.0,
        update=_on_rebar_setting_changed,
    )
    debris_irregularity: FloatProperty(
        name="Debris Rough",
        description=(
            "Roughness of the debris chunks — "
            "0 is smooth chunks; 1 is angular, fractured, irregular shapes"
        ),
        default=0.4,
        min=0.0,
        max=1.0,
        update=_on_rebar_setting_changed,
    )
    debris_concentration: FloatProperty(
        name="Debris Cluster",
        description=(
            "How close the debris sits to the crack opening — "
            "0 is spread along the whole bar; 1 is bunched at the concrete surface"
        ),
        default=0.7,
        min=0.0,
        max=1.0,
        update=_on_rebar_setting_changed,
    )

    # --- Advanced ---
    diameter_mm: FloatProperty(
        name="Diameter (mm)",
        description=(
            "Bar diameter in millimetres — "
            "default 40 mm, the same bar as Red Panda; "
            "a 12 mm bar looks slimmer. Ignore the abbreviation next to the field"
        ),
        default=40.0,
        min=0.1,
        max=200.0,
        update=_on_rebar_setting_changed,
    )
    align_x: BoolProperty(
        name="Align X",
        description="Try planting bars along this axis — flat surfaces need two axes; enable all three for thick blocks",
        default=True,
        update=_on_rebar_setting_changed,
    )
    align_y: BoolProperty(
        name="Align Y",
        description="Try planting bars along this axis — flat surfaces need two axes; enable all three for thick blocks",
        default=True,
        update=_on_rebar_setting_changed,
    )
    align_z: BoolProperty(
        name="Align Z",
        description="Try planting bars along this axis — flat surfaces need two axes; enable all three for thick blocks",
        default=True,
        update=_on_rebar_setting_changed,
    )
    spacing_x: FloatProperty(
        name="Spacing X (mm)",
        description="Spacing along this axis in millimetres — editing manually switches the Density dropdown above to Custom",
        default=400.0,
        min=1.0,
        update=_on_rebar_spacing_changed,
    )
    spacing_y: FloatProperty(
        name="Spacing Y (mm)",
        description="Spacing along this axis in millimetres — editing manually switches the Density dropdown above to Custom",
        default=400.0,
        min=1.0,
        update=_on_rebar_spacing_changed,
    )
    spacing_z: FloatProperty(
        name="Spacing Z (mm)",
        description="Spacing along this axis in millimetres — editing manually switches the Density dropdown above to Custom",
        default=400.0,
        min=1.0,
        update=_on_rebar_spacing_changed,
    )
    grid_offset: FloatVectorProperty(
        name="Offset (mm)",
        description="Shift the whole bar grid by this many millimetres — use when bars land on a seam or edge you want to avoid",
        subtype="TRANSLATION",
        size=3,
        default=(0.0, 0.0, 0.0),
        update=_on_rebar_setting_changed,
    )
    angle_threshold: FloatProperty(
        name="Angle",
        description=(
            "Reject bars that graze the surface at too shallow an angle — "
            "0.5 works for most cases; 0.8 is stricter, bars push out more straight"
        ),
        default=0.5,
        min=0.0,
        max=1.0,
        update=_on_rebar_setting_changed,
    )
    normal_bias: FloatProperty(
        name="Normal",
        description="Weight for bending bars along the surface normal direction — 0 has no effect; 1 is a good balance",
        default=0.5,
        min=0.0,
        max=10.0,
        update=_on_rebar_setting_changed,
    )
    gravity_bias: FloatProperty(
        name="Gravity",
        description="Weight for drooping bar tips downward — 0 has no effect; 1 is a good balance",
        default=0.5,
        min=0.0,
        max=10.0,
        update=_on_rebar_setting_changed,
    )
    avoidance_strength: FloatProperty(
        name="Avoid",
        description="Weight for steering bars away from nearby geometry — 0 has no effect; 1 is balanced; 2 avoids strongly",
        default=0.5,
        min=0.0,
        max=2.0,
        update=_on_rebar_setting_changed,
    )
    smooth_radius: FloatProperty(
        name="Smooth (mm)",
        description=(
            "How much surrounding surface to sample when deciding bar direction, in millimetres — "
            "300 uses an area of about 30 cm so bars don't jump around following tiny cracks"
        ),
        default=300.0,
        min=1.0,
        update=_on_rebar_setting_changed,
    )
    subdivisions: IntProperty(
        name="Smooth Steps",
        description=(
            "Smoothness of the bar bending — 6 is just right for bent curves; higher is smoother but slower. "
            "This is not the bar count"
        ),
        default=6,
        min=1,
        max=12,
        update=_on_rebar_setting_changed,
    )

    # --- System ---
    rebar_material: PointerProperty(
        name="Rebar Mat",
        description="Color or surface of the protruding bars — normally found automatically from the bundled file",
        type=bpy.types.Material,
        update=_on_rebar_setting_changed,
    )
    debris_material: PointerProperty(
        name="Debris Mat",
        description=(
            "Color or surface of the concrete debris chunks — "
            "if not set, the chunks reuse the Target Material"
        ),
        type=bpy.types.Material,
        update=_on_rebar_setting_changed,
    )
    max_bars: IntProperty(
        name="Max Bars",
        description=(
            "Prevents too many bars from slowing the machine down — set to 5,000 and the system "
            "will build at most 5,000 bars and report that the limit was reached"
        ),
        default=5000,
        min=1,
        max=200000,
        update=_on_rebar_setting_changed,
    )
    fast_drag: BoolProperty(
        name="Fast Drag",
        description="While dragging sliders show only the blue guide lines; build the real rebars when you stop dragging",
        default=True,
        update=_on_rebar_setting_changed,
    )

    # Status fields are plain data, deliberately without update callbacks.
    rebar_active_sid: StringProperty(name="Active Generator", default="")
    rebar_estimate: IntProperty(name="Estimated Bars", default=0)
    rebar_status: StringProperty(name="Rebar Status", default="")


_LOADING_CUTTER_ROUGH = False


def _on_cutter_rough_changed(self, context):
    if _LOADING_CUTTER_ROUGH:
        return
    owner = getattr(self, "id_data", None)
    if owner is not None and getattr(owner, "type", "") == "MESH":
        apple_bite.flash_rough_wire_preview(owner.name, duration=1.5)
    if context is not None and context.scene is not None:
        apple_bite.rebuild_session(context)


class FDT_CutterRoughSettings(bpy.types.PropertyGroup):
    """Per-cutter independent Rough Cut settings stored directly on each cutter Object."""

    inward_depth: FloatProperty(
        name="Inward Depth",
        description="Uniformly scale the jagged cutter inward toward its center (preserves exact jagged pattern)",
        subtype="FACTOR",
        default=0.0,
        min=0.0,
        max=1.0,
        update=_on_cutter_rough_changed,
    )
    jaggedness: FloatProperty(
        name="Jaggedness",
        description="Fracture depth of the jagged edge around this cutter (0% = flat, 100% = deep jagged)",
        subtype="FACTOR",
        default=0.45,
        min=0.0,
        max=1.0,
        update=_on_cutter_rough_changed,
    )
    noise_scale: FloatProperty(
        name="Noise Scale",
        description="Number of fracture chunks across this cutter (lower = huge chunks, higher = finer)",
        default=2.5,
        min=0.5,
        max=10.0,
        update=_on_cutter_rough_changed,
    )
    detail: IntProperty(
        name="Detail",
        description="Low-poly subdivision level on this cutter (1 = ~48 tris, 2 = ~192 tris, 3 = ~768 tris)",
        default=2,
        min=1,
        max=3,
        update=_on_cutter_rough_changed,
    )
    seed: FloatProperty(
        name="Seed",
        description="Random seed for fracture variation on this cutter",
        default=0.0,
        update=_on_cutter_rough_changed,
    )


CLASSES = (FDT_CutterLayerItem, FDT_CutterRoughSettings, FDT_SceneSettings, FDT_RebarSettings)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Object.fdt_rough = PointerProperty(type=FDT_CutterRoughSettings)
    bpy.types.Scene.fdt_settings = PointerProperty(type=FDT_SceneSettings)
    bpy.types.Scene.fdt_rebar_settings = PointerProperty(type=FDT_RebarSettings)


def unregister():
    if hasattr(bpy.types.Scene, "fdt_rebar_settings"):
        del bpy.types.Scene.fdt_rebar_settings
    if hasattr(bpy.types.Scene, "fdt_settings"):
        del bpy.types.Scene.fdt_settings
    if hasattr(bpy.types.Object, "fdt_rough"):
        del bpy.types.Object.fdt_rough
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
