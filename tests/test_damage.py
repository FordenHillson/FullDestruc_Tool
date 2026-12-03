"""Automated Blender 5.2 headless test suite for the Concrete Damage Tool."""

from __future__ import annotations

import struct
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

import FullDestruc_Tool as fdt
from FullDestruc_Tool.core import damage_concrete as dc
from FullDestruc_Tool.core import damage_state as ds
from FullDestruc_Tool.core import zone_shield
from FullDestruc_Tool.ui import icons, panel_damage


def _reset_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if not hasattr(bpy.context.scene, "fdt_settings") or not hasattr(bpy.context.scene, "fdt_damage"):
        fdt.register()


def _make_concrete_block(
    name: str,
    size: tuple[float, float, float] = (1.0, 0.4, 2.0),
    location: tuple[float, float, float] = (0.0, 0.0, 0.0),
    outer_mat: bpy.types.Material | None = None,
) -> bpy.types.Object:
    """Create a UV-mapped concrete box mesh (`UVMap0`) with applied dimensions."""
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co.x *= size[0]
        v.co.y *= size[1]
        v.co.z *= size[2]
    uv_layer = bm.loops.layers.uv.new("UVMap0")
    for f in bm.faces:
        for lp in f.loops:
            # Distinct outer UV coordinates in [0.1 .. 0.9]
            lp[uv_layer].uv = (
                0.5 + lp.vert.co.x * 0.25 + lp.vert.co.z * 0.1,
                0.5 + lp.vert.co.y * 0.25 + lp.vert.co.z * 0.15,
            )
    bm.to_mesh(mesh)
    bm.free()
    if outer_mat is not None:
        mesh.materials.append(outer_mat)

    obj = bpy.data.objects.new(name, mesh)
    obj.location = Vector(location)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _select_only(objs: list[bpy.types.Object]) -> None:
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    for o in objs:
        o.select_set(True)
    if objs:
        bpy.context.view_layer.objects.active = objs[0]


def _assert_manifold_closed(bm: bmesh.BMesh, label: str) -> None:
    assert len(bm.verts) >= 4 and len(bm.faces) >= 4, f"{label}: empty BMesh"
    for e in bm.edges:
        assert len(e.link_faces) == 2, f"{label}: non-manifold/open edge with {len(e.link_faces)} faces"


def test_d01_direct_noise_fracture_deterministic_and_manifold() -> None:
    _reset_scene()
    block = _make_concrete_block("Block_D01", size=(1.0, 0.5, 1.8))
    params = ds.normalize_params(
        {
            "enable_edge_chip": True,
            "edge_coverage": 0.65,
            "edge_depth": 0.04,
            "enable_corner_break": True,
            "corner_chance": 1.0,
            "corner_depth": 0.07,
            "enable_spalling": False,
            "enable_cracks": False,
        }
    )

    m_a = dc.apply_direct_concrete_damage(block.data, block.matrix_world, params, seed=42, inner_mat_idx=1)
    m_b = dc.apply_direct_concrete_damage(block.data, block.matrix_world, params, seed=42, inner_mat_idx=1)
    try:
        assert len(m_a.polygons) > 12, f"Expected direct fracture polygons > 12, got {len(m_a.polygons)}"
        assert len(m_a.vertices) == len(m_b.vertices) and len(m_a.polygons) == len(m_b.polygons)
        assert all((va.co - vb.co).length < 1e-6 for va, vb in zip(m_a.vertices, m_b.vertices)), (
            "Direct concrete fracture must be deterministic for fixed seed"
        )
        bm = bmesh.new()
        try:
            bm.from_mesh(m_a)
            _assert_manifold_closed(bm, "DirectFracture_D01")
        finally:
            bm.free()
    finally:
        bpy.data.meshes.remove(m_a)
        bpy.data.meshes.remove(m_b)


def test_d02_peel_and_crack_polycount_bounded() -> None:
    _reset_scene()
    wall = _make_concrete_block("Wall_D02", size=(3.0, 0.3, 2.5))

    counts = {}
    for detail in ("LOW", "MEDIUM", "HIGH"):
        params = ds.normalize_params(
            {
                "detail_level": detail,
                "enable_edge_chip": False,
                "enable_corner_break": False,
                "enable_spalling": True,
                "spall_density": 0.8,
                "spall_radius": 0.12,
                "spall_depth": 0.014,
                "enable_cracks": True,
                "crack_count": 20,
                "crack_length": 0.5,
                "crack_width": 0.015,
                "crack_depth": 0.012,
            }
        )
        out_m = dc.apply_direct_concrete_damage(wall.data, wall.matrix_world, params, seed=7, inner_mat_idx=1)
        try:
            n_polys = len(out_m.polygons)
            assert n_polys > 6, f"{detail}: expected peel/crack faces added"
            assert n_polys < 400, f"{detail}: peel/crack polycount blew up ({n_polys})"
            counts[detail] = n_polys
        finally:
            bpy.data.meshes.remove(out_m)

    assert counts["LOW"] < counts["HIGH"], f"Expected LOW ({counts['LOW']}) < HIGH ({counts['HIGH']})"


def test_d03_add_damage_preserves_outer_uvs_and_tags_inner_faces() -> None:
    for solver in ("RUST", "EXACT"):
        _reset_scene()
        mat_outer = bpy.data.materials.new("Concrete_Outer")
        mat_inner = bpy.data.materials.new("Concrete_Inner")
        block = _make_concrete_block("Pillar_D03", size=(0.8, 0.8, 2.0), location=(1.2, -0.5, 0.0), outer_mat=mat_outer)
        _select_only([block])

        dmg = bpy.context.scene.fdt_damage
        dmg.solver = solver
        dmg.inner_material = mat_inner
        dmg.enable_edge_chip = True
        dmg.edge_coverage = 0.85
        dmg.enable_corner_break = True
        dmg.corner_chance = 0.85
        dmg.enable_spalling = True
        dmg.spall_density = 0.4

        res = bpy.ops.fdt.damage_add()
        assert res == {"FINISHED"}
        assert len(block.data.polygons) > 12, f"{solver}: expected chipped geometry > 12 faces"

        # Bake with is_live=False + Game-Ready finalize so inner materials & UVs are finalized
        res_b = bpy.ops.fdt.damage_bake()
        assert res_b == {"FINISHED"}

        mats = [m for m in block.data.materials if m is not None]
        assert mat_outer in mats and mat_inner in mats, f"{solver}: missing outer/inner mats: {mats}"

        # Verify outer faces retain outer material and undamaged UVs are finite & distinct from inner box projection
        outer_idx = mats.index(mat_outer)
        inner_idx = mats.index(mat_inner)
        outer_faces = [p for p in block.data.polygons if p.material_index == outer_idx]
        inner_faces = [p for p in block.data.polygons if p.material_index == inner_idx]
        assert len(outer_faces) > 0 and len(inner_faces) > 0, f"{solver}: outer={len(outer_faces)}, inner={len(inner_faces)}"

        uv = block.data.uv_layers.get("UVMap0")
        assert uv is not None, f"{solver}: missing UVMap0"
        outer_uvs = [tuple(round(x, 4) for x in uv.data[li].uv) for p in outer_faces for li in p.loop_indices]
        assert any(0.1 < u < 0.9 and 0.1 < v < 0.9 for u, v in outer_uvs), f"{solver}: outer UVs lost!"


def test_d04_multi_object_auto_varied_seed_and_revert() -> None:
    _reset_scene()
    b1 = _make_concrete_block("Col_A", size=(0.6, 0.6, 1.5), location=(0.0, 0.0, 0.0))
    b2 = _make_concrete_block("Col_B", size=(0.6, 0.6, 1.5), location=(2.0, 0.0, 0.0))
    orig_verts_1 = len(b1.data.vertices)
    orig_polys_1 = len(b1.data.polygons)

    _select_only([b1, b2])
    dmg = bpy.context.scene.fdt_damage
    dmg.enable_edge_chip = True
    dmg.enable_corner_break = True
    dmg.enable_spalling = False

    assert bpy.ops.fdt.damage_add() == {"FINISHED"}
    reg = ds.load_registry(bpy.context.scene)
    assert len(reg) == 2
    offsets = sorted(e["seed_offset"] for e in reg.values())
    assert offsets[0] != offsets[1], f"Expected distinct per-object seed offsets, got {offsets}"

    # Verify meshes differ in local vertex coordinates due to varied seed offsets
    coords1 = sorted((round(v.co.x, 4), round(v.co.y, 4), round(v.co.z, 4)) for v in b1.data.vertices)
    coords2 = sorted((round(v.co.x, 4), round(v.co.y, 4), round(v.co.z, 4)) for v in b2.data.vertices)
    assert coords1 != coords2, "Multi-object damage produced identical local patterns!"

    # Revert both
    _select_only([b1, b2])
    assert bpy.ops.fdt.damage_revert() == {"FINISHED"}
    assert len(b1.data.vertices) == orig_verts_1 and len(b1.data.polygons) == orig_polys_1
    assert len(b2.data.vertices) == orig_verts_1 and len(b2.data.polygons) == orig_polys_1
    assert ds.DAMAGE_ID_PROP not in b1 and ds.DAMAGE_ID_PROP not in b2
    assert ds.COL_BACKUP not in bpy.data.collections
    assert ds.COL_STAMPS not in bpy.data.collections


def test_d05_selection_mask_restricts_damage_to_tagged_edges() -> None:
    _reset_scene()
    block = _make_concrete_block("MaskBox_D05", size=(1.0, 1.0, 1.0))

    # Tag ONLY top-front edge (z > 0.45 and y < -0.45)
    for e in block.data.edges:
        v0 = block.data.vertices[e.vertices[0]].co
        v1 = block.data.vertices[e.vertices[1]].co
        mid = (v0 + v1) * 0.5
        e.select = (mid.z > 0.45 and mid.y < -0.45)
    for p in block.data.polygons:
        p.select = False

    _select_only([block])
    dmg = bpy.context.scene.fdt_damage
    dmg.enable_edge_chip = True
    dmg.edge_coverage = 1.0
    dmg.edge_depth_mm = 60.0
    dmg.enable_corner_break = False
    dmg.enable_spalling = False
    dmg.enable_cracks = False

    assert bpy.ops.fdt.damage_tag_selection() == {"FINISHED"}
    assert dmg.target_mode == "TAGGED_ONLY"

    # Every newly displaced vertex should lie near z > 0.3, y < -0.3; bottom-back corners remain exact
    new_verts = [
        v.co for v in block.data.vertices
        if not (abs(abs(v.co.x) - 0.5) < 1e-4 and abs(abs(v.co.y) - 0.5) < 1e-4 and abs(abs(v.co.z) - 0.5) < 1e-4)
    ]
    assert len(new_verts) > 0, "Expected chipped verts on tagged edge"
    assert all(co.z > 0.2 and co.y < -0.2 for co in new_verts), "Untagged edges should not be chipped!"


def test_d06_stamps_cut_and_cleanup_on_bake() -> None:
    _reset_scene()
    mat_outer = bpy.data.materials.new("Wall_Outer")
    mat_inner = bpy.data.materials.new("Concrete_Break")
    wall = _make_concrete_block("Wall_D06", size=(2.0, 0.3, 2.0), outer_mat=mat_outer)
    _select_only([wall])

    dmg = bpy.context.scene.fdt_damage
    dmg.target_mode = "STAMPS_ONLY"
    dmg.inner_material = mat_inner
    dmg.apply_weighted_normal = True
    dmg.keep_original_backup = False

    # Add 1 CRATER, 1 CHIP, 1 CRACK stamp on front face (y = -0.15, normal = (0, -1, 0))
    for stype, x in (("CRATER", -0.5), ("CHIP", 0.0), ("CRACK", 0.5)):
        res = bpy.ops.fdt.damage_add_stamp(
            stamp_type=stype,
            location=(x, -0.15, 0.0),
            normal=(0.0, -1.0, 0.0),
            radius_mm=140.0,
            depth_mm=45.0,
        )
        assert res == {"FINISHED"}

    reg = ds.load_registry(bpy.context.scene)
    entry = next(iter(reg.values()))
    assert len(ds.list_stamps_for_did(entry["did"])) == 3
    assert entry["cur_tris"] > entry["orig_tris"], "Live tri counter should reflect stamp cuts"

    assert bpy.ops.fdt.damage_bake() == {"FINISHED"}

    # Zero n-gons, zero leftover modifiers, zero stamps, zero backup
    assert all(len(p.vertices) <= 4 for p in wall.data.polygons), "Baked mesh must have zero n-gons!"
    assert len(wall.modifiers) == 0, "Baked mesh must have zero leftover modifiers!"
    assert len(ds.load_registry(bpy.context.scene)) == 0
    assert ds.COL_STAMPS not in bpy.data.collections
    assert ds.COL_BACKUP not in bpy.data.collections

    sharp_attr = wall.data.attributes.get("sharp_edge")
    assert sharp_attr is not None
    sharp_vals = [False] * len(wall.data.edges)
    sharp_attr.data.foreach_get("value", sharp_vals)
    assert any(sharp_vals), "Fracture rims must be marked sharp!"
    assert mat_inner in list(wall.data.materials)
    assert wall.data.uv_layers.get("UVMap0") is not None


def test_d07_keep_backup_and_reedit_roundtrip() -> None:
    _reset_scene()
    block = _make_concrete_block("Block_D07", size=(1.0, 1.0, 1.0))
    orig_polys = len(block.data.polygons)
    _select_only([block])

    dmg = bpy.context.scene.fdt_damage
    dmg.keep_original_backup = True
    dmg.enable_edge_chip = True
    dmg.enable_corner_break = True

    assert bpy.ops.fdt.damage_add() == {"FINISHED"}
    assert bpy.ops.fdt.damage_bake() == {"FINISHED"}

    reg = ds.load_registry(bpy.context.scene)
    assert len(reg) == 1
    entry = next(iter(reg.values()))
    assert entry["baked"] is True and entry["has_backup"] is True
    assert ds.find_backup_by_did(entry["did"]) is not None

    # Re-edit then Revert
    assert bpy.ops.fdt.damage_reedit() == {"FINISHED"}
    reg2 = ds.load_registry(bpy.context.scene)
    assert next(iter(reg2.values()))["baked"] is False

    assert bpy.ops.fdt.damage_revert() == {"FINISHED"}
    assert len(block.data.polygons) == orig_polys


def test_d08_vault_protected_objects_skipped() -> None:
    _reset_scene()
    vault_obj = _make_concrete_block("Vault_Protected", size=(1.0, 1.0, 1.0))
    zone_shield.mark_protected(vault_obj)
    _select_only([vault_obj])

    res = bpy.ops.fdt.damage_add()
    assert res == {"CANCELLED"}, "Protected Vault objects must never be damaged!"
    assert len(ds.load_registry(bpy.context.scene)) == 0


def test_d09_damage_panel_draw_and_icon() -> None:
    _reset_scene()
    icon_path = Path(icons.get_icon_path("tool_damage"))
    assert icon_path.is_file(), f"Missing tool_damage.png at {icon_path}"
    hdr = icon_path.read_bytes()[:24]
    assert hdr[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", hdr[16:24]) == (64, 64)

    class _MockLayout:
        def __init__(self):
            self.props = []
            self.ops = []
            self.scale_y = 1.0
            self.enabled = True
            self.alert = False

        def row(self, align=False):
            return self

        def column(self, align=False):
            return self

        def box(self):
            return self

        def label(self, text="", **kwargs):
            return None

        def prop(self, data, prop_name, **kwargs):
            assert hasattr(data, prop_name), f"Missing RNA prop: {prop_name}"
            self.props.append(prop_name)

        def operator(self, op_id, text="", **kwargs):
            self.ops.append(op_id)
            return type("_OpProps", (), {})()

    block = _make_concrete_block("Panel_D09")
    _select_only([block])

    # Idle draw
    panel_damage.draw_damage(_MockLayout(), bpy.context)

    # Live draw
    bpy.ops.fdt.damage_add()
    panel_damage.draw_damage(_MockLayout(), bpy.context)

    # Baked with backup draw
    bpy.context.scene.fdt_damage.keep_original_backup = True
    bpy.ops.fdt.damage_bake()
    panel_damage.draw_damage(_MockLayout(), bpy.context)


def _count_connected_face_components(mesh: bpy.types.Mesh) -> int:
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        visited: set[int] = set()
        comps = 0
        for seed in bm.faces:
            if seed.index in visited:
                continue
            comps += 1
            stack = [seed]
            visited.add(seed.index)
            while stack:
                f = stack.pop()
                for v in f.verts:
                    for nf in v.link_faces:
                        if nf.index not in visited:
                            visited.add(nf.index)
                            stack.append(nf)
        return comps
    finally:
        bm.free()


def test_d10_thin_wall_thickness_clamp_and_no_floating_shards() -> None:
    _reset_scene()
    wall = _make_concrete_block("ThinWall_D10", size=(2.0, 0.14, 1.8))
    _select_only([wall])

    assert bpy.ops.fdt.damage_apply_preset(preset="HEAVY") == {"FINISHED"}
    # Check structural edge/corner bevels produce exactly 1 solid component
    dmg = bpy.context.scene.fdt_damage
    dmg.enable_spalling = False
    dmg.enable_cracks = False
    assert bpy.ops.fdt.damage_add() == {"FINISHED"}
    assert bpy.ops.fdt.damage_bake() == {"FINISHED"}

    comps = _count_connected_face_components(wall.data)
    assert comps == 1, f"Expected single solid concrete mesh without floating shards, got {comps} components"
    tris = ds.count_mesh_tris(wall.data)
    cap = dmg.target_added_tris + 200  # budget follows the preset's Max +Tris
    assert 50 < tris <= cap, f"Expected game-ready tri count <= {cap} on thin wall, got {tris}"

    # Verify wall wasn't punched completely through (front and back faces still cover opposite Y sides)
    ys = [v.co.y for v in wall.data.vertices]
    assert min(ys) < -0.065 and max(ys) > 0.065, f"Thin wall punched through: y=[{min(ys):.4f}, {max(ys):.4f}]"


def test_d11_damaged_zone_decimate_respects_tri_budget_and_outer_uvs() -> None:
    _reset_scene()
    mat_outer = bpy.data.materials.new("WallOuter_D11")
    mat_inner = bpy.data.materials.new("WallInner_D11")
    wall = _make_concrete_block("BudgetWall_D11", size=(2.2, 0.25, 1.8), outer_mat=mat_outer)
    _select_only([wall])

    dmg = bpy.context.scene.fdt_damage
    dmg.inner_material = mat_inner
    bpy.ops.fdt.damage_apply_preset(preset="HEAVY")
    dmg.target_added_tris = 650
    dmg.simplify_strength = 0.60

    assert bpy.ops.fdt.damage_add() == {"FINISHED"}
    live_tris = ds.count_mesh_tris(wall.data)

    assert bpy.ops.fdt.damage_bake() == {"FINISHED"}
    baked_tris = ds.count_mesh_tris(wall.data)

    assert baked_tris < live_tris * 0.78, f"Expected Decimate to reduce tris: live={live_tris} -> baked={baked_tris}"
    assert all(len(p.vertices) <= 4 for p in wall.data.polygons), "Baked mesh must have zero n-gons"

    mats = [m for m in wall.data.materials if m is not None]
    outer_idx = mats.index(mat_outer)
    uv = wall.data.uv_layers.get("UVMap0")
    assert uv is not None
    outer_uvs = [
        tuple(round(x, 4) for x in uv.data[li].uv)
        for p in wall.data.polygons
        if p.material_index == outer_idx
        for li in p.loop_indices
    ]
    assert len(outer_uvs) > 0 and any(0.1 < u < 0.9 and 0.1 < v < 0.9 for u, v in outer_uvs)


def test_d12_preset_preserved_on_seed_and_baked_ui_state() -> None:
    _reset_scene()
    block = _make_concrete_block("PresetLock_D12", size=(1.0, 0.3, 1.5))
    _select_only([block])

    dmg = bpy.context.scene.fdt_damage
    bpy.ops.fdt.damage_apply_preset(preset="HEAVY")
    assert dmg.preset == "HEAVY"

    # Changing meta parameters keeps preset highlight intact
    dmg.seed = 9
    dmg.sharp_angle_deg = 30.0
    dmg.detail_level = "HIGH"
    assert dmg.preset == "HEAVY", f"Expected preset to remain HEAVY, got {dmg.preset}"

    # Changing shape parameter switches preset to CUSTOM
    dmg.edge_depth_mm = 42.0
    assert dmg.preset == "CUSTOM", f"Expected preset CUSTOM on shape tweak, got {dmg.preset}"

    # Verify panel locks tuning columns when viewing a baked object with backup
    bpy.ops.fdt.damage_apply_preset(preset="MEDIUM")
    dmg.keep_original_backup = True
    assert bpy.ops.fdt.damage_add() == {"FINISHED"}
    assert bpy.ops.fdt.damage_bake() == {"FINISHED"}

    class _TrackingLayout:
        def __init__(self):
            self.children = []
            self.enabled = True
            self.alert = False
            self.scale_y = 1.0

        def row(self, align=False):
            c = _TrackingLayout()
            self.children.append(c)
            return c

        def column(self, align=False):
            c = _TrackingLayout()
            self.children.append(c)
            return c

        def box(self):
            c = _TrackingLayout()
            self.children.append(c)
            return c

        def label(self, text="", **kwargs):
            return None

        def prop(self, data, prop_name, **kwargs):
            assert hasattr(data, prop_name), prop_name

        def operator(self, op_id, text="", **kwargs):
            return type("_Op", (), {})()

    root = _TrackingLayout()
    panel_damage.draw_damage(root, bpy.context)
    assert any(not c.enabled for c in root.children), "Expected tuning column disabled when viewing baked object!"


def test_d13_target_material_protects_non_concrete_parts() -> None:
    """Multi-material chunk (Concrete + Metal Frame): only Concrete is damaged; Metal is untouched."""
    _reset_scene()
    mat_concrete = bpy.data.materials.new("Concrete_Wall")
    mat_metal = bpy.data.materials.new("Window_Metal")
    mat_inner = bpy.data.materials.new("Concrete_Inner")

    mesh = bpy.data.meshes.new("MultiMat_D13")
    bm = bmesh.new()
    ret_c = bmesh.ops.create_cube(bm, size=1.0)
    for v in ret_c["verts"]:
        v.co.x *= 2.0
        v.co.y *= 0.2
        v.co.z *= 1.8
    for f in bm.faces:
        f.material_index = 0
    ret_m = bmesh.ops.create_cube(bm, size=1.0)
    for v in ret_m["verts"]:
        v.co.x = v.co.x * 0.7 - 0.3
        v.co.y = v.co.y * 0.26
        v.co.z = v.co.z * 0.9 - 0.2
    m_faces = [f for f in bm.faces if all(v in ret_m["verts"] for v in f.verts)]
    for f in m_faces:
        f.material_index = 1
    bm.to_mesh(mesh)
    bm.free()

    mesh.materials.append(mat_concrete)
    mesh.materials.append(mat_metal)
    obj = bpy.data.objects.new("BuildingChunk_D13", mesh)
    bpy.context.scene.collection.objects.link(obj)
    _select_only([obj])

    orig_metal_verts = sorted(
        (round(v.co.x, 5), round(v.co.y, 5), round(v.co.z, 5))
        for p in obj.data.polygons
        if p.material_index == 1
        for vi in p.vertices
        for v in (obj.data.vertices[vi],)
    )
    orig_metal_faces = sum(1 for p in obj.data.polygons if p.material_index == 1)

    dmg = bpy.context.scene.fdt_damage
    dmg.target_material = mat_concrete
    dmg.inner_material = mat_inner
    bpy.ops.fdt.damage_apply_preset(preset="HEAVY")
    dmg.detail_level = "HIGH"

    assert bpy.ops.fdt.damage_add() == {"FINISHED"}
    assert bpy.ops.fdt.damage_bake() == {"FINISHED"}

    mats = [m for m in obj.data.materials if m is not None]
    assert mat_metal in mats and mat_inner in mats
    metal_idx = mats.index(mat_metal)
    inner_idx = mats.index(mat_inner)

    new_metal_faces = sum(1 for p in obj.data.polygons if p.material_index == metal_idx)
    new_metal_verts = sorted(
        (round(v.co.x, 5), round(v.co.y, 5), round(v.co.z, 5))
        for p in obj.data.polygons
        if p.material_index == metal_idx
        for vi in p.vertices
        for v in (obj.data.vertices[vi],)
    )
    assert new_metal_faces == orig_metal_faces, f"Metal frame altered! {orig_metal_faces} -> {new_metal_faces}"
    assert new_metal_verts == orig_metal_verts, "Metal frame vertices must stay 100% untouched!"
    assert any(p.material_index == inner_idx for p in obj.data.polygons), "Concrete inner faces missing!"
    total_tris = ds.count_mesh_tris(obj.data)
    cap = dmg.target_added_tris + 250
    assert total_tris <= cap, f"Expected Game-Ready tri count <= {cap}, got {total_tris}"


ALL_TESTS = [
    test_d01_direct_noise_fracture_deterministic_and_manifold,
    test_d02_peel_and_crack_polycount_bounded,
    test_d03_add_damage_preserves_outer_uvs_and_tags_inner_faces,
    test_d04_multi_object_auto_varied_seed_and_revert,
    test_d05_selection_mask_restricts_damage_to_tagged_edges,
    test_d06_stamps_cut_and_cleanup_on_bake,
    test_d07_keep_backup_and_reedit_roundtrip,
    test_d08_vault_protected_objects_skipped,
    test_d09_damage_panel_draw_and_icon,
    test_d10_thin_wall_thickness_clamp_and_no_floating_shards,
    test_d11_damaged_zone_decimate_respects_tri_budget_and_outer_uvs,
    test_d12_preset_preserved_on_seed_and_baked_ui_state,
    test_d13_target_material_protects_non_concrete_parts,
]


def test_d14_rockcut_budget_tiers_single_solid_no_punch_through() -> None:
    """Rock-Cut: Detail tier + Max +Tris drive the budget; thin wall stays one solid, no punch-through."""
    import bmesh as _bm
    from FullDestruc_Tool.core import damage_rockcut as drc
    from FullDestruc_Tool.core import damage_state as _ds

    results = {}
    for tier, added in (("LOW", 1300), ("HIGH", 6800)):
        bm = _bm.new()
        _bm.ops.create_cube(bm, size=1.0)
        _bm.ops.scale(bm, verts=bm.verts, vec=(2.0, 0.18, 1.8))
        _bm.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=3, use_grid_fill=True)
        _bm.ops.triangulate(bm, faces=list(bm.faces))
        me = bpy.data.meshes.new(f"RC_{tier}")
        bm.to_mesh(me)
        bm.free()
        tgt = bpy.data.objects.new(f"RC_{tier}", me)
        bak = bpy.data.objects.new(f"RC_{tier}_bak", me.copy())
        bpy.context.scene.collection.objects.link(tgt)
        bpy.context.scene.collection.objects.link(bak)
        params = _ds.normalize_params({"preset": "HEAVY", "detail_level": tier, "target_added_tris": added,
                                       "solver": "ROCKCUT", "edge_coverage": 0.6, "spall_density": 0.4})
        assert drc.apply_rockcut_damage(bpy.context, tgt, bak, params, 88, None), f"{tier}: rockcut failed"
        tris = _ds.count_mesh_tris(tgt.data)
        orig = _ds.count_mesh_tris(bak.data)
        assert tris <= orig + added + 8, f"{tier}: {tris} tris exceeds budget {orig + added}"
        bm2 = _bm.new()
        bm2.from_mesh(tgt.data)
        seen, comps = set(), 0
        for f in bm2.faces:
            if f.index in seen:
                continue
            comps += 1
            stack = [f]
            seen.add(f.index)
            while stack:
                cf = stack.pop()
                for e in cf.edges:
                    for nf in e.link_faces:
                        if nf.index not in seen:
                            seen.add(nf.index)
                            stack.append(nf)
        ys = [v.co.y for v in bm2.verts]
        bm2.free()
        assert comps == 1, f"{tier}: {comps} components"
        assert min(ys) >= -0.0905 and max(ys) <= 0.0905, f"{tier}: punch-through/bulge y=({min(ys)}, {max(ys)})"
        inner = [m for m in tgt.data.materials if m and m.name == drc.INNER_MAT_NAME]
        assert inner, f"{tier}: PBR inner concrete material not assigned"
        results[tier] = tris
    assert results["HIGH"] > results["LOW"] * 2, f"tier budgets not distinct: {results}"


ALL_TESTS.append(test_d14_rockcut_budget_tiers_single_solid_no_punch_through)
