"""Tier B Isolated GPU N-Panel POC ('FDT UI POC' tab) driven by ``design_tokens.json``.

Mirrors FullDestruc_Tool's real 8-tool N-Panel without modifying ``panel_n.py``.
"""

from __future__ import annotations

import logging
from pathlib import Path
import re
from typing import Callable

import bpy

from ..core import apple_bite
from . import gpu_batch_view
from .gpu_ui import GPUNPanelHost, Rect, UIBuilder, WidgetHit, get_active_host
from .gpu_ui.widgets import lerp_rgba, scale_alpha

_LOG = logging.getLogger(__name__)

_TAB_CATEGORY = "FDT UI POC"
_VERSION_DATE = "2026-12-27"
_SCALE_PRESETS: tuple[tuple[float, str], ...] = (
    (0.85, "85%"),
    (1.00, "100%"),
    (1.15, "115%"),
    (1.25, "125%"),
)
_CACHED_VERSION: str | None = None


def _get_addon_version() -> str:
    global _CACHED_VERSION
    if _CACHED_VERSION is not None:
        return _CACHED_VERSION
    manifest = Path(__file__).resolve().parents[1] / "blender_manifest.toml"
    ver = "0.2.0"
    if manifest.is_file():
        try:
            m = re.search(r'^version\s*=\s*"([^"]+)"', manifest.read_text(encoding="utf-8"), re.MULTILINE)
            if m:
                ver = m.group(1).strip()
        except OSError:
            pass
    _CACHED_VERSION = ver
    return ver

_TOOLS: tuple[tuple[str, str, str], ...] = (
    ("APPLE_BITE", "apple_bite", "Apple Bite"),
    ("FRACTURE", "fracture", "Fracture"),
    ("DAMAGE", "damage", "Concrete Damage"),
    ("BRICK", "brick", "Brick Generator"),
    ("REBAR", "rebar", "Concrete Rebars"),
    ("NAMING", "naming", "Naming & Validate"),
    ("CLEANUP", "cleanup", "Cleanup"),
    ("BATCH", "batch", "Batch"),
)

_HOST: GPUNPanelHost | None = None
_ROUTER_BOOT_PENDING = False
_LAST_STATUS = "Ready — GPU SDF N-Panel active"


def _set_status(msg: str) -> None:
    global _LAST_STATUS
    _LAST_STATUS = msg


def _safe_op(op_path: str, label: str, **kwargs) -> Callable[[], None]:
    """Build a Poka-Yoke operator callback that checks ``poll()`` before calling."""

    def _run() -> None:
        cat, name = op_path.split(".", 1)
        op_cat = getattr(bpy.ops, cat, None)
        op_fn = getattr(op_cat, name, None) if op_cat is not None else None
        if op_fn is None:
            _set_status(f"Missing op: {op_path}")
            return
        if not op_fn.poll():
            _set_status(f"Blocked by poll(): {label}")
            return
        try:
            op_fn("INVOKE_DEFAULT", **kwargs) if kwargs else op_fn("INVOKE_DEFAULT")
            _set_status(f"Ran: {label}")
        except RuntimeError as exc:
            _LOG.warning("Operator %s failed: %s", op_path, exc)
            _set_status(f"Error: {exc}")

    return _run


def _op_poll(op_path: str) -> bool:
    cat, name = op_path.split(".", 1)
    op_cat = getattr(bpy.ops, cat, None)
    op_fn = getattr(op_cat, name, None) if op_cat is not None else None
    if op_fn is None:
        return False
    return bool(op_fn.poll())


def _deferred_boot_router() -> float | None:
    global _ROUTER_BOOT_PENDING
    _ROUTER_BOOT_PENDING = False
    host = get_active_host()
    if host is not None and not host.modal_running:
        try:
            bpy.ops.fdt.gpu_ui_router("INVOKE_DEFAULT")
        except RuntimeError as exc:
            _LOG.warning("Could not start GPU UI router: %s", exc)
    return None


def _ensure_router_running() -> None:
    global _ROUTER_BOOT_PENDING
    host = get_active_host()
    if host is not None and not host.modal_running and not _ROUTER_BOOT_PENDING:
        _ROUTER_BOOT_PENDING = True
        bpy.app.timers.register(_deferred_boot_router, first_interval=0.0)


def _draw_poc_layout(
    ui: UIBuilder, context: bpy.types.Context, origin_x: float, w: float, top_edge_y: float, scroll_y: float
) -> float:
    """Build the 8-tool FullDestruc GPU N-Panel layout (top-down from top_edge_y)."""
    t = ui.t
    pad = ui.px(8)
    gap = ui.px(8)
    rail_w = ui.px(48)

    scene = context.scene
    settings = getattr(scene, "fdt_settings", None)
    active_tool = str(getattr(settings, "ui_active_tool", "APPLE_BITE")) if settings else "APPLE_BITE"
    tool_title = next((title for tid, _c, title in _TOOLS if tid == active_tool), "Apple Bite")

    top_y = top_edge_y - pad + scroll_y

    # --- Left 8-Tool Icon Rail (matches Stitch 48px rail + clean 1px hairline divider) ---
    rail_x = origin_x + ui.px(4)
    btn_sz = ui.px(32)
    rail_gap = ui.px(6)
    rail_pad = ui.px(6)
    rail_h = rail_pad * 2 + len(_TOOLS) * btn_sz + (len(_TOOLS) - 1) * rail_gap

    cy = top_y - rail_pad
    for tid, icon_name, _title in _TOOLS:
        cy -= btn_sz
        is_act = tid == active_tool

        def _pick(target_id: str = tid) -> None:
            if settings is not None:
                settings.ui_active_tool = target_id
            _set_status(f"Tool: {target_id}")

        ui.button(
            f"rail:{tid}",
            rail_x + (rail_w - btn_sz) * 0.5,
            cy,
            btn_sz,
            btn_sz,
            "",
            variant="primary" if is_act else "ghost",
            on_click=_pick,
            radius=ui.px(8),
            icon_name=icon_name,
            icon_color=t.text_on_accent if is_act else t.text_muted,
        )
        cy -= rail_gap

    # --- Right Content Column ---
    cx = rail_x + rail_w + ui.px(10)
    cw = max(ui.px(120), (origin_x + w) - cx - pad)
    y = top_y

    # Header bar: Title (headline-md 18px) + Top-Right Settings Gear trigger [⚙] + bottom outline divider
    hdr_h = ui.px(30)
    y -= hdr_h
    ui.text(cx, y + ui.px(7), tool_title, style="title_1", color=t.text_primary)

    host = get_active_host()
    gear_sz = ui.px(26)
    gear_open = ui.open_dropdown_id == "hdr:settings"
    trig_rect = ui.button(
        "hdr:settings",
        cx + cw - gear_sz,
        y + ui.px(2),
        gear_sz,
        gear_sz,
        "",
        variant="soft" if gear_open else "ghost",
        on_click=lambda: ui.toggle_dropdown("hdr:settings"),
        radius=ui.px(6),
        icon_name="settings",
        icon_color=t.accent_primary if gear_open else t.text_secondary,
    )
    if gear_open:
        _draw_settings_popover(ui, host, trig_rect)

    y -= ui.px(8)
    ui.rect(cx, y, cw, ui.px(1), fill=t.border_default)
    y -= ui.px(10)

    # Dispatch active tool view (matching real addon/ui/panel_*.py controls)
    if active_tool == "APPLE_BITE":
        y = _draw_apple_bite(ui, context, settings, cx, y, cw)
    elif active_tool == "DAMAGE":
        y = _draw_damage(ui, context, cx, y, cw)
    elif active_tool == "REBAR":
        y = _draw_rebar(ui, context, cx, y, cw)
    elif active_tool == "FRACTURE":
        y = _draw_fracture(ui, context, cx, y, cw)
    elif active_tool == "BRICK":
        y = _draw_brick(ui, context, cx, y, cw)
    elif active_tool == "NAMING":
        y = _draw_naming(ui, context, cx, y, cw)
    elif active_tool == "CLEANUP":
        y = _draw_cleanup(ui, context, cx, y, cw)
    else:
        y = _draw_batch(ui, context, cx, y, cw)

    # Clean vertical hairline divider between Left Tool Rail and Right Content Column (Stitch border-outline)
    used_h = max(rail_h, top_y - y) + pad * 2
    ui.rect(rail_x + rail_w + ui.px(2), top_edge_y - used_h + pad, ui.px(1), used_h - pad * 2, fill=t.border_default)
    return used_h


def _draw_settings_popover(ui: UIBuilder, host: GPUNPanelHost | None, trig: Rect) -> None:
    """Render Option A Floating Settings Popover on Layer 2 overlay (Theme, UI Scale, Version Strip)."""
    t = ui.t
    pop_t = ui.anim_float("dd:hdr:settings", 1.0, speed=22.0)
    px0, _py0, px1, _py1 = ui.panel_bounds
    pad = ui.px(12)
    mw = min(ui.px(224), max(ui.px(176), (px1 - px0) - ui.px(16)))
    mh = ui.px(164)
    mx = max(px0 + ui.px(8), min(px1 - mw - ui.px(8), trig.x + trig.w - mw))
    my = trig.y - ui.px(4) - mh + (1.0 - pop_t) * ui.px(6)

    # Clicking the gear trigger while open closes the popover cleanly
    ui.overlay_hits.append(
        WidgetHit(widget_id="hdr:settings:close", rect=trig, kind="button", on_click=ui.close_dropdown)
    )
    ui.overlay_rect(
        mx,
        my,
        mw,
        mh,
        fill=scale_alpha(t.bg_card, max(0.25, pop_t)),
        radius=ui.px(10),
        border_color=scale_alpha(t.border_default, max(0.25, pop_t)),
        border_width=ui.px(1.0),
    )

    ix = mx + pad
    iw = mw - pad * 2
    cy = my + mh - pad

    # --- Section 1: Theme (Dark / Light) ---
    cy -= ui.px(14)
    ui.overlay_text(ix, cy + ui.px(1), "Theme", style="caption", color=t.text_secondary)

    seg_h = ui.px(28)
    cy -= ui.px(6) + seg_h
    cur_theme = host.theme_mode if host is not None else t.theme_mode
    theme_opts: tuple[tuple[str, str, str], ...] = (
        ("dark", "Dark", "dark_mode"),
        ("light", "Light", "light_mode"),
    )
    theme_idx = 0 if cur_theme == "dark" else 1
    t_slide = ui.anim_float("seg:hdr:theme", float(theme_idx), speed=18.0)

    ui.overlay_rect(ix, cy, iw, seg_h, fill=t.bg_panel, radius=ui.px(7), border_color=t.border_default, border_width=ui.px(1.0))
    sp = ui.px(3)
    sg = ui.px(3)
    sw = (iw - sp * 2 - sg) * 0.5
    sh = seg_h - sp * 2
    ui.overlay_rect(ix + sp + t_slide * (sw + sg), cy + sp, sw, sh, fill=t.bg_control, radius=ui.px(5))

    ic_sz = ui.px(13)
    fsize = ui.font_size("caption")
    for idx, (k, lbl, ic_n) in enumerate(theme_opts):
        bx = ix + sp + idx * (sw + sg)
        wid = f"hdr:theme:{k}"
        is_hov = ui.hovered_id == wid
        act_w = max(0.0, 1.0 - abs(float(idx) - t_slide))
        col = lerp_rgba(t.text_secondary, t.text_primary, max(act_w, 0.85 if is_hov else 0.0))
        tw = ui.measure_text(lbl, "caption")
        tot = ic_sz + ui.px(4) + tw
        sx = bx + max(ui.px(4), (sw - tot) * 0.5)
        ui.overlay_icon(ic_n, sx + ic_sz * 0.5, cy + seg_h * 0.5, ic_sz, col)
        ui.overlay_text(sx + ic_sz + ui.px(4), cy + sp + (sh - fsize * 0.72) * 0.5, lbl, style="caption", color=col)

        def _set_t(mode: str = k) -> None:
            if host is not None:
                host.set_theme_mode(mode)
            _set_status(f"Theme: {mode.title()}")

        ui.overlay_hits.append(WidgetHit(widget_id=wid, rect=Rect(bx, cy + sp, sw, sh), kind="segment", on_click=_set_t))

    # --- Section 2: UI Scale (85% / 100% / 115% / 125% + Reset) ---
    cy -= ui.px(10) + ui.px(14)
    cur_scale = host.user_scale if host is not None else 1.0
    scale_flash = ui.pulse("hdr:scale")
    ui.overlay_text(ix, cy + ui.px(1), "UI Scale", style="caption", color=t.text_secondary)
    pct_txt = f"{int(round(cur_scale * 100))}%"
    pct_col = lerp_rgba(t.text_primary, t.accent_primary, scale_flash)
    ui.overlay_text(ix + iw, cy + ui.px(1), pct_txt, style="mono", color=pct_col, align="RIGHT")

    if abs(cur_scale - 1.0) > 0.01:
        rst_w = ui.measure_text("Reset", "caption") + ui.px(8)
        pct_w = ui.measure_text(pct_txt, "mono")
        rst_x = ix + iw - pct_w - rst_w - ui.px(4)
        rst_hov = ui.hovered_id == "hdr:scale:reset"
        ui.overlay_text(rst_x + rst_w * 0.5, cy + ui.px(1), "Reset", style="caption", color=t.accent_primary if rst_hov else t.text_muted, align="CENTER")

        def _reset_scale() -> None:
            if host is not None:
                host.set_user_scale(1.0)
            _set_status("UI Scale: 100%")

        ui.overlay_hits.append(WidgetHit(widget_id="hdr:scale:reset", rect=Rect(rst_x, cy - ui.px(2), rst_w, ui.px(18)), kind="button", on_click=_reset_scale))

    cy -= ui.px(6) + seg_h
    scale_idx = min(range(len(_SCALE_PRESETS)), key=lambda i: abs(_SCALE_PRESETS[i][0] - cur_scale))
    s_slide = ui.anim_float("seg:hdr:scale", float(scale_idx), speed=18.0)
    ui.overlay_rect(ix, cy, iw, seg_h, fill=t.bg_panel, radius=ui.px(7), border_color=t.border_default, border_width=ui.px(1.0))
    n_sc = len(_SCALE_PRESETS)
    sc_w = (iw - sp * 2 - sg * (n_sc - 1)) / n_sc
    ui.overlay_rect(ix + sp + s_slide * (sc_w + sg), cy + sp, sc_w, sh, fill=t.bg_control, radius=ui.px(5))

    for idx, (sc_val, sc_lbl) in enumerate(_SCALE_PRESETS):
        bx = ix + sp + idx * (sc_w + sg)
        wid = f"hdr:scale:{sc_val:.2f}"
        is_hov = ui.hovered_id == wid
        act_w = max(0.0, 1.0 - abs(float(idx) - s_slide))
        col = lerp_rgba(t.text_secondary, t.text_primary, max(act_w, 0.85 if is_hov else 0.0))
        ui.overlay_text(bx + sc_w * 0.5, cy + sp + (sh - fsize * 0.72) * 0.5, sc_lbl, style="caption", color=col, align="CENTER")

        def _set_sc(val: float = sc_val, lbl_s: str = sc_lbl) -> None:
            if host is not None:
                host.set_user_scale(val)
            _set_status(f"UI Scale: {lbl_s}")

        ui.overlay_hits.append(WidgetHit(widget_id=wid, rect=Rect(bx, cy + sp, sc_w, sh), kind="segment", on_click=_set_sc))

    # --- Hairline Divider + Version Strip Footer ---
    cy -= ui.px(10)
    ui.overlay_rect(ix, cy, iw, ui.px(1), fill=t.border_default)

    ver_txt = f"v{_get_addon_version()}"
    pill_h = ui.px(20)
    cy -= ui.px(8) + pill_h
    pill_w = ui.measure_text(ver_txt, "mono") + ui.px(14)
    ui.overlay_rect(ix, cy, pill_w, pill_h, fill=t.accent_soft, radius=pill_h * 0.5, border_color=t.border_focus, border_width=ui.px(1.0))
    ui.overlay_text(ix + pill_w * 0.5, cy + (pill_h - ui.font_size("mono") * 0.72) * 0.5, ver_txt, style="mono", color=t.on_accent_soft, align="CENTER")
    ui.overlay_text(ix + iw, cy + (pill_h - ui.font_size("mono") * 0.72) * 0.5, _VERSION_DATE, style="mono", color=t.text_muted, align="RIGHT")


def _draw_card_bg(ui: UIBuilder, x: float, bottom_y: float, w: float, h: float) -> None:
    ui.rect(
        x,
        bottom_y,
        w,
        h,
        fill=ui.t.bg_card,
        radius=ui.px(10),
        border_color=ui.t.border_subtle,
        border_width=ui.px(1),
    )


def _draw_apple_bite(ui: UIBuilder, context: bpy.types.Context, settings, cx: float, y: float, cw: float) -> float:
    t = ui.t
    p = ui.px(10)
    g = ui.px(7)
    iw = cw - p * 2
    ix = cx + p

    info = apple_bite.get_selection_entry_info(context) if hasattr(apple_bite, "get_selection_entry_info") else None
    active_obj = context.active_object
    obj_name = active_obj.name if active_obj is not None else "No Mesh"
    has_mesh = active_obj is not None and active_obj.type == "MESH"
    mat = getattr(settings, "cut_material", None) if settings is not None else None
    mat_label = mat.name if mat is not None else "Material (unset)"

    card_h = ui.px(146)
    card_y = y - card_h
    _draw_card_bg(ui, cx, card_y, cw, card_h)

    cy = y - p - ui.px(14)
    status_txt = f"Ready · {obj_name}" if has_mesh else "Select a Mesh object"
    ui.text(ix, cy, status_txt, style="body", color=t.success if has_mesh else t.text_muted)

    cy -= g + ui.px(34)
    ui.button(
        "ab:start",
        ix,
        cy,
        iw,
        ui.px(34),
        "Start Cut" if has_mesh else "Select Mesh",
        variant="primary",
        on_click=_safe_op("fdt.applebite_smart_start", "Start Cut"),
        radius=ui.px(8),
        enabled=has_mesh and _op_poll("fdt.applebite_smart_start"),
        style="headline",
    )

    cy -= g + ui.px(28)
    mat_bg = t.danger_bg if mat is None else t.bg_elevated
    mat_bd = t.danger if mat is None else t.border_subtle
    mat_tc = t.danger if mat is None else t.text_secondary
    ui.rect(ix, cy, iw - ui.px(44), ui.px(28), fill=mat_bg, radius=ui.px(7), border_color=mat_bd, border_width=ui.px(1))
    ui.text(ix + ui.px(8), cy + ui.px(8), mat_label, style="caption", color=mat_tc)
    ui.button(
        "ab:pick_mat",
        ix + iw - ui.px(40),
        cy,
        ui.px(40),
        ui.px(28),
        "Pick",
        variant="danger" if mat is None else "secondary",
        on_click=_safe_op("fdt.pick_surface_material", "Pick Material"),
        radius=ui.px(7),
        style="caption",
    )

    cy -= g + ui.px(28)
    ui.button(
        "ab:fill_cap",
        ix,
        cy,
        iw,
        ui.px(28),
        "Fill Cap",
        variant="secondary",
        on_click=_safe_op("fdt.applebite_fill_cut_caps", "Fill Cap"),
        enabled=has_mesh and _op_poll("fdt.applebite_fill_cut_caps"),
    )
    return card_y


def _draw_damage(ui: UIBuilder, context: bpy.types.Context, cx: float, y: float, cw: float) -> float:
    dmg = getattr(context.scene, "fdt_damage", None)
    p = ui.px(10)
    g = ui.px(7)
    iw = cw - p * 2
    ix = cx + p

    card_h = ui.px(214)
    card_y = y - card_h
    _draw_card_bg(ui, cx, card_y, cw, card_h)
    cy = y - p

    cy -= ui.px(32)
    ui.button(
        "dmg:add",
        ix,
        cy,
        iw,
        ui.px(32),
        "Add Concrete Damage",
        variant="primary",
        on_click=_safe_op("fdt.damage_add", "Add Concrete Damage"),
        enabled=_op_poll("fdt.damage_add"),
        style="headline",
    )

    cy -= g + ui.px(26)
    cur_preset = str(getattr(dmg, "preset", "MEDIUM")) if dmg is not None else "MEDIUM"

    def _pick_preset(key: str) -> None:
        if _op_poll("fdt.damage_apply_preset"):
            bpy.ops.fdt.damage_apply_preset(preset=key)
            _set_status(f"Damage preset: {key}")

    ui.segmented(
        "dmg:preset",
        ix,
        cy,
        iw,
        ui.px(26),
        [("LIGHT", "Light"), ("MEDIUM", "Medium"), ("HEAVY", "Heavy")],
        cur_preset,
        on_select=_pick_preset,
    )

    cy -= g + ui.px(34)
    depth_mm = float(getattr(dmg, "corner_depth_mm", 45.0)) if dmg is not None else 45.0

    def _set_depth(norm: float) -> None:
        if dmg is not None:
            dmg.corner_depth_mm = round(norm * 120.0, 1)

    ui.slider("dmg:corner", ix, cy, iw, ui.px(34), "Corner Break", f"{depth_mm:.0f} mm", depth_mm / 120.0, _set_depth)

    cy -= g + ui.px(24)
    keep_bk = bool(getattr(dmg, "keep_original_backup", True)) if dmg is not None else True

    def _toggle_bk() -> None:
        if dmg is not None:
            dmg.keep_original_backup = not dmg.keep_original_backup

    ui.switch_row("dmg:backup", ix, cy, iw, ui.px(24), "Keep Original Backup", keep_bk, _toggle_bk)

    cy -= g + ui.px(28)
    ui.button(
        "dmg:stamp",
        ix,
        cy,
        iw,
        ui.px(28),
        "Click-to-Stamp",
        variant="secondary",
        on_click=_safe_op("fdt.damage_stamp_modal", "Click-to-Stamp"),
        enabled=_op_poll("fdt.damage_stamp_modal"),
    )

    cy -= g + ui.px(30)
    ui.button(
        "dmg:bake",
        ix,
        cy,
        iw,
        ui.px(30),
        "Bake Damage",
        variant="soft",
        on_click=_safe_op("fdt.damage_bake", "Bake Damage"),
        radius=ui.px(999),
        enabled=_op_poll("fdt.damage_bake"),
    )
    return card_y


def _draw_rebar(ui: UIBuilder, context: bpy.types.Context, cx: float, y: float, cw: float) -> float:
    rb = getattr(context.scene, "fdt_rebar_settings", None)
    p = ui.px(10)
    g = ui.px(7)
    iw = cw - p * 2
    ix = cx + p

    card_h = ui.px(196)
    card_y = y - card_h
    _draw_card_bg(ui, cx, card_y, cw, card_h)
    cy = y - p

    cy -= ui.px(26)
    cur_dens = str(getattr(rb, "density_preset", "SPARSE")) if rb is not None else "SPARSE"

    def _set_dens(k: str) -> None:
        if rb is not None:
            rb.density_preset = k

    ui.segmented(
        "rb:dens",
        ix,
        cy,
        iw,
        ui.px(26),
        [("SPARSE", "Sparse"), ("MEDIUM", "Medium"), ("DENSE", "Dense")],
        cur_dens,
        on_select=_set_dens,
    )

    cy -= g + ui.px(34)
    bend_mm = float(getattr(rb, "bending_strength", 160.0)) if rb is not None else 160.0

    def _set_bend(norm: float) -> None:
        if rb is not None:
            rb.bending_strength = round(norm * 320.0, 1)

    ui.slider("rb:bend", ix, cy, iw, ui.px(34), "Bend Amount", f"{bend_mm:.0f} mm", bend_mm / 320.0, _set_bend)

    cy -= g + ui.px(24)
    deb_on = bool(getattr(rb, "enable_debris", False)) if rb is not None else False

    def _toggle_deb() -> None:
        if rb is not None:
            rb.enable_debris = not rb.enable_debris

    ui.switch_row("rb:debris", ix, cy, iw, ui.px(24), "Concrete Debris", deb_on, _toggle_deb)

    cy -= g + ui.px(32)
    ui.button(
        "rb:create",
        ix,
        cy,
        iw,
        ui.px(32),
        "+ Create Rebar",
        variant="primary",
        on_click=_safe_op("fdt.rebar_create", "Create Rebar"),
        radius=ui.px(999),
        enabled=_op_poll("fdt.rebar_create"),
        style="headline",
    )

    cy -= g + ui.px(28)
    ui.button(
        "rb:bake",
        ix,
        cy,
        iw,
        ui.px(28),
        "Bake Rebar",
        variant="secondary",
        on_click=_safe_op("fdt.rebar_bake", "Bake Rebar"),
        enabled=_op_poll("fdt.rebar_bake"),
    )
    return card_y


def _draw_fracture(ui: UIBuilder, context: bpy.types.Context, cx: float, y: float, cw: float) -> float:
    return _draw_action_stack(
        ui,
        cx,
        y,
        cw,
        [
            ("fr:gen", "Step 1: Generate Cutters", "fdt.fracture_generate", "primary"),
            ("fr:app", "Step 2: Apply Cutters & UVs", "fdt.fracture_apply", "secondary"),
            ("fr:can", "Cancel Fracture", "fdt.fracture_cancel", "danger"),
        ],
    )


def _draw_brick(ui: UIBuilder, context: bpy.types.Context, cx: float, y: float, cw: float) -> float:
    return _draw_action_stack(
        ui,
        cx,
        y,
        cw,
        [
            ("bk:create", "Create Brick", "fdt.brick_create", "primary"),
            ("bk:path", "Draw Brick Path", "fdt.brick_draw_path", "secondary"),
            ("bk:faces", "Add by Selected Faces", "fdt.brick_from_faces", "secondary"),
            ("bk:repair", "Append New Node / Repair", "fdt.brick_repair", "elevated"),
        ],
    )


def _draw_naming(ui: UIBuilder, context: bpy.types.Context, cx: float, y: float, cw: float) -> float:
    return _draw_action_stack(
        ui,
        cx,
        y,
        cw,
        [
            ("nm:val", "Validate Name", "fdt.validate_name", "primary"),
            ("nm:merge", "Merge Same Condition", "fdt.merge_same_condition", "secondary"),
            ("nm:ref", "Refresh Type View", "fdt.type_view_refresh", "elevated"),
        ],
    )


def _draw_cleanup(ui: UIBuilder, context: bpy.types.Context, cx: float, y: float, cw: float) -> float:
    return _draw_action_stack(
        ui,
        cx,
        y,
        cw,
        [
            ("cl:run", "Run Cleanup Checklist", "fdt.cleanup_checklist", "primary"),
            ("cl:tex", "Relink Missing Textures", "fdt.find_texture", "secondary"),
            ("cl:fix", "Fix Broken Mat Slots", "fdt.fix_material_slots", "elevated"),
        ],
    )


def _draw_batch(ui: UIBuilder, context: bpy.types.Context, cx: float, y: float, cw: float) -> float:
    return gpu_batch_view.draw_batch_gpu(ui, context, cx, y, cw, _safe_op, _op_poll, _set_status)


def _draw_action_stack(
    ui: UIBuilder, cx: float, y: float, cw: float, items: list[tuple[str, str, str, str]]
) -> float:
    p = ui.px(10)
    g = ui.px(7)
    btn_h = ui.px(30)
    iw = cw - p * 2
    ix = cx + p
    card_h = p * 2 + len(items) * btn_h + max(0, len(items) - 1) * g
    card_y = y - card_h
    _draw_card_bg(ui, cx, card_y, cw, card_h)
    cy = y - p
    for wid, lbl, op_path, variant in items:
        cy -= btn_h
        ui.button(
            wid,
            ix,
            cy,
            iw,
            btn_h,
            lbl,
            variant=variant,
            on_click=_safe_op(op_path, lbl),
            enabled=_op_poll(op_path),
            style="headline" if variant == "primary" else "subhead",
        )
        cy -= g
    return card_y


class FDT_PT_gpu_ui_poc(bpy.types.Panel):
    """Dummy host Panel that registers the isolated 'FDT UI POC' N-Panel tab."""

    bl_label = "FDT UI POC"
    bl_idname = "FDT_PT_gpu_ui_poc"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = _TAB_CATEGORY
    bl_options = {"HIDE_HEADER"}

    def draw(self, context: bpy.types.Context) -> None:
        # Side-effect-free: only schedules modal router boot if not yet running.
        _ensure_router_running()
        # Match native Panel height to our GPU content height so Blender's
        # region_overlap left-edge resize handle spans the ENTIRE panel edge.
        host = get_active_host()
        ui_scale = float(getattr(context.preferences.system, "ui_scale", 1.0))
        target_h = host._content_h if (host is not None and host._content_h > 40.0) else (480.0 * ui_scale)
        unit_px = max(1.0, 20.0 * ui_scale)
        spacer = self.layout.column()
        spacer.scale_y = max(1.0, (target_h - 16.0 * ui_scale) / unit_px)
        spacer.label(text="")


CLASSES = (FDT_PT_gpu_ui_poc,)


def register() -> None:
    global _HOST
    from .gpu_ui import host as gpu_host_mod

    gpu_host_mod.register()
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    _HOST = GPUNPanelHost(category=_TAB_CATEGORY, build_fn=_draw_poc_layout, accent_mode="sage")
    _HOST.start()


def unregister() -> None:
    global _HOST
    from .gpu_ui import host as gpu_host_mod

    if _HOST is not None:
        _HOST.stop()
        _HOST = None
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    gpu_host_mod.unregister()
