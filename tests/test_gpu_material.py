"""Headless tests for GPU-preview material descriptor resolution (white-preview fix).

Covers:
- PBR game-shader group detection (1-level and nested wrapper layouts)
- MatPBRMulti early-bail when no layer images exist (the white-building bug)
- MatPBRBasic BCRMap resolution
- Generic fallback: linked Base Color with no image -> SOLID_UNRESOLVED (never white)
- Generic fallback: located image -> SOLID_AVG with the image's real average color
"""

from __future__ import annotations

import bpy

from FullDestruc_Tool.core import gpu_preview


def _reset_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _make_group_input(ng, name: str, socket_type: str = "NodeSocketColor") -> None:
    ng.interface.new_socket(name=name, in_out="INPUT", socket_type=socket_type)


def _make_pbr_group(
    tree_name: str,
    image_node_names,
    image_colors=None,
    input_names=("Color_1",),
    wrapper_depth: int = 1,
):
    """Build a PBR game-shader group tree + material with `wrapper_depth` group layers.

    `wrapper_depth=1`  -> material tree has the `Main` group node directly
    `wrapper_depth=2`  -> material tree -> `Shader Nodetree` group -> `Main` group
    Returns the material.
    """
    # PBR inner tree (MatPBRMulti_shader / MatPBRBasic_shader)
    inner = bpy.data.node_groups.new(tree_name, "ShaderNodeTree")
    for iname in input_names:
        _make_group_input(inner, iname)
    colors = image_colors or [(1.0, 0.0, 0.0, 1.0)] * len(image_node_names)
    for i, nd_name in enumerate(image_node_names):
        nd = inner.nodes.new("ShaderNodeTexImage")
        nd.name = nd_name
        img = bpy.data.images.new(f"TestTex_{nd_name}", 4, 4)
        px = [0.0] * 64
        for p in range(16):
            px[p * 4: p * 4 + 4] = colors[i]
        img.pixels = px
        nd.image = img
    inner.nodes.new("ShaderNodeOutputMaterial")

    # Main group node lives in the "containing" tree
    if wrapper_depth <= 1:
        containing = bpy.data.node_groups.new("MatTop", "ShaderNodeTree")
    else:
        containing = bpy.data.node_groups.new("Shader Nodetree", "ShaderNodeTree")

    def _attach_main(tree):
        gn = tree.nodes.new("ShaderNodeGroup")
        gn.name = "Main"
        gn.node_tree = inner
        return gn

    main = _attach_main(containing)

    mat = bpy.data.materials.new(tree_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    if wrapper_depth <= 1:
        gn = nt.nodes.new("ShaderNodeGroup")
        gn.name = "Main"
        gn.node_tree = inner
    else:
        gn = nt.nodes.new("ShaderNodeGroup")
        gn.name = "Shader Nodetree"
        gn.node_tree = containing
    return mat


def test_1_multimat_structure_resolves_layer1() -> None:
    _reset_scene()
    mat = _make_pbr_group(
        "MatPBRMulti_shader",
        ["BCR_1", "BCR_2", "BCR_3", "BCR_4"],
        input_names=("Color_1", "Color_2", "Color_3", "Color_4"),
    )
    mat.name = "Multi_1"
    desc = gpu_preview._try_resolve_pbr_multimat(mat, has_uv1=False)
    assert desc is not None, "MatPBRMulti with images must resolve (L1 fallback at minimum)"
    assert desc["kind"] == "BASIC"
    assert "PBR_L1" in desc["note"], desc["note"]
    assert "TestTex_BCR_1" in desc["note"], desc["note"]

    full = gpu_preview._resolve_material_gpu_info(mat)
    assert full["kind"] in ("BASIC", "MULTIMAT")
    assert "PBR_L1" in full["note"] or "MULTIMAT" in full["note"], full["note"]


def test_2_multimat_without_images_bails_to_generic() -> None:
    _reset_scene()
    # PBRMulti-named group but with NO image nodes at all
    mat = _make_pbr_group("MatPBRMulti_shader", [], input_names=("Color_1",))
    mat.name = "Multi_NoImg"
    assert (
        gpu_preview._try_resolve_pbr_multimat(mat, has_uv1=False) is None
    ), "Structure match without images MUST bail out (white-fallback bug)"

    full = gpu_preview._resolve_material_gpu_info(mat)
    assert full["kind"] == "BASIC"
    assert "SOLID" in full["note"], full["note"]


def test_3_multimat_nested_wrapper_and_renamed_nodes() -> None:
    _reset_scene()
    # 2-level wrapper + renamed image nodes (BCRMap 2 / Layer3 instead of BCR_2 / BCR_3)
    mat = _make_pbr_group(
        "MatPBRMulti_shader",
        ["BCR_1", "BCRMap 2", "Layer3"],
        input_names=("Color_1",),
        wrapper_depth=2,
    )
    mat.name = "Multi_Nested"
    desc = gpu_preview._try_resolve_pbr_multimat(mat, has_uv1=False)
    assert desc is not None, "Nested wrapper + renamed nodes must still resolve"
    assert "PBR_L1" in desc["note"], desc["note"]
    assert "TestTex_BCR_1" in desc["note"], desc["note"]


def test_4_pbr_basic_resolves_bcrmap() -> None:
    _reset_scene()
    mat = _make_pbr_group("MatPBRBasic_shader", ["BCRMap"], input_names=("Color",))
    mat.name = "Basic_1"
    full = gpu_preview._resolve_material_gpu_info(mat)
    assert full["kind"] == "BASIC"
    assert "PBR_BASIC" in full["note"], full["note"]
    assert "TestTex_BCRMap" in full["note"], full["note"]


def test_5_linked_base_color_no_image_never_white() -> None:
    _reset_scene()
    mat = bpy.data.materials.new("LinkedNoImg")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    val = nt.nodes.new("ShaderNodeValue")
    val.name = "MysteryValue"
    nt.links.new(val.outputs["Value"], bsdf.inputs["Base Color"])

    full = gpu_preview._resolve_material_gpu_info(mat)
    assert full["kind"] == "BASIC"
    assert "SOLID_UNRESOLVED" in full["note"], full["note"]
    r, g, b = full["base_col"][:3]
    assert 0.3 < r < 0.8, f"Unresolved color must be neutral gray, got ({r}, {g}, {b})"


def test_6_image_found_uses_average_color() -> None:
    _reset_scene()
    mat = bpy.data.materials.new("ImgAvg")
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    tex = nt.nodes.new("ShaderNodeTexImage")
    img = bpy.data.images.new("SolidGreen", 4, 4)
    px = [0.0] * 64
    for p in range(16):
        px[p * 4: p * 4 + 4] = (0.0, 1.0, 0.0, 1.0)
    img.pixels = px
    tex.image = img
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])

    full = gpu_preview._resolve_material_gpu_info(mat)
    assert full["kind"] == "BASIC"
    assert "SOLID_AVG" in full["note"], full["note"]
    r, g, b = full["base_col"][:3]
    assert g > 0.9 and r < 0.1 and b < 0.1, f"Expected green-ish avg, got ({r}, {g}, {b})"


def test_7_layer_pattern_matching() -> None:
    p1 = gpu_preview._layer_image_pattern(1)
    p2 = gpu_preview._layer_image_pattern(2)
    for good in ("BCR_1", "BCRMap 1", "layer1", "Color-1", "albedo_1.png"):
        assert p1.match(good), f"pattern 1 should match '{good}'"
    for bad in ("BCR_10", "BCR_2", "MaskMap", "GlobalMCRMap"):
        assert not p1.match(bad), f"pattern 1 must NOT match '{bad}'"
    assert p2.match("BCRMap 2")
    assert not p2.match("BCRMap 22")


ALL_TESTS = [
    test_1_multimat_structure_resolves_layer1,
    test_2_multimat_without_images_bails_to_generic,
    test_3_multimat_nested_wrapper_and_renamed_nodes,
    test_4_pbr_basic_resolves_bcrmap,
    test_5_linked_base_color_no_image_never_white,
    test_6_image_found_uses_average_color,
    test_7_layer_pattern_matching,
]
