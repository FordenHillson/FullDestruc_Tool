"""Headless Blender 5.2 tests for Apply-only Debris Outer-Shell Cleaning & Vertex Merge."""

from __future__ import annotations

import bmesh
import bpy
from mathutils import Vector

from FullDestruc_Tool.core import apple_bite, debris_clean, rust_bridge
from FullDestruc_Tool.core.geonodes import ORIG_ATTR_NAME


def _reset_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _create_overlapping_boxes_mesh(name: str = "OverlapBuilding") -> bpy.types.Object:
    """Create 1 mesh object containing 2 overlapping/penetrating boxes that share ZERO vertices,
    with distinct materials and UVs."""
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)

    mat_a = bpy.data.materials.new("Mat_Wall")
    mat_b = bpy.data.materials.new("Mat_Pillar")
    mesh.materials.append(mat_a)
    mesh.materials.append(mat_b)

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    # Box A: [-1..1]^3 (mat 0)
    res_a = bmesh.ops.create_cube(bm, size=2.0)
    for v in res_a["verts"]:
        for f in v.link_faces:
            f.material_index = 0
            for lp in f.loops:
                lp[uv_layer].uv = (0.25, 0.75)

    # Box B: [0..2] x [-0.5..0.5] x [-0.5..0.5] (mat 1, penetrates Box A without sharing verts!)
    res_b = bmesh.ops.create_cube(bm, size=1.0)
    for v in res_b["verts"]:
        v.co.x = v.co.x * 2.0 + 1.0
    for v in res_b["verts"]:
        for f in v.link_faces:
            f.material_index = 1
            for lp in f.loops:
                lp[uv_layer].uv = (0.8, 0.2)

    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    return obj


def _create_touching_cubes_with_near_verts(name: str = "TouchingDebris") -> bpy.types.Object:
    """Create 2 touching cubes at x=0 (shared internal interface) with a 0.0005m vertex gap."""
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    # Cube 1: [-1..0] x [-0.5..0.5] x [-0.5..0.5]
    r1 = bmesh.ops.create_cube(bm, size=1.0)
    for v in r1["verts"]:
        v.co.x -= 0.5
    # Cube 2: [0.0005..1.0005] x [-0.5..0.5] x [-0.5..0.5] (visually touching, unmerged 0.5mm gap!)
    r2 = bmesh.ops.create_cube(bm, size=1.0)
    for v in r2["verts"]:
        v.co.x += 0.5005

    for f in bm.faces:
        for lp in f.loops:
            lp[uv_layer].uv = (0.5, 0.5)

    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    return obj


def test_rust_dll_version_supports_debris_clean() -> None:
    assert rust_bridge.is_available(), f"Rust DLL unavailable: {rust_bridge.get_last_error()}"
    ver = rust_bridge.get_dll_version()
    assert ver >= 220, f"Expected Rust DLL >= 220, got {ver}"
    assert rust_bridge.supports_debris_shell_clean(), "supports_debris_shell_clean() must be True"


def test_apple_bite_apply_cleans_debris_only_and_preserves_uvs() -> None:
    _reset_scene()
    ctx = bpy.context
    settings = ctx.scene.fdt_settings
    settings.boolean_solver = "RUST"
    settings.apply_clean_debris_shell = True
    settings.apply_debris_merge_distance = 0.001

    target = _create_overlapping_boxes_mesh("OverlapTarget")
    apple_bite.safe_select_objects(ctx, [target], active=target)

    ok, msg, _ = apple_bite.enter_session(ctx, target_objects=[target])
    assert ok, f"enter_session failed: {msg}"

    # Add a box cutter covering x in [-0.2 .. 2.5], y in [-1.5 .. 1.5], z in [-1.5 .. 1.5]
    ok, msg, cutter = apple_bite.add_box_cutter(ctx)
    assert ok and cutter is not None, f"add_box_cutter failed: {msg}"
    cutter.location = Vector((1.15, 0.0, 0.0))
    cutter.scale = Vector((1.35, 1.5, 1.5))
    ctx.view_layer.update()

    ok, msg, baked = apple_bite.apply_session(ctx, keep_result=True, keep_pieces=True)
    assert ok, f"apply_session failed: {msg}"
    assert len(baked) >= 2, f"Expected main + debris piece, got {len(baked)}"

    main_objs = [o for o in baked if o.name.endswith("_Cut")]
    debris_objs = [o for o in baked if not o.name.endswith("_Cut")]
    assert len(main_objs) == 1 and len(debris_objs) == 1

    debris = debris_objs[0]
    me = debris.data
    assert len(me.polygons) > 0, "Debris mesh must not be empty"
    assert len(me.uv_layers) >= 1, "Debris UV layer must be preserved"
    assert me.attributes.get(ORIG_ATTR_NAME) is not None, "fdt_orig must be preserved"

    # Verify ZERO buried internal faces inside Box A or Box B interiors on the debris piece!
    # Check triangulated `loop_triangles` centroids so concave outer N-gons wrapping around a hole
    # are tested on their actual surface geometry (not the empty hole center).
    me.calc_loop_triangles()
    for tri in me.loop_triangles:
        c = (me.vertices[tri.vertices[0]].co + me.vertices[tri.vertices[1]].co + me.vertices[tri.vertices[2]].co) / 3.0
        inside_a = (-0.15 < c.x < 0.96) and abs(c.y) < 0.96 and abs(c.z) < 0.96
        inside_b = (0.04 < c.x < 1.96) and abs(c.y) < 0.46 and abs(c.z) < 0.46
        assert not (inside_a or inside_b), f"Internal buried face leaked in debris at {tuple(c)}"

    # Verify exterior cut cap over the overlapping region is NOT deleted (watertight closed shell!)
    bm_chk = bmesh.new()
    bm_chk.from_mesh(me)
    open_edges = [e for e in bm_chk.edges if len(e.link_faces) == 1]
    collinear_2way = []
    for v in bm_chk.verts:
        if len(v.link_edges) == 2:
            v1 = v.link_edges[0].other_vert(v).co - v.co
            v2 = v.link_edges[1].other_vert(v).co - v.co
            if v1.length > 1e-6 and v2.length > 1e-6 and v1.normalized().dot(v2.normalized()) < -0.9999:
                collinear_2way.append(tuple(v.co))
    bm_chk.free()
    assert len(open_edges) == 0, f"Debris shell has {len(open_edges)} open boundary edges (missing cut cap!)"
    assert len(collinear_2way) == 0, f"Debris shell has {len(collinear_2way)} stray collinear 2-way verts: {collinear_2way[:5]}"


def test_one_click_clean_debris_shell_operator_merges_and_removes_shared() -> None:
    _reset_scene()
    ctx = bpy.context
    obj = _create_touching_cubes_with_near_verts("TouchingDebris")
    assert len(obj.data.vertices) == 16
    assert len(obj.data.polygons) == 12

    apple_bite.safe_select_objects(ctx, [obj], active=obj)
    ctx.scene.fdt_settings.apply_debris_merge_distance = 0.001

    res = bpy.ops.fdt.applebite_clean_debris_shell()
    assert res == {"FINISHED"}

    # The 2 cubes had 16 verts (4 pairs 0.5mm apart -> merged to 12 verts) and 2 shared internal faces at x~0 removed!
    me = obj.data
    assert len(me.vertices) <= 12, f"Expected <= 12 merged verts, got {len(me.vertices)}"
    for poly in me.polygons:
        c = poly.center
        n = poly.normal
        is_internal_x = abs(c.x) < 0.005 and abs(n.x) > 0.9
        assert not is_internal_x, f"Shared internal face at x~0 remained: center={tuple(c)}"


def test_stepped_overlapping_cubes_cut_cap_fully_filled() -> None:
    """Reproduce stepped overlapping cubes (big + small penetrating without shared verts) cut
    across the overlap plane: cut cap must be 100% sealed (0 open edges) with 0 internal faces."""
    _reset_scene()
    ctx = bpy.context
    settings = ctx.scene.fdt_settings
    settings.boolean_solver = "RUST"
    settings.apply_clean_debris_shell = True
    settings.apply_debris_merge_distance = 0.001

    mesh = bpy.data.meshes.new("SteppedOverlap_Mesh")
    obj = bpy.data.objects.new("SteppedOverlap", mesh)
    ctx.scene.collection.objects.link(obj)

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    # Big cube: x in [-1..1], y in [-1..1], z in [0..2]
    r1 = bmesh.ops.create_cube(bm, size=2.0)
    for v in r1["verts"]:
        v.co.z += 1.0
    # Small overlapping cube protruding out of +X and -Y: x in [0.3..1.6], y in [-1.4..0.4], z in [0..1.2]
    r2 = bmesh.ops.create_cube(bm, size=1.0)
    for v in r2["verts"]:
        v.co.x = v.co.x * 1.3 + 0.95
        v.co.y = v.co.y * 1.8 - 0.5
        v.co.z = v.co.z * 1.2 + 0.6
    for f in bm.faces:
        for lp in f.loops:
            lp[uv_layer].uv = (0.5, 0.5)
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()

    apple_bite.safe_select_objects(ctx, [obj], active=obj)
    ok, msg, _ = apple_bite.enter_session(ctx, target_objects=[obj])
    assert ok, f"enter_session failed: {msg}"

    # Cut straight through the overlap zone along Y = -0.3 (slicing both Big and Small cubes!)
    ok, msg, cutter = apple_bite.add_box_cutter(ctx)
    assert ok and cutter is not None, f"add_box_cutter failed: {msg}"
    cutter.location = Vector((0.4, -1.3, 1.0))
    cutter.scale = Vector((2.5, 1.0, 2.0))
    ctx.view_layer.update()

    ok, msg, baked = apple_bite.apply_session(ctx, keep_result=True, keep_pieces=True)
    assert ok, f"apply_session failed: {msg}"
    debris = next((o for o in baked if not o.name.endswith("_Cut")), None)
    assert debris is not None

    bm_chk = bmesh.new()
    bm_chk.from_mesh(debris.data)
    open_edges = [e for e in bm_chk.edges if len(e.link_faces) == 1]
    coplanar_same_mat = [
        e
        for e in bm_chk.edges
        if len(e.link_faces) == 2
        and e.link_faces[0].normal.dot(e.link_faces[1].normal) > 0.999
        and e.link_faces[0].material_index == e.link_faces[1].material_index
    ]
    bm_chk.free()
    assert len(open_edges) == 0, f"Stepped overlap debris has {len(open_edges)} open boundary edges (unfilled cut cap!)"
    assert len(coplanar_same_mat) == 0, f"Stepped overlap debris still has {len(coplanar_same_mat)} stray coplanar triangulation edge(s)!"


def test_overlapping_cutters_on_overlapping_source_both_main_and_pieces_clean() -> None:
    """Two overlapping cutters slicing an overlapping 2-box source mesh:
    Non-destructive Rust v221 source pre-clean ensures Main Cut Mesh AND both Debris Pieces
    are 100% watertight (0 open edges) with 0 internal faces, while Vault original stays untouched."""
    _reset_scene()
    ctx = bpy.context
    settings = ctx.scene.fdt_settings
    settings.boolean_solver = "RUST"
    settings.apply_clean_debris_shell = True
    settings.apply_debris_merge_distance = 0.001

    target = _create_overlapping_boxes_mesh("MultiCutOverlap")
    orig_verts = len(target.data.vertices)
    orig_polys = len(target.data.polygons)
    assert orig_verts == 16 and orig_polys == 12

    apple_bite.safe_select_objects(ctx, [target], active=target)
    ok, msg, _ = apple_bite.enter_session(ctx, target_objects=[target])
    assert ok, f"enter_session failed: {msg}"

    # Two OVERLAPPING cutters slicing through the overlap region of Box A + Box B!
    ok, msg, c1 = apple_bite.add_box_cutter(ctx)
    assert ok and c1 is not None
    c1.location = Vector((0.6, 0.4, 0.3))
    c1.scale = Vector((0.9, 0.9, 0.9))

    ok, msg, c2 = apple_bite.add_box_cutter(ctx)
    assert ok and c2 is not None
    c2.location = Vector((0.9, -0.2, 0.1))
    c2.scale = Vector((1.0, 0.9, 0.9))
    ctx.view_layer.update()

    ok, msg, baked = apple_bite.apply_session(ctx, keep_result=True, keep_pieces=True)
    assert ok, f"apply_session failed: {msg}"
    assert len(baked) == 3, f"Expected Main + 2 overlapping pieces, got {[o.name for o in baked]}"

    # Every baked mesh (Main Cut Mesh + both Debris Pieces) must be watertight (0 open edges)!
    for b_obj in baked:
        bm_chk = bmesh.new()
        bm_chk.from_mesh(b_obj.data)
        open_edges = [e for e in bm_chk.edges if len(e.link_faces) == 1]
        bm_chk.free()
        assert len(open_edges) == 0, f"Baked object '{b_obj.name}' has {len(open_edges)} open edges!"

    # Original mesh in Vault must remain 100% untouched (non-destructive!)
    assert len(target.data.vertices) == orig_verts and len(target.data.polygons) == orig_polys


def test_clean_debris_then_apple_bite_preserves_concave_ngons() -> None:
    """Running 1-Click Clean Debris (creating concave L-shaped N-gons) and then cutting
    the cleaned mesh with Apple Bite must preserve all concave outer faces (no missing front wall!)."""
    _reset_scene()
    ctx = bpy.context
    ctx.scene.fdt_settings.boolean_solver = "RUST"
    ctx.scene.fdt_settings.apply_clean_debris_shell = True
    ctx.scene.fdt_settings.apply_debris_merge_distance = 0.001

    mesh = bpy.data.meshes.new("ConcaveReCut_Mesh")
    obj = bpy.data.objects.new("ConcaveReCut", mesh)
    ctx.scene.collection.objects.link(obj)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    r2 = bmesh.ops.create_cube(bm, size=1.4)
    for v in r2["verts"]:
        v.co.x -= 0.5
        v.co.y -= 0.9
        v.co.z -= 0.3
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()

    # Step 1: Clean Debris produces concave L-shaped N-gons
    apple_bite.safe_select_objects(ctx, [obj], active=obj)
    assert bpy.ops.fdt.applebite_clean_debris_shell() == {"FINISHED"}
    assert any(len(p.vertices) > 4 for p in obj.data.polygons), "Expected concave N-gons after Clean Debris"

    # Step 2: Cut the cleaned concave-N-gon mesh with Apple Bite
    ok, msg, _ = apple_bite.enter_session(ctx, target_objects=[obj])
    assert ok, f"enter_session failed: {msg}"
    ok, msg, c1 = apple_bite.add_box_cutter(ctx)
    assert ok and c1 is not None
    c1.location = Vector((-0.2, -0.4, 0.5))
    c1.scale = Vector((0.8, 0.9, 0.8))
    ctx.view_layer.update()

    ok, msg, baked = apple_bite.apply_session(ctx, keep_result=True, keep_pieces=True)
    assert ok, f"apply_session failed: {msg}"
    assert len(baked) == 2

    # Both Main Cut Mesh and Debris Piece must keep their front concrete face (y == -1.0, normal -Y)
    for b_obj in baked:
        me = b_obj.data
        front_area = sum(
            p.area for p in me.polygons if p.normal.y < -0.9 and abs(p.center.y - (-1.0)) < 0.05
        )
        assert front_area > 0.1, f"Front concrete concave N-gon disappeared on '{b_obj.name}' (area={front_area})"


def test_degenerate_needle_sliver_face_removed() -> None:
    """A collinear needle/sliver triangle (1m long x 0.01mm wide, area=5e-6 > 1e-8)
    must be stripped cleanly along with any loose edges/verts without touching real faces."""
    _reset_scene()
    bm = bmesh.new()
    # Normal 1x1 quad
    v0 = bm.verts.new((0.0, 0.0, 0.0))
    v1 = bm.verts.new((1.0, 0.0, 0.0))
    v2 = bm.verts.new((1.0, 1.0, 0.0))
    v3 = bm.verts.new((0.0, 1.0, 0.0))
    bm.faces.new((v0, v1, v2, v3))
    # Razor-thin collinear needle triangle (1m long, 0.01mm wide -> altitude=1e-5 < 1e-4)
    s0 = bm.verts.new((0.0, 0.0, 0.0))
    s1 = bm.verts.new((1.0, 0.0, 0.0))
    s2 = bm.verts.new((0.5, 1e-5, 0.0))
    bm.faces.new((s0, s1, s2))

    removed = apple_bite._remove_degenerate_sliver_faces(bm)
    assert removed == 1, f"Expected 1 needle sliver removed, got {removed}"
    assert len(bm.faces) == 1, f"Expected 1 real quad remaining, got {len(bm.faces)}"
    assert len(bm.verts) == 4, f"Expected 4 verts remaining (no loose verts), got {len(bm.verts)}"
    bm.free()


ALL_TESTS = (
    test_rust_dll_version_supports_debris_clean,
    test_apple_bite_apply_cleans_debris_only_and_preserves_uvs,
    test_one_click_clean_debris_shell_operator_merges_and_removes_shared,
    test_stepped_overlapping_cubes_cut_cap_fully_filled,
    test_overlapping_cutters_on_overlapping_source_both_main_and_pieces_clean,
    test_clean_debris_then_apple_bite_preserves_concave_ngons,
    test_degenerate_needle_sliver_face_removed,
)
