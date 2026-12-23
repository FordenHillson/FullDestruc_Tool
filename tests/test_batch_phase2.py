"""Phase 2 Batch tests: naming builders, S1-S3 steps and timer orchestrator."""

from __future__ import annotations

import os
import shutil
import tempfile

import bmesh
import bpy

from FullDestruc_Tool.core import batch, batch_common, batch_naming, batch_steps


def _reset_batch_props() -> None:
    props = bpy.context.scene.fdt_batch
    props.scope = "SCENE"
    props.abort_on_error = True
    clean = props.clean_scene
    clean.enabled = True
    clean.backup_enabled = True
    clean.backup_folder = ""
    clean.check_uv_channels = True
    clean.max_uv_channels = 2
    clean.check_uv_names = True
    clean.uv_name_0 = "UVMap0"
    clean.uv_name_1 = "UVMap1"
    clean.check_color_attributes = True
    rename = props.fix_name
    rename.enabled = True
    rename.mode = "FDST"
    rename.input_name = ""
    rename.dst_components.clear()
    rename.dst_component_index = 0
    geometry = props.fix_geometry
    geometry.enabled = True
    geometry.clear_unused_materials = True
    geometry.apply_transforms = True
    geometry.origin_to_center = True
    geometry.merge_by_distance = True
    geometry.merge_distance = 0.001
    geometry.triangulate = True
    geometry.reset_custom_normals = True
    geometry.smooth_by_angle = True
    geometry.smooth_angle = 30.0
    geometry.weighted_normal = True
    geometry.apply_modifiers = True
    props.gen_convex.enabled = False
    props.lod.enabled = False
    props.mesh_cleanup.enabled = False
    props.bake_mlod.enabled = False
    props.bake_mlod.use_custom_bake_path = False
    props.bake_mlod.custom_bake_path = ""
    props.export.enabled = False
    props.export.export_path = ""
    props.meta_file.enabled = False
    props.report_json = ""
    props.last_error = ""
    props.is_running = False
    props.progress_step = ""
    props.progress_label = ""
    props.progress_current = 0
    props.progress_total = 0


def _remove_object(obj) -> None:
    if obj is None:
        return
    mesh = obj.data if obj.type == "MESH" else None
    if obj.name in bpy.data.objects:
        bpy.data.objects.remove(obj, do_unlink=True)
    if mesh is not None and mesh.users == 0 and mesh.name in bpy.data.meshes:
        bpy.data.meshes.remove(mesh)


def _make_quad_object(name: str, uv_names=("UVMap0", "UVMap1"), colors=()) -> object:
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    mesh.update()
    for uv_name in uv_names:
        mesh.uv_layers.new(name=uv_name)
    for color_name in colors:
        mesh.color_attributes.new(name=color_name, type="BYTE_COLOR", domain="CORNER")
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _make_empty_mesh_object(name: str) -> object:
    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _select_only(objects) -> None:
    for obj in bpy.context.view_layer.objects:
        if obj.select_get():
            obj.select_set(False)
    for obj in objects:
        obj.select_set(True)
    if objects:
        bpy.context.view_layer.objects.active = objects[0]


def _find_result(step_dict: dict, name: str) -> dict:
    for item in step_dict["objects"]:
        if item["name"] == name:
            return item
    raise AssertionError(f"Missing result entry for {name}: {step_dict['objects']}")


def test_batch_naming_fdst_and_dst_builders() -> None:
    assert (
        batch_naming.build_fdst_name("Box_FDST_ID-A_VIS-1.001", "BOX", 2)
        == "BOX_FDST_ID-A_VIS-1_dbr_02_LOD0"
    )
    assert batch_naming.build_fdst_name("Brick_LOD2", "BOX", 1) == "BOX_dbr_01_LOD2"
    shortened = batch_naming.shorten_input_for_fdst(
        "VERY_LONG_INPUT_NAME_WITH_MANY_PARTS", ["SomeObjectName"]
    )
    assert len(batch_naming.build_fdst_name("SomeObjectName", shortened, 1)) <= 50
    assert "VERY_LONG_INPUT_NAME_WITH_MANY_PARTS".startswith(shortened)
    assert batch_naming.is_fdst_name_ready("BOX_dbr_03_LOD0", "BOX") is True
    assert batch_naming.is_fdst_name_ready("BOX_dbr_03", "BOX") is False
    assert batch_naming.is_fdst_name_ready("OTHER_dbr_03_LOD0", "BOX") is False
    assert batch_naming.default_rename_target("Foo.001") == "Foo_LOD0"
    assert batch_naming.build_dst_name("BOX", 1) == "BOX_dst_01"
    assert batch_naming.build_dst_name("BOX", 2, 3) == "BOX_dst_02_dbr_03"
    assert batch_naming.build_dst_part_name("BOX", 1, 2) == "BOX_dst_01_part_02"


def test_batch_s1_validation_reports_uv_and_colors() -> None:
    props = bpy.context.scene.fdt_batch
    props.scope = "SELECTED"
    props.clean_scene.backup_enabled = False
    warn_obj = _make_quad_object("FDT_ValWarn", ("UVMap0", "UVMap1", "Extra"), ("Col",))
    clean_obj = _make_quad_object("FDT_ValClean", ("UVMap0", "UVMap1"))
    missing_obj = _make_quad_object("FDT_ValMissing", ("WrongName",))
    try:
        _select_only([warn_obj, clean_obj, missing_obj])
        runner = batch.BatchRunner(
            bpy.context,
            props,
            only_steps=("s01",),
            check_preflight=False,
        )
        runner.start()
        delay = runner.tick()
        assert delay is None
        assert runner.finished is True
        assert runner.state is not None
        assert runner.state.color_attributes.get("FDT_ValWarn") == ["Col"]
        assert runner.state.color_attributes.get("FDT_ValClean") == []
        step = runner.report.steps[0]
        assert step.step_id == "s01"
        warn_entry = _find_result(step.to_dict(), "FDT_ValWarn")
        assert warn_entry["status"] == batch_common.STATUS_WARNING
        assert "UV channels 3 > 2" in warn_entry["message"]
        assert "Colors: Col" in warn_entry["message"]
        clean_entry = _find_result(step.to_dict(), "FDT_ValClean")
        assert clean_entry["status"] == batch_common.STATUS_SUCCESS
        missing_entry = _find_result(step.to_dict(), "FDT_ValMissing")
        assert missing_entry["status"] == batch_common.STATUS_WARNING
        assert "Missing UV channel 2" in missing_entry["message"]
        assert "UV channel 1 name 'WrongName' != 'UVMap0'" in missing_entry["message"]
        stored = batch_common.load_report(bpy.context.scene)
        assert stored is not None and stored["steps"][0]["step_id"] == "s01"
    finally:
        _remove_object(warn_obj)
        _remove_object(clean_obj)
        _remove_object(missing_obj)
        _reset_batch_props()


def test_batch_s1_backup_copy_timestamped_no_overwrite() -> None:
    props = bpy.context.scene.fdt_batch
    temp_root = tempfile.mkdtemp(prefix="fdt_batch_backup_")
    try:
        main_path = os.path.join(temp_root, "job.blend")
        result = bpy.ops.wm.save_as_mainfile(filepath=main_path)
        assert "FINISHED" in result and os.path.isfile(main_path)
        saved_path = bpy.data.filepath
        first = batch_steps.create_backup_copy(props.clean_scene)
        second = batch_steps.create_backup_copy(props.clean_scene)
        assert first != second
        assert os.path.isfile(first) and os.path.isfile(second)
        assert os.path.basename(first).startswith("job_backup_")
        assert os.path.dirname(first) == os.path.dirname(main_path)
        assert bpy.data.filepath == saved_path
        assert os.path.isfile(main_path)

        extra_dir = os.path.join(temp_root, "backups")
        props.clean_scene.backup_folder = extra_dir
        third = batch_steps.create_backup_copy(props.clean_scene)
        assert os.path.isfile(third)
        assert os.path.dirname(third) == os.path.abspath(extra_dir)
        props.clean_scene.backup_folder = ""
    finally:
        _reset_batch_props()
        shutil.rmtree(temp_root, ignore_errors=True)


def test_batch_s2_rename_fdst() -> None:
    props = bpy.context.scene.fdt_batch
    props.scope = "SELECTED"
    props.fix_name.enabled = True
    props.fix_name.mode = "FDST"
    props.fix_name.input_name = "BOX"
    ready = _make_empty_mesh_object("BOX_dbr_03_LOD0")
    mesh_a = _make_empty_mesh_object("Mesh_A_LOD0")
    mesh_b = _make_empty_mesh_object("Mesh_B_LOD1")
    try:
        _select_only([ready, mesh_a, mesh_b])
        report = batch.run_sync(
            bpy.context,
            props,
            only_steps=("s02",),
            check_preflight=False,
        )
        assert report.ok is True
        step_dict = report.to_dict()["steps"][0]
        assert ready.name == "BOX_dbr_03_LOD0"
        assert mesh_a.name == "BOX_dbr_01_LOD0"
        assert mesh_b.name == "BOX_dbr_02_LOD1"
        assert _find_result(step_dict, "BOX_dbr_03_LOD0")["status"] == batch_common.STATUS_SKIPPED
        assert _find_result(step_dict, "Mesh_A_LOD0")["message"] == "→ BOX_dbr_01_LOD0"
        assert _find_result(step_dict, "Mesh_B_LOD1")["message"] == "→ BOX_dbr_02_LOD1"
        assert mesh_b.get("fdt_batch_full_name") == "BOX_dbr_02_LOD1"
    finally:
        _remove_object(ready)
        _remove_object(mesh_a)
        _remove_object(mesh_b)
        _reset_batch_props()


def test_batch_s2_rename_default() -> None:
    props = bpy.context.scene.fdt_batch
    props.scope = "SELECTED"
    props.fix_name.mode = "DEFAULT"
    plain = _make_empty_mesh_object("Foo.001")
    already = _make_empty_mesh_object("Bar_LOD2")
    try:
        _select_only([plain, already])
        report = batch.run_sync(bpy.context, props, only_steps=("s02",), check_preflight=False)
        assert report.ok is True
        assert plain.name == "Foo_LOD0"
        assert already.name == "Bar_LOD2"
        step_dict = report.to_dict()["steps"][0]
        assert _find_result(step_dict, "Bar_LOD2")["status"] == batch_common.STATUS_SKIPPED
    finally:
        _remove_object(plain)
        _remove_object(already)
        _reset_batch_props()


def test_batch_s2_rename_dst_components() -> None:
    props = bpy.context.scene.fdt_batch
    props.scope = "SELECTED"
    rename = props.fix_name
    rename.mode = "DST"
    rename.input_name = "BOX"
    rename.dst_components.clear()
    comp1 = rename.dst_components.add()
    comp1.label = "A"
    comp1.dst_objects.add().object_name = "Main1"
    comp1.dbr_objects.add().object_name = "Debris1"
    comp1.dbr_objects.add().object_name = "Debris2"
    comp2 = rename.dst_components.add()
    comp2.label = "B"
    comp2.dst_objects.add().object_name = "Main2"
    comp2.dbr_objects.add().object_name = "Debris3"
    comp2.dbr_objects.add().object_name = "Ghost"
    objects = [
        _make_empty_mesh_object("Main1"),
        _make_empty_mesh_object("Main2"),
        _make_empty_mesh_object("Debris1"),
        _make_empty_mesh_object("Debris2"),
        _make_empty_mesh_object("Debris3"),
        _make_empty_mesh_object("Unlisted"),
    ]
    by_old = {obj.name: obj for obj in objects}
    try:
        _select_only(objects)
        report = batch.run_sync(bpy.context, props, only_steps=("s02",), check_preflight=False)
        assert report.ok is True
        assert by_old["Main1"].name == "BOX_dst_01"
        assert by_old["Main2"].name == "BOX_dst_02"
        assert by_old["Debris1"].name == "BOX_dst_01_dbr_01"
        assert by_old["Debris2"].name == "BOX_dst_01_dbr_02"
        assert by_old["Debris3"].name == "BOX_dst_02_dbr_01"
        assert by_old["Unlisted"].name == "Unlisted"
        step_dict = report.to_dict()["steps"][0]
        assert _find_result(step_dict, "Main1")["message"] == "→ BOX_dst_01"
        assert _find_result(step_dict, "Debris2")["message"] == "→ BOX_dst_01_dbr_02"
        assert _find_result(step_dict, "Unlisted")["status"] == batch_common.STATUS_SKIPPED
        ghost = _find_result(step_dict, "Ghost")
        assert ghost["status"] == batch_common.STATUS_WARNING
        assert "Object not found" in ghost["message"]
    finally:
        for obj in objects:
            _remove_object(obj)
        _reset_batch_props()


def test_batch_s3_fix_geometry() -> None:
    props = bpy.context.scene.fdt_batch
    props.scope = "SELECTED"
    bm = bmesh.new()
    try:
        bmesh.ops.create_cube(bm, size=2.0)
        bm.verts.ensure_lookup_table()
        bm.verts.new(bm.verts[0].co.copy())
        mesh = bpy.data.meshes.new("FDT_GeomMesh")
        bm.to_mesh(mesh)
    finally:
        bm.free()
    obj = bpy.data.objects.new("FDT_GeomObj", mesh)
    bpy.context.scene.collection.objects.link(obj)
    mat_used = bpy.data.materials.new("FDT_GeomMatUsed")
    mat_unused = bpy.data.materials.new("FDT_GeomMatUnused")
    try:
        mesh.materials.append(mat_used)
        mesh.materials.append(mat_unused)
        obj.location = (3.0, 2.0, 1.0)
        obj.rotation_euler = (0.0, 0.0, 0.5)
        obj.scale = (2.0, 3.0, 1.0)
        array = obj.modifiers.new(name="Array", type="ARRAY")
        array.count = 2
        _select_only([obj])
        report = batch.run_sync(bpy.context, props, only_steps=("s03",), check_preflight=False)
        assert report.ok is True
        step_dict = report.to_dict()["steps"][0]
        assert _find_result(step_dict, "FDT_GeomObj")["status"] == batch_common.STATUS_SUCCESS
        final_mesh = obj.data
        assert len(obj.modifiers) == 0
        assert len(final_mesh.materials) == 1 and final_mesh.materials[0] == mat_used
        assert len(final_mesh.vertices) == 16
        assert len(final_mesh.polygons) == 24
        assert all(len(poly.vertices) == 3 for poly in final_mesh.polygons)
        assert all(abs(obj.scale[i] - 1.0) < 1e-5 for i in range(3))
        assert all(abs(obj.rotation_euler[i]) < 1e-5 for i in range(3))
        assert abs(obj.location.x - 3.0) < 1e-3
        assert abs(obj.location.y - 2.0) < 1e-3
        assert abs(obj.location.z - 1.0) < 1e-3
    finally:
        _remove_object(obj)
        for mat in (mat_used, mat_unused):
            if mat.name in bpy.data.materials:
                bpy.data.materials.remove(mat)
        _reset_batch_props()


ALL_TESTS = (
    test_batch_naming_fdst_and_dst_builders,
    test_batch_s1_validation_reports_uv_and_colors,
    test_batch_s1_backup_copy_timestamped_no_overwrite,
    test_batch_s2_rename_fdst,
    test_batch_s2_rename_default,
    test_batch_s2_rename_dst_components,
    test_batch_s3_fix_geometry,
)
