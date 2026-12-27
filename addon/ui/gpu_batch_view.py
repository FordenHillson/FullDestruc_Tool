"""Batch Pipeline GPU N-Panel view matched 1:1 to Stitch project 5444072172022059116.

Features full-width icon-only Scope bar, readout line, clickable Preflight banner,
icon-prefixed Sub-Tabs, individual rounded cards per S1-S9 step with real inline controls,
3-card Prep & DB with checkboxes + Game MAT card + proportional bar, Results KPI pills +
per-object cards, and Running Progress.
"""

from __future__ import annotations

import json
import logging
import math
from typing import Callable

import bpy

from ..core import batch_presets, batch_registry, batch_size_grade
from . import batch_size_overlay
from .gpu_ui import Rect, UIBuilder, WidgetHit
from .gpu_ui.widgets import lerp_rgba, scale_alpha

_LOG = logging.getLogger(__name__)
_SUB_TAB = "PIPELINE"  # "PIPELINE" | "PREP" | "RESULTS"

# (prop_attr, show_prop, code, label, vector_icon_name)
_STEP_SPECS: tuple[tuple[str, str, str, str, str], ...] = (
    ("clean_scene", "show_step_clean_scene", "S1", "Validate & Backup", "shield"),
    ("fix_name", "show_step_rename", "S2", "Rename", "pen"),
    ("fix_geometry", "show_step_geometry", "S3", "Fix Geometry", "wrench"),
    ("gen_convex", "show_step_convex", "S4", "Generate Convex", "cube"),
    ("lod", "show_step_lod", "S5", "Generate LOD", "batch"),
    ("mesh_cleanup", "show_step_mesh_cleanup", "S6", "Mesh Cleanup", "cleanup_step"),
    ("bake_mlod", "show_step_bake", "S7", "Bake MLOD", "texture"),
    ("export", "show_step_export", "S8", "Export", "export"),
    ("meta_file", "show_step_meta", "S9", "Meta Inspector", "fact_check"),
)

_AUTO_UPDATE_LABELS: dict[str, str] = {
    "OFF": "Off",
    "STARTUP": "Startup",
    "3H": "Every 3h",
    "1D": "Daily",
}

_SCOPE_LABELS: dict[str, str] = {
    "SELECTED": "Selected",
    "ACTIVE_COLLECTION": "Collection",
    "SCENE": "Scene",
}

_BAKE_RES_PRESETS: tuple[int, ...] = (256, 512, 1024, 2048, 4096)


def set_batch_sub_tab(tab: str) -> None:
    global _SUB_TAB
    if tab in {"PIPELINE", "PREP", "RESULTS"}:
        _SUB_TAB = tab


def get_batch_sub_tab() -> str:
    return _SUB_TAB


def _scope_target_count(context: bpy.types.Context, scope: str) -> int:
    sc = str(scope or "SELECTED").upper()
    if sc == "SELECTED":
        return sum(1 for o in (getattr(context, "selected_objects", None) or ()) if o.type == "MESH")
    if sc in {"ACTIVE_COLLECTION", "COLLECTION"}:
        col = getattr(context, "collection", None)
        return sum(1 for o in col.all_objects if o.type == "MESH") if col is not None else 0
    return sum(1 for o in context.scene.objects if o.type == "MESH")


def _enabled_step_count(props) -> int:
    return sum(1 for attr, _s, _c, _l, _i in _STEP_SPECS if bool(getattr(getattr(props, attr, None), "enabled", False)))


def _card(ui: UIBuilder, x: float, bottom_y: float, w: float, h: float, outlined: bool = False) -> None:
    ui.rect(
        x,
        bottom_y,
        w,
        h,
        fill=ui.t.bg_card,
        radius=ui.px(12),
        border_color=ui.t.border_default if outlined else (0.0, 0.0, 0.0, 0.0),
        border_width=ui.px(1) if outlined else 0.0,
    )


def _split_gamemat_label(raw: str) -> tuple[str, str]:
    """Split ``Name_GUID`` or ``Name · GUID`` into display name and short GUID."""
    s = raw.strip()
    if not s:
        return ("", "")
    if " · " in s:
        a, b = s.split(" · ", 1)
        return (a.strip(), b.strip()[:8])
    if "_" in s:
        head, tail = s.rsplit("_", 1)
        if len(tail) >= 6 and all(ch in "0123456789abcdefABCDEF" for ch in tail[:6]):
            return (head, tail[:8].upper())
    return (s, "")


def draw_batch_gpu(
    ui: UIBuilder,
    context: bpy.types.Context,
    cx: float,
    y: float,
    cw: float,
    safe_op: Callable[..., Callable[[], None]],
    op_poll: Callable[[str], bool],
    set_status: Callable[[str], None],
) -> float:
    """Render the Stitch-matched Batch Pipeline view inside the GPU N-Panel."""
    props = getattr(context.scene, "fdt_batch", None)
    if props is None:
        ui.text(cx, y - ui.px(16), "Batch settings not registered", style="body", color=ui.t.danger)
        return y - ui.px(24)

    gap = ui.px(10)
    y = _draw_sticky_run_header(ui, context, props, cx, y, cw, safe_op, op_poll, set_status)
    y -= gap

    if props.is_running:
        return _draw_running_steps_list(ui, props, cx, y, cw)

    # 3 Icon-Prefixed Sub-Tabs matching Stitch (Pipeline | Prep & DB • | Results)
    prep_warn = (
        not bool(props.prep.checklist_debris_material)
        or not bool(props.prep.checklist_non_manifold)
        or int(props.game_mat.entry_count) == 0
    )
    sub_h = ui.px(32)
    y -= sub_h
    ui.segmented(
        "bt:subtab",
        cx,
        y,
        cw,
        sub_h,
        [
            ("PIPELINE", "Pipeline", "tab_pipe"),
            ("PREP", "Prep & DB", "tab_prep"),
            ("RESULTS", "Results", "tab_res"),
        ],
        _SUB_TAB,
        on_select=lambda k: (set_batch_sub_tab(k), set_status(f"Batch: {k}")),
        dot_key="PREP" if prep_warn else None,
        dot_color=ui.t.warning,
    )
    y -= gap

    if _SUB_TAB == "PREP":
        return _draw_prep_and_db(ui, context, props, cx, y, cw, safe_op, op_poll, set_status)
    if _SUB_TAB == "RESULTS":
        return _draw_results(ui, props, cx, y, cw, safe_op, op_poll, set_status)
    return _draw_pipeline_cards(ui, props, cx, y, cw, safe_op, op_poll, set_status)


def _draw_sticky_run_header(
    ui: UIBuilder,
    context: bpy.types.Context,
    props,
    cx: float,
    y: float,
    cw: float,
    safe_op: Callable[..., Callable[[], None]],
    op_poll: Callable[[str], bool],
    set_status: Callable[[str], None],
) -> float:
    t = ui.t
    g = ui.px(8)

    if props.is_running:
        total = max(1, int(props.progress_total))
        cur = max(0, min(total, int(props.progress_current)))
        smooth_pct = ui.anim_float("bt:progress", cur / float(total))
        y -= ui.px(16)
        ui.text(cx, y, f"{props.progress_label or 'Running Batch'} ({cur}/{total})", style="mono", color=t.text_primary, max_w=cw - ui.px(40))
        ui.text(cx + cw, y, f"{int(round(smooth_pct * 100))}%", style="mono", color=t.accent_primary, align="RIGHT")
        y -= ui.px(14)
        ui.progress_bar(cx, y, cw, ui.px(8), smooth_pct, shimmer=True)
        y -= ui.px(18)
        act_obj = getattr(context, "active_object", None)
        obj_hint = f"{act_obj.name} · step {cur}/{total}" if act_obj is not None else f"Processing step {cur}/{total}"
        ui.text(cx, y, obj_hint, style="caption", color=t.text_muted, max_w=cw)
        y -= ui.px(8) + ui.px(38)
        ui.button(
            "bt:cancel",
            cx,
            y,
            cw,
            ui.px(38),
            "Cancel Batch",
            variant="danger_outline",
            on_click=safe_op("fdt.batch_cancel", "Cancel Batch"),
            enabled=op_poll("fdt.batch_cancel"),
            radius=ui.px(8),
            style="headline",
            icon_name="stop_circle",
        )
        y -= ui.px(18)
        ui.text(cx + cw * 0.5, y, "Stops safely after current step · S1 backup preserved", style="caption", color=t.text_muted, align="CENTER", max_w=cw)
        y -= ui.px(10)
        ui.rect(cx, y, cw, ui.px(1), fill=t.border_default)
        return y

    # 1. Full-width 3-icon Scope Bar (matches Stitch 1:1)
    scope = str(getattr(props, "scope", "SELECTED"))
    target_cnt = _scope_target_count(context, scope)
    enabled_cnt = _enabled_step_count(props)
    checks = [c for c in batch_registry.preflight_checks(props) if not c.ok]

    y -= ui.px(34)
    ui.segmented(
        "bt:scope",
        cx,
        y,
        cw,
        ui.px(34),
        [("SELECTED", "", "scope_sel"), ("ACTIVE_COLLECTION", "", "folder_copy"), ("SCENE", "", "globe")],
        scope,
        on_select=lambda k: (setattr(props, "scope", k), set_status(f"Scope: {_SCOPE_LABELS.get(k, k)}")),
    )

    # 2. Left-aligned Scope Target Readout directly below Scope bar
    y -= ui.px(18)
    noun = "object" if target_cnt == 1 else "objects"
    ui.text(
        cx + ui.px(2),
        y + ui.px(2),
        f"{_SCOPE_LABELS.get(scope, scope.title())} · {target_cnt} {noun}",
        style="mono",
        color=t.warning if target_cnt == 0 else t.text_secondary,
        max_w=cw - ui.px(4),
    )

    # 3. Clickable Preflight Warning Banner (Amber / Danger) with vector arrow icon & hover nudge
    if checks:
        y -= ui.px(6) + ui.px(28)
        is_err = checks[0].level == "ERROR"
        is_fix_hov = ui.hovered_id == "bt:preflight_fix"
        fix_t = ui.anim_float("bt:fix_nudge", 1.0 if is_fix_hov else 0.0, speed=22.0)
        base_bg = t.danger_bg if is_err else t.warning_bg
        bd = t.danger if is_err else t.warning
        fg = t.on_danger_bg if is_err else t.on_warning_bg
        bg = lerp_rgba(base_bg, (bd[0], bd[1], bd[2], 0.24), fix_t * 0.45)
        ui.rect(cx, y, cw, ui.px(28), fill=bg, radius=ui.px(8), border_color=lerp_rgba(bd, fg, fix_t * 0.35), border_width=ui.px(1))
        ui.icon("warn", cx + ui.px(14), y + ui.px(14), ui.px(13), bd)
        msg = checks[0].message
        ui.text(cx + ui.px(26), y + ui.px(8), msg, style="caption", color=fg, max_w=max(ui.px(40), cw - ui.px(74)))
        ui.text(cx + cw - ui.px(22), y + ui.px(8), "Fix", style="caption", color=bd, align="RIGHT")
        ui.icon("arrow_right", cx + cw - ui.px(12) + ui.px(3.0) * fix_t, y + ui.px(14), ui.px(12), bd)

        def _smart_fix(m: str = msg) -> None:
            low = m.lower()
            if "rename" in low or "input name" in low:
                set_batch_sub_tab("PIPELINE")
                props.show_step_rename = True
                ui.trigger_pulse("bt:focus:S2", 0.45)
                set_status("Opened S2 Rename to set Input Name")
            elif "export" in low:
                set_batch_sub_tab("PIPELINE")
                props.show_step_export = True
                ui.trigger_pulse("bt:focus:S8", 0.45)
                set_status("Opened S8 Export to set Export Path")
            else:
                set_batch_sub_tab("PREP")
                set_status("Jumped to Prep & DB")

        ui.hits.append(
            WidgetHit(
                widget_id="bt:preflight_fix",
                rect=Rect(cx, y, cw, ui.px(28)),
                kind="button",
                on_click=_smart_fix,
            )
        )

    # 4. Single Primary Sage CTA: "▶ Run Batch" (h=38px, radius=8px, matching Stitch)
    block_reason = ""
    if target_cnt == 0:
        block_reason = "Select at least 1 mesh object"
    elif enabled_cnt == 0:
        block_reason = "Enable at least 1 step (S1–S9)"
    elif props.export.enabled and not props.export.export_path.strip():
        block_reason = "Set Export Path in S8 Export"

    y -= g + ui.px(38)
    can_run = (not block_reason) and op_poll("fdt.batch_run")
    ui.button(
        "bt:run",
        cx,
        y,
        cw,
        ui.px(38),
        "Run Batch",
        variant="primary",
        on_click=safe_op("fdt.batch_run", "Run Batch"),
        radius=ui.px(8),
        enabled=can_run,
        style="headline",
        icon_name="play",
    )
    if block_reason:
        y -= ui.px(16)
        ui.text(cx + cw * 0.5, y, block_reason, style="caption", color=t.warning, align="CENTER", max_w=cw)

    # Crisp bottom outline divider separating Sticky Run Header from Sub-Tabs (Stitch border-b border-outline)
    y -= ui.px(10)
    ui.rect(cx, y, cw, ui.px(1), fill=t.border_default)
    return y


def _step_detail_height(ui: UIBuilder, props, attr: str) -> float:
    if attr == "gen_convex":
        return ui.px(74)
    if attr == "lod":
        return ui.px(64)
    if attr == "export":
        return ui.px(88)
    if attr == "fix_name":
        return ui.px(68) if str(props.fix_name.mode) in {"FDST", "DST"} else ui.px(34)
    if attr in {"clean_scene", "fix_geometry", "mesh_cleanup"}:
        return ui.px(56)
    if attr == "bake_mlod":
        return ui.px(114 if props.bake_mlod.use_custom_bake_path else 84)
    if attr == "meta_file":
        return ui.px(32)
    return 0.0


def _draw_pipeline_cards(
    ui: UIBuilder,
    props,
    cx: float,
    y: float,
    cw: float,
    safe_op: Callable[..., Callable[[], None]],
    op_poll: Callable[[str], bool],
    set_status: Callable[[str], None],
) -> float:
    """Draw individual rounded cards per S1-S9 step (matching Stitch 04 1:1)."""
    t = ui.t
    p = ui.px(10)
    hdr_h = ui.px(36)
    card_gap = ui.px(8)
    iw = cw - p * 2
    ix = cx + p

    for attr, show_prop, code, label, icon_name in _STEP_SPECS:
        step_pg = getattr(props, attr, None)
        is_on = bool(getattr(step_pg, "enabled", False)) if step_pg is not None else False
        is_open = bool(getattr(props, show_prop, False))
        s9_dep = attr == "meta_file" and not bool(props.export.enabled)

        open_t = ui.anim_float(f"bt:acc:{code}", 1.0 if is_open else 0.0, speed=14.0)
        hdr_hov = ui.anim_float(f"bt:hdr:{code}", 1.0 if ui.hovered_id == f"bt:exp:{code}" else 0.0, speed=22.0)
        focus_t = ui.pulse(f"bt:focus:{code}")

        full_detail_h = _step_detail_height(ui, props, attr)
        if open_t > 0.01:
            detail_h = full_detail_h * open_t + ui.px(8) * open_t
        elif s9_dep:
            detail_h = ui.px(26)
        else:
            detail_h = 0.0

        ch = hdr_h + detail_h
        cy = y - ch

        # Subtle hover lift (#1F2228 -> #23272F) + smooth outline fade + Preflight target focus pulse
        card_fill = lerp_rgba(t.bg_card, t.bg_control, hdr_hov * 0.45)
        base_bd = scale_alpha(t.border_default, max(open_t, hdr_hov * 0.55))
        card_bd = lerp_rgba(base_bd, t.accent_primary, focus_t)
        card_bw = ui.px(1.0 + 0.8 * focus_t) if (card_bd[3] > 0.02 or focus_t > 0.01) else 0.0
        ui.rect(cx, cy, cw, ch, fill=card_fill, radius=ui.px(12), border_color=card_bd, border_width=card_bw)

        # Header row: [chevron] [Sage step icon] [Left-aligned title] ... [Switch]
        hy = y - hdr_h
        ic_y = hy + hdr_h * 0.5
        chev_col = lerp_rgba(t.text_muted, t.text_secondary, max(open_t, hdr_hov))
        ui.icon("chevron_d" if open_t >= 0.5 else "chevron_r", ix + ui.px(5), ic_y, ui.px(10), chev_col)
        ui.icon(icon_name, ix + ui.px(22), ic_y, ui.px(14), t.accent_primary if is_on else t.text_muted)
        ui.text(
            ix + ui.px(36),
            hy + (hdr_h - ui.font_size("subhead") * 0.72) * 0.5,
            f"{code} {label}",
            style="subhead",
            color=t.text_primary if is_on else t.text_muted,
            max_w=max(ui.px(40), cw - ui.px(98)),
        )
        ui.hits.append(
            WidgetHit(
                widget_id=f"bt:exp:{code}",
                rect=Rect(cx, hy, cw - ui.px(52), hdr_h),
                kind="button",
                on_click=lambda sp=show_prop: setattr(props, sp, not bool(getattr(props, sp, False))),
            )
        )

        def _toggle_step(pg=step_pg, st_code: str = code) -> None:
            if pg is not None:
                pg.enabled = not bool(pg.enabled)
                set_status(f"{st_code}: {'ON' if pg.enabled else 'OFF'}")

        ui.switch_row(f"bt:en:{code}", cx + cw - p - ui.px(36), hy + ui.px(6), ui.px(36), ui.px(24), "", is_on, _toggle_step)

        if s9_dep and open_t <= 0.01:
            ui.icon("link_off", ix + ui.px(22), cy + ui.px(13), ui.px(12), t.text_muted)
            ui.text(ix + ui.px(36), cy + ui.px(8), "Requires S8 Export", style="caption", color=t.text_muted, max_w=iw - ui.px(40))
        elif open_t > 0.05:
            # Stitch internal divider fades in smoothly; body reveals cleanly once card is nearly open (keeps 1 GPU batch)
            div_y = hy - ui.px(1)
            ui.rect(ix, div_y, iw, ui.px(1), fill=scale_alpha(t.border_default, open_t))
            if open_t >= 0.72:
                _draw_step_body(ui, props, attr, ix, div_y - ui.px(6), iw, safe_op, op_poll)

        y = cy - card_gap

    return y + card_gap


def _draw_step_body(
    ui: UIBuilder,
    props,
    attr: str,
    x: float,
    top_y: float,
    w: float,
    safe_op: Callable[..., Callable[[], None]],
    op_poll: Callable[[str], bool],
) -> None:
    t = ui.t
    if attr == "gen_convex":
        # Row 1: Mode + Native Floating GPU Dropdown Menu
        r1 = top_y - ui.px(26)
        ui.text(x, r1 + ui.px(7), "Mode", style="caption", color=t.text_secondary)
        convex_opts = [(it.identifier, it.name) for it in props.gen_convex.bl_rna.properties["convex_mode"].enum_items]
        ui.dropdown(
            "bt:s4_mode",
            x + w - ui.px(100),
            r1,
            ui.px(100),
            ui.px(26),
            convex_opts,
            str(props.gen_convex.convex_mode),
            on_select=lambda k: setattr(props.gen_convex, "convex_mode", k),
            style="subhead",
            menu_min_w=ui.px(130),
        )
        # Row 2: Clickable Material swatch input + outline folder button (both open GPU MAT Modal)
        r2 = r1 - ui.px(38)
        sw = ui.px(22)
        open_s4_modal = safe_op("fdt.gpu_gamemat_modal", "Browse S4 MAT", target="CONVEX")
        box_w = w - ui.px(36)
        is_box_hov = ui.hovered_id == "bt:s4_mat_box"
        ui.rect(
            x,
            r2,
            box_w,
            ui.px(30),
            fill=t.bg_control if is_box_hov else t.bg_panel,
            radius=ui.px(7),
            border_color=t.border_focus if is_box_hov else t.border_default,
            border_width=ui.px(1),
        )
        ui.rect(x + ui.px(4), r2 + ui.px(4), sw, sw, fill=t.accent_soft, radius=ui.px(5), border_color=t.border_focus, border_width=ui.px(1))
        ui.icon("texture", x + ui.px(4) + sw * 0.5, r2 + ui.px(4) + sw * 0.5, ui.px(12), t.on_accent_soft)
        raw_gm = props.gen_convex.gamemat.strip()
        if raw_gm:
            gm_name, gm_guid = _split_gamemat_label(raw_gm)
            gm_disp = f"{gm_name} · {gm_guid[:4]}…" if gm_guid else gm_name
        else:
            gm_disp = "Select Game MAT..."
        ui.text(
            x + ui.px(32),
            r2 + ui.px(9),
            gm_disp,
            style="mono" if raw_gm else "caption",
            color=t.text_primary if raw_gm else t.text_muted,
            max_w=max(ui.px(30), box_w - ui.px(38)),
        )
        ui.hits.append(
            WidgetHit(
                widget_id="bt:s4_mat_box",
                rect=Rect(x, r2, box_w, ui.px(30)),
                kind="button",
                on_click=open_s4_modal,
                enabled=op_poll("fdt.gpu_gamemat_modal"),
            )
        )
        ui.button(
            "bt:s4_browse",
            x + w - ui.px(30),
            r2,
            ui.px(30),
            ui.px(30),
            "",
            variant="outline",
            on_click=open_s4_modal,
            radius=ui.px(7),
            enabled=op_poll("fdt.gpu_gamemat_modal"),
            icon_name="folder",
            icon_color=t.text_secondary,
        )
    elif attr == "lod":
        r1 = top_y - ui.px(28)
        half = (w - ui.px(8)) * 0.5
        ui.number_box(
            "bt:s5_lod",
            x,
            r1,
            half,
            ui.px(28),
            "LOD",
            str(props.lod.lod_count),
            on_dec=lambda: setattr(props.lod, "lod_count", max(1, int(props.lod.lod_count) - 1)),
            on_inc=lambda: setattr(props.lod, "lod_count", min(4, int(props.lod.lod_count) + 1)),
            raw_value=float(props.lod.lod_count),
            min_val=1.0,
            max_val=4.0,
            step=1.0,
            is_int=True,
            on_change=lambda v: setattr(props.lod, "lod_count", int(round(v))),
        )
        ui.number_box(
            "bt:s5_stop",
            x + half + ui.px(8),
            r1,
            half,
            ui.px(28),
            "Stop",
            str(props.lod.lod_face_stop),
            on_dec=lambda: setattr(props.lod, "lod_face_stop", max(10, int(props.lod.lod_face_stop) - 20)),
            on_inc=lambda: setattr(props.lod, "lod_face_stop", min(5000, int(props.lod.lod_face_stop) + 20)),
            raw_value=float(props.lod.lod_face_stop),
            min_val=10.0,
            max_val=5000.0,
            step=20.0,
            is_int=True,
            on_change=lambda v: setattr(props.lod, "lod_face_stop", int(round(v))),
        )
        r2 = r1 - ui.px(30)
        ui.switch_row(
            "bt:s5_col",
            x,
            r2,
            w,
            ui.px(22),
            "Use Collections",
            bool(props.lod.use_collections),
            lambda: setattr(props.lod, "use_collections", not bool(props.lod.use_collections)),
            label_color=t.text_secondary,
        )
    elif attr == "export":
        r1 = top_y - ui.px(28)
        ep_raw = props.export.export_path.strip()
        ep = ep_raw or "//exports/destruct/ (click)"
        pick_exp = safe_op("fdt.batch_pick_folder", "Pick Export Folder", target="EXPORT")
        if ep_raw:
            ui.button(
                "bt:s8_folder",
                x,
                r1,
                w,
                ui.px(28),
                ep,
                variant="panel",
                on_click=pick_exp,
                radius=ui.px(7),
                style="mono",
                align="LEFT",
                icon_right="folder",
                icon_right_color=t.text_muted,
            )
        else:
            ui.rect(x, r1, w, ui.px(28), fill=t.bg_panel, radius=ui.px(7), border_color=t.danger, border_width=ui.px(1))
            ui.text(x + ui.px(10), r1 + ui.px(8), ep, style="caption", color=t.danger, max_w=w - ui.px(34))
            ui.icon("folder", x + w - ui.px(15), r1 + ui.px(14), ui.px(13), t.danger)
            ui.hits.append(WidgetHit(widget_id="bt:s8_folder", rect=Rect(x, r1, w, ui.px(28)), kind="button", on_click=pick_exp))
        r2 = r1 - ui.px(28)
        ui.switch_row("bt:s8_nc", x, r2, w, ui.px(22), "Non-Compound", bool(props.export.non_compound), lambda: setattr(props.export, "non_compound", not bool(props.export.non_compound)), label_color=t.text_secondary)
        r3 = r2 - ui.px(26)
        ui.switch_row("bt:s8_hi", x, r3, w, ui.px(22), "Export Hierarchy", bool(props.export.export_scene_hierarchy), lambda: setattr(props.export, "export_scene_hierarchy", not bool(props.export.export_scene_hierarchy)), label_color=t.text_secondary)
    elif attr == "clean_scene":
        r1 = top_y - ui.px(24)
        ui.switch_row("bt:s1_bk", x, r1, w, ui.px(22), "Backup Copy", bool(props.clean_scene.backup_enabled), lambda: setattr(props.clean_scene, "backup_enabled", not bool(props.clean_scene.backup_enabled)), label_color=t.text_secondary)
        r2 = r1 - ui.px(26)
        ui.switch_row("bt:s1_uv", x, r2, w, ui.px(22), "Check UV Channels", bool(props.clean_scene.check_uv_channels), lambda: setattr(props.clean_scene, "check_uv_channels", not bool(props.clean_scene.check_uv_channels)), label_color=t.text_secondary)
    elif attr == "fix_name":
        r1 = top_y - ui.px(28)
        ui.segmented("bt:s2_mode", x, r1, w, ui.px(28), [("DEFAULT", "Def"), ("FDST", "FDST"), ("DST", "DST")], str(props.fix_name.mode), on_select=lambda k: setattr(props.fix_name, "mode", k))
        if str(props.fix_name.mode) in {"FDST", "DST"}:
            r2 = r1 - ui.px(34)
            ui.text_input(
                "bt:s2_input",
                x,
                r2,
                w,
                ui.px(28),
                props.fix_name.input_name,
                placeholder="Input Name (click to type)...",
                on_commit=lambda v: setattr(props.fix_name, "input_name", v.strip()),
                danger_if_empty=True,
                style="caption",
            )
    elif attr == "fix_geometry":
        r1 = top_y - ui.px(24)
        ui.switch_row("bt:s3_tri", x, r1, w, ui.px(22), "Triangulate", bool(props.fix_geometry.triangulate), lambda: setattr(props.fix_geometry, "triangulate", not bool(props.fix_geometry.triangulate)), label_color=t.text_secondary)
        r2 = r1 - ui.px(26)
        ui.switch_row("bt:s3_wn", x, r2, w, ui.px(22), "Weighted Normal", bool(props.fix_geometry.weighted_normal), lambda: setattr(props.fix_geometry, "weighted_normal", not bool(props.fix_geometry.weighted_normal)), label_color=t.text_secondary)
    elif attr == "mesh_cleanup":
        r1 = top_y - ui.px(24)
        ui.switch_row("bt:s6_dm", x, r1, w, ui.px(22), "Remove Dup Mats", bool(props.mesh_cleanup.remove_duplicate_materials), lambda: setattr(props.mesh_cleanup, "remove_duplicate_materials", not bool(props.mesh_cleanup.remove_duplicate_materials)), label_color=t.text_secondary)
        r2 = r1 - ui.px(26)
        ui.switch_row("bt:s6_wn", x, r2, w, ui.px(22), "Weighted Normal", bool(props.mesh_cleanup.weighted_normal), lambda: setattr(props.mesh_cleanup, "weighted_normal", not bool(props.mesh_cleanup.weighted_normal)), label_color=t.text_secondary)
    elif attr == "bake_mlod":
        r1 = top_y - ui.px(26)
        ui.text(x, r1 + ui.px(7), "Resolution", style="caption", color=t.text_secondary)
        res_opts = [(str(r), f"{r} px") for r in _BAKE_RES_PRESETS]
        ui.dropdown(
            "bt:s7_res",
            x + w - ui.px(96),
            r1,
            ui.px(96),
            ui.px(26),
            res_opts,
            str(int(props.bake_mlod.resolution)),
            on_select=lambda k: setattr(props.bake_mlod, "resolution", int(k)),
            style="mono",
            menu_min_w=ui.px(110),
        )
        r2 = r1 - ui.px(26)
        ui.switch_row("bt:s7_cp", x, r2, w, ui.px(22), "Custom Bake Path", bool(props.bake_mlod.use_custom_bake_path), lambda: setattr(props.bake_mlod, "use_custom_bake_path", not bool(props.bake_mlod.use_custom_bake_path)), label_color=t.text_secondary)
        next_y = r2
        if props.bake_mlod.use_custom_bake_path:
            next_y -= ui.px(32)
            bp = props.bake_mlod.custom_bake_path.strip() or "Set Bake Path (click)..."
            pick_bake = safe_op("fdt.batch_pick_folder", "Pick Bake Path", target="BAKE")
            ui.button(
                "bt:s7_folder",
                x,
                next_y,
                w,
                ui.px(26),
                bp,
                variant="panel",
                on_click=pick_bake,
                radius=ui.px(7),
                style="mono",
                align="LEFT",
                icon_right="folder",
                icon_right_color=t.text_muted,
            )
        r3 = next_y - ui.px(26)
        ui.switch_row("bt:s7_cm", x, r3, w, ui.px(22), "Create Basic Material", bool(props.bake_mlod.step_create_material), lambda: setattr(props.bake_mlod, "step_create_material", not bool(props.bake_mlod.step_create_material)), label_color=t.text_secondary)
    elif attr == "meta_file":
        r1 = top_y - ui.px(24)
        if not props.export.enabled:
            ui.icon("link_off", x + ui.px(8), r1 + ui.px(11), ui.px(12), t.warning)
            ui.text(x + ui.px(22), r1 + ui.px(6), "Requires S8 Export ON", style="caption", color=t.warning, max_w=w - ui.px(24))
        else:
            ui.switch_row("bt:s9_sg", x, r1, w, ui.px(22), "Auto Tag Simplygon", bool(props.meta_file.auto_tag_simplygon), lambda: setattr(props.meta_file, "auto_tag_simplygon", not bool(props.meta_file.auto_tag_simplygon)), label_color=t.text_secondary)


def _draw_prep_and_db(
    ui: UIBuilder,
    context: bpy.types.Context,
    props,
    cx: float,
    y: float,
    cw: float,
    safe_op: Callable[..., Callable[[], None]],
    op_poll: Callable[[str], bool],
    set_status: Callable[[str], None],
) -> float:
    """Match Stitch 04b: 3 separate cards (Prep, Game MAT DB, Advanced Presets)."""
    t = ui.t
    p = ui.px(12)
    g = ui.px(8)
    card_gap = ui.px(10)
    iw = cw - p * 2
    ix = cx + p
    prep = props.prep
    gm = props.game_mat

    # --- Card 1: Prep ---
    c1_h = ui.px(292)
    c1_y = y - c1_h
    _card(ui, cx, c1_y, cw, c1_h)
    cy = y - p

    cy -= ui.px(18)
    ui.text(ix, cy + ui.px(2), "Prep", style="title_2", color=t.text_primary)

    cy -= g + ui.px(22)
    ui.checkbox_row("bt:chk1", ix, cy, iw, ui.px(22), "1. Debris Material Checked", bool(prep.checklist_debris_material), lambda: setattr(prep, "checklist_debris_material", not bool(prep.checklist_debris_material)))
    cy -= ui.px(24)
    ui.checkbox_row("bt:chk2", ix, cy, iw, ui.px(22), "2. Mesh Non-Manifold Checked", bool(prep.checklist_non_manifold), lambda: setattr(prep, "checklist_non_manifold", not bool(prep.checklist_non_manifold)))

    # Pre-game MAT Selector sub-card (bg-panel + border-outline)
    mat_card_h = ui.px(80)
    cy -= g + mat_card_h
    open_prep_modal = safe_op("fdt.gpu_gamemat_modal", "Browse Game MAT", target="PREP")
    ui.rect(ix, cy, iw, mat_card_h, fill=t.bg_panel, radius=ui.px(8), border_color=t.border_default, border_width=ui.px(1))
    mp = ui.px(8)
    sw = ui.px(28)
    top_r = cy + mat_card_h - mp - sw
    ui.rect(ix + mp, top_r, sw, sw, fill=t.accent_soft, radius=ui.px(6), border_color=t.border_focus, border_width=ui.px(1))
    ui.icon("texture", ix + mp + sw * 0.5, top_r + sw * 0.5, ui.px(14), t.on_accent_soft)

    raw_mat = prep.pre_gamemat.strip()
    mat_name, mat_guid = _split_gamemat_label(raw_mat)
    ui.text(ix + mp + sw + ui.px(8), top_r + ui.px(15), mat_name or "Select Game MAT...", style="subhead", color=t.text_primary if raw_mat else t.text_muted, max_w=iw - mp * 2 - sw - ui.px(10))
    ui.text(ix + mp + sw + ui.px(8), top_r + ui.px(2), mat_guid or "Click to browse DB", style="mono" if mat_guid else "caption", color=t.text_muted, max_w=iw - mp * 2 - sw - ui.px(10))
    ui.hits.append(WidgetHit(widget_id="bt:prep_mat_box", rect=Rect(ix, top_r, iw, sw + mp), kind="button", on_click=open_prep_modal, enabled=op_poll("fdt.gpu_gamemat_modal")))

    btn_r = cy + mp
    ui.button(
        "bt:prep_assign",
        ix + mp,
        btn_r,
        iw - mp * 2 - ui.px(36),
        ui.px(28),
        "Assign",
        variant="outline",
        on_click=safe_op("fdt.batch_assign_pre_gamemat", "Assign Pre-game MAT"),
        radius=ui.px(7),
        enabled=op_poll("fdt.batch_assign_pre_gamemat"),
        style="subhead",
        icon_name="paint",
    )
    ui.button(
        "bt:prep_browse",
        ix + iw - mp - ui.px(30),
        btn_r,
        ui.px(30),
        ui.px(28),
        "",
        variant="outline",
        on_click=open_prep_modal,
        radius=ui.px(7),
        enabled=op_poll("fdt.gpu_gamemat_modal"),
        icon_name="folder",
    )

    # Size Inspector: Min / Max + Show Size Overlay + Stacked Bar + Colored Legend Dots
    cy -= g + ui.px(28)
    half_sz = (iw - ui.px(8)) * 0.5
    ui.number_box(
        "bt:sz_min",
        ix,
        cy,
        half_sz,
        ui.px(28),
        "Min",
        f"{float(prep.size_min):.2f}m",
        on_dec=lambda: setattr(prep, "size_min", round(max(0.0, float(prep.size_min) - 0.05), 2)),
        on_inc=lambda: setattr(prep, "size_min", round(min(float(prep.size_max), float(prep.size_min) + 0.05), 2)),
        raw_value=float(prep.size_min),
        min_val=0.0,
        max_val=float(prep.size_max),
        step=0.05,
        is_int=False,
        on_change=lambda v: setattr(prep, "size_min", round(float(v), 2)),
    )
    ui.number_box(
        "bt:sz_max",
        ix + half_sz + ui.px(8),
        cy,
        half_sz,
        ui.px(28),
        "Max",
        f"{float(prep.size_max):.2f}m",
        on_dec=lambda: setattr(prep, "size_max", round(max(float(prep.size_min), float(prep.size_max) - 0.25), 2)),
        on_inc=lambda: setattr(prep, "size_max", round(min(100.0, float(prep.size_max) + 0.25), 2)),
        raw_value=float(prep.size_max),
        min_val=float(prep.size_min),
        max_val=100.0,
        step=0.25,
        is_int=False,
        on_change=lambda v: setattr(prep, "size_max", round(float(v), 2)),
    )

    grades = batch_size_overlay.collect_scene_size_grades(context.scene, float(prep.size_min), float(prep.size_max))
    summary = batch_size_grade.summarize_grades(grades)
    cy -= g + ui.px(30)
    ov_on = bool(prep.size_overlay_enabled)
    ui.button(
        "bt:size_ov",
        ix,
        cy,
        iw,
        ui.px(30),
        "Hide Size Overlay" if ov_on else "Show Size Overlay",
        variant="soft" if ov_on else "outline",
        on_click=safe_op("fdt.batch_toggle_size_overlay", "Toggle Size Overlay"),
        radius=ui.px(7),
        style="subhead",
        icon_name="eye",
    )
    cy -= ui.px(12)
    ui.stacked_bar(ix, cy, iw, ui.px(6), [(summary["small"], t.warning), (summary["ideal"], t.success), (summary["large"], t.info)])
    cy -= ui.px(18)
    dot_d = ui.px(7)
    dot_y = cy + ui.px(3)
    # Left: Small
    ui.rect(ix, dot_y, dot_d, dot_d, fill=t.warning, radius=dot_d * 0.5)
    ui.text(ix + dot_d + ui.px(4), cy, f"S {summary['small']}", style="caption", color=t.on_warning_bg)
    # Center: Ideal
    ideal_txt = f"Ideal {summary['ideal']}"
    ideal_w = ui.measure_text(ideal_txt, "caption")
    mid_sx = ix + (iw - (dot_d + ui.px(4) + ideal_w)) * 0.5
    ui.rect(mid_sx, dot_y, dot_d, dot_d, fill=t.success, radius=dot_d * 0.5)
    ui.text(mid_sx + dot_d + ui.px(4), cy, ideal_txt, style="caption", color=t.on_success_bg)
    # Right: Large
    lrg_txt = f"L {summary['large']}"
    lrg_w = ui.measure_text(lrg_txt, "caption")
    r_sx = ix + iw - (dot_d + ui.px(4) + lrg_w)
    ui.rect(r_sx, dot_y, dot_d, dot_d, fill=t.info, radius=dot_d * 0.5)
    ui.text(r_sx + dot_d + ui.px(4), cy, lrg_txt, style="caption", color=t.on_info_bg)

    # --- Card 2: Game MAT DB ---
    c2_h = ui.px(124)
    c2_y = c1_y - card_gap - c2_h
    _card(ui, cx, c2_y, cw, c2_h)
    cy = c2_y + c2_h - p

    cy -= ui.px(28)
    ui.text(ix, cy + ui.px(7), "Game MAT DB", style="title_2", color=t.text_primary)
    ui.text(ix + iw - ui.px(36), cy + ui.px(8), f"{gm.entry_count} entries", style="caption", color=t.warning if gm.entry_count == 0 else t.text_muted, align="RIGHT")
    ui.button("bt:db_scan", ix + iw - ui.px(28), cy, ui.px(28), ui.px(28), "", variant="outline", on_click=safe_op("fdt.batch_gamemat_scan", "Scan Game MAT DB"), radius=ui.px(7), icon_name="sync")

    cy -= g + ui.px(28)
    db_raw = gm.scan_folder.strip()
    db_folder = db_raw or "Set Game MAT DB Folder..."
    pick_gm_dir = safe_op("fdt.batch_pick_folder", "Pick Game MAT Folder", target="GAMEMAT")
    if db_raw:
        ui.button(
            "bt:db_folder",
            ix,
            cy,
            iw,
            ui.px(28),
            db_folder,
            variant="panel",
            on_click=pick_gm_dir,
            radius=ui.px(7),
            style="caption",
            align="LEFT",
            icon_right="folder",
            icon_right_color=t.text_muted,
        )
    else:
        ui.rect(ix, cy, iw, ui.px(28), fill=t.bg_panel, radius=ui.px(7), border_color=t.warning, border_width=ui.px(1))
        ui.text(ix + ui.px(10), cy + ui.px(8), db_folder, style="caption", color=t.warning, max_w=iw - ui.px(34))
        ui.icon("folder", ix + iw - ui.px(15), cy + ui.px(14), ui.px(13), t.warning)
        ui.hits.append(WidgetHit(widget_id="bt:db_folder", rect=Rect(ix, cy, iw, ui.px(28)), kind="button", on_click=pick_gm_dir))

    cy -= g + ui.px(26)
    ui.text(ix, cy + ui.px(7), "Auto Update", style="caption", color=t.text_secondary)
    cur_auto = str(getattr(gm, "auto_update", "OFF"))
    auto_opts = [(k, _AUTO_UPDATE_LABELS[k]) for k in ("OFF", "STARTUP", "3H", "1D")]
    ui.dropdown(
        "bt:gm_auto",
        ix + iw - ui.px(100),
        cy,
        ui.px(100),
        ui.px(26),
        auto_opts,
        cur_auto,
        on_select=lambda k: (setattr(gm, "auto_update", k), set_status(f"Auto Update: {_AUTO_UPDATE_LABELS.get(k, k)}")),
        style="subhead",
        menu_min_w=ui.px(116),
    )

    # --- Card 3: Advanced Presets ---
    has_status = bool(str(getattr(props, "preset_status", "") or "").strip())
    c3_h = ui.px(124 if has_status else 106)
    c3_y = c2_y - card_gap - c3_h
    _card(ui, cx, c3_y, cw, c3_h)
    cy = c3_y + c3_h - p

    cy -= ui.px(18)
    ui.text(ix, cy + ui.px(2), "Advanced Presets", style="title_2", color=t.text_primary)

    enum_items = batch_presets.enum_items(props, context)
    cur_preset_id = str(getattr(props, "active_preset", batch_presets.NONE_ID) or batch_presets.NONE_ID)
    preset_opts = [(ident, lbl) for ident, lbl, *_r in enum_items] or [(batch_presets.NONE_ID, "(None)")]

    cy -= g + ui.px(28)
    has_preset = cur_preset_id not in {"", batch_presets.NONE_ID}
    ui.dropdown(
        "bt:preset_pick",
        ix,
        cy,
        iw - ui.px(68),
        ui.px(28),
        preset_opts,
        cur_preset_id,
        on_select=lambda k: (setattr(props, "active_preset", k), set_status(f"Preset: {k}")),
        style="subhead",
        menu_min_w=iw - ui.px(68),
    )
    ui.button(
        "bt:preset_save",
        ix + iw - ui.px(62),
        cy,
        ui.px(28),
        ui.px(28),
        "",
        variant="outline",
        on_click=safe_op("fdt.batch_preset_save", "Save Preset"),
        radius=ui.px(7),
        icon_name="save",
    )
    ui.hold_button(
        "bt:preset_del",
        ix + iw - ui.px(28),
        cy,
        ui.px(28),
        ui.px(28),
        "",
        on_confirm=safe_op("fdt.batch_preset_delete", "Delete Preset"),
        duration=0.8,
        enabled=has_preset,
        icon_name="trash",
        hint_text="Hold 0.8s to delete",
    )

    cy -= ui.px(6) + ui.px(26)
    ui.text_input(
        "bt:preset_name",
        ix,
        cy,
        iw,
        ui.px(26),
        props.preset_name,
        placeholder="New Preset Name (click to type)...",
        on_commit=lambda v: setattr(props, "preset_name", v.strip()),
        style="caption",
    )

    if has_status:
        st_txt = str(props.preset_status).strip()
        ui.text(ix, c3_y + ui.px(8), st_txt, style="caption", color=t.success, max_w=iw)
    return c3_y


def _draw_results(
    ui: UIBuilder,
    props,
    cx: float,
    y: float,
    cw: float,
    safe_op: Callable[..., Callable[[], None]],
    op_poll: Callable[[str], bool],
    set_status: Callable[[str], None],
) -> float:
    """Match Stitch 04c: 3 KPI pills + per-object result list card + stacked footer actions."""
    t = ui.t
    p = ui.px(8)
    g = ui.px(8)
    iw = cw - p * 2
    ix = cx + p

    counts = {"SUCCESS": 0, "WARNING": 0, "FAILED": 0}
    rows: list[tuple[str, str, str]] = []
    raw = str(getattr(props, "report_json", "") or "").strip()
    parse_error = False
    if raw:
        try:
            data = json.loads(raw)
            counts.update(data.get("counts", {}))
            for item in (data.get("items", []) or [])[:6]:
                obj_n = str(item.get("object", ""))
                st = str(item.get("status", "SUCCESS")).upper()
                detail = str(item.get("message", "") or item.get("summary", "") or st.title())
                rows.append((obj_n, st, detail))
        except ValueError as exc:
            _LOG.warning("Batch report JSON unreadable: %s", exc)
            parse_error = True

    # 1. Summary KPI Pill Bar (3 separate pills matching Stitch 04c)
    pill_h = ui.px(34)
    y -= pill_h
    kw = (cw - ui.px(12)) / 3.0
    kpis = (
        (f"OK {counts['SUCCESS']}", "check_circle", t.success_bg, (0.0, 0.0, 0.0, 0.0), t.success, t.on_success_bg),
        (
            f"Warn {counts['WARNING']}",
            "warn",
            t.warning_bg if counts["WARNING"] > 0 else t.bg_card,
            (0.0, 0.0, 0.0, 0.0) if counts["WARNING"] > 0 else t.border_default,
            t.warning if counts["WARNING"] > 0 else t.text_muted,
            t.on_warning_bg if counts["WARNING"] > 0 else t.text_muted,
        ),
        (
            f"Fail {counts['FAILED']}",
            "cancel_circle",
            t.danger_bg if counts["FAILED"] > 0 else t.bg_card,
            (0.0, 0.0, 0.0, 0.0) if counts["FAILED"] > 0 else t.border_default,
            t.danger if counts["FAILED"] > 0 else t.text_muted,
            t.on_danger_bg if counts["FAILED"] > 0 else t.text_muted,
        ),
    )
    for idx, (txt, ic_n, bg, bd, ic_c, fg) in enumerate(kpis):
        kx = cx + idx * (kw + ui.px(6))
        ui.rect(kx, y, kw, pill_h, fill=bg, radius=ui.px(10), border_color=bd, border_width=ui.px(1) if bd[3] > 0.01 else 0.0)
        ic_sz = ui.px(13)
        tw = ui.measure_text(txt, "subhead")
        sx = kx + max(ui.px(4), (kw - (ic_sz + ui.px(4) + tw)) * 0.5)
        ui.icon(ic_n, sx + ic_sz * 0.5, y + pill_h * 0.5, ic_sz, ic_c)
        ui.text(sx + ic_sz + ui.px(4), y + (pill_h - ui.font_size("subhead") * 0.72) * 0.5, txt, style="subhead", color=fg, max_w=kw - ic_sz - ui.px(10))

    # 2. Per-Object Result List Card
    y -= ui.px(10)
    row_h = ui.px(46)
    row_gap = ui.px(6)
    card_h = (p * 2 + len(rows) * row_h + max(0, len(rows) - 1) * row_gap) if rows else ui.px(44)
    card_y = y - card_h
    _card(ui, cx, card_y, cw, card_h)

    if not rows:
        ui.text(
            cx + cw * 0.5,
            card_y + (card_h - ui.font_size("caption") * 0.72) * 0.5,
            "Report JSON unreadable" if parse_error else "No batch report yet",
            style="caption",
            color=t.danger if parse_error else t.text_muted,
            align="CENTER",
            max_w=iw,
        )
    else:
        ry = y - p
        for idx, (obj_name, status, detail) in enumerate(rows):
            ry -= row_h
            wid = f"bt:res:{idx}"
            is_hov = ui.hovered_id == wid
            ui.rect(ix, ry, iw, row_h, fill=t.bg_control if is_hov else t.bg_panel, radius=ui.px(8))
            if status == "FAILED":
                st_ic, st_col, sub_col = "cancel_circle", t.danger, t.on_danger_bg
            elif status == "WARNING":
                st_ic, st_col, sub_col = "warn", t.warning, t.on_warning_bg
            else:
                st_ic, st_col, sub_col = "check_circle", t.success, t.text_muted

            ui.icon(st_ic, ix + ui.px(15), ry + ui.px(30), ui.px(14), st_col)
            ui.text(ix + ui.px(28), ry + ui.px(25), obj_name, style="mono", color=t.text_primary, max_w=iw - ui.px(56))
            ui.text(ix + ui.px(28), ry + ui.px(9), detail, style="caption", color=sub_col, max_w=iw - ui.px(56))
            ui.icon("target", ix + iw - ui.px(16), ry + row_h * 0.5, ui.px(14), st_col if status != "SUCCESS" else t.text_muted)
            ui.hits.append(
                WidgetHit(
                    widget_id=wid,
                    rect=Rect(ix, ry, iw, row_h),
                    kind="button",
                    on_click=safe_op("fdt.batch_select_object", f"Select {obj_name}", object_name=obj_name),
                )
            )
            ry -= row_gap

    # 3. Stacked Footer Actions (matching Stitch 04c)
    fy = card_y - ui.px(10) - ui.px(32)
    ui.button(
        "bt:open_res",
        cx,
        fy,
        cw,
        ui.px(32),
        "Open Results",
        variant="outline",
        on_click=safe_op("fdt.batch_open_results", "Open Results"),
        radius=ui.px(8),
        enabled=op_poll("fdt.batch_open_results"),
        style="subhead",
        icon_name="open_ext",
    )
    fy -= g + ui.px(32)
    ui.hold_button(
        "bt:clear_res",
        cx,
        fy,
        cw,
        ui.px(32),
        "Hold to Clear",
        on_confirm=safe_op("fdt.batch_clear_report", "Clear Report"),
        duration=0.8,
        enabled=bool(raw),
        icon_name="cleanup",
        hint_text="Hold 0.8s to clear",
    )
    return fy


def _draw_running_steps_list(ui: UIBuilder, props, cx: float, y: float, cw: float) -> float:
    """Match Stitch 04d: individual step cards with done/active-spinner/queued/skipped icons."""
    t = ui.t
    row_h = ui.px(34)
    gap = ui.px(6)
    cur_label = str(getattr(props, "progress_label", "") or "")
    cur_step = str(getattr(props, "progress_step", "") or "")

    active_idx = -1
    for idx, (attr, _sp, code, label, _ic) in enumerate(_STEP_SPECS):
        if code in cur_label or label in cur_label or (cur_step and cur_step in attr):
            active_idx = idx
            break

    for idx, (attr, _sp, code, label, icon_name) in enumerate(_STEP_SPECS):
        is_on = bool(getattr(getattr(props, attr, None), "enabled", False))
        is_active = is_on and idx == active_idx
        is_done = is_on and active_idx >= 0 and idx < active_idx

        y -= row_h
        done_t = ui.anim_float(f"bt:done:{code}", 1.0 if is_done else 0.0, speed=16.0)
        if is_active:
            breath = 0.55 + 0.45 * math.sin(ui.anim_phase * 0.65)
            act_bd = lerp_rgba(t.border_focus, t.accent_primary, breath * 0.55)
            ui.rect(cx, y, cw, row_h, fill=t.accent_soft, radius=ui.px(10), border_color=act_bd, border_width=ui.px(1.2))
            ic_col = t.accent_primary
            tx_col = t.on_accent_soft
        else:
            ui.rect(cx, y, cw, row_h, fill=t.bg_card, radius=ui.px(10))
            ic_col = t.text_muted
            tx_col = t.text_secondary if is_done else t.text_muted

        mid_y = y + row_h * 0.5
        ui.icon(icon_name, cx + ui.px(18), mid_y, ui.px(14), ic_col)
        ui.text(cx + ui.px(34), y + (row_h - ui.font_size("subhead") * 0.72) * 0.5, f"{code} {label}", style="subhead", color=tx_col, max_w=cw - ui.px(64))

        rx = cx + cw - ui.px(18)
        if is_active:
            ui.spinner(rx, mid_y, ui.px(6), t.accent_primary)
        elif is_done or done_t > 0.05:
            ui.icon("check_circle", rx, mid_y, ui.px(14), scale_alpha(t.success, max(0.2, done_t)))
        elif is_on:
            ui.icon("clock", rx, mid_y, ui.px(13), t.text_muted)
        else:
            ui.icon("skip_circle", rx, mid_y, ui.px(13), t.text_muted)

        y -= gap
    return y + gap
