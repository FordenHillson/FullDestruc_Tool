"""Headless tests for GPU-preview material descriptor resolution (white-preview fix).

Covers:
- PBR game-shader group detection (1-level and nested wrapper layouts)
- MatPBRMulti early-bail when no layer images exist (the white-building bug)
- MatPBRBasic BCRMap resolution
- Custom-node (EBT) MatPBRMulti / MatPBRBasic layouts with per-channel texture nodes
- Generic fallback: linked Base Color with no image -> SOLID_UNRESOLVED (never white)
- Generic fallback: located image -> SOLID_AVG with the image's real average color
"""

from __future__ import annotations

import bpy

from FullDestruc_Tool.core import gpu_preview


# ---------------------------------------------------------------------------
# Fake stand-ins for the external custom PBR shader nodes (EBT_NODE_*) so the
# custom-node resolution path can be exercised headless without the real addon.
# ---------------------------------------------------------------------------

class _FakeMatPBRMulti(bpy.types.ShaderNodeCustomGroup):
    bl_idname = "EBT_NODE_mat_pbr_multi"
    bl_label = "Fake MatPBRMulti"
    bl_width_default = 240.0
    image: bpy.props.PointerProperty(type=bpy.types.Image)


class _FakeMatPBRBasic(bpy.types.ShaderNodeCustomGroup):
    bl_idname = "EBT_NODE_mat_pbr_basic"
    bl_label = "Fake MatPBRBasic"
    bl_width_default = 240.0
    image: bpy.props.PointerProperty(type=bpy.types.Image)


class _FakeTextureNode(bpy.types.ShaderNodeCustomGroup):
    bl_idname = "EBT_NODE_fake_texture"
    bl_label = "Fake Texture"
    bl_width_default = 180.0
    image: bpy.props.PointerProperty(type=bpy.types.Image)


_FAKE_REGISTERED = False


def _ensure_fake_registered() -> None:
    global _FAKE_REGISTERED
    if _FAKE_REGISTERED:
        return
    for cls in (_FakeMatPBRMulti, _FakeMatPBRBasic, _FakeTextureNode):
        try:
            bpy.utils.register_class(cls)
        except RuntimeError:
            pass  # already registered earlier in this Blender session
    _FAKE_REGISTERED = True


def _ng_new(tree_name: str, inputs, outputs) -> bpy.types.NodeTree:
    ng = bpy.data.node_groups.new(tree_name, "ShaderNodeTree")
    for iname, itype in inputs:
        ng.interface.new_socket(name=iname, in_out="INPUT", socket_type=itype)
    for oname, otype in outputs:
        ng.interface.new_socket(name=oname, in_out="OUTPUT", socket_type=otype)
    return ng


def _make_image(name: str, color: tuple) -> bpy.types.Image:
    img = bpy.data.images.new(name, 4, 4)
    px = [0.0] * 64
    for p in range(16):
        px[p * 4: p * 4 + 4] = color
    img.pixels = px
    return img


def _add_fake_texture(nt, img, link_to, sock_name: str):
    tex = nt.nodes.new("EBT_NODE_fake_texture")
    tex.node_tree = _ng_new(f"FakeTex_{tex.name}", [("Image", "NodeSocketFloat")], [("Texture", "NodeSocketFloat")])
    tex.image = img
    nt.links.new(tex.outputs.get("Texture"), link_to.inputs.get(sock_name))
    return tex


_MULTI_INPUTS = [
    ("Color", "NodeSocketColor"),
    ("Color_1", "NodeSocketColor"),
    ("Color_2", "NodeSocketColor"),
    ("Color_3", "NodeSocketColor"),
    ("Color_4", "NodeSocketColor"),
    ("BCR_1", "NodeSocketFloat"),
    ("BCR_2", "NodeSocketFloat"),
    ("BCR_3", "NodeSocketFloat"),
    ("BCR_4", "NodeSocketFloat"),
    ("Mask Map", "NodeSocketFloat"),
    ("Global MCR Map", "NodeSocketFloat"),
    ("Enabled_2", "NodeSocketFloat"),
    ("Enabled_3", "NodeSocketFloat"),
    ("Enabled_4", "NodeSocketFloat"),
    ("UV Transform_1", "NodeSocketFloat"),
    ("UV Transform_1 Tiling U", "NodeSocketFloat"),
    ("UV Transform_1 Tiling V", "NodeSocketFloat"),
    ("UV Transform_1 Offset U", "NodeSocketFloat"),
    ("UV Transform_1 Offset V", "NodeSocketFloat"),
    ("UV Transform_1 Rotation", "NodeSocketFloat"),
    ("Global Maps", "NodeSocketFloat"),
    ("Global Maps Tiling U", "NodeSocketFloat"),
    ("Global Maps Tiling V", "NodeSocketFloat"),
    ("Global Maps Offset U", "NodeSocketFloat"),
    ("Global Maps Offset V", "NodeSocketFloat"),
    ("Global Maps Rotation", "NodeSocketFloat"),
    ("Mask Red Scale", "NodeSocketFloat"),
    ("Mask Green Scale", "NodeSocketFloat"),
    ("Mask Blue Scale", "NodeSocketFloat"),
    ("Mask Sharpness_2", "NodeSocketFloat"),
    ("Mask Sharpness_3", "NodeSocketFloat"),
    ("Mask Sharpness_4", "NodeSocketFloat"),
    ("Mask Offset_2", "NodeSocketFloat"),
    ("Mask Offset_3", "NodeSocketFloat"),
    ("Mask Offset_4", "NodeSocketFloat"),
    ("Global MCR Mode", "NodeSocketFloat"),
    ("MCR Opacity Blend", "NodeSocketFloat"),
    ("Overlay White Power", "NodeSocketFloat"),
    ("Overlay Black Power", "NodeSocketFloat"),
    ("MCR Brightness", "NodeSocketFloat"),
    ("Combine Mode_2", "NodeSocketFloat"),
    ("Combine Mode_3", "NodeSocketFloat"),
    ("Combine Mode_4", "NodeSocketFloat"),
]

_LAYER_COLORS = (
    (1.0, 0.2, 0.2, 1.0),
    (0.2, 1.0, 0.2, 1.0),
    (0.2, 0.2, 1.0, 1.0),
    (1.0, 1.0, 0.2, 1.0),
)


def _build_custom_multimat(bcr_links, mat_name: str = "CustomMulti") -> bpy.types.Material:
    _ensure_fake_registered()
    ng = _ng_new("FakePBRMultiTree", _MULTI_INPUTS, [("Shader", "NodeSocketShader")])
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    mnode = nt.nodes.new("EBT_NODE_mat_pbr_multi")
    mnode.node_tree = ng
    nt.links.new(mnode.outputs.get("Shader"), out.inputs.get("Surface"))
    # Sane defaults so UV transforms read as identity
    for iname in ("UV Transform_1 Tiling U", "UV Transform_1 Tiling V", "Global Maps Tiling U", "Global Maps Tiling V"):
        s = mnode.inputs.get(iname)
        if s is not None:
            s.default_value = 1.0
    for i, sock in enumerate(bcr_links):
        img = _make_image(f"TestTex_{sock}", _LAYER_COLORS[i % 4])
        _add_fake_texture(nt, img, mnode, sock)
    return mat


_BASIC_INPUTS = [
    ("Color", "NodeSocketColor"),
    ("BCR Map", "NodeSocketFloat"),
    ("Global Layer BCR Map", "NodeSocketFloat"),
    ("Global Maps", "NodeSocketFloat"),
    ("Global Maps Tiling U", "NodeSocketFloat"),
    ("Global Maps Tiling V", "NodeSocketFloat"),
    ("Global Maps Offset U", "NodeSocketFloat"),
    ("Global Maps Offset V", "NodeSocketFloat"),
    ("Global Maps Rotation", "NodeSocketFloat"),
]


def _build_custom_basic(mat_name: str = "CustomBasic") -> bpy.types.Material:
    _ensure_fake_registered()
    ng = _ng_new("FakePBRBasicTree", _BASIC_INPUTS, [("Shader", "NodeSocketShader")])
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bnode = nt.nodes.new("EBT_NODE_mat_pbr_basic")
    bnode.node_tree = ng
    nt.links.new(bnode.outputs.get("Shader"), out.inputs.get("Surface"))
    for iname in ("Global Maps Tiling U", "Global Maps Tiling V"):
        s = bnode.inputs.get(iname)
        if s is not None:
            s.default_value = 1.0
    _add_fake_texture(nt, _make_image("TestTex_BCRMap", (0.8, 0.6, 0.4, 1.0)), bnode, "BCR Map")
    return mat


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


def test_8_custom_multimat_resolves_layer1() -> None:
    _reset_scene()
    mat = _build_custom_multimat(["BCR_1", "BCR_2", "BCR_3", "BCR_4"])
    mat.name = "CustomMulti_4L"
    desc = gpu_preview._try_resolve_pbr_multimat(mat, has_uv1=False)
    assert desc is not None, "Custom MatPBRMulti with linked texture nodes must resolve"
    assert desc["kind"] == "BASIC"
    assert "PBR_L1" in desc["note"], desc["note"]
    assert "TestTex_BCR_1" in desc["note"], desc["note"]

    full = gpu_preview._resolve_material_gpu_info(mat)
    assert full["kind"] in ("BASIC", "MULTIMAT"), full["note"]
    assert "SOLID" not in full["note"], f"Custom multi must NOT fall back to solid: {full['note']}"


def test_9_custom_multimat_without_images_bails() -> None:
    _reset_scene()
    mat = _build_custom_multimat([])
    mat.name = "CustomMulti_NoImg"
    assert (
        gpu_preview._try_resolve_pbr_multimat(mat, has_uv1=False) is None
    ), "Custom multi structure without any texture must bail out (white-fallback bug)"

    full = gpu_preview._resolve_material_gpu_info(mat)
    assert full["kind"] == "BASIC"
    assert "SOLID" in full["note"], full["note"]


def test_10_custom_basic_resolves_bcrmap() -> None:
    _reset_scene()
    mat = _build_custom_basic()
    mat.name = "CustomBasic_1"
    full = gpu_preview._resolve_material_gpu_info(mat)
    assert full["kind"] == "BASIC"
    assert "PBR_BASIC" in full["note"], full["note"]
    assert "TestTex_BCRMap" in full["note"], full["note"]


ALL_TESTS = [
    test_1_multimat_structure_resolves_layer1,
    test_2_multimat_without_images_bails_to_generic,
    test_3_multimat_nested_wrapper_and_renamed_nodes,
    test_4_pbr_basic_resolves_bcrmap,
    test_5_linked_base_color_no_image_never_white,
    test_6_image_found_uses_average_color,
    test_7_layer_pattern_matching,
    test_8_custom_multimat_resolves_layer1,
    test_9_custom_multimat_without_images_bails,
    test_10_custom_basic_resolves_bcrmap,
]
