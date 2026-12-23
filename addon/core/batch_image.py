"""Reusable image and pixel-packing helpers (Tier A candidate).

Pure NumPy helpers live here so BCR packing can be tested outside Blender and
moved into a Cross-Project Shared Gallery once ``gallery.config.json`` is set.
"""

from __future__ import annotations

import os

import numpy as np


def merge_bcr_pixels(base_rgba, rough_rgba, width: int, height: int) -> np.ndarray:
    """Pack RGB from ``base_rgba`` and R-channel roughness into RGBA alpha.

    Both buffers are flat RGBA float sequences of length ``width * height * 4``.
    Raises ``ValueError`` when dimensions or buffer sizes do not match.
    """
    w = int(width)
    h = int(height)
    if w <= 0 or h <= 0:
        raise ValueError(f"Invalid image dimensions: {w}x{h}")
    expected = w * h * 4
    base_arr = np.asarray(base_rgba, dtype=np.float32)
    rough_arr = np.asarray(rough_rgba, dtype=np.float32)
    if base_arr.size != expected:
        raise ValueError(f"Base color buffer size mismatch: got {base_arr.size}, expected {expected}")
    if rough_arr.size != expected:
        raise ValueError(f"Roughness buffer size mismatch: got {rough_arr.size}, expected {expected}")
    out = base_arr.copy()
    out[3::4] = rough_arr[0::4]
    return out


def new_bake_image(name: str, resolution: int, *, non_color: bool = False):
    """Create or replace a square RGBA float image in ``bpy.data.images``."""
    import bpy

    size = max(1, int(resolution))
    existing = bpy.data.images.get(name)
    if existing is not None:
        bpy.data.images.remove(existing)
    img = bpy.data.images.new(name, width=size, height=size, alpha=True, float_buffer=False)
    img.alpha_mode = "STRAIGHT"
    if hasattr(img, "colorspace_settings"):
        img.colorspace_settings.name = "Non-Color" if non_color else "sRGB"
    return img


def save_image_tiff(img, filepath: str) -> str:
    """Save a Blender image datablock as TIFF, creating parent folders if needed."""
    abs_path = os.path.abspath(filepath)
    parent = os.path.dirname(abs_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    img.filepath_raw = abs_path
    img.file_format = "TIFF"
    img.save()
    return abs_path


def merge_bcr_images(diff_img, rough_img, filepath: str, name: str, *, pack: bool = False):
    """Merge BaseColor (RGB) and Roughness (R -> A) into one RGBA TIFF image."""
    import bpy

    width, height = int(diff_img.size[0]), int(diff_img.size[1])
    if (int(rough_img.size[0]), int(rough_img.size[1])) != (width, height):
        raise ValueError(
            "BaseColor and Roughness sizes differ: "
            f"{width}x{height} vs {int(rough_img.size[0])}x{int(rough_img.size[1])}"
        )
    expected = width * height * 4
    base_buf = np.empty(expected, dtype=np.float32)
    rough_buf = np.empty(expected, dtype=np.float32)
    diff_img.pixels.foreach_get(base_buf)
    rough_img.pixels.foreach_get(rough_buf)
    merged = merge_bcr_pixels(base_buf, rough_buf, width, height)

    existing = bpy.data.images.get(name)
    if existing is not None:
        bpy.data.images.remove(existing)
    out = bpy.data.images.new(name, width=width, height=height, alpha=True)
    out.alpha_mode = "STRAIGHT"
    out.pixels.foreach_set(merged)
    out.update()
    save_image_tiff(out, filepath)
    if pack:
        out.pack()
    return out
