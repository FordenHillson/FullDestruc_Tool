"""Pure-Python immediate-style layout & widget builder backed by SDFBatchRenderer + blf."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import blf

from . import fonts
from .icons_vec import VectorIconBatch
from .shader import SDFBatchRenderer
from .theme import RGBA, DesignTokens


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
    kind: str  # "button", "switch", "slider", "hold", "segment"
    on_click: Callable[[], None] | None = None
    on_drag: Callable[[float], None] | None = None
    hold_duration: float = 0.8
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
    ) -> None:
        self.t = tokens
        self.renderer = renderer
        self.s = max(0.75, float(scale))
        self.hovered_id = hovered_id
        self.pressed_id = pressed_id
        self.hold_id = hold_id
        self.hold_progress = hold_progress
        self.anim_values = anim_values if anim_values is not None else {}
        self.anim_phase = anim_phase
        self.anim_targets: dict[str, float] = {}
        self.icons = VectorIconBatch()
        self.icon_glyphs: list[IconGlyphCmd] = []
        self.texts: list[TextCmd] = []
        self.hits: list[WidgetHit] = []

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

    def anim_float(self, key: str, target: float) -> float:
        """Register an animated float target and return its smoothly interpolated value."""
        self.anim_targets[key] = float(target)
        return float(self.anim_values.get(key, target))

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

        fill, border, txt_col = self._resolve_button_colors(variant, is_hover, is_press, enabled)
        bw = self.px(1.0) if border[3] > 0.01 else 0.0
        r = self.rect(x, y, w, h, fill=fill, radius=rad, border_color=border, border_width=bw)

        fsize = self.font_size(style)
        ty = y + (h - fsize * 0.72) * 0.5
        ic_sz = self.px(14)
        ic_col = icon_color if icon_color is not None else txt_col
        right_pad = (ic_sz + self.px(10)) if icon_right else self.px(8)

        if icon_right:
            rc = icon_right_color if icon_right_color is not None else self.t.text_muted
            self.icon(icon_right, x + w - self.px(8) - ic_sz * 0.5, y + h * 0.5, ic_sz * 0.9, rc)

        if icon_name and not label:
            self.icon(icon_name, x + w * 0.5, y + h * 0.5, ic_sz, ic_col)
        elif align == "LEFT":
            tx = x + self.px(10)
            if icon_name:
                self.icon(icon_name, tx + ic_sz * 0.5, y + h * 0.5, ic_sz, ic_col)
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
                self.icon(icon_name, start_x + ic_sz * 0.5, y + h * 0.5, ic_sz, ic_col)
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
    ) -> Rect:
        rad = self.px(self.t.radius_md)
        bg = self.t.danger_bg if enabled else self.t.bg_control
        bd = self.t.danger if enabled else self.t.border_default
        fg = self.t.on_danger_bg if enabled else self.t.text_muted
        r = self.rect(
            x,
            y,
            w,
            h,
            fill=bg,
            radius=rad,
            border_color=bd,
            border_width=self.px(1.0),
        )
        if self.hold_id == widget_id and self.hold_progress > 0.0:
            pw = max(self.px(4), w * min(1.0, self.hold_progress))
            self.rect(
                x,
                y,
                pw,
                h,
                fill=(self.t.danger[0], self.t.danger[1], self.t.danger[2], 0.38),
                radius=rad,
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
                enabled=enabled,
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
        t_anim = self.anim_float(f"sw:{widget_id}", 1.0 if value else 0.0)
        c0, c1 = self.t.bg_control, self.t.accent_primary
        track_col = (
            c0[0] + (c1[0] - c0[0]) * t_anim,
            c0[1] + (c1[1] - c0[1]) * t_anim,
            c0[2] + (c1[2] - c0[2]) * t_anim,
            1.0,
        )
        # Stitch OFF switch has crisp 1px border_default outline; ON switch is borderless sage
        bd_col = self.t.border_default if t_anim < 0.5 else (0.0, 0.0, 0.0, 0.0)
        bd_w = self.px(1.0) if t_anim < 0.5 else 0.0
        self.rect(tx, tty, tw, th, fill=track_col, radius=th * 0.5, border_color=bd_col, border_width=bd_w)

        knob = self.px(13.5)
        kx_off = tx + self.px(2.75)
        kx_on = tx + tw - knob - self.px(2.75)
        kx = kx_off + (kx_on - kx_off) * t_anim
        ky = tty + (th - knob) * 0.5
        knob_col = self.t.text_on_accent if t_anim > 0.5 else self.t.text_secondary
        self.rect(kx, ky, knob, knob, fill=knob_col, radius=knob * 0.5)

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
        lbl_col = self.t.text_primary if value else self.t.text_secondary
        self.text(x, ty, label, style="subhead", color=lbl_col, max_w=max(self.px(20), w - self.px(24)))

        box = self.px(16)
        bx = x + w - box
        by = y + (h - box) * 0.5
        if value:
            self.rect(bx, by, box, box, fill=self.t.accent_primary, radius=self.px(4))
            self.icon("check", bx + box * 0.5, by + box * 0.5, self.px(11), self.t.text_on_accent)
        else:
            self.rect(bx, by, box, box, fill=self.t.bg_panel, radius=self.px(4), border_color=self.t.border_default, border_width=self.px(1.0))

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
    ) -> Rect:
        """Compact interactive number control with Stitch border_default outline & -/+ steppers."""
        is_hov = self.hovered_id == f"{widget_id}:val"
        outer = self.rect(
            x,
            y,
            w,
            h,
            fill=self.t.bg_control if is_hov else self.t.bg_panel,
            radius=self.px(7),
            border_color=self.t.border_focus if is_hov else self.t.border_default,
            border_width=self.px(1.0),
        )
        btn_w = self.px(17)
        ty = y + (h - self.font_size("caption") * 0.72) * 0.5
        self.text(x + self.px(8), ty, label, style="caption", color=self.t.text_muted)
        self.text(x + w - btn_w * 2 - self.px(6), ty, value_text, style="mono", color=self.t.text_primary, align="RIGHT")
        if on_edit is not None:
            self.hits.append(
                WidgetHit(
                    widget_id=f"{widget_id}:val",
                    rect=Rect(x, y, max(1.0, w - btn_w * 2 - self.px(2)), h),
                    kind="button",
                    on_click=on_edit,
                )
            )
        self.button(f"{widget_id}:dec", x + w - btn_w * 2 - self.px(2), y + self.px(3), btn_w - self.px(1), h - self.px(6), "-", variant="ghost", on_click=on_dec, radius=self.px(4), style="caption")
        self.button(f"{widget_id}:inc", x + w - btn_w - self.px(2), y + self.px(3), btn_w - self.px(1), h - self.px(6), "+", variant="ghost", on_click=on_inc, radius=self.px(4), style="caption")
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
        for idx, opt in enumerate(options):
            key = opt[0]
            label = opt[1]
            icon_name = opt[2] if len(opt) > 2 else None
            ix = x + pad + idx * (iw + gap)
            iy = y + pad
            wid = f"{base_id}:{key}"
            is_act = key == active_key
            is_hov = self.hovered_id == wid
            fill = self.t.bg_control if is_act else (self.t.bg_control_hover if is_hov else (0.0, 0.0, 0.0, 0.0))
            txt_c = self.t.text_primary if (is_act or is_hov) else self.t.text_secondary
            if fill[3] > 0.01:
                self.rect(ix, iy, iw, ih, fill=fill, radius=self.px(self.t.radius_sm))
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
    ) -> Rect:
        clamped = max(0.0, min(1.0, float(progress)))
        rad = h * 0.5
        outer = self.rect(x, y, w, h, fill=self.t.bg_control, radius=rad)
        if clamped > 0.005:
            fw = max(h, w * clamped)
            self.rect(
                x,
                y,
                min(w, fw),
                h,
                fill=fill_color if fill_color is not None else self.t.accent_primary,
                radius=rad,
            )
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

    def flush_text(self) -> None:
        """Render SDF fallback/spinner icons, Material Symbols font glyphs, and styled BLF text."""
        self.icons.draw(line_width=1.3 * self.s)

        icon_fid = fonts.get_icon_font_id()
        if icon_fid >= 0 and self.icon_glyphs:
            for ic in self.icon_glyphs:
                blf.size(icon_fid, int(round(ic.size)))
                blf.color(icon_fid, *ic.color)
                gw, gh = blf.dimensions(icon_fid, ic.glyph)
                blf.position(icon_fid, round(ic.cx - gw * 0.5), round(ic.cy - gh * 0.5), 0)
                blf.draw(icon_fid, ic.glyph)

        for cmd in self.texts:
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
