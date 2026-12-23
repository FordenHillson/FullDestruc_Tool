"""Tier A Reusable Pure-Python GPU N-Panel UI Core for Blender 5.2+.

Zero native binaries, Vulkan/OpenGL/Metal safe via ``gpu.types.GPUShaderCreateInfo``,
single-batch SDF rounded-rect rendering, and strict dirty-only ``ui_region.tag_redraw()``.
"""

from .host import GPUNPanelHost, get_active_host
from .shader import SDFBatchRenderer
from .theme import DesignTokens, load_design_tokens
from .widgets import Rect, UIBuilder, WidgetHit

__all__ = [
    "DesignTokens",
    "GPUNPanelHost",
    "Rect",
    "SDFBatchRenderer",
    "UIBuilder",
    "WidgetHit",
    "get_active_host",
    "load_design_tokens",
]
