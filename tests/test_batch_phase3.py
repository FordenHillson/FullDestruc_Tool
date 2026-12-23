"""Phase 3 Batch tests: S4 internal convex, S5 LOD and S6 mesh cleanup."""

from __future__ import annotations

import os
import shutil
import tempfile

import bmesh
import bpy

from FullDestruc_Tool.core import (
    batch,
    batch_common,
    batch_convex,
    batch_gamemat,
    batch_lod,
    batch_naming,
)

from test_batch_phase2 import (
    _find_result,
    _remove_object,
    _reset_batch_props,
    _select_only,
)


def _make_box_object(name: str, cuts: int = 0, location=(0.0, 0.0, 0.0)) -> object:
    bm = bmesh.new()
    try:
        bmesh.ops.create_cube(bm, size=2.0)
        if cuts > 0:
            bmesh.ops.subdivide_edges(
                bm,
                edges=bm.edges[:],
                cuts=cuts,
                use_grid_fill=True,
            )
        mesh = bpy.data.meshes.new(f"{name}_Mesh")
        bm.to_mesh(mesh)
    finally:
        bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _make_material_box(name: str, materials: list, face_slots: list) -> object:
    obj = _make_box_object(name)
    mesh = obj.data
    for material in materials:
        mesh.materials.append(material)
    for index, polygon in enumerate(mesh.polygons):
        polygon.material_index = face_slots[index % len(face_slots)]
    mesh.update()
    return obj


def _remove_collection(name: str) -> None:
    collection = bpy.data.collections.get(name)
    if collection is not None:
        bpy.data.collections.remove(collection)


def _remove_material(name: str) -> None:
    material = bpy.data.materials.get(name)
    if material is not None:
        bpy.data.materials.remove(material)


def test_batch_naming_collider_and_lod_helpers() -> None:
    assert batch_naming.get_base_name("UCX_BOX") == "BOX"
    assert batch_naming.get_base_name("BOX_LOD2") == "BOX"
    assert batch_naming.get_base_name("BOX_LOD0.001") == "BOX"
    assert batch_naming.get_base_name("UCX_D_BOX_LOD1") == "D_BOX"
    assert batch_naming.is_collider_name("UCX_BOX") is True
    assert batch_naming.is_collider_name("COM_PROP") is True
    assert batch_naming.is_collider_name("BOX") is False
    assert batch_naming.get_lod_index("BOX_LOD3") == 3
    assert batch_naming.get_lod_index("BOX") is None
    assert batch_naming.lod_strip("BOX_LOD0") == "BOX"
    assert batch_naming.lod_strip("BOX_LOD0.001") == "BOX"
    assert batch_naming.lod_strip("BOX.001") == "BOX.001"
    assert batch_convex.acronym_from_value("Destructible") == "D"
    assert batch_convex.acronym_from_value("Dynamic Crate") == "DC"
    assert batch_convex.acronym_from_value("crate") == "CRA"


def test_batch_s4_generate_convex_internal_and_gamemat() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    props.scope = "SELECTED"
    p = props.gen_convex
    p.enabled = True
    p.convex_mode = "SMART"
    p.use_smart_mode = True
    p.dissolve_angle = 5.0
    p.collapse_ratio = 0.9
    p.use_gamemat = True
    p.gamemat = ""
    p.use_layer_preset = True
    p.layer_preset = "Destructible"
    p.create_com = False

    temp_root = tempfile.mkdtemp(prefix="fdt_batch_p3_")
    db_path = os.path.join(temp_root, "gamemat_db.json")
    old_override = batch_gamemat.database_path_override
    source = _make_box_object("BOX_LOD0", location=(2.0, 0.0, 0.0))
    source[batch_common.PRE_GAMEMAT_PROP] = "concrete_1F9B1EF71C02CCF6"
    collider = None
    try:
        batch_gamemat.write_database(
            [batch_gamemat.GameMatEntry("concrete", "1F9B1EF71C02CCF6")],
            path=db_path,
        )
        batch_gamemat.database_path_override = db_path
        _select_only([source])
        report = batch.run_sync(
            bpy.context,
            props,
            only_steps=("s04",),
            check_preflight=False,
        )
        assert report.ok is True
        collider = bpy.data.objects.get("UCX_D_BOX")
        assert collider is not None and collider.type == "MESH"
        assert bpy.data.objects.get("COM_BOX") is None
        assert len(collider.data.vertices) == 8
        assert len(collider.data.polygons) >= 6
        assert all(poly.use_smooth is False for poly in collider.data.polygons)
        assert collider.get("usage") == "Destructible"
        assert len(collider.data.materials) == 1
        material = collider.data.materials[0]
        assert material is not None
        assert material.name == "concrete_1F9B1EF71C02CCF6"
        assert collider.get("fdt_gamemat_key") == "concrete_1F9B1EF71C02CCF6"
        assert abs(collider.matrix_world.translation.x - 2.0) < 1e-4
        assert abs(collider.matrix_world.translation.y) < 1e-4
        step_dict = report.to_dict()["steps"][0]
        entry = _find_result(step_dict, "BOX_LOD0")
        assert entry["status"] == batch_common.STATUS_SUCCESS
        assert "Convex → UCX_D_BOX" in entry["message"]
    finally:
        _remove_object(source)
        _remove_object(collider)
        _remove_material("concrete_1F9B1EF71C02CCF6")
        batch_gamemat.database_path_override = old_override
        shutil.rmtree(temp_root, ignore_errors=True)
        _reset_batch_props()


def test_batch_s4_lod_convex_warning_com_and_skip_existing() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    props.scope = "SELECTED"
    p = props.gen_convex
    p.enabled = True
    p.convex_mode = "LOD_CONVEX"
    p.use_gamemat = True
    p.gamemat = "missing_mat_0000000000000000"
    p.use_layer_preset = False
    p.create_com = True
    source = _make_box_object("PROP_LOD0")
    skip_source = _make_box_object("SKIP_LOD0")
    existing = _make_box_object("UCX_SKIP")
    created = []
    try:
        _select_only([source, skip_source])
        report = batch.run_sync(
            bpy.context,
            props,
            only_steps=("s04",),
            check_preflight=False,
        )
        assert report.ok is True
        collider = bpy.data.objects.get("UCX_PROP")
        com = bpy.data.objects.get("COM_PROP")
        assert collider is not None and len(collider.data.polygons) >= 4
        assert len(collider.data.materials) == 0
        assert com is not None and com.type == "EMPTY"
        assert com.empty_display_type == "PLAIN_AXES"
        assert abs(com.location.x) < 1e-3 and abs(com.location.y) < 1e-3
        assert bpy.data.objects.get("UCX_SKIP_01") is None
        step_dict = report.to_dict()["steps"][0]
        entry = _find_result(step_dict, "PROP_LOD0")
        assert entry["status"] == batch_common.STATUS_WARNING
        assert "LOD Convex → UCX_PROP" in entry["message"]
        assert "not found in database" in entry["message"]
        skipped = _find_result(step_dict, "SKIP_LOD0")
        assert skipped["status"] == batch_common.STATUS_SKIPPED
        assert skipped["message"] == "Collider already exists"
        created.extend([collider, com])
    finally:
        _remove_object(source)
        _remove_object(skip_source)
        _remove_object(existing)
        for obj in created:
            _remove_object(obj)
        _reset_batch_props()


def test_batch_s5_lod_plan_face_budget() -> None:
    assert batch_lod.lod_plan(50, [0.4, 0.2], 80) == ("COPY", [1.0])
    mode, effective = batch_lod.lod_plan(1000, [0.4, 0.2], 80)
    assert mode == "DECIMATE"
    assert len(effective) == 2
    assert abs(effective[0] - 0.4) < 1e-9
    assert abs(effective[1] - 0.079) < 1e-9
    mode, effective = batch_lod.lod_plan(1000, [0.4, 0.2, 0.1], 250)
    assert mode == "DECIMATE"
    assert effective == [0.4, 0.2]
    try:
        batch_lod.lod_plan(100, [], 10)
    except ValueError as exc:
        assert "at least one ratio" in str(exc)
    else:
        raise AssertionError("Expected ValueError for empty ratios")


def test_batch_s5_generate_lod_step_and_skip() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    props.scope = "SELECTED"
    p = props.lod
    p.enabled = True
    p.lod_count = 2
    p.lod_face_stop = 10
    p.engine = "LOD_TOOL"
    p.lod1_ratio = 0.4
    p.lod2_ratio = 0.2
    p.use_collections = True
    source = _make_box_object("LODBOX_LOD0", cuts=2, location=(1.0, 2.0, 3.0))
    tiny = _make_box_object("TINY_LOD0")
    dup_source = _make_box_object("DUP_LOD0")
    dup_existing = _make_box_object("DUP_LOD1")
    created_names = ["LODBOX_LOD1", "LODBOX_LOD2", "TINY_LOD1"]
    try:
        mesh = tiny.data
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            faces = bm.faces[:]
            bmesh.ops.delete(bm, geom=faces[1:], context="FACES")
            bm.to_mesh(mesh)
        finally:
            bm.free()
        mesh.update()

        _select_only([source])
        report = batch.run_sync(bpy.context, props, only_steps=("s05",), check_preflight=False)
        assert report.ok is True
        lod1 = bpy.data.objects.get("LODBOX_LOD1")
        lod2 = bpy.data.objects.get("LODBOX_LOD2")
        assert lod1 is not None and lod2 is not None
        assert 0 < len(lod2.data.polygons) <= len(lod1.data.polygons)
        assert len(lod1.data.polygons) < len(source.data.polygons)
        assert abs(lod1.matrix_world.translation.x - 1.0) < 1e-4
        assert abs(lod1.matrix_world.translation.y - 2.0) < 1e-4
        assert abs(lod1.matrix_world.translation.z - 3.0) < 1e-4
        collection = bpy.data.collections.get("LODBOX_LODs")
        assert collection is not None
        assert "LODBOX_LOD1" in collection.objects and "LODBOX_LOD2" in collection.objects
        step_dict = report.to_dict()["steps"][0]
        entry = _find_result(step_dict, "LODBOX_LOD0")
        assert entry["status"] == batch_common.STATUS_SUCCESS
        assert entry["message"].startswith("2 LODs (Decimate)")

        _select_only([tiny])
        report = batch.run_sync(bpy.context, props, only_steps=("s05",), check_preflight=False)
        assert report.ok is True
        tiny_lod = bpy.data.objects.get("TINY_LOD1")
        assert tiny_lod is not None
        assert len(tiny_lod.data.polygons) == len(tiny.data.polygons)
        tiny_entry = _find_result(report.to_dict()["steps"][0], "TINY_LOD0")
        assert tiny_entry["message"] == "1 LODs (COPY)"

        _select_only([dup_source])
        report = batch.run_sync(bpy.context, props, only_steps=("s05",), check_preflight=False)
        assert report.ok is True
        dup_entry = _find_result(report.to_dict()["steps"][0], "DUP_LOD0")
        assert dup_entry["status"] == batch_common.STATUS_SKIPPED
        assert dup_entry["message"] == "LOD1 already exists"
    finally:
        for name in [source.name, tiny.name, dup_source.name, dup_existing.name, *created_names]:
            _remove_object(bpy.data.objects.get(name))
        _remove_collection("LODBOX_LODs")
        _remove_collection("TINY_LODs")
        _reset_batch_props()


def test_batch_s6_mesh_cleanup_materials_and_normals() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    props.scope = "SELECTED"
    p = props.mesh_cleanup
    p.enabled = True
    p.remove_duplicate_materials = True
    p.remove_unused_slots = True
    p.smooth_by_angle = True
    p.smooth_angle = 30.0
    p.weighted_normal = True
    base_mat = bpy.data.materials.new("FDT_CleanMat")
    dup_mat = bpy.data.materials.new("FDT_CleanMat.001")
    unused_mat = bpy.data.materials.new("FDT_CleanUnused")
    seed = _make_material_box("CLEAN_LOD0", [base_mat, dup_mat, unused_mat], [0, 1])
    lod1 = _make_material_box("CLEAN_LOD1", [base_mat, dup_mat, unused_mat], [1, 0])
    collider = _make_material_box("UCX_CLEAN", [base_mat, dup_mat], [0, 1])
    try:
        _select_only([seed])
        report = batch.run_sync(bpy.context, props, only_steps=("s06",), check_preflight=False)
        assert report.ok is True
        step_dict = report.to_dict()["steps"][0]
        names = {item["name"] for item in step_dict["objects"]}
        assert {"CLEAN_LOD0", "CLEAN_LOD1", "UCX_CLEAN"} <= names
        for obj in (seed, lod1, collider):
            assert len(obj.data.materials) == 1
            assert obj.data.materials[0] == base_mat
            assert all(poly.material_index == 0 for poly in obj.data.polygons)
            assert all(poly.use_smooth is True for poly in obj.data.polygons)
            assert len(obj.modifiers) == 0
        seed_entry = _find_result(step_dict, "CLEAN_LOD0")
        assert seed_entry["status"] == batch_common.STATUS_SUCCESS
        assert "duplicate materials fixed" in seed_entry["message"]
        assert "duplicate slots merged" in seed_entry["message"]
        assert "unused slots removed" in seed_entry["message"]
        assert "weighted normal" in seed_entry["message"]
        assert seed.data.attributes.get("custom_normal") is not None or seed.data.has_custom_normals
    finally:
        for obj in (seed, lod1, collider):
            _remove_object(obj)
        for name in ("FDT_CleanMat", "FDT_CleanMat.001", "FDT_CleanUnused"):
            _remove_material(name)
        _reset_batch_props()


ALL_TESTS = (
    test_batch_naming_collider_and_lod_helpers,
    test_batch_s4_generate_convex_internal_and_gamemat,
    test_batch_s4_lod_convex_warning_com_and_skip_existing,
    test_batch_s5_lod_plan_face_budget,
    test_batch_s5_generate_lod_step_and_skip,
    test_batch_s6_mesh_cleanup_materials_and_normals,
)
