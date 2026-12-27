"""BLF Font Manager for Inter, Source Code Pro, and Material Symbols Outlined.

Loads bundled TrueType fonts from ``addon/resources/fonts/`` via ``blf.load()``
with automatic fallback to Blender's default font (``0``) when unavailable.
"""

from __future__ import annotations

import logging
from pathlib import Path

import blf

_LOG = logging.getLogger(__name__)

_FONT_FILES: dict[str, str] = {
    "regular": "Inter-Regular.ttf",
    "medium": "Inter-Medium.ttf",
    "semibold": "Inter-SemiBold.ttf",
    "bold": "Inter-Bold.ttf",
    "mono": "SourceCodePro-Medium.ttf",
    "icons": "MaterialSymbolsOutlined.ttf",
}

_STYLE_TO_ROLE: dict[str, str] = {
    "large_title": "bold",
    "title_1": "bold",
    "title_2": "semibold",
    "headline": "semibold",
    "body": "regular",
    "subhead": "medium",
    "caption": "regular",
    "mono": "mono",
}

# Exact Material Symbols Outlined Unicode codepoints matching Stitch project 5444072172022059116
ICON_GLYPHS: dict[str, str] = {
    # 8 Left Tool Rail icons
    "apple_bite": "\ue14e",      # content_cut
    "fracture": "\ue268",        # scatter_plot
    "damage": "\uea3c",          # construction
    "brick": "\ue9b0",           # grid_view
    "rebar": "\ue8fe",           # reorder
    "naming": "\ue893",          # label
    "cleanup": "\ue16c",         # delete_sweep
    "batch": "\ue53b",           # layers
    # Scope & Sub-tab icons
    "scope_sel": "\ue162",       # select_all
    "folder_copy": "\uebbd",     # folder_copy
    "folder": "\ue2c8",          # folder_open
    "globe": "\ue80b",           # public
    "tab_pipe": "\ue97a",        # account_tree
    "tab_prep": "\ue429",        # tune
    "tab_res": "\ue862",         # assignment_turned_in
    # S1-S9 Step icons & UI glyphs
    "shield": "\uf013",          # verified_user
    "pen": "\ue9a2",             # drive_file_rename_outline
    "wrench": "\uf8cd",          # build
    "cube": "\uf720",            # deployed_code
    "cleanup_step": "\uf0ff",    # cleaning_services
    "texture": "\ue421",         # texture
    "export": "\ue6b8",          # ios_share
    "fact_check": "\uf0c5",      # fact_check
    "play": "\ue037",            # play_arrow
    "warn": "\uf083",            # warning
    "link_off": "\ue16f",        # link_off
    "chevron_r": "\ue5cc",       # chevron_right
    "chevron_d": "\ue5cf",       # expand_more
    "sync": "\ue627",            # sync
    "check_circle": "\uf0be",    # check_circle
    "clock": "\uefd6",           # schedule
    "skip_circle": "\uf08f",     # remove_circle_outline
    "stop_circle": "\uef71",     # stop_circle
    "arrow_right": "\ue5c8",     # arrow_forward
    "dropdown": "\ue5c5",        # arrow_drop_down
    "check": "\ue668",           # check
    "eye": "\ue8f4",             # visibility
    "paint": "\ue243",           # format_paint
    "save": "\ue161",            # save
    "trash": "\ue92e",           # delete
    "open_ext": "\ue89e",        # open_in_new
    "target": "\ue55c",          # my_location
    "cancel_circle": "\ue888",   # cancel
    "settings": "\ue8b8",        # settings
    "dark_mode": "\ue51c",       # dark_mode
    "light_mode": "\ue518",      # light_mode
}

_LOADED_IDS: dict[str, int] = {}
_LOADED_PATHS: dict[str, str] = {}
_MISSING_ROLES: set[str] = set()


def _fonts_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "resources" / "fonts"


def get_font_id(role: str) -> int:
    """Return the BLF font ID for ``role`` (``regular``, ``medium``, ``semibold``, ``bold``, ``mono``, ``icons``)."""
    if role in _LOADED_IDS:
        return _LOADED_IDS[role]
    if role in _MISSING_ROLES:
        return -1 if role == "icons" else 0

    fname = _FONT_FILES.get(role)
    if not fname:
        return 0

    fpath = _fonts_dir() / fname
    if not fpath.is_file():
        _MISSING_ROLES.add(role)
        return -1 if role == "icons" else 0

    try:
        fid = int(blf.load(str(fpath)))
    except (OSError, RuntimeError, ValueError) as exc:
        _LOG.warning("Failed to load font %s: %s", fpath, exc)
        _MISSING_ROLES.add(role)
        return -1 if role == "icons" else 0

    if fid < 0:
        _MISSING_ROLES.add(role)
        return -1 if role == "icons" else 0

    _LOADED_IDS[role] = fid
    _LOADED_PATHS[role] = str(fpath)
    return fid


def get_style_font_id(style: str) -> int:
    """Return the BLF font ID matching a DesignTokens typography style name."""
    role = _STYLE_TO_ROLE.get(style, "regular")
    return get_font_id(role)


def get_icon_font_id() -> int:
    """Return the Material Symbols Outlined BLF font ID, or ``-1`` if unavailable."""
    return get_font_id("icons")


def get_icon_glyph(name: str) -> str | None:
    """Return the Material Symbols Unicode glyph for ``name``, if mapped."""
    return ICON_GLYPHS.get(name)


def unload_fonts() -> None:
    """Unload all fonts loaded by this module (safe to call on addon ``unregister()``)."""
    for role, path in list(_LOADED_PATHS.items()):
        try:
            blf.unload(path)
        except (OSError, RuntimeError, ValueError) as exc:
            _LOG.warning("Failed to unload font %s (%s): %s", role, path, exc)
    _LOADED_IDS.clear()
    _LOADED_PATHS.clear()
    _MISSING_ROLES.clear()
