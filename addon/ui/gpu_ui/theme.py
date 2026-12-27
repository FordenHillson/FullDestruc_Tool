"""Design token loader reading ``docs/ui_spec/design_tokens.json`` (Single Source of Truth)."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import Any

_LOG = logging.getLogger(__name__)

RGBA = tuple[float, float, float, float]


def _srgb_chan_to_linear(c: float) -> float:
    if c <= 0.04045:
        return c / 12.92
    return ((c + 0.055) / 1.055) ** 2.4


def srgb_to_linear_rgba(rgba: RGBA) -> RGBA:
    """Convert sRGB 0..1 RGBA to Linear RGB (for Blender 3D Viewport 'WINDOW' framebuffer)."""
    return (
        _srgb_chan_to_linear(rgba[0]),
        _srgb_chan_to_linear(rgba[1]),
        _srgb_chan_to_linear(rgba[2]),
        rgba[3],
    )


def hex_to_rgba(hex_str: str, alpha: float = 1.0) -> RGBA:
    """Convert ``#RRGGBB`` (or ``#RRGGBBAA``) hex string to 0..1 RGBA tuple."""
    s = hex_str.strip().lstrip("#")
    if len(s) == 6:
        r = int(s[0:2], 16) / 255.0
        g = int(s[2:4], 16) / 255.0
        b = int(s[4:6], 16) / 255.0
        return (r, g, b, alpha)
    if len(s) == 8:
        r = int(s[0:2], 16) / 255.0
        g = int(s[2:4], 16) / 255.0
        b = int(s[4:6], 16) / 255.0
        a = int(s[6:8], 16) / 255.0
        return (r, g, b, a)
    raise ValueError(f"Invalid hex color: {hex_str!r}")


_DEFAULT_TOKENS: dict[str, Any] = {
    "color": {
        "bg": {
            "canvas": "#121316",
            "panel": "#181A1F",
            "card": "#1F2228",
            "elevated": "#1F2228",
            "input": "#1F2228",
            "control": "#262A32",
            "control_hover": "#2E333D",
        },
        "border": {
            "subtle": "#262A32",
            "default": "#383E4A",
            "focus": "#9CC29B",
        },
        "text": {
            "primary": "#F2F4F8",
            "secondary": "#B5BCC9",
            "muted": "#8D95A5",
            "on_accent": "#121316",
        },
        "accent": {
            "primary": "#9CC29B",
            "primary_hover": "#84B083",
            "soft": "#1E2D22",
            "on_soft": "#C5EDC3",
            "vivid": "#B6FF1A",
        },
        "status": {
            "danger": "#E56B6F",
            "danger_bg": "#361E22",
            "on_danger_bg": "#FFDAD9",
            "success": "#52C48A",
            "success_bg": "#1B3126",
            "on_success_bg": "#88F9BA",
            "warning": "#E5A94C",
            "warning_bg": "#352A1A",
            "on_warning_bg": "#FFDDB1",
            "info": "#5EA2F5",
            "info_bg": "#1C2A3D",
            "on_info_bg": "#D3E3FF",
        },
    },
    "spacing": {"xs": 4, "sm": 8, "md": 16, "lg": 24},
    "radius": {"sm": 6, "md": 8, "lg": 12, "pill": 999},
    "typography": {
        "font_family": "Inter",
        "scale": {
            "large_title": {"size": 24, "line_height": 30, "weight": 700},
            "title_1": {"size": 18, "line_height": 24, "weight": 700},
            "title_2": {"size": 15, "line_height": 20, "weight": 600},
            "headline": {"size": 13, "line_height": 18, "weight": 600},
            "body": {"size": 12, "line_height": 17, "weight": 400},
            "subhead": {"size": 12, "line_height": 15, "weight": 500},
            "caption": {"size": 12, "line_height": 14, "weight": 400},
        },
    },
    "layout": {
        "panel_width": 320,
        "panel_min_width": 260,
        "rail_width": 48,
        "card_padding": 12,
        "section_gap": 16,
        "control_height": 32,
        "hero_height": 36,
    },
}


_LIGHT_COLOR_TOKENS: dict[str, Any] = {
    "bg": {
        "canvas": "#F4F5F7",
        "panel": "#FFFFFF",
        "card": "#EEF0F4",
        "elevated": "#F7F8FA",
        "input": "#FFFFFF",
        "control": "#E2E6EE",
        "control_hover": "#D5DBE6",
    },
    "border": {
        "subtle": "#E2E6EE",
        "default": "#CFD5E0",
        "focus": "#4F8A5B",
    },
    "text": {
        "primary": "#15181E",
        "secondary": "#4A5260",
        "muted": "#6B7280",
        "on_accent": "#FFFFFF",
    },
    "accent": {
        "primary": "#4F8A5B",
        "primary_hover": "#41754C",
        "soft": "#E2F1E5",
        "on_soft": "#24542E",
        "vivid": "#6EA800",
    },
    "status": {
        "danger": "#C93B40",
        "danger_bg": "#FDECEC",
        "on_danger_bg": "#8E1F24",
        "success": "#238A53",
        "success_bg": "#E5F6EC",
        "on_success_bg": "#155D37",
        "warning": "#B97312",
        "warning_bg": "#FDF3E2",
        "on_warning_bg": "#7D4C08",
        "info": "#2563EB",
        "info_bg": "#EBF2FE",
        "on_info_bg": "#1E40AF",
    },
}


@dataclass(frozen=True)
class DesignTokens:
    """Resolved RGBA & metric tokens for the GPU N-Panel renderer."""

    bg_panel: RGBA
    bg_card: RGBA
    bg_elevated: RGBA
    bg_input: RGBA
    bg_control: RGBA
    bg_control_hover: RGBA
    border_subtle: RGBA
    border_default: RGBA
    border_focus: RGBA
    text_primary: RGBA
    text_secondary: RGBA
    text_muted: RGBA
    text_on_accent: RGBA
    accent_primary: RGBA
    accent_primary_hover: RGBA
    accent_soft: RGBA
    on_accent_soft: RGBA
    accent_vivid: RGBA
    danger: RGBA
    danger_bg: RGBA
    on_danger_bg: RGBA
    success: RGBA
    success_bg: RGBA
    on_success_bg: RGBA
    warning: RGBA
    warning_bg: RGBA
    on_warning_bg: RGBA
    info: RGBA
    info_bg: RGBA
    on_info_bg: RGBA
    spacing_xs: float
    spacing_sm: float
    spacing_md: float
    spacing_lg: float
    radius_sm: float
    radius_md: float
    radius_lg: float
    radius_pill: float
    type_scale: dict[str, tuple[float, float]]
    source_path: str
    accent_mode: str = "sage"
    theme_mode: str = "dark"


def _find_tokens_json() -> Path | None:
    """Locate ``docs/ui_spec/design_tokens.json`` relative to the repo or addon."""
    here = Path(__file__).resolve()
    candidates = (
        here.parents[3] / "docs" / "ui_spec" / "design_tokens.json",
        here.parents[2] / "resources" / "design_tokens.json",
    )
    for path in candidates:
        if path.is_file():
            return path
    return None


def linearize_tokens(tokens: DesignTokens) -> DesignTokens:
    """Return a copy of ``DesignTokens`` with all RGBA fields converted from sRGB to Linear RGB."""
    updates: dict[str, Any] = {}
    for f in fields(tokens):
        val = getattr(tokens, f.name)
        if isinstance(val, tuple) and len(val) == 4 and all(isinstance(v, (int, float)) for v in val):
            updates[f.name] = srgb_to_linear_rgba(val)
    return replace(tokens, **updates)


def load_design_tokens(
    accent_mode: str = "sage",
    json_path: Path | None = None,
    theme_mode: str = "dark",
) -> DesignTokens:
    """Load tokens from ``design_tokens.json`` (falling back to embedded defaults)."""
    resolved = json_path if json_path is not None else _find_tokens_json()
    raw = _DEFAULT_TOKENS
    source = "embedded"
    if resolved is not None and resolved.is_file():
        try:
            raw = json.loads(resolved.read_text(encoding="utf-8"))
            source = str(resolved)
        except (OSError, json.JSONDecodeError) as exc:
            _LOG.warning("Failed to parse %s (%s); using embedded tokens", resolved, exc)

    is_light = theme_mode.lower() == "light"
    c = _LIGHT_COLOR_TOKENS if is_light else raw["color"]
    sp = raw["spacing"]
    rd = raw["radius"]
    ty = raw["typography"]["scale"]

    use_lime = accent_mode.lower() == "lime"
    accent_primary = hex_to_rgba(c["accent"]["vivid"] if use_lime else c["accent"]["primary"])
    accent_hover = hex_to_rgba("#5B8C00" if (use_lime and is_light) else ("#9FE60F" if use_lime else c["accent"]["primary_hover"]))
    accent_soft = hex_to_rgba("#ECF7D4" if (use_lime and is_light) else ("#222E12" if use_lime else c["accent"]["soft"]))
    border_focus = accent_primary

    return DesignTokens(
        bg_panel=hex_to_rgba(c["bg"]["panel"]),
        bg_card=hex_to_rgba(c["bg"]["card"]),
        bg_elevated=hex_to_rgba(c["bg"]["elevated"]),
        bg_input=hex_to_rgba(c["bg"]["input"]),
        bg_control=hex_to_rgba(c["bg"]["control"]),
        bg_control_hover=hex_to_rgba(c["bg"]["control_hover"]),
        border_subtle=hex_to_rgba(c["border"]["subtle"]),
        border_default=hex_to_rgba(c["border"]["default"]),
        border_focus=border_focus,
        text_primary=hex_to_rgba(c["text"]["primary"]),
        text_secondary=hex_to_rgba(c["text"]["secondary"]),
        text_muted=hex_to_rgba(c["text"]["muted"]),
        text_on_accent=hex_to_rgba(c["text"]["on_accent"]),
        accent_primary=accent_primary,
        accent_primary_hover=accent_hover,
        accent_soft=accent_soft,
        on_accent_soft=hex_to_rgba(c["accent"].get("on_soft", "#24542E" if is_light else "#C5EDC3") if not use_lime else ("#3F6200" if is_light else "#E2FF9E")),
        accent_vivid=hex_to_rgba(c["accent"]["vivid"]),
        danger=hex_to_rgba(c["status"]["danger"]),
        danger_bg=hex_to_rgba(c["status"]["danger_bg"]),
        on_danger_bg=hex_to_rgba(c["status"].get("on_danger_bg", "#8E1F24" if is_light else "#FFDAD9")),
        success=hex_to_rgba(c["status"]["success"]),
        success_bg=hex_to_rgba(c["status"]["success_bg"]),
        on_success_bg=hex_to_rgba(c["status"].get("on_success_bg", "#155D37" if is_light else "#88F9BA")),
        warning=hex_to_rgba(c["status"]["warning"]),
        warning_bg=hex_to_rgba(c["status"]["warning_bg"]),
        on_warning_bg=hex_to_rgba(c["status"].get("on_warning_bg", "#7D4C08" if is_light else "#FFDDB1")),
        info=hex_to_rgba(c["status"]["info"]),
        info_bg=hex_to_rgba(c["status"]["info_bg"]),
        on_info_bg=hex_to_rgba(c["status"].get("on_info_bg", "#1E40AF" if is_light else "#D3E3FF")),
        spacing_xs=float(sp["xs"]),
        spacing_sm=float(sp["sm"]),
        spacing_md=float(sp["md"]),
        spacing_lg=float(sp["lg"]),
        radius_sm=float(rd["sm"]),
        radius_md=float(rd["md"]),
        radius_lg=float(rd["lg"]),
        radius_pill=float(rd["pill"]),
        type_scale={
            **{k: (float(v["size"]), float(v["line_height"])) for k, v in ty.items()},
            "mono": (12.0, 15.0),
        },
        source_path=source,
        accent_mode="lime" if use_lime else "sage",
        theme_mode="light" if is_light else "dark",
    )
