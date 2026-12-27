"""Pure-Python immediate-style layout & widget builder backed by SDFBatchRenderer + blf."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Callable

import blf

from . import fonts
from .icons_vec import VectorIconBatch
from .shader import SDFBatchRenderer
from .theme import RGBA, DesignTokens


def lerp_rgba(a: RGBA, b: RGBA, t: float) -> RGBA:
    """Linearly interpolate between two RGBA tuples."""
    c = max(0.0, min(1.0, float(t)))
    return (
        a[0] + (b[0] - a[0]) * c,
        a[1] + (b[1] - a[1]) * c,
        a[2] + (b[2] - a[2]) * c,
        a[3] + (b[3] - a[3]) * c,
    )


def scale_alpha(col: RGBA, mul: float) -> RGBA:
    """Scale only the alpha channel of an RGBA tuple."""
    return (col[0], col[1], col[2], col[3] * max(0.0, min(1.0, float(mul))))


@dataclass(frozen=True)
class Rect:
    """2D rectangle in Blender region pixel space (origin at bottom-left)."""

    x: float
    y: float
    w: float
    h: float

    def contains(self, px: float, py: float) -> bool:
        return self.x <= px <= (self.x + self.w) and self.y <= py <= (self.y + self.h)


@dataclass(frozen=True)
class TextCmd:
    x: float
    y: float
    text: str
    size: float
    color: RGBA
    font_id: int = 0
    align: str = "LEFT"
    max_w: float = 0.0


@dataclass(frozen=True)
class IconGlyphCmd:
    cx: float
    cy: float
    size: float
    glyph: str
    color: RGBA


@dataclass
class WidgetHit:
    """Interactive hit target registered during a layout pass."""

    widget_id: str
    rect: Rect
    kind: str  # "button", "switch", "slider", "hold", "segment", "text_input", "number_scrub", "scrollbar"
    on_click: Callable[[], None] | None = None
    on_drag: Callable[[float], None] | None = None
    on_scrub: Callable[[float, bool], None] | None = None
    hold_duration: float = 0.8
    hint_text: str = ""
    enabled: bool = True


class UIBuilder:
    """Builds a top-down layout pass into batched SDF rects, text commands, and hit boxes."""

    def __init__(
        self,
        tokens: DesignTokens,
        renderer: SDFBatchRenderer,
        scale: float = 1.0,
        hovered_id: str | None = None,
        pressed_id: str | None = None,
        hold_id: str | None = None,
        hold_progress: float = 0.0,
        anim_values: dict[str, float] | None = None,
        anim_phase: float = 0.0,
        pulses: dict[str, float] | None = None,
        trigger_pulse: Callable[[str, float], None] | None = None,
        overlay_renderer: SDFBatchRenderer | None = None,
        panel_bounds: tuple[float, float, float, float] = (0.0, 0.0, 400.0, 800.0),
        open_dropdown_id: str | None = None,
        toggle_dropdown: Callable[[str], None] | None = None,
        close_dropdown: Callable[[], None] | None = None,
        active_input_id: str | None = None,
        input_buffer: str = "",
        input_cursor: int = 0,
        input_select_all: bool = False,
        caret_visible: bool = True,
        begin_input: Callable[[str, str, bool, Callable[[str], None] | None], None] | None = None,
        scrubbing_id: str | None = None,
    ) -> None:
        self.t = tokens
        self.renderer = renderer
        self.overlay_renderer = overlay_renderer if overlay_renderer is not None else SDFBatchRenderer()
        self.s = max(0.75, float(scale))
        self.hovered_id = hovered_id
        self.pressed_id = pressed_id
        self.hold_id = hold_id
        self.hold_progress = hold_progress
        self.anim_values = anim_values if anim_values is not None else {}
        self.anim_phase = anim_phase
        self.anim_targets: dict[str, float] = {}
        self.anim_speeds: dict[str, float] = {}
        self._pulses: dict[str, float] = pulses if pulses is not None else {}
        self._trigger_pulse_cb = trigger_pulse
        self.panel_bounds = panel_bounds
        self.open_dropdown_id = open_dropdown_id
        self._toggle_dropdown_cb = toggle_dropdown
        self._close_dropdown_cb = close_dropdown
        self.active_input_id = active_input_id
        self.input_buffer = input_buffer
        self.input_cursor = input_cursor
        self.input_select_all = input_select_all
        self.caret_visible = caret_visible
        self._begin_input_cb = begin_input
        self.scrubbing_id = scrubbing_id
        self.icons = VectorIconBatch()
        self.icon_glyphs: list[IconGlyphCmd] = []
        self.texts: list[TextCmd] = []
        self.hits: list[WidgetHit] = []
        self.overlay_icon_glyphs: list[IconGlyphCmd] = []
        self.overlay_texts: list[TextCmd] = []
        self.overlay_hits: list[WidgetHit] = []

    def overlay_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        fill: RGBA,
        radius: float = 0.0,
        border_color: RGBA = (0.0, 0.0, 0.0, 0.0),
        border_width: float = 0.0,
    ) -> Rect:
        self.overlay_renderer.add_rect(
            x,
            y,
            w,
            h,
            fill=fill,
            radius=radius,
            border_color=border_color,
            border_width=border_width,
        )
        return Rect(x, y, w, h)

    def overlay_text(
        self,
        x: float,
        y: float,
        label: str,
        style: str = "body",
        color: RGBA | None = None,
        align: str = "LEFT",
        max_w: float = 0.0,
    ) -> None:
        self.overlay_texts.append(
            TextCmd(
                x=x,
                y=y,
                text=label,
                size=self.font_size(style),
                color=color if color is not None else self.t.text_primary,
                font_id=fonts.get_style_font_id(style),
                align=align,
                max_w=max_w,
            )
        )

    def overlay_icon(self, name: str, cx: float, cy: float, size: float, color: RGBA | None = None) -> None:
        col = color if color is not None else self.t.text_primary
        glyph = fonts.get_icon_glyph(name)
        if glyph is not None and fonts.get_icon_font_id() >= 0:
            self.overlay_icon_glyphs.append(IconGlyphCmd(cx=cx, cy=cy, size=size + self.px(1.5), glyph=glyph, color=col))

    def toggle_dropdown(self, widget_id: str) -> None:
        if self._toggle_dropdown_cb is not None:
            self._toggle_dropdown_cb(widget_id)

    def close_dropdown(self) -> None:
        if self._close_dropdown_cb is not None:
            self._close_dropdown_cb()

    def begin_input(
        self,
        widget_id: str,
        initial: str,
        numeric: bool,
        on_commit: Callable[[str], None] | None,
    ) -> None:
        if self._begin_input_cb is not None:
            self._begin_input_cb(widget_id, initial, numeric, on_commit)

    def icon(self, name: str, cx: float, cy: float, size: float, color: RGBA | None = None) -> None:
        col = color if color is not None else self.t.text_primary
        glyph = fonts.get_icon_glyph(name)
        if glyph is not None and fonts.get_icon_font_id() >= 0:
            # Scale slightly (+1.5px) so Material Symbols optical bounds match Stitch 16px icons
            self.icon_glyphs.append(IconGlyphCmd(cx=cx, cy=cy, size=size + self.px(1.5), glyph=glyph, color=col))
            return
        self.icons.add(name, cx, cy, size, col)

    def spinner(self, cx: float, cy: float, radius: float, color: RGBA | None = None) -> None:
        self.icons.add_spinner(cx, cy, radius, self.anim_phase, color if color is not None else self.t.accent_primary)

    def anim_float(self, key: str, target: float, speed: float = 16.0) -> float:
        """Register an animated float target with per-key speed and return its interpolated value."""
        self.anim_targets[key] = float(target)
        self.anim_speeds[key] = float(speed)
        return float(self.anim_values.get(key, target))

    def pulse(self, key: str) -> float:
        """Return current ease-out decay intensity (1.0 -> 0.0) for a one-shot pulse."""
        return float(self._pulses.get(key, 0.0))

    def trigger_pulse(self, key: str, duration: float = 0.22) -> None:
        """Fire a one-shot decay pulse on the active host if attached."""
        if self._trigger_pulse_cb is not None:
            self._trigger_pulse_cb(key, duration)

    def px(self, val: float) -> float:
        return val * self.s

    def font_size(self, style: str) -> float:
        base = self.t.type_scale.get(style, (12.0, 17.0))[0]
        return max(9.0, base * self.s)

    def rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        fill: RGBA,
        radius: float = 0.0,
        border_color: RGBA = (0.0, 0.0, 0.0, 0.0),
        border_width: float = 0.0,
    ) -> Rect:
        self.renderer.add_rect(
            x,
            y,
            w,
            h,
            fill=fill,
            radius=radius,
            border_color=border_color,
            border_width=border_width,
        )
        return Rect(x, y, w, h)

    def text(
        self,
        x: float,
        y: float,
        label: str,
        style: str = "body",
        color: RGBA | None = None,
        align: str = "LEFT",
        max_w: float = 0.0,
    ) -> None:
        self.texts.append(
            TextCmd(
                x=x,
                y=y,
                text=label,
                size=self.font_size(style),
                color=color if color is not None else self.t.text_primary,
                font_id=fonts.get_style_font_id(style),
                align=align,
                max_w=max_w,
            )
        )

    def measure_text(self, label: str, style: str = "body") -> float:
        """Measure pixel width of ``label`` using its styled BLF font."""
        if not label:
            return 0.0
        font_id = fonts.get_style_font_id(style)
        blf.size(font_id, int(round(self.font_size(style))))
        tw, _th = blf.dimensions(font_id, label)
        return float(tw)

    def button(
        self,
        widget_id: str,
        x: float,
        y: float,
        w: float,
        h: float,
        label: str,
        variant: str = "secondary",
        on_click: Callable[[], None] | None = None,
        radius: float | None = None,
        enabled: bool = True,
        style: str = "subhead",
        icon_name: str | None = None,
        icon_color: RGBA | None = None,
        icon_right: str | None = None,
        icon_right_color: RGBA | None = None,
        align: str = "CENTER",
    ) -> Rect:
        is_hover = enabled and (self.hovered_id == widget_id)
        is_press = enabled and (self.pressed_id == widget_id)
        rad = self.px(self.t.radius_md) if radius is None else radius

        if enabled:
            hov_t = self.anim_float(f"hov:{widget_id}", 1.0 if is_hover else 0.0, speed=22.0)
            prs_t = self.anim_float(f"prs:{widget_id}", 1.0 if is_press else 0.0, speed=28.0)
            i_fill, i_bd, i_txt = self._resolve_button_colors(variant, False, False, True)
            h_fill, h_bd, h_txt = self._resolve_button_colors(variant, True, False, True)
            fill = lerp_rgba(i_fill, h_fill, hov_t)
            border = lerp_rgba(i_bd, h_bd, hov_t)
            txt_col = lerp_rgba(i_txt, h_txt, hov_t)
            if prs_t > 0.01:
                fill = lerp_rgba(fill, (0.05, 0.06, 0.07, max(fill[3], 0.35)), prs_t * 0.24)
        else:
            prs_t = 0.0
            fill, border, txt_col = self._resolve_button_colors(variant, False, False, False)

        inset = self.px(0.8) * prs_t
        press_dy = -self.px(0.6) * prs_t
        bw = self.px(1.0) if border[3] > 0.01 else 0.0
        self.rect(
            x + inset,
            y + inset,
            max(1.0, w - inset * 2.0),
            max(1.0, h - inset * 2.0),
            fill=fill,
            radius=max(0.0, rad - inset * 0.5),
            border_color=border,
            border_width=bw,
        )
        r = Rect(x, y, w, h)

        fsize = self.font_size(style)
        ty = y + (h - fsize * 0.72) * 0.5 + press_dy
        mid_y = y + h * 0.5 + press_dy
        ic_sz = self.px(14)
        ic_col = icon_color if icon_color is not None else txt_col
        right_pad = (ic_sz + self.px(10)) if icon_right else self.px(8)

        if icon_right:
            rc = icon_right_color if icon_right_color is not None else self.t.text_muted
            self.icon(icon_right, x + w - self.px(8) - ic_sz * 0.5, mid_y, ic_sz * 0.9, rc)

        if icon_name and not label:
            self.icon(icon_name, x + w * 0.5, mid_y, ic_sz, ic_col)
        elif align == "LEFT":
            tx = x + self.px(10)
            if icon_name:
                self.icon(icon_name, tx + ic_sz * 0.5, mid_y, ic_sz, ic_col)
                tx += ic_sz + self.px(6)
            if label:
                avail = max(self.px(16), (x + w - right_pad) - tx)
                self.text(tx, ty, label, style=style, color=txt_col, align="LEFT", max_w=avail)
        else:
            if icon_name and label:
                gap = self.px(6)
                tw = self.measure_text(label, style=style)
                total_w = ic_sz + gap + tw
                start_x = x + (w - total_w) * 0.5
                self.icon(icon_name, start_x + ic_sz * 0.5, mid_y, ic_sz, ic_col)
                self.text(start_x + ic_sz + gap, ty, label, style=style, color=txt_col, align="LEFT", max_w=max(self.px(16), w - ic_sz - self.px(16)))
            elif label:
                cx_t = x + (w - (ic_sz * 0.6 if icon_right else 0.0)) * 0.5
                self.text(cx_t, ty, label, style=style, color=txt_col, align="CENTER", max_w=max(self.px(16), w - right_pad - self.px(8)))
        self.hits.append(WidgetHit(widget_id=widget_id, rect=r, kind="button", on_click=on_click, enabled=enabled))
        return r

    def hold_button(
        self,
        widget_id: str,
        x: float,
        y: float,
        w: float,
        h: float,
        label: str,
        on_confirm: Callable[[], None] | None = None,
        duration: float = 0.8,
        enabled: bool = True,
        icon_name: str | None = None,
        hint_text: str = "Hold 0.8s to confirm",
    ) -> Rect:
        rad = self.px(self.t.radius_md)
        is_holding = enabled and (self.hold_id == widget_id) and self.hold_progress > 0.0
        disp_p = min(1.0, self.hold_progress) if is_holding else self.anim_float(f"hold:{widget_id}", 0.0, speed=22.0)
        hov_t = self.anim_float(f"hov:{widget_id}", 1.0 if (enabled and self.hovered_id == widget_id) else 0.0, speed=22.0)

        bg = lerp_rgba(self.t.danger_bg, (self.t.danger[0], self.t.danger[1], self.t.danger[2], 0.22), hov_t * 0.5) if enabled else self.t.bg_control
        bd = lerp_rgba(self.t.danger, self.t.on_danger_bg, disp_p * 0.35) if enabled else self.t.border_default
        fg = self.t.on_danger_bg if enabled else self.t.text_muted
        r = self.rect(
            x,
            y,
            w,
            h,
            fill=bg,
            radius=rad,
            border_color=bd,
            border_width=self.px(1.0 + 0.5 * disp_p),
        )
        if disp_p > 0.005:
            pw = max(self.px(4), w * min(1.0, disp_p))
            self.rect(
                x,
                y,
                pw,
                h,
                fill=(self.t.danger[0], self.t.danger[1], self.t.danger[2], 0.36 + 0.14 * disp_p),
                radius=rad,
            )
            if pw < w - self.px(3):
                self.rect(
                    x + pw - self.px(2.0),
                    y + self.px(2.0),
                    self.px(2.0),
                    max(self.px(2.0), h - self.px(4.0)),
                    fill=(self.t.on_danger_bg[0], self.t.on_danger_bg[1], self.t.on_danger_bg[2], 0.7),
                    radius=self.px(1.0),
                )
        fsize = self.font_size("subhead")
        ty = y + (h - fsize * 0.72) * 0.5
        ic_sz = self.px(14)
        if icon_name and not label:
            self.icon(icon_name, x + w * 0.5, y + h * 0.5, ic_sz, self.t.danger if enabled else self.t.text_muted)
        elif icon_name and label:
            gap = self.px(6)
            tw = self.measure_text(label, style="subhead")
            start_x = x + (w - (ic_sz + gap + tw)) * 0.5
            self.icon(icon_name, start_x + ic_sz * 0.5, y + h * 0.5, ic_sz, fg)
            self.text(start_x + ic_sz + gap, ty, label, style="subhead", color=fg, align="LEFT", max_w=w - ic_sz - self.px(12))
        else:
            self.text(x + w * 0.5, ty, label, style="subhead", color=fg, align="CENTER", max_w=w - self.px(8))
        self.hits.append(
            WidgetHit(
                widget_id=widget_id,
                rect=r,
                kind="hold",
                on_click=on_confirm,
                hold_duration=duration,
                hint_text=hint_text,
                enabled=enabled,
            )
        )
        return r

    def dropdown(
        self,
        widget_id: str,
        x: float,
        y: float,
        w: float,
        h: float,
        options: list[tuple[str, str]],
        active_key: str,
        on_select: Callable[[str], None] | None = None,
        style: str = "subhead",
        menu_min_w: float = 0.0,
    ) -> Rect:
        """Native floating GPU popover dropdown menu (renders menu on Layer 2 overlay)."""
        is_open = self.open_dropdown_id == widget_id
        cur_lbl = next((lbl for k, lbl in options if k == active_key), active_key)
        is_hov = self.hovered_id == widget_id
        hov_t = self.anim_float(f"hov:{widget_id}", 1.0 if (is_hov or is_open) else 0.0, speed=22.0)

        fill = lerp_rgba(self.t.bg_panel, self.t.bg_control, hov_t)
        bd = self.t.accent_primary if is_open else lerp_rgba(self.t.border_default, self.t.border_focus, hov_t)
        r = self.rect(x, y, w, h, fill=fill, radius=self.px(7), border_color=bd, border_width=self.px(1.2 if is_open else 1.0))

        fsize = self.font_size(style)
        ty = y + (h - fsize * 0.72) * 0.5
        ic_sz = self.px(13)
        self.text(x + self.px(10), ty, cur_lbl, style=style, color=self.t.text_primary, align="LEFT", max_w=max(self.px(16), w - ic_sz - self.px(20)))
        self.icon("dropdown", x + w - self.px(8) - ic_sz * 0.5, y + h * 0.5, ic_sz, self.t.accent_primary if is_open else self.t.text_muted)

        self.hits.append(
            WidgetHit(
                widget_id=widget_id,
                rect=r,
                kind="button",
                on_click=lambda wid=widget_id: self.toggle_dropdown(wid),
            )
        )

        if is_open and options:
            pop_t = self.anim_float(f"dd:{widget_id}", 1.0, speed=24.0)
            px0, py0, px1, py1 = self.panel_bounds
            row_h = self.px(26)
            pad = self.px(4)
            mw = max(w, menu_min_w, self.px(108))
            mw = min(mw, max(self.px(80), (px1 - px0) - self.px(16)))
            mh = pad * 2 + len(options) * row_h
            mx = max(px0 + self.px(8), min(px1 - mw - self.px(8), x + w - mw))
            below_y = y - self.px(4) - mh
            if below_y >= py0 + self.px(8):
                my = below_y + (1.0 - pop_t) * self.px(5)
            else:
                my = min(py1 - mh - self.px(8), y + h + self.px(4)) - (1.0 - pop_t) * self.px(5)

            # Register trigger toggle in overlay_hits too so clicking trigger closes it cleanly
            self.overlay_hits.append(
                WidgetHit(
                    widget_id=f"{widget_id}:close",
                    rect=r,
                    kind="button",
                    on_click=self.close_dropdown,
                )
            )
            self.overlay_rect(
                mx,
                my,
                mw,
                mh,
                fill=scale_alpha(self.t.bg_card, max(0.2, pop_t)),
                radius=self.px(8),
                border_color=scale_alpha(self.t.border_default, max(0.2, pop_t)),
                border_width=self.px(1.0),
            )
            ry = my + mh - pad
            for opt_key, opt_lbl in options:
                ry -= row_h
                oid = f"{widget_id}:opt:{opt_key}"
                is_act = opt_key == active_key
                is_opt_hov = self.hovered_id == oid
                if is_opt_hov:
                    self.overlay_rect(mx + pad, ry, mw - pad * 2, row_h, fill=self.t.bg_control, radius=self.px(5))
                elif is_act:
                    self.overlay_rect(mx + pad, ry, mw - pad * 2, row_h, fill=scale_alpha(self.t.accent_soft, 0.75), radius=self.px(5))
                oty = ry + (row_h - fsize * 0.72) * 0.5
                txt_col = self.t.on_accent_soft if is_act else (self.t.text_primary if is_opt_hov else self.t.text_secondary)
                self.overlay_text(mx + pad + self.px(8), oty, opt_lbl, style=style, color=txt_col, max_w=mw - pad * 2 - self.px(28))
                if is_act:
                    self.overlay_icon("check", mx + mw - pad - self.px(11), ry + row_h * 0.5, self.px(12), self.t.accent_primary)

                def _pick(k: str = opt_key) -> None:
                    if on_select is not None:
                        on_select(k)
                    self.close_dropdown()

                self.overlay_hits.append(
                    WidgetHit(
                        widget_id=oid,
                        rect=Rect(mx + pad, ry, mw - pad * 2, row_h),
                        kind="button",
                        on_click=_pick,
                    )
                )
        return r

    def text_input(
        self,
        widget_id: str,
        x: float,
        y: float,
        w: float,
        h: float,
        value: str,
        placeholder: str = "",
        on_commit: Callable[[str], None] | None = None,
        danger_if_empty: bool = False,
        style: str = "caption",
    ) -> Rect:
        """Direct inline text input inside GPU N-Panel (zero Blender popup dialogs)."""
        is_focused = self.active_input_id == widget_id
        is_hov = self.hovered_id == widget_id
        hov_t = self.anim_float(f"hov:{widget_id}", 1.0 if is_hov else 0.0, speed=22.0)

        if is_focused:
            fill = self.t.bg_panel
            bd = self.t.accent_primary
            bw = self.px(1.5)
        elif danger_if_empty and not value.strip():
            fill = lerp_rgba(self.t.danger_bg, self.t.bg_control, hov_t * 0.35)
            bd = self.t.danger
            bw = self.px(1.0)
        else:
            fill = lerp_rgba(self.t.bg_panel, self.t.bg_control, hov_t)
            bd = lerp_rgba(self.t.border_default, self.t.border_focus, hov_t)
            bw = self.px(1.0)

        r = self.rect(x, y, w, h, fill=fill, radius=self.px(7), border_color=bd, border_width=bw)
        fsize = self.font_size(style)
        ty = y + (h - fsize * 0.72) * 0.5
        tx = x + self.px(10)
        avail = max(self.px(16), w - self.px(18))

        if is_focused:
            disp = self.input_buffer
            if self.input_select_all and disp:
                sel_w = min(avail, self.measure_text(disp, style) + self.px(4))
                self.rect(tx - self.px(2), y + self.px(4), sel_w, max(self.px(4), h - self.px(8)), fill=self.t.accent_soft, radius=self.px(3))
            if disp:
                self.text(tx, ty, disp, style=style, color=self.t.text_primary, max_w=avail)
            if self.caret_visible:
                cur_prefix = disp[: max(0, min(len(disp), self.input_cursor))]
                cx = tx + min(avail, self.measure_text(cur_prefix, style))
                self.rect(cx, y + self.px(5), self.px(1.5), max(self.px(6), h - self.px(10)), fill=self.t.accent_primary, radius=self.px(0.5))
        else:
            if value.strip():
                self.text(tx, ty, value, style=style, color=self.t.text_primary, max_w=avail)
            else:
                ph_col = self.t.on_danger_bg if danger_if_empty else self.t.text_muted
                self.text(tx, ty, placeholder, style=style, color=ph_col, max_w=avail)

        self.hits.append(
            WidgetHit(
                widget_id=widget_id,
                rect=r,
                kind="text_input",
                on_click=lambda wid=widget_id, v=value, cb=on_commit: self.begin_input(wid, v, False, cb),
            )
        )
        return r

    def switch_row(
        self,
        widget_id: str,
        x: float,
        y: float,
        w: float,
        h: float,
        label: str,
        value: bool,
        on_toggle: Callable[[], None] | None = None,
        label_color: RGBA | None = None,
    ) -> Rect:
        fsize = self.font_size("caption")
        ty = y + (h - fsize * 0.72) * 0.5
        if label:
            self.text(
                x,
                ty,
                label,
                style="caption",
                color=label_color if label_color is not None else self.t.text_primary,
                max_w=max(self.px(20), w - self.px(42)),
            )

        tw, th = self.px(34), self.px(19)
        tx = x + w - tw
        tty = y + (h - th) * 0.5
        t_anim = self.anim_float(f"sw:{widget_id}", 1.0 if value else 0.0, speed=18.0)
        hov_t = self.anim_float(f"hov:{widget_id}", 1.0 if self.hovered_id == widget_id else 0.0, speed=22.0)
        track_col = lerp_rgba(self.t.bg_control, self.t.accent_primary, t_anim)
        # Stitch OFF switch has crisp 1px border_default outline; ON switch is borderless sage (subtle hover ring)
        off_bd = lerp_rgba(self.t.border_default, self.t.border_focus, hov_t)
        bd_col = lerp_rgba(off_bd, scale_alpha(self.t.accent_primary_hover, hov_t * 0.8), t_anim)
        bd_w = self.px(1.0) if (t_anim < 0.85 or hov_t > 0.05) else 0.0
        self.rect(tx, tty, tw, th, fill=track_col, radius=th * 0.5, border_color=bd_col, border_width=bd_w)

        knob = self.px(13.5)
        squish = math.sin(math.pi * max(0.0, min(1.0, t_anim))) * self.px(2.5)
        kw = knob + squish
        kx_off = tx + self.px(2.75)
        kx_on = tx + tw - kw - self.px(2.75)
        kx = kx_off + (kx_on - kx_off) * t_anim
        ky = tty + (th - knob) * 0.5
        knob_col = lerp_rgba(self.t.text_secondary, self.t.text_on_accent, t_anim)
        self.rect(kx, ky, kw, knob, fill=knob_col, radius=knob * 0.5)

        hit_r = Rect(x, y, w, h)
        self.hits.append(WidgetHit(widget_id=widget_id, rect=hit_r, kind="switch", on_click=on_toggle))
        return hit_r

    def checkbox_row(
        self,
        widget_id: str,
        x: float,
        y: float,
        w: float,
        h: float,
        label: str,
        value: bool,
        on_toggle: Callable[[], None] | None = None,
    ) -> Rect:
        """Stitch-matched checklist row with right-aligned 16px rounded checkbox."""
        fsize = self.font_size("subhead")
        ty = y + (h - fsize * 0.72) * 0.5
        chk_t = self.anim_float(f"chk:{widget_id}", 1.0 if value else 0.0, speed=20.0)
        hov_t = self.anim_float(f"hov:{widget_id}", 1.0 if self.hovered_id == widget_id else 0.0, speed=22.0)
        lbl_col = lerp_rgba(self.t.text_secondary, self.t.text_primary, max(chk_t, hov_t * 0.7))
        self.text(x, ty, label, style="subhead", color=lbl_col, max_w=max(self.px(20), w - self.px(24)))

        box = self.px(16)
        bx = x + w - box
        by = y + (h - box) * 0.5
        idle_fill = lerp_rgba(self.t.bg_panel, self.t.bg_control, hov_t)
        box_fill = lerp_rgba(idle_fill, self.t.accent_primary, chk_t)
        idle_bd = lerp_rgba(self.t.border_default, self.t.border_focus, hov_t)
        box_bd = scale_alpha(idle_bd, 1.0 - chk_t)
        self.rect(bx, by, box, box, fill=box_fill, radius=self.px(4), border_color=box_bd, border_width=self.px(1.0) if chk_t < 0.95 else 0.0)
        if chk_t > 0.08:
            pop = 0.65 + 0.35 * chk_t + 0.14 * math.sin(math.pi * max(0.0, min(1.0, chk_t)))
            self.icon("check", bx + box * 0.5, by + box * 0.5, self.px(11) * pop, scale_alpha(self.t.text_on_accent, min(1.0, chk_t * 1.4)))

        hit_r = Rect(x, y, w, h)
        self.hits.append(WidgetHit(widget_id=widget_id, rect=hit_r, kind="switch", on_click=on_toggle))
        return hit_r

    def slider(
        self,
        widget_id: str,
        x: float,
        y: float,
        w: float,
        h: float,
        label: str,
        value_text: str,
        norm_val: float,
        on_drag: Callable[[float], None] | None = None,
    ) -> Rect:
        clamped = max(0.0, min(1.0, float(norm_val)))
        top_y = y + h - self.font_size("caption")
        self.text(x, top_y, label, style="caption", color=self.t.text_secondary)

        pill_w, pill_h = self.px(46), self.px(16)
        self.rect(x + w - pill_w, top_y - self.px(2), pill_w, pill_h, fill=self.t.bg_elevated, radius=self.px(5))
        self.text(
            x + w - pill_w * 0.5,
            top_y + self.px(1),
            value_text,
            style="caption",
            color=self.t.text_primary,
            align="CENTER",
        )

        tr_h = self.px(6)
        tr_y = y + self.px(4)
        self.rect(x, tr_y, w, tr_h, fill=self.t.bg_control, radius=tr_h * 0.5)
        fill_w = max(tr_h, w * clamped)
        self.rect(x, tr_y, fill_w, tr_h, fill=self.t.accent_primary, radius=tr_h * 0.5)

        knob = self.px(12)
        kx = x + w * clamped - knob * 0.5
        kx = max(x, min(x + w - knob, kx))
        self.rect(
            kx,
            tr_y + (tr_h - knob) * 0.5,
            knob,
            knob,
            fill=self.t.text_primary,
            radius=knob * 0.5,
            border_color=self.t.bg_panel,
            border_width=self.px(1.5),
        )

        hit_r = Rect(x, y, w, h)
        self.hits.append(WidgetHit(widget_id=widget_id, rect=hit_r, kind="slider", on_drag=on_drag))
        return hit_r

    def number_box(
        self,
        widget_id: str,
        x: float,
        y: float,
        w: float,
        h: float,
        label: str,
        value_text: str,
        on_dec: Callable[[], None] | None = None,
        on_inc: Callable[[], None] | None = None,
        on_edit: Callable[[], None] | None = None,
        raw_value: float | None = None,
        min_val: float = 0.0,
        max_val: float = 100.0,
        step: float = 1.0,
        is_int: bool = False,
        on_change: Callable[[float], None] | None = None,
    ) -> Rect:
        """Compact number control with -/+ steppers, horizontal drag scrub, and inline numeric typing."""
        val_wid = f"{widget_id}:val"
        is_focused = self.active_input_id == val_wid
        is_scrubbing = self.scrubbing_id == val_wid
        is_hov = self.hovered_id == val_wid
        hov_t = self.anim_float(f"hov:{val_wid}", 1.0 if is_hov else 0.0, speed=22.0)
        flash_t = self.pulse(f"num:{widget_id}")

        if is_focused or is_scrubbing:
            outer_fill = self.t.accent_soft if is_scrubbing else self.t.bg_panel
            outer_bd = self.t.accent_primary
            outer_bw = self.px(1.5)
        else:
            outer_fill = lerp_rgba(self.t.bg_panel, self.t.bg_control, hov_t)
            base_bd = lerp_rgba(self.t.border_default, self.t.border_focus, hov_t)
            outer_bd = lerp_rgba(base_bd, self.t.accent_primary, flash_t)
            outer_bw = self.px(1.0 + 0.4 * flash_t)

        outer = self.rect(x, y, w, h, fill=outer_fill, radius=self.px(7), border_color=outer_bd, border_width=outer_bw)
        btn_w = self.px(17)
        ty = y + (h - self.font_size("caption") * 0.72) * 0.5
        self.text(x + self.px(8), ty, label, style="caption", color=self.t.accent_primary if is_scrubbing else self.t.text_muted)

        val_right_x = x + w - btn_w * 2 - self.px(6)
        if is_focused:
            disp = self.input_buffer
            tw = self.measure_text(disp, "mono")
            tx_start = max(x + self.px(32), val_right_x - tw)
            if self.input_select_all and disp:
                self.rect(tx_start - self.px(2), y + self.px(4), tw + self.px(4), max(self.px(4), h - self.px(8)), fill=self.t.accent_soft, radius=self.px(3))
            if disp:
                self.text(val_right_x, ty, disp, style="mono", color=self.t.text_primary, align="RIGHT")
            if self.caret_visible:
                cur_tail = disp[max(0, min(len(disp), self.input_cursor)) :]
                cx = val_right_x - self.measure_text(cur_tail, "mono")
                self.rect(cx, y + self.px(5), self.px(1.5), max(self.px(6), h - self.px(10)), fill=self.t.accent_primary, radius=self.px(0.5))
        else:
            val_col = self.t.accent_primary if is_scrubbing else lerp_rgba(self.t.text_primary, self.t.accent_primary, flash_t * 0.65)
            self.text(val_right_x, ty, value_text, style="mono", color=val_col, align="RIGHT")

        val_rect = Rect(x, y, max(1.0, w - btn_w * 2 - self.px(2)), h)
        if on_change is not None and raw_value is not None:
            init_str = str(int(round(raw_value))) if is_int else f"{float(raw_value):.2f}"
            scrub_state = [float(raw_value)]

            def _commit_num(raw_s: str) -> None:
                try:
                    parsed = float(raw_s.strip())
                except ValueError:
                    return
                clamped = max(float(min_val), min(float(max_val), parsed))
                final_v = float(int(round(clamped))) if is_int else round(clamped, 3)
                on_change(final_v)
                self.trigger_pulse(f"num:{widget_id}", 0.18)

            def _do_scrub(dx_px: float, is_shift: bool) -> None:
                scale = 0.1 if is_shift else 1.0
                delta = (dx_px / max(1.0, self.px(10.0))) * float(step) * scale
                scrub_state[0] = max(float(min_val), min(float(max_val), scrub_state[0] + delta))
                final_v = float(int(round(scrub_state[0]))) if is_int else round(scrub_state[0], 2)
                on_change(final_v)

            self.hits.append(
                WidgetHit(
                    widget_id=val_wid,
                    rect=val_rect,
                    kind="number_scrub",
                    on_click=lambda wid=val_wid, s=init_str: self.begin_input(wid, s, True, _commit_num),
                    on_scrub=_do_scrub,
                )
            )
        elif on_edit is not None:
            self.hits.append(WidgetHit(widget_id=val_wid, rect=val_rect, kind="button", on_click=on_edit))

        dec_cb = (lambda: (on_dec(), self.trigger_pulse(f"num:{widget_id}", 0.18))) if on_dec is not None else None
        inc_cb = (lambda: (on_inc(), self.trigger_pulse(f"num:{widget_id}", 0.18))) if on_inc is not None else None
        self.button(f"{widget_id}:dec", x + w - btn_w * 2 - self.px(2), y + self.px(3), btn_w - self.px(1), h - self.px(6), "-", variant="ghost", on_click=dec_cb, radius=self.px(4), style="caption")
        self.button(f"{widget_id}:inc", x + w - btn_w - self.px(2), y + self.px(3), btn_w - self.px(1), h - self.px(6), "+", variant="ghost", on_click=inc_cb, radius=self.px(4), style="caption")
        return outer

    def segmented(
        self,
        base_id: str,
        x: float,
        y: float,
        w: float,
        h: float,
        options: list[tuple[str, str]] | list[tuple[str, str, str]],
        active_key: str,
        on_select: Callable[[str], None] | None = None,
        dot_key: str | None = None,
        dot_color: RGBA | None = None,
    ) -> Rect:
        outer = self.rect(
            x,
            y,
            w,
            h,
            fill=self.t.bg_card,
            radius=self.px(self.t.radius_md),
            border_color=self.t.border_default,
            border_width=self.px(1.0),
        )
        if not options:
            return outer
        pad = self.px(3)
        gap = self.px(3)
        n = len(options)
        iw = (w - pad * 2 - gap * (n - 1)) / n
        ih = h - pad * 2
        ic_sz = self.px(13)

        active_idx = next((i for i, opt in enumerate(options) if opt[0] == active_key), 0)
        slide_idx = self.anim_float(f"seg:{base_id}", float(active_idx), speed=18.0)

        # Draw subtle hover fill on non-active segments behind the sliding pill
        for idx, opt in enumerate(options):
            key = opt[0]
            ix = x + pad + idx * (iw + gap)
            iy = y + pad
            wid = f"{base_id}:{key}"
            hov_t = self.anim_float(f"hov:{wid}", 1.0 if (self.hovered_id == wid and key != active_key) else 0.0, speed=22.0)
            if hov_t > 0.01:
                self.rect(ix, iy, iw, ih, fill=scale_alpha(self.t.bg_control_hover, hov_t * 0.75), radius=self.px(self.t.radius_sm))

        # Single smoothly gliding active pill indicator
        pill_x = x + pad + slide_idx * (iw + gap)
        self.rect(pill_x, y + pad, iw, ih, fill=self.t.bg_control, radius=self.px(self.t.radius_sm))

        for idx, opt in enumerate(options):
            key = opt[0]
            label = opt[1]
            icon_name = opt[2] if len(opt) > 2 else None
            ix = x + pad + idx * (iw + gap)
            iy = y + pad
            wid = f"{base_id}:{key}"
            is_hov = self.hovered_id == wid
            act_w = max(0.0, 1.0 - abs(float(idx) - slide_idx))
            txt_c = lerp_rgba(self.t.text_secondary, self.t.text_primary, max(act_w, 0.85 if is_hov else 0.0))
            fsize = self.font_size("caption")
            ty = iy + (ih - fsize * 0.72) * 0.5
            has_dot = (dot_key is not None and key == dot_key)
            dot_sz = self.px(5.5) if has_dot else 0.0
            dot_gap = self.px(4) if has_dot else 0.0
            if icon_name and not label:
                self.icon(icon_name, ix + iw * 0.5, iy + ih * 0.5, ic_sz + self.px(1), txt_c)
            elif icon_name and label:
                ic_gap = self.px(4)
                max_lbl_w = max(self.px(16), iw - ic_sz - ic_gap - dot_sz - dot_gap - self.px(8))
                tw = min(self.measure_text(label, style="caption"), max_lbl_w)
                total_w = ic_sz + ic_gap + tw + dot_gap + dot_sz
                sx = ix + max(self.px(4), (iw - total_w) * 0.5)
                self.icon(icon_name, sx + ic_sz * 0.5, iy + ih * 0.5, ic_sz, txt_c)
                self.text(sx + ic_sz + ic_gap, ty, label, style="caption", color=txt_c, align="LEFT", max_w=max_lbl_w)
                if has_dot:
                    dx = sx + ic_sz + ic_gap + tw + dot_gap
                    self.rect(dx, iy + (ih - dot_sz) * 0.5, dot_sz, dot_sz, fill=dot_color if dot_color is not None else self.t.warning, radius=dot_sz * 0.5)
            else:
                self.text(ix + iw * 0.5, ty, label, style="caption", color=txt_c, align="CENTER", max_w=iw - self.px(6))
            cb = (lambda k=key: on_select(k)) if on_select is not None else None
            self.hits.append(WidgetHit(widget_id=wid, rect=Rect(ix, iy, iw, ih), kind="segment", on_click=cb))
        return outer

    def progress_bar(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        progress: float,
        fill_color: RGBA | None = None,
        shimmer: bool = False,
    ) -> Rect:
        clamped = max(0.0, min(1.0, float(progress)))
        rad = h * 0.5
        outer = self.rect(x, y, w, h, fill=self.t.bg_control, radius=rad)
        if clamped > 0.005:
            fw = min(w, max(h, w * clamped))
            self.rect(
                x,
                y,
                fw,
                h,
                fill=fill_color if fill_color is not None else self.t.accent_primary,
                radius=rad,
            )
            if shimmer and fw > self.px(16):
                p = (1.0 - (self.anim_phase / 6.2831853)) % 1.0
                sw = min(fw * 0.45, w * 0.28)
                sx = x + (fw - sw) * p
                edge = math.sin(math.pi * p)
                if edge > 0.05:
                    self.rect(sx, y, sw, h, fill=(1.0, 1.0, 1.0, 0.24 * edge), radius=rad)
        return outer

    def stacked_bar(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        segments: list[tuple[float, RGBA]],
    ) -> Rect:
        rad = h * 0.5
        outer = self.rect(x, y, w, h, fill=self.t.bg_control, radius=rad)
        total = sum(max(0.0, float(v)) for v, _c in segments)
        if total <= 0.0:
            return outer
        cur_x = x
        for idx, (val, col) in enumerate(segments):
            if val <= 0.0:
                continue
            sw = (x + w - cur_x) if idx == len(segments) - 1 else (w * (val / total))
            if sw >= 1.5:
                self.rect(cur_x, y, sw, h, fill=col, radius=rad if len(segments) == 1 else self.px(2.0))
                cur_x += sw
        return outer

    @staticmethod
    def _fit_text(font_id: int, text: str, max_w: float) -> str:
        """Truncate ``text`` with '…' so its pixel width never exceeds ``max_w``."""
        if max_w <= 0.0 or not text:
            return text
        tw, _th = blf.dimensions(font_id, text)
        if tw <= max_w:
            return text
        ell = "…"
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            cw, _ch = blf.dimensions(font_id, text[:mid] + ell)
            if cw <= max_w:
                lo = mid
            else:
                hi = mid - 1
        return (text[:lo].rstrip() + ell) if lo > 0 else ell

    def _draw_text_and_icons(self, glyphs: list[IconGlyphCmd], texts: list[TextCmd]) -> None:
        icon_fid = fonts.get_icon_font_id()
        if icon_fid >= 0 and glyphs:
            for ic in glyphs:
                blf.size(icon_fid, int(round(ic.size)))
                blf.color(icon_fid, *ic.color)
                gw, gh = blf.dimensions(icon_fid, ic.glyph)
                blf.position(icon_fid, round(ic.cx - gw * 0.5), round(ic.cy - gh * 0.5), 0)
                blf.draw(icon_fid, ic.glyph)

        for cmd in texts:
            fid = cmd.font_id
            blf.size(fid, int(round(cmd.size)))
            blf.color(fid, *cmd.color)
            txt = self._fit_text(fid, cmd.text, cmd.max_w)
            draw_x = cmd.x
            if cmd.align == "CENTER":
                tw, _th = blf.dimensions(fid, txt)
                draw_x = cmd.x - tw * 0.5
            elif cmd.align == "RIGHT":
                tw, _th = blf.dimensions(fid, txt)
                draw_x = cmd.x - tw
            blf.position(fid, round(draw_x), round(cmd.y), 0)
            blf.draw(fid, txt)

    def flush_text(self) -> None:
        """Render SDF fallback/spinner icons, Material Symbols font glyphs, and styled BLF text."""
        self.icons.draw(line_width=1.3 * self.s)
        self._draw_text_and_icons(self.icon_glyphs, self.texts)

    def flush_overlay_text(self) -> None:
        """Render Layer 2 overlay Material Symbols glyphs and text (popovers, hints)."""
        self._draw_text_and_icons(self.overlay_icon_glyphs, self.overlay_texts)

    def _resolve_button_colors(
        self, variant: str, is_hover: bool, is_press: bool, enabled: bool
    ) -> tuple[RGBA, RGBA, RGBA]:
        no_border = (0.0, 0.0, 0.0, 0.0)
        if not enabled:
            return (self.t.bg_control, self.t.border_default, self.t.text_muted)
        if variant == "primary":
            fill = self.t.accent_primary_hover if (is_hover or is_press) else self.t.accent_primary
            return (fill, no_border, self.t.text_on_accent)
        if variant == "soft":
            fill = self.t.bg_control_hover if is_hover else self.t.accent_soft
            return (fill, self.t.border_focus, self.t.on_accent_soft)
        if variant == "danger":
            return (self.t.danger_bg, self.t.danger, self.t.on_danger_bg)
        if variant == "danger_outline":
            fill = self.t.danger_bg if is_hover else (0.0, 0.0, 0.0, 0.0)
            txt = self.t.on_danger_bg if is_hover else self.t.danger
            return (fill, self.t.danger, txt)
        if variant == "success":
            return (self.t.success_bg, self.t.success, self.t.on_success_bg)
        if variant == "outline":
            fill = self.t.bg_control if is_hover else (0.0, 0.0, 0.0, 0.0)
            return (fill, self.t.border_default, self.t.text_primary)
        if variant == "panel":
            fill = self.t.bg_control if is_hover else self.t.bg_panel
            return (fill, self.t.border_default, self.t.text_primary)
        if variant == "ghost":
            fill = self.t.bg_control if is_hover else (0.0, 0.0, 0.0, 0.0)
            return (fill, no_border, self.t.text_muted if not is_hover else self.t.text_primary)
        if variant == "elevated":
            fill = self.t.bg_control if is_hover else self.t.bg_elevated
            return (fill, self.t.border_default, self.t.text_secondary)
        # default: secondary
        fill = self.t.bg_control_hover if is_hover else self.t.bg_control
        return (fill, no_border, self.t.text_primary)
