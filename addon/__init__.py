"""FullDestruc_Tool — Fast boolean cutting & destruction workflow for Blender 5.2+."""

from __future__ import annotations

bl_info = {
    "name": "FullDestruc Tool",
    "author": "FullDestruc Team",
    "version": (0, 2, 2),
    "blender": (5, 2, 0),
    "location": "View3D > Sidebar (N-Panel) > FullDestruc | Alt+Shift+Q | PySide6 Window",
    "description": "Fast multi-object Apple Bite boolean cutting, protected original vault, rebar, fracture, brick, FDST naming and cleanup tools",
    "category": "Object",
}

import importlib
import sys

from . import ops, preferences, props, props_batch, props_damage, props_fracture, props_tools, ui


_RELOAD_ORDER = (
    "core.zone_shield",
    "core.vault",
    "core.session",
    "core.geonodes",
    "core.perf_score",
    "core.profiler",
    "core.rust_bridge",
    "core.gpu_imposter",
    "core.gpu_preview",
    "core.live_sync",
    "core.draw_engine",
    "core.cap_fill",
    "core.debris_clean",
    "core.apple_bite",
    "core.rebar_spline",
    "core.rebar_generate",
    "core.rebar_debris",
    "core.rebar_state",
    "core.rebar_overlay",
    "core.cleanup",
    "core.naming",
    "core.type_visibility",
    "core.brick",
    "core.fracture_seeds",
    "core.fracture_geonodes",
    "core.fracture",
    "core.damage_state",
    "core.damage_concrete",
    "core.damage_engine",
    "core.damage_finalize",
    "core.batch_common",
    "core.batch_presets",
    "core.batch_gamemat",
    "core.batch_naming",
    "core.batch_geometry",
    "core.batch_steps",
    "core.batch_convex",
    "core.batch_lod",
    "core.batch_cleanup",
    "core.batch_image",
    "core.batch_bake",
    "core.batch_meta",
    "core.batch_export",
    "core.batch_size_grade",
    "core.batch_registry",
    "core.batch",
    "core",
    "preferences",
    "props",
    "props_tools",
    "props_fracture",
    "props_damage",
    "props_batch",
    "ops.material_picker",
    "ops.apple_bite_ops",
    "ops.batch_ops",
    "ops.batch_ui_ops",
    "ops.batch_gamemat_picker",
    "ops.rebar_ops",
    "ops.tools_ops",
    "ops.brick_ops",
    "ops.fracture_ops",
    "ops.damage_ops",
    "ops",
    "ui.cutter_gizmo",
    "ui.wheel_menu",
    "ui.floating_menu",
    "ui.panel_rebar",
    "ui.panel_tools",
    "ui.panel_fracture",
    "ui.panel_damage",
    "ui.batch_size_overlay",
    "ui.batch_result_window",
    "ui.panel_batch",
    "ui.panel_n",
    "ui.gpu_ui.theme",
    "ui.gpu_ui.icons_vec",
    "ui.gpu_ui.shader",
    "ui.gpu_ui.widgets",
    "ui.gpu_ui.host",
    "ui.gpu_ui",
    "ui.gpu_gamemat_modal",
    "ui.gpu_batch_view",
    "ui.panel_gpu_demo",
    "ui.qt_window",
    "ui.qt_bridge",
    "ui.debug_window",
    "ui.draw_overlay",
    "ui",
)


def _reload_submodules() -> None:
    prefix = f"{__name__}."
    order_map = {f"{prefix}{rel}": idx for idx, rel in enumerate(_RELOAD_ORDER)}
    to_reload = sorted(
        (
            (order_map.get(name, 999), name, mod)
            for name, mod in sys.modules.items()
            if name.startswith(prefix) and mod is not None
        ),
        key=lambda item: (item[0], item[1]),
    )
    for _rank, name, mod in to_reload:
        try:
            importlib.reload(mod)
        except Exception as exc:
            print(f"[FullDestruc_Tool] Reload failed for {name}: {exc}")


def register():
    _reload_submodules()
    from .core import live_sync

    preferences.register()
    props.register()
    props_tools.register()
    props_fracture.register()
    props_damage.register()
    props_batch.register()
    ops.register()
    ui.register()
    live_sync.register()


def unregister():
    from .core import live_sync

    live_sync.unregister()
    ui.unregister()
    ops.unregister()
    props_batch.unregister()
    props_damage.unregister()
    props_fracture.unregister()
    props_tools.unregister()
    props.unregister()
    preferences.unregister()


if __name__ == "__main__":
    register()
