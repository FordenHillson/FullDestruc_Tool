"""N-Panel ('UI' region) GPU Draw Handler & Dirty-Only Modal Event Router for Blender 5.2+."""

from __future__ import annotations

import logging
import time
from typing import Callable

import bpy
import gpu

from . import fonts
from .icons_vec import VectorIconBatch
from .shader import SDFBatchRenderer
from .theme import DesignTokens, load_design_tokens
from .widgets import UIBuilder, WidgetHit

_LOG = logging.getLogger(__name__)

_ACTIVE_HOST: "GPUNPanelHost | None" = None
# Blender's right-side vertical N-Panel category tab strip is ~1.2 * widget_unit (24px * ui_scale)
_TAB_STRIP_BASE_PX = 26.0
# Left-edge resize gutter so Blender's native N-Panel drag-resize handle is never blocked
_RESIZE_GUTTER_BASE_PX = 8.0
_TOP_INSET_BASE_PX = 4.0


def get_active_host() -> "GPUNPanelHost | None":
    return _ACTIVE_HOST


def _panel_horizontal_bounds(context: bpy.types.Context, region_w: float) -> tuple[float, float]:
    """Return ``(left_x, right_x)`` flush to the left resize border, leaving right tab strip free."""
    ui_scale = float(getattr(context.preferences.system, "ui_scale", 1.0))
    left_x = 0.0
    right_x = max(120.0, float(region_w) - _TAB_STRIP_BASE_PX * ui_scale)
    return (left_x, right_x)


class GPUNPanelHost:
    """Hosts a custom GPU-drawn UI inside a specific N-Panel category tab.

    Performance guardrails enforced:
    1. Only draws when ``region.active_panel_category == self.category``.
    2. Never calls ``area.tag_redraw()`` — only ``ui_region.tag_redraw()`` on state change.
    3. Single batched SDF GPU draw call + cached layout rebuilt only when dirty/resized.
    4. On-demand modal timer created ONLY while a Hold-to-Confirm press is active.
    """

    def __init__(
        self,
        category: str,
        build_fn: Callable[[UIBuilder, bpy.types.Context, float, float, float], float],
        accent_mode: str = "sage",
    ) -> None:
        self.category = category
        self.build_fn = build_fn
        self.tokens: DesignTokens = load_design_tokens(accent_mode=accent_mode)
        self.renderer = SDFBatchRenderer()
        self._draw_handle = None
        self._builder: UIBuilder | None = None
        self._hits: list[WidgetHit] = []
        self._dirty = True
        self._last_size: tuple[int, int] = (0, 0)
        self._last_scale: float = 1.0
        self._last_state_sig: tuple = ()
        self.scroll_y: float = 0.0
        self._content_h: float = 0.0
        self._panel_bounds: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
        self.hovered_id: str | None = None
        self.pressed_id: str | None = None
        self.dragging_hit: WidgetHit | None = None
        self.hold_hit: WidgetHit | None = None
        self.hold_start: float = 0.0
        self.hold_progress: float = 0.0
        self.last_draw_ms: float = 0.0
        self.modal_running: bool = False
        self._anim_values: dict[str, float] = {}
        self._anim_targets: dict[str, float] = {}
        self._anim_last_t: float = 0.0
        self._anim_phase: float = 0.0
        self._anim_timer_active: bool = False

    def _step_animations(self) -> float | None:
        """On-demand 60fps ease-out animator; stops automatically when all targets settle."""
        now = time.perf_counter()
        dt = min(0.05, max(0.001, now - self._anim_last_t)) if self._anim_last_t > 0.0 else 0.016
        self._anim_last_t = now
        speed = min(1.0, dt * 16.0)  # ~120ms ease-out
        still_moving = False
        for k, target in list(self._anim_targets.items()):
            cur = self._anim_values.get(k, target)
            diff = target - cur
            if abs(diff) > 0.008:
                self._anim_values[k] = cur + diff * speed
                still_moving = True
            else:
                self._anim_values[k] = target

        scene = getattr(bpy.context, "scene", None)
        bp = getattr(scene, "fdt_batch", None) if scene is not None else None
        is_running = bool(getattr(bp, "is_running", False)) if bp is not None else False
        if is_running:
            self._anim_phase = (self._anim_phase - dt * 5.2) % 6.2831853
            still_moving = True

        ui_region = self.find_active_ui_region(bpy.context)
        if still_moving and ui_region is not None:
            self._dirty = True
            ui_region.tag_redraw()
            return 0.016
        self._anim_timer_active = False
        self._anim_last_t = 0.0
        return None

    def _ensure_anim_timer(self) -> None:
        if not self._anim_timer_active:
            self._anim_timer_active = True
            self._anim_last_t = time.perf_counter()
            bpy.app.timers.register(self._step_animations, first_interval=0.016)

    def set_accent(self, mode: str) -> None:
        self.tokens = load_design_tokens(accent_mode=mode)
        self.mark_dirty()

    def mark_dirty(self) -> None:
        self._dirty = True

    def start(self) -> None:
        global _ACTIVE_HOST
        if self._draw_handle is None:
            self._draw_handle = bpy.types.SpaceView3D.draw_handler_add(
                self._draw_callback, (), "UI", "POST_PIXEL"
            )
        _ACTIVE_HOST = self
        self._dirty = True

    def stop(self) -> None:
        global _ACTIVE_HOST
        if self._draw_handle is not None:
            try:
                bpy.types.SpaceView3D.draw_handler_remove(self._draw_handle, "UI")
            except (RuntimeError, ValueError) as exc:
                _LOG.warning("Failed to remove GPU UI draw handler: %s", exc)
            self._draw_handle = None
        self.renderer.clear()
        self._hits.clear()
        self.modal_running = False
        if _ACTIVE_HOST is self:
            _ACTIVE_HOST = None

    def find_active_ui_region(self, context: bpy.types.Context) -> bpy.types.Region | None:
        area, region = self.find_active_ui_area_and_region(context)
        return region

    def find_active_ui_area_and_region(
        self, context: bpy.types.Context
    ) -> tuple[bpy.types.Area | None, bpy.types.Region | None]:
        screen = getattr(context, "screen", None)
        if screen is None:
            return (None, None)
        for area in screen.areas:
            if area.type != "VIEW_3D":
                continue
            for region in area.regions:
                if region.type == "UI" and region.width > 1:
                    if getattr(region, "active_panel_category", "") == self.category:
                        return (area, region)
        return (None, None)

    def _draw_callback(self) -> None:
        context = bpy.context
        region = getattr(context, "region", None)
        if region is None or region.type != "UI":
            return
        if getattr(region, "active_panel_category", "") != self.category:
            return

        t0 = time.perf_counter()
        w, h = int(region.width), int(region.height)
        ui_scale = float(getattr(context.preferences.system, "ui_scale", 1.0))
        left_x, right_x = _panel_horizontal_bounds(context, float(w))
        content_w = right_x - left_x
        top_y = float(h) - _TOP_INSET_BASE_PX * ui_scale

        # Lightweight live state signature so background Batch progress & selection changes
        # always invalidate the cached GPU layout immediately.
        scene = getattr(context, "scene", None)
        bp = getattr(scene, "fdt_batch", None) if scene is not None else None
        act_obj = getattr(context, "active_object", None)
        sel_cnt = len(getattr(context, "selected_objects", None) or ())
        state_sig = (
            act_obj.name if act_obj is not None else "",
            sel_cnt,
            bool(getattr(bp, "is_running", False)) if bp is not None else False,
            int(getattr(bp, "progress_current", 0)) if bp is not None else 0,
            int(getattr(bp, "progress_total", 0)) if bp is not None else 0,
            str(getattr(bp, "progress_label", "")) if bp is not None else "",
            len(str(getattr(bp, "report_json", ""))) if bp is not None else 0,
        )

        # Rebuild layout + SDF batch when dirty, resized, scale changed, or scene/batch state changed
        if (
            self._dirty
            or self._last_size != (w, h)
            or abs(self._last_scale - ui_scale) > 0.001
            or state_sig != self._last_state_sig
        ):
            self._last_state_sig = state_sig
            self.renderer.clear()
            builder = UIBuilder(
                tokens=self.tokens,
                renderer=self.renderer,
                scale=ui_scale,
                hovered_id=self.hovered_id,
                pressed_id=self.pressed_id,
                hold_id=self.hold_hit.widget_id if self.hold_hit is not None else None,
                hold_progress=self.hold_progress,
                anim_values=self._anim_values,
                anim_phase=self._anim_phase,
            )
            # Measure & build widgets first so the backdrop hugs exact content height (no empty black void)
            self._content_h = self.build_fn(builder, context, left_x, content_w, top_y, self.scroll_y)
            self._anim_targets = builder.anim_targets
            needs_anim = bool(getattr(bp, "is_running", False)) if bp is not None else False
            for k, tgt in self._anim_targets.items():
                if k not in self._anim_values:
                    self._anim_values[k] = tgt
                elif abs(self._anim_values[k] - tgt) > 0.008:
                    needs_anim = True
            if needs_anim:
                self._ensure_anim_timer()
            panel_h = min(top_y - 4.0 * ui_scale, max(64.0 * ui_scale, self._content_h))
            panel_y = top_y - panel_h
            self._panel_bounds = (left_x, panel_y, right_x, top_y)
            self.renderer.add_rect(
                left_x,
                panel_y,
                content_w,
                panel_h,
                fill=self.tokens.bg_panel,
                radius=builder.px(12.0),
                border_color=self.tokens.border_default,
                border_width=builder.px(1.0),
                prepend=True,
            )
            self._builder = builder
            self._hits = builder.hits
            self._last_size = (w, h)
            self._last_scale = ui_scale
            self._dirty = False

        px0, py0, px1, py1 = self._panel_bounds
        sx = max(0, int(px0))
        sy = max(0, int(py0))
        sw = max(1, int(px1 - px0) + 1)
        sh = max(1, int(py1 - py0) + 1)
        gpu.state.scissor_test_set(True)
        gpu.state.scissor_set(sx, sy, sw, sh)
        try:
            self.renderer.draw()
            if self._builder is not None:
                self._builder.flush_text()
        finally:
            gpu.state.scissor_test_set(False)
        self.last_draw_ms = (time.perf_counter() - t0) * 1000.0

    def hit_test(self, rx: float, ry: float) -> WidgetHit | None:
        for hit in reversed(self._hits):
            if hit.rect.contains(rx, ry):
                return hit
        return None


class FDT_OT_gpu_ui_router(bpy.types.Operator):
    """Background modal event router for the GPU N-Panel (strict PASS_THROUGH outside tab)."""

    bl_idname = "fdt.gpu_ui_router"
    bl_label = "FDT GPU UI Event Router"
    bl_options = {"INTERNAL"}

    _timer = None

    def _start_hold_timer(self, context: bpy.types.Context) -> None:
        if self._timer is None and context.window is not None:
            self._timer = context.window_manager.event_timer_add(0.016, window=context.window)

    def _stop_hold_timer(self, context: bpy.types.Context) -> None:
        if self._timer is not None:
            context.window_manager.event_timer_remove(self._timer)
            self._timer = None

    def invoke(self, context: bpy.types.Context, event: bpy.types.Event):
        host = get_active_host()
        if host is None or host.modal_running:
            return {"CANCELLED"}
        host.modal_running = True
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context: bpy.types.Context, event: bpy.types.Event):
        host = get_active_host()
        if host is None or not host.modal_running:
            self._stop_hold_timer(context)
            return {"FINISHED"}

        ui_area, ui_region = host.find_active_ui_area_and_region(context)
        if ui_region is None or ui_area is None:
            # Tab closed or switched away: exit modal cleanly so Blender's Reload Scripts is never blocked
            host.hovered_id = None
            host.pressed_id = None
            host.dragging_hit = None
            host.hold_hit = None
            host.hold_progress = 0.0
            host.modal_running = False
            self._stop_hold_timer(context)
            return {"FINISHED"}

        # Auto-yield modal on F3 search or when mouse enters Topbar/other areas (prevents Reload Scripts lock)
        in_view3d = (
            ui_area.x <= event.mouse_x <= (ui_area.x + ui_area.width)
            and ui_area.y <= event.mouse_y <= (ui_area.y + ui_area.height)
        )
        if host.dragging_hit is None and host.hold_hit is None:
            if event.type == "F3" or (event.type == "MOUSEMOVE" and not in_view3d):
                host.hovered_id = None
                host.pressed_id = None
                host.modal_running = False
                self._stop_hold_timer(context)
                host.mark_dirty()
                ui_region.tag_redraw()
                return {"FINISHED"}

        # Handle on-demand Hold-to-Confirm timer tick
        if event.type == "TIMER" and host.hold_hit is not None:
            elapsed = time.perf_counter() - host.hold_start
            dur = max(0.1, host.hold_hit.hold_duration)
            host.hold_progress = min(1.0, elapsed / dur)
            if host.hold_progress >= 1.0:
                cb = host.hold_hit.on_click
                host.hold_hit = None
                host.hold_progress = 0.0
                self._stop_hold_timer(context)
                if cb is not None:
                    cb()
            host.mark_dirty()
            ui_region.tag_redraw()
            return {"PASS_THROUGH"}

        rx = event.mouse_x - ui_region.x
        ry = event.mouse_y - ui_region.y
        px0, py0, px1, py1 = host._panel_bounds
        # Leave entire left vertical edge (0..10px) pass-through so Blender's resize handle works anywhere
        ui_scale = float(getattr(context.preferences.system, "ui_scale", 1.0))
        resize_gutter = (_RESIZE_GUTTER_BASE_PX + 2.0) * ui_scale
        inside = ((px0 + resize_gutter) <= rx <= px1) and (py0 <= ry <= py1)

        # Active slider drag can continue slightly outside the track until mouse release
        if host.dragging_hit is not None:
            if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                host.dragging_hit = None
                host.pressed_id = None
                host.mark_dirty()
                ui_region.tag_redraw()
                return {"RUNNING_MODAL"}
            if event.type == "MOUSEMOVE" and host.dragging_hit.on_drag is not None:
                r = host.dragging_hit.rect
                norm = (rx - r.x) / max(1.0, r.w)
                host.dragging_hit.on_drag(max(0.0, min(1.0, norm)))
                host.mark_dirty()
                ui_region.tag_redraw()
                return {"RUNNING_MODAL"}

        if not inside:
            if host.hovered_id is not None or host.hold_hit is not None:
                host.hovered_id = None
                host.hold_hit = None
                host.hold_progress = 0.0
                self._stop_hold_timer(context)
                host.mark_dirty()
                ui_region.tag_redraw()
            return {"PASS_THROUGH"}

        # Mouse wheel scrolling inside N-panel
        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            max_scroll = max(0.0, host._content_h - ui_region.height + 24.0)
            if max_scroll > 0.0:
                step = 28.0 if event.type == "WHEELDOWNMOUSE" else -28.0
                new_scroll = max(0.0, min(max_scroll, host.scroll_y + step))
                if abs(new_scroll - host.scroll_y) > 0.1:
                    host.scroll_y = new_scroll
                    host.mark_dirty()
                    ui_region.tag_redraw()
                return {"RUNNING_MODAL"}
            return {"PASS_THROUGH"}

        hit = host.hit_test(rx, ry)

        if event.type == "MOUSEMOVE":
            new_hover = hit.widget_id if (hit is not None and hit.enabled) else None
            if new_hover != host.hovered_id:
                host.hovered_id = new_hover
                host.mark_dirty()
                ui_region.tag_redraw()
            return {"PASS_THROUGH"}

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            if hit is not None and hit.enabled:
                host.pressed_id = hit.widget_id
                if hit.kind == "slider":
                    host.dragging_hit = hit
                    if hit.on_drag is not None:
                        norm = (rx - hit.rect.x) / max(1.0, hit.rect.w)
                        hit.on_drag(max(0.0, min(1.0, norm)))
                elif hit.kind == "hold":
                    host.hold_hit = hit
                    host.hold_start = time.perf_counter()
                    host.hold_progress = 0.01
                    self._start_hold_timer(context)
                host.mark_dirty()
                ui_region.tag_redraw()
                return {"RUNNING_MODAL"}
            return {"PASS_THROUGH"}

        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            consumed = False
            if host.hold_hit is not None:
                host.hold_hit = None
                host.hold_progress = 0.0
                self._stop_hold_timer(context)
                consumed = True
            if host.pressed_id is not None:
                if hit is not None and hit.enabled and hit.widget_id == host.pressed_id:
                    if hit.kind in {"button", "switch", "segment"} and hit.on_click is not None:
                        hit.on_click()
                host.pressed_id = None
                consumed = True
            if consumed:
                host.mark_dirty()
                ui_region.tag_redraw()
                return {"RUNNING_MODAL"}

        return {"PASS_THROUGH"}


CLASSES = (FDT_OT_gpu_ui_router,)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    if _ACTIVE_HOST is not None:
        _ACTIVE_HOST.stop()
    SDFBatchRenderer.clear_shader_cache()
    VectorIconBatch.clear_shader_cache()
    fonts.unload_fonts()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
