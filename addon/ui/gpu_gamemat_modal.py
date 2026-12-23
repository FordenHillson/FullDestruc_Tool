"""1:1 Stitch-matched Custom GPU Game MAT Picker Modal (``fdt.gpu_gamemat_modal``).

Draws a centered 420px dark SDF overlay modal over the 3D Viewport with live keyboard
search, pill category chips, colored material swatches, scrollable list, and
``Assigned`` preview strip matching Stitch node ``node_9758664759889684813``.
"""

from __future__ import annotations

import logging

import bpy
from bpy.props import EnumProperty

from ..core import batch_common, batch_gamemat
from ..ops.batch_gamemat_picker import filter_gamemat_entries
from .gpu_ui.shader import SDFBatchRenderer
from .gpu_ui.theme import RGBA, linearize_tokens, load_design_tokens
from .gpu_ui.widgets import Rect, UIBuilder, WidgetHit

_LOG = logging.getLogger(__name__)

_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("ALL", "All"),
    ("CONCRETE", "Concrete"),
    ("BRICK", "Brick"),
    ("METAL", "Metal"),
    ("WOOD", "Wood"),
)


def _swatch_style(entry: batch_gamemat.GameMatEntry, t) -> tuple[RGBA, RGBA, str]:
    hay = f"{entry.name} {entry.resource_path}".lower()
    if any(k in hay for k in ("brick", "masonry", "tile")):
        return (t.warning_bg, t.warning, "brick")
    if any(k in hay for k in ("metal", "steel", "iron", "rebar")):
        return (t.info_bg, t.info, "rebar")
    if any(k in hay for k in ("wood", "timber", "plank")):
        return (t.danger_bg, t.danger, "damage")
    return (t.accent_soft, t.accent_primary, "texture")


class FDT_OT_gpu_gamemat_modal(bpy.types.Operator):
    """Custom GPU SDF Game MAT Picker Modal matching Stitch 04e 1:1."""

    bl_idname = "fdt.gpu_gamemat_modal"
    bl_label = "Select Game Material (GPU)"
    bl_description = "Open the custom GPU Game MAT Picker modal"
    bl_options = {"REGISTER", "UNDO"}

    target: EnumProperty(
        name="Target",
        items=(("PREP", "Prep", ""), ("CONVEX", "Convex", "")),
        default="PREP",
    )

    _handle = None
    _timer = None
    _area = None
    _win_region = None
    _renderer: SDFBatchRenderer | None = None
    _tokens = None
    _builder: UIBuilder | None = None
    _hits: list = None
    _all_entries: list = None
    _filtered: list = None
    _query: str = ""
    _category: str = "ALL"
    _selected_idx: int = 0
    _scroll: int = 0
    _hovered_id: str | None = None
    _search_focused: bool = True
    _caret_on: bool = True
    _cursor_mode: str = "DEFAULT"
    _modal_rect: Rect = Rect(0, 0, 0, 0)

    def _reload_db(self) -> None:
        self._all_entries = batch_gamemat.load_database()
        self._apply_filter()

    def _apply_filter(self) -> None:
        self._filtered = filter_gamemat_entries(self._all_entries or [], self._query, self._category)
        self._scroll = 0
        if self._selected_idx >= len(self._filtered):
            self._selected_idx = max(0, len(self._filtered) - 1)

    def _find_view3d_window(self, context):
        screen = getattr(context, "screen", None)
        if screen is None and getattr(context, "window", None) is not None:
            screen = context.window.screen
        if screen is None:
            return (None, None)
        for area in screen.areas:
            if area.type != "VIEW_3D":
                continue
            for reg in area.regions:
                if reg.type == "WINDOW" and reg.width > 1:
                    return (area, reg)
        return (None, None)

    def _redraw_modal(self) -> None:
        if self._win_region is not None:
            self._win_region.tag_redraw()
        elif self._area is not None:
            self._area.tag_redraw()

    def _cleanup(self, context) -> None:
        if self._timer is not None:
            try:
                context.window_manager.event_timer_remove(self._timer)
            except (RuntimeError, ValueError) as exc:
                _LOG.warning("Failed to remove modal blink timer: %s", exc)
            self._timer = None
        if getattr(context, "window", None) is not None and self._cursor_mode != "DEFAULT":
            context.window.cursor_set("DEFAULT")
            self._cursor_mode = "DEFAULT"
        if self._handle is not None:
            try:
                bpy.types.SpaceView3D.draw_handler_remove(self._handle, "WINDOW")
            except (RuntimeError, ValueError) as exc:
                _LOG.warning("Failed to remove modal draw handler: %s", exc)
            self._handle = None
        if self._renderer is not None:
            self._renderer.clear()
        self._redraw_modal()
        self._area = None
        self._win_region = None

    def invoke(self, context, event):
        area, win_region = self._find_view3d_window(context)
        if area is None or win_region is None:
            return bpy.ops.fdt.batch_gamemat_picker("INVOKE_DEFAULT", target=self.target)
        self._area = area
        self._win_region = win_region
        # 3D Viewport 'WINDOW' region uses a Linear framebuffer (sRGB-encoded on display),
        # so convert sRGB DesignTokens -> Linear RGB to match the N-Panel ('UI' region) 1:1.
        self._tokens = linearize_tokens(load_design_tokens("sage"))
        self._renderer = SDFBatchRenderer()
        self._hits = []
        self._query = ""
        self._category = "ALL"
        self._selected_idx = 0
        self._scroll = 0
        self._hovered_id = None
        self._search_focused = True
        self._caret_on = True
        self._cursor_mode = "DEFAULT"
        self._reload_db()
        self._handle = bpy.types.SpaceView3D.draw_handler_add(self._draw, (), "WINDOW", "POST_PIXEL")
        self._timer = context.window_manager.event_timer_add(0.5, window=context.window)
        context.window_manager.modal_handler_add(self)
        self._redraw_modal()
        return {"RUNNING_MODAL"}

    def _confirm_selection(self, context) -> bool:
        props = getattr(context.scene, "fdt_batch", None)
        if props is None or not self._filtered or not (0 <= self._selected_idx < len(self._filtered)):
            return False
        chosen = self._filtered[self._selected_idx]
        if self.target == "CONVEX":
            props.gen_convex.gamemat = chosen.material_name
            self.report({"INFO"}, f"S4 Convex MAT set: {chosen.material_name}")
            return True
        props.prep.pre_gamemat = chosen.material_name
        assigned = 0
        for obj in getattr(context, "selected_objects", []) or []:
            if obj.type == "MESH":
                obj[batch_common.PRE_GAMEMAT_PROP] = chosen.material_name
                batch_gamemat.assign_game_material(obj, chosen, replace_all=False)
                assigned += 1
        self.report({"INFO"}, f"Selected {chosen.material_name} (assigned to {assigned} mesh(es))")
        return True

    def _draw(self) -> None:
        context = bpy.context
        region = getattr(context, "region", None) or self._win_region
        if region is None or self._renderer is None:
            return
        if self._win_region is not None and region != self._win_region:
            return
        w, h = float(region.width), float(region.height)
        scale = float(getattr(context.preferences.system, "ui_scale", 1.0))
        t = self._tokens
        self._renderer.clear()
        ui = UIBuilder(tokens=t, renderer=self._renderer, scale=scale, hovered_id=self._hovered_id)

        # Dimmed backdrop (Linear RGB for WINDOW framebuffer)
        ui.rect(0, 0, w, h, fill=(0.002, 0.002, 0.003, 0.65))

        mw = min(w - ui.px(32), ui.px(420))
        mh = min(h - ui.px(40), ui.px(540))
        mx = (w - mw) * 0.5
        my = (h - mh) * 0.5
        self._modal_rect = Rect(mx, my, mw, mh)
        pad = ui.px(16)
        ix = mx + pad
        iw = mw - pad * 2

        ui.rect(mx, my, mw, mh, fill=t.bg_panel, radius=ui.px(12), border_color=t.border_default, border_width=ui.px(1))

        # Header: Title + entries pill + Folder + Sync + Close
        y = my + mh - pad - ui.px(24)
        ui.text(ix, y + ui.px(4), "Select Game Material", style="title_2", color=t.text_primary)
        cnt_txt = f"{len(self._all_entries or [])} entries"
        ui.rect(ix + ui.px(158), y + ui.px(2), ui.px(74), ui.px(20), fill=t.bg_control, radius=ui.px(999))
        ui.text(ix + ui.px(195), y + ui.px(6), cnt_txt, style="caption", color=t.text_secondary, align="CENTER")

        ui.button("gm:close", mx + mw - pad - ui.px(26), y, ui.px(26), ui.px(26), "×", variant="ghost", radius=ui.px(6))
        ui.button("gm:scan", mx + mw - pad - ui.px(58), y, ui.px(26), ui.px(26), "", variant="outline", radius=ui.px(6), icon_name="sync")
        ui.button("gm:folder", mx + mw - pad - ui.px(90), y, ui.px(26), ui.px(26), "", variant="outline", radius=ui.px(6), icon_name="folder")

        # Divider
        y -= ui.px(10)
        ui.rect(mx, y, mw, ui.px(1), fill=t.border_subtle)

        # Focused Sage Search Input with clickable focus + blinking caret
        y -= ui.px(12) + ui.px(34)
        search_border = t.border_focus if self._search_focused else t.border_default
        ui.rect(ix, y, iw, ui.px(34), fill=t.bg_card, radius=ui.px(8), border_color=search_border, border_width=ui.px(1.4 if self._search_focused else 1.0))
        ui.hits.append(WidgetHit(widget_id="gm:search", rect=Rect(ix, y, iw, ui.px(34)), kind="button"))
        if self._query:
            q_txt = self._query + ("|" if (self._search_focused and self._caret_on) else "")
            ui.text(ix + ui.px(12), y + ui.px(10), q_txt, style="body", color=t.text_primary)
            ui.button("gm:clear", ix + iw - ui.px(28), y + ui.px(4), ui.px(24), ui.px(26), "×", variant="ghost", radius=ui.px(6))
        else:
            if self._search_focused and self._caret_on:
                ui.rect(ix + ui.px(11), y + ui.px(8), ui.px(1.6), ui.px(18), fill=t.accent_primary, radius=ui.px(1))
            ui.text(ix + ui.px(16), y + ui.px(10), "Search by name, folder, or GUID...", style="body", color=t.text_muted)

        # Category Pill Chips
        y -= ui.px(10) + ui.px(26)
        cx = ix
        for key, lbl in _CATEGORIES:
            cw = ui.px(max(44, len(lbl) * 7 + 20))
            is_act = key == self._category
            ui.button(
                f"gm:cat:{key}",
                cx,
                y,
                cw,
                ui.px(26),
                lbl,
                variant="soft" if is_act else "outline",
                radius=ui.px(999),
                style="caption",
            )
            cx += cw + ui.px(6)

        # Divider
        y -= ui.px(10)
        ui.rect(mx, y, mw, ui.px(1), fill=t.border_subtle)

        # Footer area reserved at bottom
        footer_h = ui.px(86)
        list_top = y - ui.px(10)
        list_bot = my + footer_h
        row_h = ui.px(48)
        row_gap = ui.px(6)
        max_vis = max(1, int((list_top - list_bot) // (row_h + row_gap)))

        if not self._all_entries:
            cy = (list_top + list_bot) * 0.5
            ui.text(mx + mw * 0.5, cy + ui.px(14), "No Game MATs loaded yet", style="headline", color=t.warning, align="CENTER")
            ui.text(mx + mw * 0.5, cy - ui.px(6), "Click the Folder icon above to pick your Game MAT folder", style="caption", color=t.text_muted, align="CENTER")
        elif not self._filtered:
            cy = (list_top + list_bot) * 0.5
            ui.text(mx + mw * 0.5, cy, "No materials match your search", style="body", color=t.text_muted, align="CENTER")
        else:
            ry = list_top
            visible = self._filtered[self._scroll : self._scroll + max_vis]
            for local_i, entry in enumerate(visible):
                abs_i = self._scroll + local_i
                ry -= row_h
                is_sel = abs_i == self._selected_idx
                bg = t.accent_soft if is_sel else t.bg_card
                bd = t.border_focus if is_sel else t.border_subtle
                ui.rect(ix, ry, iw, row_h, fill=bg, radius=ui.px(8), border_color=bd, border_width=ui.px(1.2 if is_sel else 1.0))

                sw_bg, sw_fg, sw_ic = _swatch_style(entry, t)
                sw = ui.px(28)
                ui.rect(ix + ui.px(10), ry + (row_h - sw) * 0.5, sw, sw, fill=sw_bg, radius=ui.px(6), border_color=sw_fg, border_width=ui.px(1))
                ui.icon(sw_ic, ix + ui.px(10) + sw * 0.5, ry + row_h * 0.5, ui.px(14), sw_fg)

                ui.text(ix + ui.px(48), ry + ui.px(26), entry.name, style="subhead", color=t.text_primary)
                path_short = (entry.resource_path[:30] + "…") if len(entry.resource_path) > 31 else entry.resource_path
                ui.text(ix + ui.px(48), ry + ui.px(9), path_short or "Game MAT", style="caption", color=t.text_muted)
                short_guid = entry.guid[:8] if len(entry.guid) > 8 else entry.guid
                ui.text(ix + iw - ui.px(10), ry + ui.px(18), short_guid, style="caption", color=t.on_accent_soft if is_sel else t.text_secondary, align="RIGHT")

                ui.hits.append(WidgetHit(widget_id=f"gm:row:{abs_i}", rect=Rect(ix, ry, iw, row_h), kind="button"))
                ry -= row_gap

        # Footer: Assigned preview strip + Cancel + Select & Assign (Sage)
        ui.rect(mx, my + footer_h, mw, ui.px(1), fill=t.border_subtle)
        sel_name = self._filtered[self._selected_idx].material_name if (self._filtered and 0 <= self._selected_idx < len(self._filtered)) else "None selected"
        ui.text(ix, my + footer_h - ui.px(22), "Assigned", style="caption", color=t.text_muted)
        ui.text(ix + iw, my + footer_h - ui.px(22), (sel_name[:34] + "…") if len(sel_name) > 35 else sel_name, style="caption", color=t.text_primary, align="RIGHT")

        by = my + ui.px(14)
        ui.button("gm:assign", ix + iw - ui.px(136), by, ui.px(136), ui.px(34), "Select & Assign", variant="primary", radius=ui.px(8), enabled=bool(self._filtered), style="headline")
        ui.button("gm:cancel", ix + iw - ui.px(214), by, ui.px(70), ui.px(34), "Cancel", variant="outline", radius=ui.px(8), style="subhead")

        self._builder = ui
        self._hits = ui.hits
        self._renderer.draw()
        ui.flush_text()

    def modal(self, context, event):
        region = self._win_region
        if region is None:
            self._cleanup(context)
            return {"CANCELLED"}

        if event.type == "TIMER":
            if self._search_focused:
                self._caret_on = not self._caret_on
                self._redraw_modal()
            return {"RUNNING_MODAL"}

        if event.type == "ESC" and event.value == "PRESS":
            self._cleanup(context)
            return {"CANCELLED"}

        if event.type in {"RET", "NUMPAD_ENTER"} and event.value == "PRESS":
            self._confirm_selection(context)
            self._cleanup(context)
            return {"FINISHED"}

        # Live keyboard typing & list navigation
        if event.value == "PRESS":
            if event.type == "UP_ARROW" and self._filtered:
                self._selected_idx = max(0, self._selected_idx - 1)
                if self._selected_idx < self._scroll:
                    self._scroll = self._selected_idx
                self._redraw_modal()
                return {"RUNNING_MODAL"}
            if event.type == "DOWN_ARROW" and self._filtered:
                self._selected_idx = min(len(self._filtered) - 1, self._selected_idx + 1)
                if self._selected_idx >= self._scroll + 5:
                    self._scroll = self._selected_idx - 4
                self._redraw_modal()
                return {"RUNNING_MODAL"}
            if event.type == "BACK_SPACE":
                self._search_focused = True
                self._caret_on = True
                if self._query:
                    self._query = "" if event.ctrl else self._query[:-1]
                    self._apply_filter()
                    self._redraw_modal()
                return {"RUNNING_MODAL"}
            if event.unicode and event.unicode.isprintable() and not event.ctrl and not event.alt:
                self._search_focused = True
                self._caret_on = True
                self._query += event.unicode
                self._apply_filter()
                self._redraw_modal()
                return {"RUNNING_MODAL"}

        rx = event.mouse_x - region.x
        ry = event.mouse_y - region.y

        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            if self._filtered:
                step = 1 if event.type == "WHEELDOWNMOUSE" else -1
                self._scroll = max(0, min(max(0, len(self._filtered) - 4), self._scroll + step))
                self._redraw_modal()
            return {"RUNNING_MODAL"}

        hit = None
        for h_item in reversed(self._hits or []):
            if h_item.rect.contains(rx, ry):
                hit = h_item
                break

        if event.type == "MOUSEMOVE":
            new_hov = hit.widget_id if hit is not None else None
            desired_cursor = "TEXT" if new_hov == "gm:search" else "DEFAULT"
            if getattr(context, "window", None) is not None and desired_cursor != self._cursor_mode:
                context.window.cursor_set(desired_cursor)
                self._cursor_mode = desired_cursor
            if new_hov != self._hovered_id:
                self._hovered_id = new_hov
                self._redraw_modal()
            return {"RUNNING_MODAL"}

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            if not self._modal_rect.contains(rx, ry):
                self._cleanup(context)
                return {"CANCELLED"}
            if hit is None:
                self._search_focused = False
                self._redraw_modal()
                return {"RUNNING_MODAL"}
            wid = hit.widget_id
            if wid == "gm:search":
                self._search_focused = True
                self._caret_on = True
                self._redraw_modal()
                return {"RUNNING_MODAL"}
            if wid == "gm:clear":
                self._query = ""
                self._search_focused = True
                self._caret_on = True
                self._apply_filter()
                self._redraw_modal()
                return {"RUNNING_MODAL"}
            if wid in {"gm:close", "gm:cancel"}:
                self._cleanup(context)
                return {"CANCELLED"}
            if wid == "gm:assign":
                self._confirm_selection(context)
                self._cleanup(context)
                return {"FINISHED"}
            if wid == "gm:scan":
                props = getattr(context.scene, "fdt_batch", None)
                if props is not None:
                    summary = batch_gamemat.scan_and_update(props.game_mat)
                    self.report({"INFO" if summary.get("ok") else "WARNING"}, summary.get("message", "Scan finished"))
                self._reload_db()
                self._redraw_modal()
                return {"RUNNING_MODAL"}
            if wid == "gm:folder":
                tgt = self.target
                self._cleanup(context)
                bpy.ops.fdt.batch_pick_folder("INVOKE_DEFAULT", target="GAMEMAT", reopen_modal_target=tgt)
                return {"CANCELLED"}
            if wid.startswith("gm:cat:"):
                self._category = wid.split(":", 2)[2]
                self._apply_filter()
                self._redraw_modal()
                return {"RUNNING_MODAL"}
            if wid.startswith("gm:row:"):
                self._selected_idx = int(wid.split(":", 2)[2])
                self._redraw_modal()
                return {"RUNNING_MODAL"}

        return {"RUNNING_MODAL"}


CLASSES = (FDT_OT_gpu_gamemat_modal,)


def register() -> None:
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister() -> None:
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
