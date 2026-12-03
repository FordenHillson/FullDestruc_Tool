"""Scene settings for the Concrete Damage Tool (registered as ``Scene.fdt_damage``).

UI-facing distances are stored in millimetres (mm) for concrete scale ergonomics;
:func:`settings_to_params` converts them once to metres for the core engine.
Property callbacks never mutate geometry directly — they only schedule a debounced
rebuild via ``ops.damage_ops.request_rebuild()``.
"""

from __future__ import annotations

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty

from .core import damage_state as ds

_LOADING_PRESET = False


def _mm_to_m(mm: float) -> float:
    return float(mm) * 0.001


def _m_to_mm(m: float) -> float:
    return float(m) * 1000.0


def _on_damage_shape_changed(self, context) -> None:
    """Mark preset CUSTOM on manual shape tweaks and schedule debounced live rebuild."""
    global _LOADING_PRESET
    if _LOADING_PRESET:
        return
    if str(getattr(self, "preset", "MEDIUM")) != "CUSTOM":
        _LOADING_PRESET = True
        try:
            self.preset = "CUSTOM"
        finally:
            _LOADING_PRESET = False
    from .ops import damage_ops

    damage_ops.request_rebuild()


def _on_damage_meta_changed(self, context) -> None:
    """Schedule live rebuild without clearing active Light/Medium/Heavy preset highlight."""
    if _LOADING_PRESET:
        return
    from .ops import damage_ops

    damage_ops.request_rebuild()


def _on_preset_changed(self, context) -> None:
    if _LOADING_PRESET:
        return
    key = str(getattr(self, "preset", "MEDIUM") or "MEDIUM")
    if key in ds.CONCRETE_PRESETS:
        apply_preset_to_settings(self, key)
        from .ops import damage_ops

        damage_ops.request_rebuild()


def apply_preset_to_settings(settings, preset_key: str) -> bool:
    """Load one of ``LIGHT`` / ``MEDIUM`` / ``HEAVY`` presets into ``Scene.fdt_damage``."""
    global _LOADING_PRESET
    preset = ds.CONCRETE_PRESETS.get(str(preset_key or "").upper())
    if preset is None or settings is None:
        return False
    _LOADING_PRESET = True
    try:
        settings.preset = str(preset_key).upper()
        settings.detail_level = preset["detail_level"]
        settings.enable_edge_chip = bool(preset["enable_edge_chip"])
        settings.edge_depth_mm = _m_to_mm(preset["edge_depth"])
        settings.edge_length_mm = _m_to_mm(preset["edge_length"])
        settings.edge_coverage = float(preset["edge_coverage"])
        settings.edge_roughness = float(preset["edge_roughness"])
        settings.enable_corner_break = bool(preset["enable_corner_break"])
        settings.corner_depth_mm = _m_to_mm(preset["corner_depth"])
        settings.corner_chance = float(preset["corner_chance"])
        settings.enable_spalling = bool(preset["enable_spalling"])
        settings.spall_density = float(preset["spall_density"])
        settings.spall_radius_mm = _m_to_mm(preset["spall_radius"])
        settings.spall_depth_mm = _m_to_mm(preset["spall_depth"])
        settings.enable_cracks = bool(preset["enable_cracks"])
        settings.crack_count = int(preset["crack_count"])
        settings.crack_length_mm = _m_to_mm(preset["crack_length"])
        settings.crack_width_mm = _m_to_mm(preset["crack_width"])
        settings.crack_depth_mm = _m_to_mm(preset["crack_depth"])
        settings.simplify_strength = float(preset["simplify_strength"])
        settings.target_added_tris = int(preset["target_added_tris"])
    finally:
        _LOADING_PRESET = False
    return True


def settings_to_params(settings) -> dict:
    """Convert ``Scene.fdt_damage`` RNA buffer into a normalized metres-based dict."""
    if settings is None:
        return ds.default_params()
    mat = getattr(settings, "inner_material", None)
    tgt_mat = getattr(settings, "target_material", None)
    raw = {
        "preset": str(getattr(settings, "preset", "MEDIUM") or "MEDIUM"),
        "detail_level": str(getattr(settings, "detail_level", "MEDIUM") or "MEDIUM"),
        "target_mode": str(getattr(settings, "target_mode", "AUTO_SHARP") or "AUTO_SHARP"),
        "sharp_angle_deg": float(getattr(settings, "sharp_angle_deg", 45.0)),
        "seed": int(getattr(settings, "seed", 0)),
        "enable_edge_chip": bool(getattr(settings, "enable_edge_chip", True)),
        "edge_depth": _mm_to_m(getattr(settings, "edge_depth_mm", 32.0)),
        "edge_length": _mm_to_m(getattr(settings, "edge_length_mm", 180.0)),
        "edge_coverage": float(getattr(settings, "edge_coverage", 0.45)),
        "edge_roughness": float(getattr(settings, "edge_roughness", 0.55)),
        "enable_corner_break": bool(getattr(settings, "enable_corner_break", True)),
        "corner_depth": _mm_to_m(getattr(settings, "corner_depth_mm", 60.0)),
        "corner_chance": float(getattr(settings, "corner_chance", 0.60)),
        "enable_spalling": bool(getattr(settings, "enable_spalling", True)),
        "spall_density": float(getattr(settings, "spall_density", 0.18)),
        "spall_radius": _mm_to_m(getattr(settings, "spall_radius_mm", 85.0)),
        "spall_depth": _mm_to_m(getattr(settings, "spall_depth_mm", 13.0)),
        "enable_cracks": bool(getattr(settings, "enable_cracks", False)),
        "crack_count": int(getattr(settings, "crack_count", 3)),
        "crack_length": _mm_to_m(getattr(settings, "crack_length_mm", 300.0)),
        "crack_width": _mm_to_m(getattr(settings, "crack_width_mm", 9.0)),
        "crack_depth": _mm_to_m(getattr(settings, "crack_depth_mm", 10.0)),
        "simplify_strength": float(getattr(settings, "simplify_strength", 0.45)),
        "target_added_tris": int(getattr(settings, "target_added_tris", 1500)),
        "texel_per_meter": float(getattr(settings, "texel_per_meter", 512.0)),
        "texture_size": float(getattr(settings, "texture_size", 1024.0)),
        "apply_weighted_normal": bool(getattr(settings, "apply_weighted_normal", True)),
        "keep_original_backup": bool(getattr(settings, "keep_original_backup", False)),
        "solver": str(getattr(settings, "solver", "ROCKCUT") or "ROCKCUT"),
        "target_material": tgt_mat.name if tgt_mat is not None else "",
        "inner_material": mat.name if mat is not None else "",
    }
    return ds.normalize_params(raw)


class FDT_DamageSettings(bpy.types.PropertyGroup):
    preset: EnumProperty(
        name="Preset",
        description="Concrete damage intensity preset",
        items=[
            ("LIGHT", "Light", "Subtle architectural edge & corner wear"),
            ("MEDIUM", "Medium", "Worn concrete with chipped edges, broken corners & light spalling"),
            ("HEAVY", "Heavy", "Battle-damaged concrete with deep breaks, spalling & crack grooves"),
            ("CUSTOM", "Custom", "Customized parameters"),
        ],
        default="MEDIUM",
        update=_on_preset_changed,
    )
    detail_level: EnumProperty(
        name="Detail",
        description="Game-ready polygon budget for fracture facets & Bake simplification",
        items=[
            ("LOW", "Low", "Lowest triangle count — coarse cleavage facets & aggressive simplify"),
            ("MEDIUM", "Medium", "Balanced game-ready concrete detail"),
            ("HIGH", "High", "Hero prop concrete detail — finer facets & tighter weld"),
        ],
        default="MEDIUM",
        update=_on_damage_meta_changed,
    )
    target_mode: EnumProperty(
        name="Target",
        description="Where procedural concrete damage is generated",
        items=[
            ("AUTO_SHARP", "Auto Sharp", "Detect sharp edges and convex corners automatically"),
            ("TAGGED_ONLY", "Selected Mask", "Restrict procedural damage to tagged edges/faces"),
            ("STAMPS_ONLY", "Stamps Only", "Apply damage only from manual Click-to-Stamp volumes"),
        ],
        default="AUTO_SHARP",
        update=_on_damage_meta_changed,
    )
    sharp_angle_deg: FloatProperty(
        name="Sharp Angle",
        description="Minimum dihedral angle (degrees) treated as a sharp concrete edge",
        default=45.0,
        min=15.0,
        max=120.0,
        update=_on_damage_meta_changed,
    )
    seed: IntProperty(
        name="Seed",
        description="Deterministic random seed for fracture shapes (multi-object selections auto-offset)",
        default=0,
        update=_on_damage_meta_changed,
    )

    # --- Edge Chipping ---
    enable_edge_chip: BoolProperty(
        name="Edge Chipping",
        description="Carve angular stepped chips along sharp concrete edges",
        default=True,
        update=_on_damage_shape_changed,
    )
    edge_depth_mm: FloatProperty(
        name="Depth (mm)",
        description="Maximum inward penetration of edge chips in millimetres",
        default=32.0,
        min=2.0,
        max=300.0,
        update=_on_damage_shape_changed,
    )
    edge_length_mm: FloatProperty(
        name="Chunk Len (mm)",
        description="Average length of each concrete chip along an edge in millimetres",
        default=180.0,
        min=15.0,
        max=1000.0,
        update=_on_damage_shape_changed,
    )
    edge_coverage: FloatProperty(
        name="Coverage",
        description="Fraction of eligible sharp edges receiving concrete chips",
        subtype="FACTOR",
        default=0.45,
        min=0.0,
        max=1.0,
        update=_on_damage_shape_changed,
    )
    edge_roughness: FloatProperty(
        name="Roughness",
        description="Intensity of stepped aggregate concrete cleavage on fractured faces",
        subtype="FACTOR",
        default=0.55,
        min=0.0,
        max=1.0,
        update=_on_damage_shape_changed,
    )

    # --- Corner Breaks ---
    enable_corner_break: BoolProperty(
        name="Corner Breaks",
        description="Knock out heavier angular concrete chunks at convex corners",
        default=True,
        update=_on_damage_shape_changed,
    )
    corner_depth_mm: FloatProperty(
        name="Corner Depth (mm)",
        description="Penetration depth of corner breaks in millimetres",
        default=60.0,
        min=5.0,
        max=500.0,
        update=_on_damage_shape_changed,
    )
    corner_chance: FloatProperty(
        name="Corner Chance",
        description="Probability that each sharp convex corner breaks",
        subtype="FACTOR",
        default=0.60,
        min=0.0,
        max=1.0,
        update=_on_damage_shape_changed,
    )

    # --- Surface Spalling ---
    enable_spalling: BoolProperty(
        name="Surface Spalling",
        description="Place shallow stepped concrete peel patches near edges and face clusters",
        default=True,
        update=_on_damage_shape_changed,
    )
    spall_density: FloatProperty(
        name="Density",
        description="Amount of spalling patches on eligible concrete faces",
        subtype="FACTOR",
        default=0.18,
        min=0.0,
        max=1.0,
        update=_on_damage_shape_changed,
    )
    spall_radius_mm: FloatProperty(
        name="Radius (mm)",
        description="Average spalling patch radius in millimetres",
        default=85.0,
        min=10.0,
        max=500.0,
        update=_on_damage_shape_changed,
    )
    spall_depth_mm: FloatProperty(
        name="Depth (mm)",
        description="Shallow concrete spalling peel depth in millimetres",
        default=13.0,
        min=2.0,
        max=60.0,
        update=_on_damage_shape_changed,
    )

    # --- Surface Crack Grooves ---
    enable_cracks: BoolProperty(
        name="Crack Grooves",
        description="Carve edge-rooted V-profile concrete cracks (higher polycount)",
        default=False,
        update=_on_damage_shape_changed,
    )
    crack_count: IntProperty(
        name="Cracks",
        description="Maximum number of surface crack grooves per object",
        default=3,
        min=1,
        max=20,
        update=_on_damage_shape_changed,
    )
    crack_length_mm: FloatProperty(
        name="Length (mm)",
        description="Target crack groove length in millimetres",
        default=300.0,
        min=40.0,
        max=2000.0,
        update=_on_damage_shape_changed,
    )
    crack_width_mm: FloatProperty(
        name="Width (mm)",
        description="Crack groove opening width in millimetres",
        default=9.0,
        min=2.0,
        max=60.0,
        update=_on_damage_shape_changed,
    )
    crack_depth_mm: FloatProperty(
        name="Depth (mm)",
        description="Crack groove depth in millimetres",
        default=10.0,
        min=2.0,
        max=80.0,
        update=_on_damage_shape_changed,
    )

    # --- Stamp Defaults ---
    stamp_type: EnumProperty(
        name="Stamp Type",
        description="Shape placed by Click-to-Stamp",
        items=[
            ("CRATER", "Peel / Spall", "Irregular Voronoi-contoured concrete surface peel patch"),
            ("CHIP", "Edge Chip", "Boost noise fracture along nearby edges & corners"),
            ("CRACK", "Crack", "Tapered jagged concrete crack strip"),
        ],
        default="CRATER",
    )
    stamp_radius_mm: FloatProperty(
        name="Stamp Size (mm)",
        description="Radius of newly placed stamps in millimetres",
        default=110.0,
        min=10.0,
        max=1000.0,
    )
    stamp_depth_mm: FloatProperty(
        name="Stamp Depth (mm)",
        description="Inward cut depth of newly placed stamps in millimetres",
        default=40.0,
        min=3.0,
        max=400.0,
    )

    # --- Target & Inner Concrete Materials + Game-Ready Output ---
    target_material: PointerProperty(
        name="Target Concrete",
        description="Restrict damage ONLY to faces using this concrete material (leave empty to affect all materials)",
        type=bpy.types.Material,
        update=_on_damage_meta_changed,
    )
    inner_material: PointerProperty(
        name="Inner Concrete",
        description="Material assigned to damaged inner concrete faces (falls back to Apple Bite Cut Material if unset)",
        type=bpy.types.Material,
        update=_on_damage_meta_changed,
    )
    simplify_strength: FloatProperty(
        name="Simplify",
        description="Damaged-zone collapse simplify strength on Bake (0% = keep raw boolean tris, 90% = aggressive game-ready)",
        subtype="FACTOR",
        default=0.45,
        min=0.0,
        max=0.90,
    )
    target_added_tris: IntProperty(
        name="Max +Tris",
        description="Target maximum added triangles in the damaged zone on Bake (0 = unlimited)",
        default=1500,
        min=0,
        max=20000,
    )
    texel_per_meter: FloatProperty(
        name="Texel (px/m)",
        description="Texel density for UVMap0 box projection on damaged faces",
        default=512.0,
        min=32.0,
        max=4096.0,
        update=_on_damage_meta_changed,
    )
    texture_size: FloatProperty(
        name="Tex Size",
        description="Texture resolution (px) for UVMap0 scale calculation",
        default=1024.0,
        min=64.0,
        max=8192.0,
        update=_on_damage_meta_changed,
    )
    apply_weighted_normal: BoolProperty(
        name="Weighted Normals",
        description="Bake WEIGHTED_NORMAL (keep sharp) into clean split normals on Bake",
        default=True,
    )
    keep_original_backup: BoolProperty(
        name="Keep Original Backup",
        description="Keep hidden protected backup after Bake so you can Re-edit or Revert later",
        default=False,
    )
    solver: EnumProperty(
        name="Fracture Engine",
        description="Concrete fracture engine (legacy boolean identifiers preserved for scene compatibility)",
        items=[
            ("ROCKCUT", "Rock-Cut", "Rocky heightfield cutters via Rust Boolean: full-thickness edge shear, corner chunks & face delamination"),
            ("DIRECT", "Direct Noise", "Fast BMesh Direct Noise Edge/Corner Fracture + Voronoi Surface Peel (Zero Booleans)"),
            ("RUST", "Direct Noise (Compat)", "Mapped to Direct Noise Fracture"),
            ("MANIFOLD", "Direct Noise (Manifold)", "Mapped to Direct Noise Fracture"),
            ("EXACT", "Direct Noise (Exact)", "Mapped to Direct Noise Fracture"),
            ("FLOAT", "Direct Noise (Float)", "Mapped to Direct Noise Fracture"),
        ],
        default="ROCKCUT",
        update=_on_damage_meta_changed,
    )

    # --- UI Collapsible Sections ---
    ui_show_edge: BoolProperty(name="Edge Chipping", default=True)
    ui_show_corner: BoolProperty(name="Corner Breaks", default=True)
    ui_show_spall: BoolProperty(name="Surface Spalling", default=False)
    ui_show_crack: BoolProperty(name="Crack Grooves", default=False)
    ui_show_output: BoolProperty(name="Game-Ready Output", default=False)


CLASSES = (FDT_DamageSettings,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.fdt_damage = PointerProperty(type=FDT_DamageSettings)


def unregister():
    if hasattr(bpy.types.Scene, "fdt_damage"):
        del bpy.types.Scene.fdt_damage
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
