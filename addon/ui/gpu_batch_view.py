"""Batch Pipeline GPU N-Panel view matched 1:1 to Stitch project 5444072172022059116.

Features full-width icon-only Scope bar, readout line, clickable Preflight banner,
icon-prefixed Sub-Tabs, individual rounded cards per S1-S9 step with real inline controls,
Prep & DB with proportional bar + Game MAT Picker modal, Results, and Running Progress.
"""

from __future__ import annotations

import json
import logging
from typing import Callable

import bpy

from ..core import batch_presets, batch_registry, batch_size_grade
from . import batch_size_overlay
from .gpu_ui import Rect, UIBuilder, WidgetHit

_LOG = logging.getLogger(__name__)
_SUB_TAB = "PIPELINE"  # "PIPELINE" | "PREP" | "RESULTS"

# (prop_attr, show_prop, code, label, vector_icon_name)
_STEP_SPECS: tuple[tuple[str, str, str, str, str], ...] = (
    ("clean_scene", "show_step_clean_scene", "S1", "Validate & Backup", "shield"),
    ("fix_name", "show_step_rename", "S2", "Rename", "pen"),
    ("fix_geometry", "show_step_geometry", "S3", "Fix Geometry", "wrench"),
    ("gen_convex", "show_step_convex", "S4", "Generate Convex", "cube"),
    ("lod", "show_step_lod", "S5", "Generate LOD", "batch"),
    ("mesh_cleanup", "show_step_mesh_cleanup", "S6", "Mesh Cleanup", "cleanup"),
    ("bake_mlod", "show_step_bake", "S7", "Bake MLOD", "texture"),
    ("export", "show_step_export", "S8", "Export", "export"),
    ("meta_file", "show_step_meta", "S9", "Meta Inspector", "tab_res"),
)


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
    if sc == "COLLECTION":
        col = getattr(context, "collection", None)
        return sum(1 for o in col.all_objects if o.type == "MESH") if col is not None else 0
    return sum(1 for o in context.scene.objects if o.type == "MESH")


def _enabled_step_count(props) -> int:
    return sum(1 for attr, _s, _c, _l, _i in _STEP_SPECS if bool(getattr(getattr(props, attr, None), "enabled", False)))


def _card(ui: UIBuilder, x: float, bottom_y: float, w: float, h: float) -> None:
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

    # 3 Icon-Prefixed Sub-Tabs matching Stitch (Pipeline | Prep • | Results)
    prep_warn = (
        not bool(props.prep.checklist_debris_material)
        or not bool(props.prep.checklist_non_manifold)
        or int(props.game_mat.entry_count) == 0
    )
    sub_h = ui.px(30)
    y -= sub_h
    ui.segmented(
        "bt:subtab",
        cx,
        y,
        cw,
        sub_h,
        [
            ("PIPELINE", "Pipeline", "tab_pipe"),
            ("PREP", "Prep" if prep_warn else "Prep", "tab_prep"),
            ("RESULTS", "Results", "tab_res"),
        ],
        _SUB_TAB,
        on_select=lambda k: (set_batch_sub_tab(k), set_status(f"Batch: {k}")),
    )
    if prep_warn:
        # Amber readiness dot on Prep sub-tab
        dot_sz = ui.px(6)
        ui.rect(cx + cw * 0.62, y + (sub_h - dot_sz) * 0.5, dot_sz, dot_sz, fill=ui.t.warning, radius=dot_sz * 0.5)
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
        ui.text(cx, y, f"{props.progress_label or 'Running Batch'} ({cur}/{total})", style="subhead", color=t.text_primary)
        ui.text(cx + cw, y, f"{int(round(smooth_pct * 100))}%", style="caption", color=t.accent_primary, align="RIGHT")
        y -= ui.px(14)
        ui.progress_bar(cx, y, cw, ui.px(6), smooth_pct)
        y -= ui.px(18)
        act_obj = getattr(context, "active_object", None)
        obj_hint = f"{act_obj.name} · step {cur}/{total}" if act_obj is not None else f"Processing step {cur}/{total}"
        ui.text(cx, y, obj_hint, style="caption", color=t.text_muted)
        y -= ui.px(8) + ui.px(34)
        ui.button(
            "bt:cancel",
            cx,
            y,
            cw,
            ui.px(34),
            "Cancel Batch",
            variant="danger",
            on_click=safe_op("fdt.batch_cancel", "Cancel Batch"),
            enabled=op_poll("fdt.batch_cancel"),
            style="headline",
            icon_name="stop_circle",
        )
        y -= ui.px(18)
        ui.text(cx + cw * 0.5, y, "Stops safely after current step · S1 backup preserved", style="caption", color=t.text_muted, align="CENTER")
        y -= ui.px(10)
        ui.rect(cx, y, cw, ui.px(1), fill=t.border_subtle)
        return y

    # 1. Full-width 3-icon Scope Bar (matches Stitch 1:1)
    scope = str(getattr(props, "scope", "SELECTED"))
    target_cnt = _scope_target_count(context, scope)
    enabled_cnt = _enabled_step_count(props)
    checks = [c for c in batch_registry.preflight_checks(props) if not c.ok]

    y -= ui.px(32)
    ui.segmented(
        "bt:scope",
        cx,
        y,
        cw,
        ui.px(32),
        [("SELECTED", "", "scope_sel"), ("COLLECTION", "", "folder"), ("SCENE", "", "globe")],
        scope,
        on_select=lambda k: (setattr(props, "scope", k), set_status(f"Scope: {k}")),
    )

    # 2. Left-aligned Scope Target Readout directly below Scope bar
    y -= ui.px(18)
    noun = "object" if target_cnt == 1 else "objects"
    ui.text(cx + ui.px(2), y + ui.px(2), f"{scope.title()} · {target_cnt} {noun}", style="caption", color=t.warning if target_cnt == 0 else t.text_secondary)

    # 3. Clickable Preflight Warning Banner (Amber / Danger)
    if checks:
        y -= ui.px(6) + ui.px(28)
        is_err = checks[0].level == "ERROR"
        bg = t.danger_bg if is_err else t.warning_bg
        bd = t.danger if is_err else t.warning
        fg = t.on_danger_bg if is_err else t.on_warning_bg
        ui.rect(cx, y, cw, ui.px(28), fill=bg, radius=ui.px(7), border_color=bd, border_width=ui.px(1))
        ui.icon("warn", cx + ui.px(14), y + ui.px(14), ui.px(13), bd)
        msg = checks[0].message
        short_msg = (msg[:24] + "…") if len(msg) > 25 else msg
        ui.text(cx + ui.px(26), y + ui.px(8), short_msg, style="caption", color=fg)
        ui.text(cx + cw - ui.px(8), y + ui.px(8), "Fix ->", style="caption", color=bd, align="RIGHT")

        def _smart_fix(m: str = msg) -> None:
            low = m.lower()
            if "rename" in low or "input name" in low:
                set_batch_sub_tab("PIPELINE")
                props.show_step_rename = True
                set_status("Opened S2 Rename to set Input Name")
            elif "export" in low:
                set_batch_sub_tab("PIPELINE")
                props.show_step_export = True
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

    # 4. Single Primary Sage CTA: "▶ Run Batch" (radius=8px, matching Stitch)
    block_reason = ""
    if target_cnt == 0:
        block_reason = "Select at least 1 mesh object"
    elif enabled_cnt == 0:
        block_reason = "Enable at least 1 step (S1–S9)"
    elif props.export.enabled and not props.export.export_path.strip():
        block_reason = "Set Export Path in S8 Export"

    y -= g + ui.px(36)
    can_run = (not block_reason) and op_poll("fdt.batch_run")
    ui.button(
        "bt:run",
        cx,
        y,
        cw,
        ui.px(36),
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
        ui.text(cx + cw * 0.5, y, block_reason, style="caption", color=t.warning, align="CENTER")

    return y


def _step_detail_height(ui: UIBuilder, props, attr: str) -> float:
    if attr == "gen_convex":
        return ui.px(66)
    if attr == "lod":
        return ui.px(58)
    if attr == "export":
        return ui.px(82)
    if attr == "fix_name":
        return ui.px(62) if str(props.fix_name.mode) in {"FDST", "DST"} else ui.px(30)
    if attr in {"clean_scene", "fix_geometry", "mesh_cleanup"}:
        return ui.px(50)
    if attr == "bake_mlod":
        return ui.px(108 if props.bake_mlod.use_custom_bake_path else 78)
    if attr == "meta_file":
        return ui.px(30)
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
    """Draw individual rounded cards per S1-S9 step (matching Stitch 1:1)."""
    t = ui.t
    p = ui.px(10)
    hdr_h = ui.px(36)
    card_gap = ui.px(6)
    iw = cw - p * 2
    ix = cx + p

    for attr, show_prop, code, label, icon_name in _STEP_SPECS:
        step_pg = getattr(props, attr, None)
        is_on = bool(getattr(step_pg, "enabled", False)) if step_pg is not None else False
        is_open = bool(getattr(props, show_prop, False))
        s9_dep = attr == "meta_file" and not bool(props.export.enabled)
        detail_h = _step_detail_height(ui, props, attr) if is_open else (ui.px(20) if s9_dep else 0.0)

        ch = hdr_h + detail_h + (ui.px(6) if detail_h > 0 else 0.0)
        cy = y - ch
        _card(ui, cx, cy, cw, ch)

        # Header row: [chevron] [Sage step icon] [Left-aligned title] ... [Switch]
        hy = y - hdr_h
        ic_y = hy + hdr_h * 0.5
        ui.icon("chevron_d" if is_open else "chevron_r", ix + ui.px(5), ic_y, ui.px(10), t.text_muted)
        ui.icon(icon_name, ix + ui.px(22), ic_y, ui.px(14), t.accent_primary if is_on else t.text_muted)
        ui.text(
            ix + ui.px(36),
            hy + (hdr_h - ui.font_size("subhead") * 0.72) * 0.5,
            f"{code} {label}",
            style="subhead",
            color=t.text_primary if is_on else t.text_muted,
        )
        # Clean hit-only target over left side of header to toggle expand (no extra border)
        ui.hits.append(
            WidgetHit(
                widget_id=f"bt:exp:{code}",
                rect=Rect(cx, hy, cw - ui.px(52), hdr_h),
                kind="button",
                on_click=lambda sp=show_prop: setattr(props, sp, not bool(getattr(props, sp, False))),
            )
        )

        # Toggle switch on right
        def _toggle_step(pg=step_pg, st_code: str = code) -> None:
            if pg is not None:
                pg.enabled = not bool(pg.enabled)
                set_status(f"{st_code}: {'ON' if pg.enabled else 'OFF'}")

        ui.switch_row(f"bt:en:{code}", cx + cw - p - ui.px(34), hy + ui.px(6), ui.px(34), ui.px(24), "", is_on, _toggle_step)

        if s9_dep and not is_open:
            ui.icon("link_off", ix + ui.px(22), cy + ui.px(12), ui.px(11), t.text_muted)
            ui.text(ix + ui.px(36), cy + ui.px(7), "Requires S8 Export", style="caption", color=t.text_muted)
        elif is_open:
            _draw_step_body(ui, props, attr, ix, hy - ui.px(2), iw, safe_op, op_poll)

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
        # Row 1: Mode + clickable cycle button
        r1 = top_y - ui.px(24)
        ui.text(x, r1 + ui.px(6), "Mode", style="caption", color=t.text_secondary)

        def _cycle_convex_mode() -> None:
            items = [it.identifier for it in props.gen_convex.bl_rna.properties["convex_mode"].enum_items]
            if items:
                cur = str(props.gen_convex.convex_mode)
                nxt = items[(items.index(cur) + 1) % len(items)] if cur in items else items[0]
                props.gen_convex.convex_mode = nxt

        ui.button(
            "bt:s4_mode",
            x + w - ui.px(84),
            r1,
            ui.px(84),
            ui.px(24),
            str(props.gen_convex.convex_mode),
            variant="secondary",
            on_click=_cycle_convex_mode,
            radius=ui.px(6),
            style="caption",
        )
        # Row 2: Material swatch + name + folder icon button (opens Stitch GPU Modal!)
        r2 = r1 - ui.px(34)
        sw = ui.px(22)
        ui.rect(x, r2, w - ui.px(34), ui.px(28), fill=t.bg_panel, radius=ui.px(7), border_color=t.border_subtle, border_width=ui.px(1))
        ui.rect(x + ui.px(4), r2 + ui.px(3), sw, sw, fill=t.accent_soft, radius=ui.px(5), border_color=t.border_focus, border_width=ui.px(1))
        ui.icon("texture", x + ui.px(4) + sw * 0.5, r2 + ui.px(3) + sw * 0.5, ui.px(12), t.accent_primary)
        gm = props.gen_convex.gamemat.strip() or "Select Game MAT..."
        ui.text(x + ui.px(32), r2 + ui.px(8), (gm[:17] + "…") if len(gm) > 18 else gm, style="caption", color=t.text_primary if props.gen_convex.gamemat.strip() else t.text_muted)
        ui.button(
            "bt:s4_browse",
            x + w - ui.px(28),
            r2,
            ui.px(28),
            ui.px(28),
            "",
            variant="elevated",
            on_click=safe_op("fdt.gpu_gamemat_modal", "Browse S4 MAT", target="CONVEX"),
            radius=ui.px(7),
            enabled=op_poll("fdt.gpu_gamemat_modal"),
            icon_name="folder",
        )
    elif attr == "lod":
        r1 = top_y - ui.px(26)
        half = (w - ui.px(6)) * 0.5
        ui.number_box(
            "bt:s5_lod",
            x,
            r1,
            half,
            ui.px(26),
            "LOD",
            str(props.lod.lod_count),
            on_dec=lambda: setattr(props.lod, "lod_count", max(1, int(props.lod.lod_count) - 1)),
            on_inc=lambda: setattr(props.lod, "lod_count", min(8, int(props.lod.lod_count) + 1)),
            on_edit=safe_op("fdt.batch_edit_number", "Edit LOD Count", field="LOD_COUNT"),
        )
        ui.number_box(
            "bt:s5_stop",
            x + half + ui.px(6),
            r1,
            half,
            ui.px(26),
            "Stop",
            str(props.lod.lod_face_stop),
            on_dec=lambda: setattr(props.lod, "lod_face_stop", max(10, int(props.lod.lod_face_stop) - 20)),
            on_inc=lambda: setattr(props.lod, "lod_face_stop", min(5000, int(props.lod.lod_face_stop) + 20)),
            on_edit=safe_op("fdt.batch_edit_number", "Edit Face Stop", field="LOD_STOP"),
        )
        r2 = r1 - ui.px(28)
        ui.switch_row(
            "bt:s5_col",
            x,
            r2,
            w,
            ui.px(22),
            "Use Collections",
            bool(props.lod.use_collections),
            lambda: setattr(props.lod, "use_collections", not bool(props.lod.use_collections)),
        )
    elif attr == "export":
        r1 = top_y - ui.px(26)
        ep = props.export.export_path.strip() or "//exports/destruct/ (click)"
        pick_exp = safe_op("fdt.batch_pick_folder", "Pick Export Folder", target="EXPORT")
        ui.rect(x, r1, w - ui.px(32), ui.px(26), fill=t.bg_panel, radius=ui.px(6), border_color=t.danger if not props.export.export_path.strip() else t.border_subtle, border_width=ui.px(1))
        ui.text(x + ui.px(8), r1 + ui.px(7), (ep[:20] + "…") if len(ep) > 21 else ep, style="caption", color=t.danger if not props.export.export_path.strip() else t.text_secondary)
        ui.hits.append(WidgetHit(widget_id="bt:s8_path_box", rect=Rect(x, r1, w - ui.px(32), ui.px(26)), kind="button", on_click=pick_exp))
        ui.button("bt:s8_folder", x + w - ui.px(28), r1, ui.px(28), ui.px(26), "", variant="elevated", on_click=pick_exp, radius=ui.px(6), icon_name="folder")
        r2 = r1 - ui.px(26)
        ui.switch_row("bt:s8_nc", x, r2, w, ui.px(22), "Non-Compound", bool(props.export.non_compound), lambda: setattr(props.export, "non_compound", not bool(props.export.non_compound)))
        r3 = r2 - ui.px(24)
        ui.switch_row("bt:s8_hi", x, r3, w, ui.px(22), "Export Hierarchy", bool(props.export.export_scene_hierarchy), lambda: setattr(props.export, "export_scene_hierarchy", not bool(props.export.export_scene_hierarchy)))
    elif attr == "clean_scene":
        r1 = top_y - ui.px(22)
        ui.switch_row("bt:s1_bk", x, r1, w, ui.px(20), "Backup Copy", bool(props.clean_scene.backup_enabled), lambda: setattr(props.clean_scene, "backup_enabled", not bool(props.clean_scene.backup_enabled)))
        r2 = r1 - ui.px(24)
        ui.switch_row("bt:s1_uv", x, r2, w, ui.px(20), "Check UV Channels", bool(props.clean_scene.check_uv_channels), lambda: setattr(props.clean_scene, "check_uv_channels", not bool(props.clean_scene.check_uv_channels)))
    elif attr == "fix_name":
        r1 = top_y - ui.px(24)
        ui.segmented("bt:s2_mode", x, r1, w, ui.px(24), [("DEFAULT", "Def"), ("FDST", "FDST"), ("DST", "DST")], str(props.fix_name.mode), on_select=lambda k: setattr(props.fix_name, "mode", k))
        if str(props.fix_name.mode) in {"FDST", "DST"}:
            r2 = r1 - ui.px(32)
            cur_in = props.fix_name.input_name.strip()
            lbl = cur_in if cur_in else "Input Name (click to edit)..."
            ui.button(
                "bt:s2_input",
                x,
                r2,
                w,
                ui.px(26),
                lbl,
                variant="danger" if not cur_in else "elevated",
                on_click=safe_op("fdt.batch_edit_text", "Edit S2 Input Name", field="INPUT_NAME"),
                radius=ui.px(6),
                style="caption",
                align="LEFT",
            )
    elif attr == "fix_geometry":
        r1 = top_y - ui.px(22)
        ui.switch_row("bt:s3_tri", x, r1, w, ui.px(20), "Triangulate", bool(props.fix_geometry.triangulate), lambda: setattr(props.fix_geometry, "triangulate", not bool(props.fix_geometry.triangulate)))
        r2 = r1 - ui.px(24)
        ui.switch_row("bt:s3_wn", x, r2, w, ui.px(20), "Weighted Normal", bool(props.fix_geometry.weighted_normal), lambda: setattr(props.fix_geometry, "weighted_normal", not bool(props.fix_geometry.weighted_normal)))
    elif attr == "mesh_cleanup":
        r1 = top_y - ui.px(22)
        ui.switch_row("bt:s6_dm", x, r1, w, ui.px(20), "Remove Dup Mats", bool(props.mesh_cleanup.remove_duplicate_materials), lambda: setattr(props.mesh_cleanup, "remove_duplicate_materials", not bool(props.mesh_cleanup.remove_duplicate_materials)))
        r2 = r1 - ui.px(24)
        ui.switch_row("bt:s6_wn", x, r2, w, ui.px(20), "Weighted Normal", bool(props.mesh_cleanup.weighted_normal), lambda: setattr(props.mesh_cleanup, "weighted_normal", not bool(props.mesh_cleanup.weighted_normal)))
    elif attr == "bake_mlod":
        # Full S7 Bake MLOD controls: Resolution + Custom Bake Path + Path Picker + Create Basic Material
        r1 = top_y - ui.px(24)
        ui.text(x, r1 + ui.px(6), "Resolution", style="caption", color=t.text_secondary)

        def _cycle_res() -> None:
            items = [it.identifier for it in props.bake_mlod.bl_rna.properties["resolution"].enum_items]
            if items:
                cur = str(props.bake_mlod.resolution)
                props.bake_mlod.resolution = items[(items.index(cur) + 1) % len(items)] if cur in items else items[0]

        ui.button("bt:s7_res", x + w - ui.px(84), r1, ui.px(84), ui.px(24), str(props.bake_mlod.resolution), variant="secondary", on_click=_cycle_res, radius=ui.px(6), style="caption")
        r2 = r1 - ui.px(24)
        ui.switch_row("bt:s7_cp", x, r2, w, ui.px(20), "Custom Bake Path", bool(props.bake_mlod.use_custom_bake_path), lambda: setattr(props.bake_mlod, "use_custom_bake_path", not bool(props.bake_mlod.use_custom_bake_path)))
        next_y = r2
        if props.bake_mlod.use_custom_bake_path:
            next_y -= ui.px(30)
            bp = props.bake_mlod.custom_bake_path.strip() or "Set Bake Path (click)..."
            pick_bake = safe_op("fdt.batch_pick_folder", "Pick Bake Path", target="BAKE")
            ui.rect(x, next_y, w - ui.px(32), ui.px(24), fill=t.bg_panel, radius=ui.px(6), border_color=t.border_subtle, border_width=ui.px(1))
            ui.text(x + ui.px(8), next_y + ui.px(6), (bp[-20:] if len(bp) > 20 else bp), style="caption", color=t.text_secondary)
            ui.hits.append(WidgetHit(widget_id="bt:s7_path_box", rect=Rect(x, next_y, w - ui.px(32), ui.px(24)), kind="button", on_click=pick_bake))
            ui.button("bt:s7_folder", x + w - ui.px(28), next_y, ui.px(28), ui.px(24), "", variant="elevated", on_click=pick_bake, radius=ui.px(6), icon_name="folder")
        r3 = next_y - ui.px(24)
        ui.switch_row("bt:s7_cm", x, r3, w, ui.px(20), "Create Basic Material", bool(props.bake_mlod.step_create_material), lambda: setattr(props.bake_mlod, "step_create_material", not bool(props.bake_mlod.step_create_material)))
    elif attr == "meta_file":
        r1 = top_y - ui.px(22)
        if not props.export.enabled:
            ui.icon("link_off", x + ui.px(8), r1 + ui.px(10), ui.px(11), t.warning)
            ui.text(x + ui.px(20), r1 + ui.px(5), "Requires S8 Export ON", style="caption", color=t.warning)
        else:
            ui.switch_row("bt:s9_sg", x, r1, w, ui.px(20), "Auto Tag Simplygon", bool(props.meta_file.auto_tag_simplygon), lambda: setattr(props.meta_file, "auto_tag_simplygon", not bool(props.meta_file.auto_tag_simplygon)))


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
    t = ui.t
    p = ui.px(10)
    g = ui.px(8)
    iw = cw - p * 2
    ix = cx + p
    prep = props.prep
    gm = props.game_mat

    c1_h = ui.px(332)
    c1_y = y - c1_h
    _card(ui, cx, c1_y, cw, c1_h)
    cy = y - p

    cy -= ui.px(22)
    ui.switch_row("bt:chk1", ix, cy, iw, ui.px(22), "1. Debris Material Checked", bool(prep.checklist_debris_material), lambda: setattr(prep, "checklist_debris_material", not bool(prep.checklist_debris_material)))
    cy -= ui.px(24)
    ui.switch_row("bt:chk2", ix, cy, iw, ui.px(22), "2. Mesh Non-Manifold Checked", bool(prep.checklist_non_manifold), lambda: setattr(prep, "checklist_non_manifold", not bool(prep.checklist_non_manifold)))

    cy -= g + ui.px(30)
    sw = ui.px(22)
    open_prep_modal = safe_op("fdt.gpu_gamemat_modal", "Browse Game MAT", target="PREP")
    ui.rect(ix, cy, iw - ui.px(80), ui.px(30), fill=t.bg_panel, radius=ui.px(7), border_color=t.border_subtle, border_width=ui.px(1))
    ui.rect(ix + ui.px(4), cy + ui.px(4), sw, sw, fill=t.accent_soft, radius=ui.px(5), border_color=t.border_focus, border_width=ui.px(1))
    ui.icon("texture", ix + ui.px(4) + sw * 0.5, cy + ui.px(4) + sw * 0.5, ui.px(12), t.accent_primary)
    mat_txt = prep.pre_gamemat.strip() or "Select Game MAT..."
    ui.text(ix + ui.px(32), cy + ui.px(9), (mat_txt[:13] + "…") if len(mat_txt) > 14 else mat_txt, style="caption", color=t.text_primary if prep.pre_gamemat.strip() else t.text_muted)
    ui.hits.append(WidgetHit(widget_id="bt:prep_mat_box", rect=Rect(ix, cy, iw - ui.px(80), ui.px(30)), kind="button", on_click=open_prep_modal))
    ui.button("bt:prep_browse", ix + iw - ui.px(76), cy, ui.px(28), ui.px(30), "", variant="soft", on_click=open_prep_modal, radius=ui.px(7), enabled=op_poll("fdt.gpu_gamemat_modal"), icon_name="folder")
    ui.button("bt:prep_assign", ix + iw - ui.px(44), cy, ui.px(44), ui.px(30), "Assign", variant="secondary", on_click=safe_op("fdt.batch_assign_pre_gamemat", "Assign Pre-game MAT"), radius=ui.px(7), enabled=op_poll("fdt.batch_assign_pre_gamemat"), style="caption")

    # Debris Size Min (m) / Max (m) interactive controls + Overlay + Proportional Bar
    cy -= g + ui.px(26)
    half_sz = (iw - ui.px(6)) * 0.5
    ui.number_box(
        "bt:sz_min",
        ix,
        cy,
        half_sz,
        ui.px(26),
        "Min",
        f"{float(prep.size_min):.2f}m",
        on_dec=lambda: setattr(prep, "size_min", round(max(0.0, float(prep.size_min) - 0.05), 2)),
        on_inc=lambda: setattr(prep, "size_min", round(min(float(prep.size_max), float(prep.size_min) + 0.05), 2)),
        on_edit=safe_op("fdt.batch_edit_number", "Edit Min Size", field="SIZE_MIN"),
    )
    ui.number_box(
        "bt:sz_max",
        ix + half_sz + ui.px(6),
        cy,
        half_sz,
        ui.px(26),
        "Max",
        f"{float(prep.size_max):.2f}m",
        on_dec=lambda: setattr(prep, "size_max", round(max(float(prep.size_min), float(prep.size_max) - 0.25), 2)),
        on_inc=lambda: setattr(prep, "size_max", round(min(100.0, float(prep.size_max) + 0.25), 2)),
        on_edit=safe_op("fdt.batch_edit_number", "Edit Max Size", field="SIZE_MAX"),
    )

    grades = batch_size_overlay.collect_scene_size_grades(context.scene, float(prep.size_min), float(prep.size_max))
    summary = batch_size_grade.summarize_grades(grades)
    cy -= g + ui.px(28)
    ov_on = bool(prep.size_overlay_enabled)
    ui.button("bt:size_ov", ix, cy, iw, ui.px(28), "Hide Size Overlay" if ov_on else "Show Size Overlay", variant="soft" if ov_on else "secondary", on_click=safe_op("fdt.batch_toggle_size_overlay", "Toggle Size Overlay"), radius=ui.px(7), style="caption")
    cy -= ui.px(12)
    ui.stacked_bar(ix, cy, iw, ui.px(6), [(summary["small"], t.warning), (summary["ideal"], t.success), (summary["large"], t.info)])
    cy -= ui.px(16)
    ui.text(ix, cy, f"S {summary['small']}  ·  Ideal {summary['ideal']}  ·  L {summary['large']}", style="caption", color=t.text_secondary)

    cy -= g + ui.px(28)
    db_folder = gm.scan_folder.strip() or "Set Game MAT DB Folder..."
    pick_gm_dir = safe_op("fdt.batch_pick_folder", "Pick Game MAT Folder", target="GAMEMAT")
    ui.rect(ix, cy, iw - ui.px(66), ui.px(28), fill=t.bg_panel, radius=ui.px(6), border_color=t.warning if not gm.scan_folder.strip() else t.border_subtle, border_width=ui.px(1))
    ui.text(ix + ui.px(8), cy + ui.px(8), (db_folder[-18:] if len(db_folder) > 18 else db_folder), style="caption", color=t.text_secondary if gm.scan_folder.strip() else t.warning)
    ui.hits.append(WidgetHit(widget_id="bt:db_folder_box", rect=Rect(ix, cy, iw - ui.px(66), ui.px(28)), kind="button", on_click=pick_gm_dir))
    ui.button("bt:db_folder", ix + iw - ui.px(62), cy, ui.px(28), ui.px(28), "", variant="elevated", on_click=pick_gm_dir, radius=ui.px(6), icon_name="folder")
    ui.button("bt:db_scan", ix + iw - ui.px(30), cy, ui.px(30), ui.px(28), "", variant="outline", on_click=safe_op("fdt.batch_gamemat_scan", "Scan Game MAT DB"), radius=ui.px(6), icon_name="sync")

    cy -= ui.px(20)
    ui.text(ix, cy + ui.px(4), f"Game MAT DB: {gm.entry_count} entries", style="caption", color=t.warning if gm.entry_count == 0 else t.text_secondary)

    # Auto Update schedule segmented bar (OFF / STARTUP / 3H / 1D)
    cy -= ui.px(16)
    ui.text(ix, cy + ui.px(2), "Auto Update Schedule", style="caption", color=t.text_muted)
    cy -= ui.px(26)
    ui.segmented(
        "bt:gm_auto",
        ix,
        cy,
        iw,
        ui.px(24),
        [("OFF", "Off"), ("STARTUP", "Start"), ("3H", "3h"), ("1D", "1d")],
        str(getattr(gm, "auto_update", "OFF")),
        on_select=lambda k: (setattr(gm, "auto_update", k), set_status(f"Auto Update: {k}")),
    )

    # Card 2: Presets (Active Preset Selector + Preset Name + Save + Hold: Del Preset + Status feedback)
    has_status = bool(str(getattr(props, "preset_status", "") or "").strip())
    c2_h = ui.px(126 if has_status else 108)
    c2_y = c1_y - ui.px(8) - c2_h
    _card(ui, cx, c2_y, cw, c2_h)
    top_p = c2_y + c2_h - ui.px(10)

    # Active Preset cycle selector
    enum_items = batch_presets.enum_items(props, context)
    cur_preset_id = str(getattr(props, "active_preset", batch_presets.NONE_ID) or batch_presets.NONE_ID)
    cur_preset_lbl = next((lbl for ident, lbl, *_r in enum_items if ident == cur_preset_id), "(None)")

    def _cycle_preset() -> None:
        ids = [ident for ident, *_r in enum_items]
        if len(ids) <= 1:
            set_status("No saved presets yet")
            return
        nxt = ids[(ids.index(cur_preset_id) + 1) % len(ids)] if cur_preset_id in ids else ids[0]
        props.active_preset = nxt
        set_status(f"Preset: {nxt}")

    top_p -= ui.px(26)
    ui.button("bt:preset_pick", ix, top_p, iw, ui.px(26), f"Preset: {cur_preset_lbl}  ▾", variant="secondary", on_click=_cycle_preset, radius=ui.px(6), style="caption", align="LEFT")

    top_p -= ui.px(6) + ui.px(26)
    p_name = props.preset_name.strip() or "New Preset Name (click to type)..."
    ui.button("bt:preset_name", ix, top_p, iw, ui.px(26), p_name, variant="elevated", on_click=safe_op("fdt.batch_edit_text", "Edit Preset Name", field="PRESET_NAME"), radius=ui.px(6), style="caption", align="LEFT")

    top_p -= ui.px(6) + ui.px(26)
    half = (iw - ui.px(6)) * 0.5
    has_preset = cur_preset_id not in {"", batch_presets.NONE_ID}
    ui.button("bt:preset_save", ix, top_p, half, ui.px(26), "Save Preset", variant="soft", on_click=safe_op("fdt.batch_preset_save", "Save Preset"), radius=ui.px(6), style="caption")
    ui.hold_button("bt:preset_del", ix + half + ui.px(6), top_p, half, ui.px(26), "Hold: Del Preset", on_confirm=safe_op("fdt.batch_preset_delete", "Delete Preset"), duration=0.8, enabled=has_preset)

    if has_status:
        st_txt = str(props.preset_status).strip()
        ui.text(ix, c2_y + ui.px(8), (st_txt[:34] + "…") if len(st_txt) > 35 else st_txt, style="caption", color=t.success)
    return c2_y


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
    t = ui.t
    p = ui.px(10)
    g = ui.px(8)
    iw = cw - p * 2
    ix = cx + p

    counts = {"SUCCESS": 0, "WARNING": 0, "FAILED": 0}
    rows: list[tuple[str, str]] = []
    raw = str(getattr(props, "report_json", "") or "").strip()
    parse_error = False
    if raw:
        try:
            data = json.loads(raw)
            counts.update(data.get("counts", {}))
            for item in (data.get("items", []) or [])[:4]:
                rows.append((str(item.get("object", "")), str(item.get("status", "SUCCESS"))))
        except ValueError as exc:
            _LOG.warning("Batch report JSON unreadable: %s", exc)
            parse_error = True

    card_h = ui.px(124) + len(rows) * ui.px(28)
    card_y = y - card_h
    _card(ui, cx, card_y, cw, card_h)
    cy = y - p

    cy -= ui.px(32)
    kw = (iw - ui.px(8)) / 3.0
    for idx, (txt, bg, fg) in enumerate((
        (f"OK {counts['SUCCESS']}", t.success_bg, t.on_success_bg),
        (f"Warn {counts['WARNING']}", t.warning_bg, t.on_warning_bg),
        (f"Fail {counts['FAILED']}", t.danger_bg, t.on_danger_bg),
    )):
        kx = ix + idx * (kw + ui.px(4))
        ui.rect(kx, cy, kw, ui.px(32), fill=bg, radius=ui.px(7))
        ui.text(kx + kw * 0.5, cy + ui.px(10), txt, style="caption", color=fg, align="CENTER")

    if not rows:
        cy -= g + ui.px(22)
        ui.text(ix + iw * 0.5, cy + ui.px(4), "Report JSON unreadable" if parse_error else "No batch report yet", style="caption", color=t.danger if parse_error else t.text_muted, align="CENTER")
    else:
        for idx, (obj_name, status) in enumerate(rows):
            cy -= ui.px(28)
            var = "danger" if status == "FAILED" else ("elevated" if status == "WARNING" else "secondary")
            ui.button(f"bt:res:{idx}", ix, cy + ui.px(2), iw, ui.px(24), f"{obj_name}  [Select]", variant=var, on_click=safe_op("fdt.batch_select_object", f"Select {obj_name}", object_name=obj_name), radius=ui.px(6), style="caption", align="LEFT")

    cy -= g + ui.px(28)
    half = (iw - ui.px(6)) * 0.5
    ui.button("bt:open_res", ix, cy, half, ui.px(28), "Open Results", variant="outline", on_click=safe_op("fdt.batch_open_results", "Open Results"), radius=ui.px(7), enabled=op_poll("fdt.batch_open_results"), style="caption")
    ui.hold_button("bt:clear_res", ix + half + ui.px(6), cy, half, ui.px(28), "Hold: Clear", on_confirm=safe_op("fdt.batch_clear_report", "Clear Report"), duration=0.8, enabled=bool(raw))
    return card_y


def _draw_running_steps_list(ui: UIBuilder, props, cx: float, y: float, cw: float) -> float:
    """Match Stitch 04d: individual step cards with done/active-spinner/queued/skipped icons."""
    t = ui.t
    row_h = ui.px(34)
    gap = ui.px(6)
    cur_label = str(getattr(props, "progress_label", "") or "")
    cur_step = str(getattr(props, "progress_step", "") or "")

    # Determine which step index is currently active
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
        if is_active:
            ui.rect(cx, y, cw, row_h, fill=t.accent_soft, radius=ui.px(9), border_color=t.border_focus, border_width=ui.px(1.2))
            ic_col = t.accent_primary
            tx_col = t.text_primary
        else:
            ui.rect(cx, y, cw, row_h, fill=t.bg_card, radius=ui.px(9), border_color=t.border_subtle, border_width=ui.px(1))
            ic_col = t.text_secondary if is_done else t.text_muted
            tx_col = t.text_secondary if is_done else t.text_muted

        mid_y = y + row_h * 0.5
        ui.icon(icon_name, cx + ui.px(18), mid_y, ui.px(14), ic_col)
        ui.text(cx + ui.px(34), y + (row_h - ui.font_size("subhead") * 0.72) * 0.5, f"{code} {label}", style="subhead", color=tx_col)

        rx = cx + cw - ui.px(18)
        if is_active:
            ui.spinner(rx, mid_y, ui.px(6), t.accent_primary)
        elif is_done:
            ui.icon("check_circle", rx, mid_y, ui.px(14), t.success)
        elif is_on:
            ui.icon("clock", rx, mid_y, ui.px(13), t.text_muted)
        else:
            ui.icon("skip_circle", rx, mid_y, ui.px(13), t.text_muted)

        y -= gap
    return y + gap
