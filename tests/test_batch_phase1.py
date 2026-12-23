"""Phase 1 Batch tests: property schema, report model, presets and game materials."""

from __future__ import annotations

import os
import shutil
import tempfile

import bpy

from FullDestruc_Tool import props_batch
from FullDestruc_Tool.core import batch_common, batch_gamemat, batch_presets


def _make_temp_dir(prefix: str) -> str:
    return tempfile.mkdtemp(prefix=prefix)


def _remove_object(obj) -> None:
    if obj is not None and obj.name in bpy.data.objects:
        bpy.data.objects.remove(obj, do_unlink=True)


def _write_meta(path: str, guid: str, resource: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    text = (
        "MetaFileClass {\r\n"
        f' Name "{{{guid}}}{resource}"\r\n'
        " Configurations {\r\n"
        "  GameMaterialResourceClass PC {\r\n"
        "  }\r\n"
        " }\r\n"
        "}\r\n"
    )
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def test_batch_props_registered_and_defaults() -> None:
    scene = bpy.context.scene
    assert hasattr(scene, "fdt_batch"), "Scene.fdt_batch was not registered"
    batch = scene.fdt_batch
    assert batch.scope == "SCENE"
    assert batch.abort_on_error is True
    for name in (
        "prep", "clean_scene", "fix_name", "fix_geometry", "gen_convex",
        "lod", "mesh_cleanup", "bake_mlod", "rebake", "export", "meta_file", "game_mat",
    ):
        assert getattr(batch, name, None) is not None, f"Missing sub-group: {name}"

    assert abs(batch.prep.size_min - 0.05) < 1e-6
    assert abs(batch.prep.size_max - 2.0) < 1e-6
    assert batch.prep.checklist_debris_material is False
    assert batch.prep.checklist_non_manifold is False
    assert batch.clean_scene.backup_enabled is True
    assert batch.clean_scene.max_uv_channels == 2
    assert batch.clean_scene.uv_name_0 == "UVMap0"
    assert batch.clean_scene.uv_name_1 == "UVMap1"
    assert batch.fix_name.mode == "FDST"
    assert [item.identifier for item in batch.fix_name.bl_rna.properties["mode"].enum_items] == [
        "DEFAULT", "FDST", "DST",
    ]
    assert abs(batch.fix_geometry.merge_distance - 0.001) < 1e-6
    assert batch.fix_geometry.clear_unused_materials is True
    assert batch.fix_geometry.origin_to_center is True
    assert batch.fix_geometry.smooth_angle == 30.0
    assert batch.gen_convex.use_gamemat is True
    assert batch.gen_convex.use_layer_preset is True
    lod_items = [item.identifier for item in batch.lod.bl_rna.properties["engine"].enum_items]
    assert lod_items == ["LOD_TOOL", "BLENDER"], lod_items
    assert batch.lod.lod_count == 2
    assert batch.mesh_cleanup.remove_duplicate_materials is True
    assert batch.mesh_cleanup.remove_unused_slots is True
    assert batch.mesh_cleanup.smooth_by_angle is True
    assert batch.mesh_cleanup.weighted_normal is True
    assert batch.bake_mlod.resolution == 512
    assert batch.bake_mlod.step_remove_uv3 is True
    assert batch.bake_mlod.step_create_material is True
    assert not hasattr(batch.bake_mlod, "step_register_mat")
    assert not hasattr(batch.rebake, "rebake_mode")
    assert not hasattr(batch.lod, "use_simplygon_qem")
    assert batch.game_mat.auto_update == "OFF"
    assert batch.report_json == ""


def test_batch_dst_components_collection() -> None:
    batch = bpy.context.scene.fdt_batch
    batch.fix_name.mode = "DST"
    components = batch.fix_name.dst_components
    components.clear()
    comp = components.add()
    comp.label = "BOX"
    comp.dst_objects.add().object_name = "BOX_dst_01"
    comp.dst_objects.add().object_name = "BOX_dst_01_extra"
    comp.dbr_objects.add().object_name = "BOX_dst_01_dbr_01"
    assert len(components) == 1
    assert len(components[0].dst_objects) == 2
    assert components[0].dst_objects[1].object_name == "BOX_dst_01_extra"
    assert components[0].dbr_objects[0].object_name == "BOX_dst_01_dbr_01"
    components.clear()
    batch.fix_name.mode = "FDST"


def test_batch_report_model_and_store() -> None:
    scene = bpy.context.scene
    step = batch_common.StepResult("s02", "Rename")
    step.add("Alpha", batch_common.STATUS_SUCCESS, "renamed")
    step.add("Beta", batch_common.STATUS_WARNING, "kept old name")
    step.finish()
    assert step.status == batch_common.STATUS_WARNING
    assert step.counts[batch_common.STATUS_SUCCESS] == 1
    assert "WARNING 1" in step.summary()

    cube = bpy.data.objects.get("Cube")
    if cube is None:
        mesh = bpy.data.meshes.new("FDT_TestCubeMesh")
        cube = bpy.data.objects.new("FDT_TestCube", mesh)
        scene.collection.objects.link(cube)
    state = batch_common.BatchState("SCENE", [cube], abort_on_error=True)
    assert state.target_object_names
    assert cube in state.surviving()
    state.exclude(cube)
    assert cube not in state.surviving()
    state.insert(cube)
    step.add(cube.name, batch_common.STATUS_FAILED, "boom", can_continue=False)
    state.append(step)
    assert cube not in state.surviving()

    report = batch_common.BatchReport(scope="SCENE", objects=1, steps=[step], total_ms=12.5)
    assert report.ok is False
    batch_common.store_report(scene, report)
    loaded = batch_common.load_report(scene)
    assert loaded is not None
    assert loaded["scope"] == "SCENE"
    assert loaded["steps"][0]["step_id"] == "s02"
    assert loaded["counts"][batch_common.STATUS_FAILED] == 1
    scene.fdt_batch.report_json = "{not valid json"
    assert batch_common.load_report(scene) is None
    scene.fdt_batch.report_json = ""


def test_batch_report_truncation_limit() -> None:
    step = batch_common.StepResult("s01", "Clean")
    for index in range(batch_common.MAX_REPORT_OBJECTS + 5):
        step.add(f"Obj_{index}", batch_common.STATUS_SUCCESS)
    step.finish()
    report = batch_common.BatchReport(scope="SCENE", objects=1, steps=[step])
    data = report.to_dict()
    assert len(data["steps"][0]["objects"]) == batch_common.MAX_REPORT_OBJECTS
    assert data["steps"][0]["truncated"] is True


def test_batch_state_progress_callback() -> None:
    events: list[dict] = []
    cube = bpy.data.objects.get("Cube")
    state = batch_common.BatchState("SELECTED", [cube] if cube else [], progress_cb=events.append)
    state.begin_step("s01", "Clean Scene", 2)
    state.advance("Cube")
    state.advance("Other")
    assert events[0]["step_id"] == "s01"
    assert events[-1]["current"] == 2
    assert events[-1]["total"] == 2
    assert events[-1]["object_name"] == "Other"


def test_batch_presets_roundtrip_and_skip_fields() -> None:
    scene = bpy.context.scene
    batch = scene.fdt_batch
    temp_folder = _make_temp_dir("fdt_batch_presets_")
    original_override = batch_presets.preset_dir_override
    try:
        batch_presets.preset_dir_override = temp_folder
        batch_presets.invalidate_cache()
        batch_presets.reload_presets()

        batch.fix_name.input_name = "PROJECT_NAME"
        batch.export.export_path = "//export_out"
        batch.fix_geometry.merge_distance = 0.0025
        batch.lod.lod_count = 3
        batch.bake_mlod.resolution = 1024
        data = batch_presets.collect_advanced(batch)
        assert "fix_name.input_name" not in data
        assert "export.export_path" not in data
        assert "bake_mlod.custom_bake_path" not in data
        assert abs(data["fix_geometry.merge_distance"] - 0.0025) < 1e-6
        assert data["lod.lod_count"] == 3
        assert "prep.size_min" not in data

        saved = batch_presets.save_user_preset(batch, "Stone Set", "stone defaults")
        assert saved["name"] == "Stone Set"
        assert os.path.isfile(batch_presets.preset_path())

        batch.fix_geometry.merge_distance = 0.01
        batch.lod.lod_count = 1
        batch.bake_mlod.resolution = 256
        ok, message = batch_presets.apply_preset(batch, "Stone Set")
        assert ok is True, message
        assert abs(batch.fix_geometry.merge_distance - 0.0025) < 1e-6
        assert batch.lod.lod_count == 3
        assert batch.bake_mlod.resolution == 1024
        assert batch.fix_name.input_name == "PROJECT_NAME"
        assert batch.export.export_path == "//export_out"

        applied, issues = batch_presets.apply_data(batch, {"lod.unknown_field": 5, "fix_name.input_name": "X"})
        assert applied == 0
        assert len(issues) == 2

        try:
            batch_presets.save_user_preset(batch, "   ")
            raise AssertionError("Empty preset name should raise")
        except ValueError as exc:
            assert str(exc)

        assert batch_presets.delete_user_preset("Stone Set") is True
        assert batch_presets.find_preset("Stone Set") is None
        assert batch_presets.delete_user_preset("Stone Set") is False
        assert batch_presets.enum_items()[0][0] == batch_presets.NONE_ID
    finally:
        batch_presets.preset_dir_override = original_override
        batch_presets.invalidate_cache()
        batch_presets.reload_presets()
        shutil.rmtree(temp_folder, ignore_errors=True)
        batch.fix_name.input_name = ""
        batch.export.export_path = ""
        batch.fix_geometry.merge_distance = 0.001
        batch.lod.lod_count = 2
        batch.bake_mlod.resolution = 512


def test_batch_gamemat_parse_scan_and_database() -> None:
    folder = _make_temp_dir("fdt_batch_gamemat_")
    temp_db = os.path.join(folder, "db", "gamemat_db.json")
    original_override = batch_gamemat.database_path_override
    try:
        batch_gamemat.database_path_override = temp_db
        master = os.path.join(folder, "Materials", "Game")
        _write_meta(
            os.path.join(master, "stone.gamemat.meta"),
            "d745fd8fc67db26a",
            "Common/Materials/Game/stone.gamemat",
        )
        _write_meta(
            os.path.join(master, "metal", "steel_plate.gamemat.meta"),
            "A1B2C3D4E5F60718",
            "Common/Materials/Game/metal/steel_plate.gamemat",
        )
        with open(os.path.join(master, "broken.gamemat.meta"), "w", encoding="utf-8") as handle:
            handle.write("MetaFileClass {\n Name \"no-guid\"\n}\n")

        result = batch_gamemat.scan_folder(folder)
        assert result["ok"] is True
        assert result["scanned"] == 3
        assert result["parsed"] == 2
        assert result["skipped"] == 1
        assert len(result["errors"]) == 1
        assert result["saved"] is True
        assert os.path.isfile(temp_db)

        entries = batch_gamemat.load_database()
        assert len(entries) == 2
        by_name = {entry.name: entry for entry in entries}
        stone = by_name["stone"]
        assert stone.guid == "D745FD8FC67DB26A"
        assert stone.resource_path == "Common/Materials/Game/stone.gamemat"
        assert stone.material_name == "stone_D745FD8FC67DB26A"
        assert batch_gamemat.find_entry("stone_D745FD8FC67DB26A") == stone
        assert batch_gamemat.find_entry("steel_plate", "a1b2c3d4e5f60718") == by_name["steel_plate"]
        info = batch_gamemat.database_info()
        assert info["count"] == 2
        assert info["scan_folder"] == os.path.abspath(folder)

        missing = batch_gamemat.scan_folder(os.path.join(folder, "nope"))
        assert missing["ok"] is False
        assert missing["errors"]
    finally:
        batch_gamemat.database_path_override = original_override
        shutil.rmtree(folder, ignore_errors=True)


def test_batch_gamemat_material_name_and_assign() -> None:
    entry = batch_gamemat.GameMatEntry(
        name="stone",
        guid="d745fd8fc67db26a",
        resource_path="Common/Materials/Game/stone.gamemat",
    )
    assert batch_gamemat.material_name_for("stone", "d745fd8fc67db26a") == "stone_D745FD8FC67DB26A"
    long_name = batch_gamemat.material_name_for("x" * 100, "ABCDEF0123456789")
    assert len(long_name) == 63
    assert long_name.endswith("_ABCDEF0123456789")
    try:
        batch_gamemat.material_name_for("", "")
        raise AssertionError("Empty name and GUID should raise")
    except ValueError as exc:
        assert str(exc)

    mesh = bpy.data.meshes.new("FDT_GameMatTestMesh")
    obj = bpy.data.objects.new("FDT_GameMatTestObj", mesh)
    bpy.context.scene.collection.objects.link(obj)
    try:
        mat = batch_gamemat.assign_game_material(obj, entry)
        assert mat is not None
        assert mat.name == "stone_D745FD8FC67DB26A"
        assert mat.use_nodes is True
        assert any(node.type == "BSDF_PRINCIPLED" for node in mat.node_tree.nodes)
        assert mat.get("fdt_gamemat_guid") == "D745FD8FC67DB26A"
        assert len(obj.data.materials) == 1
        assert obj.data.materials[0] == mat
        assert obj.get("fdt_gamemat_name") == "stone"
        assert obj.get("fdt_gamemat_key") == "stone_D745FD8FC67DB26A"
    finally:
        _remove_object(obj)
        mesh = bpy.data.meshes.get("FDT_GameMatTestMesh")
        if mesh is not None and mesh.users == 0:
            bpy.data.meshes.remove(mesh)
        mat = bpy.data.materials.get("stone_D745FD8FC67DB26A")
        if mat is not None:
            bpy.data.materials.remove(mat)


def test_batch_gamemat_auto_update() -> None:
    assert batch_gamemat.is_auto_update_due("OFF", 0.0, 10.0, "folder") is False
    assert batch_gamemat.is_auto_update_due("STARTUP", 0.0, 10.0, "folder", session_scanned=False) is True
    assert batch_gamemat.is_auto_update_due("STARTUP", 0.0, 10.0, "folder", session_scanned=True) is False
    assert batch_gamemat.is_auto_update_due("3H", 1000.0, 1000.0 + 3600.0, "folder") is False
    assert batch_gamemat.is_auto_update_due("3H", 1000.0, 1000.0 + 3 * 3600.0, "folder") is True
    assert batch_gamemat.is_auto_update_due("1D", 1000.0, 1000.0 + 3600.0, "folder") is False
    assert batch_gamemat.is_auto_update_due("1D", 0.0, 1000.0, "folder") is True

    folder = _make_temp_dir("fdt_batch_gamemat_auto_")
    temp_db = os.path.join(folder, "db.json")
    original_override = batch_gamemat.database_path_override
    settings = bpy.context.scene.fdt_batch.game_mat
    old_folder = settings.scan_folder
    old_mode = settings.auto_update
    try:
        batch_gamemat.database_path_override = temp_db
        batch_gamemat.reset_session_flags()
        _write_meta(
            os.path.join(folder, "mat", "sand.gamemat.meta"),
            "0123456789ABCDEF",
            "Common/Materials/Game/sand.gamemat",
        )
        settings.scan_folder = folder
        settings.auto_update = "STARTUP"
        settings.last_scan_time = 0.0
        result = batch_gamemat.maybe_auto_update(settings, now=100.0)
        assert result is not None and result["ok"] is True
        assert settings.entry_count == 1
        assert settings.last_scan_time > 0.0
        assert batch_gamemat.maybe_auto_update(settings, now=200.0) is None
    finally:
        batch_gamemat.database_path_override = original_override
        batch_gamemat.reset_session_flags()
        settings.scan_folder = old_folder
        settings.auto_update = old_mode
        settings.last_scan_time = 0.0
        settings.entry_count = 0
        settings.last_status = ""
        shutil.rmtree(folder, ignore_errors=True)


def test_batch_scope_resolution_excludes_vault() -> None:
    scene = bpy.context.scene
    vault = bpy.data.collections.new("FDT_Vault_BatchTest")
    scene.collection.children.link(vault)
    mesh_a = bpy.data.meshes.new("FDT_ScopeMeshA")
    obj_a = bpy.data.objects.new("FDT_ScopeObjA", mesh_a)
    scene.collection.objects.link(obj_a)
    mesh_b = bpy.data.meshes.new("FDT_ScopeMeshB")
    obj_b = bpy.data.objects.new("FDT_ScopeObjB", mesh_b)
    vault.objects.link(obj_b)
    try:
        scene_objs = batch_common.resolve_scope(bpy.context, "SCENE")
        assert obj_a in scene_objs
        assert obj_b not in scene_objs
        for obj in bpy.context.view_layer.objects:
            obj.select_set(False)
        obj_a.select_set(True)
        bpy.context.view_layer.objects.active = obj_a
        selected = batch_common.resolve_scope(bpy.context, "SELECTED")
        assert selected == [obj_a]
        all_objs = batch_common.resolve_scope(bpy.context, "SCENE")
        assert all(obj.type == "MESH" for obj in all_objs)
    finally:
        _remove_object(obj_a)
        _remove_object(obj_b)
        bpy.data.collections.remove(vault)
        for mesh_name in ("FDT_ScopeMeshA", "FDT_ScopeMeshB"):
            leftover = bpy.data.meshes.get(mesh_name)
            if leftover is not None and leftover.users == 0:
                bpy.data.meshes.remove(leftover)


ALL_TESTS = (
    test_batch_props_registered_and_defaults,
    test_batch_dst_components_collection,
    test_batch_report_model_and_store,
    test_batch_report_truncation_limit,
    test_batch_state_progress_callback,
    test_batch_presets_roundtrip_and_skip_fields,
    test_batch_gamemat_parse_scan_and_database,
    test_batch_gamemat_material_name_and_assign,
    test_batch_gamemat_auto_update,
    test_batch_scope_resolution_excludes_vault,
)
