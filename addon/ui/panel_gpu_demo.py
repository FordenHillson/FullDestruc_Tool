"""Tier B Isolated GPU N-Panel POC ('FDT UI POC' tab) driven by ``design_tokens.json``.

Mirrors FullDestruc_Tool's real 8-tool N-Panel without modifying ``panel_n.py``.
"""

from __future__ import annotations

import logging
from typing import Callable

import bpy

from ..core import apple_bite
from . import gpu_batch_view
from .gpu_ui import GPUNPanelHost, UIBuilder, get_active_host

_LOG = logging.getLogger(__name__)

_TAB_CATEGORY = "FDT UI POC"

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

    # Header bar: Title (headline-md 18px) + Sage/Lime toggle + live draw ms badge + bottom outline divider
    hdr_h = ui.px(30)
    y -= hdr_h
    ui.text(cx, y + ui.px(7), tool_title, style="title_1", color=t.text_primary)

    accent_w = ui.px(44)
    accent_lbl = "Lime" if t.accent_mode == "sage" else "Sage"
    host = get_active_host()

    def _toggle_accent() -> None:
        if host is not None:
            next_mode = "lime" if host.tokens.accent_mode == "sage" else "sage"
            host.set_accent(next_mode)
            _set_status(f"Theme: {next_mode.upper()}")

    ui.button(
        "hdr:accent",
        cx + cw - accent_w,
        y + ui.px(4),
        accent_w,
        ui.px(22),
        accent_lbl,
        variant="soft",
        on_click=_toggle_accent,
        radius=ui.px(6),
        style="caption",
    )

    ms_txt = f"{host.last_draw_ms:.2f}ms" if host is not None else "0.00ms"
    ms_w = ui.px(46)
    ui.rect(cx + cw - accent_w - ms_w - ui.px(4), y + ui.px(4), ms_w, ui.px(22), fill=t.success_bg, radius=ui.px(6))
    ui.text(
        cx + cw - accent_w - ms_w * 0.5 - ui.px(4),
        y + ui.px(9),
        ms_txt,
        style="caption",
        color=t.success,
        align="CENTER",
    )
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
