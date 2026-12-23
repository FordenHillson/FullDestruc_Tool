"""Phase 4 Batch tests: S7 Bake MLOD (no external material API) and Re-Bake TEXTURE."""

from __future__ import annotations

import os
import tempfile

import bpy
import numpy as np

from FullDestruc_Tool.core import batch, batch_bake, batch_common, batch_image

from test_batch_phase2 import _make_quad_object, _remove_object, _reset_batch_props, _select_only


def _remove_collection(name: str) -> None:
    coll = bpy.data.collections.get(name)
    if coll is None:
        return
    for obj in list(coll.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.collections.remove(coll)


def test_batch_registry_includes_s07() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    try:
        step_ids = [step.step_id for step in batch.STEPS]
        assert "s07" in step_ids
        s07 = batch.STEP_BY_ID["s07"]
        assert s07.label == "S7  Bake MLOD"
        assert s07.sub == "bake_mlod"
        props.bake_mlod.enabled = True
        assert [step.step_id for step in batch.enabled_steps(props)] == ["s07"]
    finally:
        _reset_batch_props()


def test_merge_bcr_pixels_packs_roughness_into_alpha() -> None:
    base = np.array([1.0, 0.5, 0.25, 1.0, 0.2, 0.4, 0.6, 1.0], dtype=np.float32)
    rough = np.array([0.33, 0.33, 0.33, 1.0, 0.77, 0.77, 0.77, 1.0], dtype=np.float32)
    merged = batch_image.merge_bcr_pixels(base, rough, 2, 1)
    assert np.allclose(merged[:3], [1.0, 0.5, 0.25])
    assert abs(float(merged[3]) - 0.33) < 1e-5
    assert np.allclose(merged[4:7], [0.2, 0.4, 0.6])
    assert abs(float(merged[7]) - 0.77) < 1e-5
    try:
        batch_image.merge_bcr_pixels(base, rough[:4], 2, 1)
        raise AssertionError("Expected ValueError for mismatched roughness buffer")
    except ValueError as exc:
        assert "mismatch" in str(exc).lower()


def test_mlod_names_and_output_dir_validation() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    obj = _make_quad_object("CRATE_LOD2", ("UVMap0", "UVMap1"))
    try:
        props.bake_mlod.use_custom_name = True
        props.bake_mlod.custom_name = "My Crate"
        props.bake_mlod.use_tag_name = True
        props.bake_mlod.tag_name = "dmg"
        props.bake_mlod.name_suffix = "v1"
        tex, mat = batch_bake.mlod_names(props, obj)
        assert tex == "My_Crate_dmg_v1"
        assert mat == "My_Crate_dmg_v1_mlod"

        tex_rebake, mat_rebake = batch_bake.mlod_names(props, obj, custom_tex_name="Rebaked")
        assert tex_rebake == "Rebaked"
        assert mat_rebake == "Rebaked_mlod"

        try:
            batch_bake.resolve_bake_output_dir(props)
            raise AssertionError("Expected ValueError when both bake and export paths are empty")
        except ValueError as exc:
            assert "No Bake/Export output path" in str(exc)

        props.export.export_path = "/tmp/fdt_export_fallback"
        assert batch_bake.resolve_bake_output_dir(props).endswith("fdt_export_fallback")
        props.bake_mlod.use_custom_bake_path = True
        props.bake_mlod.custom_bake_path = "/tmp/fdt_custom_bake"
        assert batch_bake.resolve_bake_output_dir(props).endswith("fdt_custom_bake")
    finally:
        _remove_object(obj)
        _reset_batch_props()


def test_collect_bake_targets_picks_highest_lod_and_skips_colliders() -> None:
    lod0 = _make_quad_object("WALL_LOD0", ("UVMap0",))
    lod1 = _make_quad_object("WALL_LOD1", ("UVMap0",))
    lod2 = _make_quad_object("WALL_LOD2", ("UVMap0",))
    ucx = _make_quad_object("UCX_WALL", ("UVMap0",))
    state = batch_common.BatchState("SELECTED", [lod0, lod1, lod2, ucx])
    try:
        targets = batch_bake.collect_bake_targets(bpy.context, state)
        assert [obj.name for obj in targets] == ["WALL_LOD2"]
    finally:
        for obj in (lod0, lod1, lod2, ucx):
            _remove_object(obj)


def test_bake_uv_layer_create_and_remove_preserves_uv0_uv1() -> None:
    obj = _make_quad_object("BENCH_LOD1", ("UVMap0", "UVMap1"))
    try:
        batch_bake.ensure_bake_uv_layer(obj, "MLOD_UV", 3)
        assert len(obj.data.uv_layers) == 3
        assert obj.data.uv_layers[2].name == "MLOD_UV"
        removed = batch_bake.remove_bake_uv_from_targets([obj], "MLOD_UV", 3)
        assert removed == 1
        assert [layer.name for layer in obj.data.uv_layers] == ["UVMap0", "UVMap1"]
    finally:
        _remove_object(obj)


def test_build_basic_bcr_material_wires_principled_bsdf() -> None:
    img = batch_image.new_bake_image("TEST_BCR_MAT", 16, non_color=False)
    mat = batch_bake.build_basic_bcr_material("TEST_BCR_MAT_mlod", img)
    try:
        assert mat.use_nodes is True
        nodes = mat.node_tree.nodes
        bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
        tex = next(n for n in nodes if n.type == "TEX_IMAGE")
        assert tex.image == img
        assert any(
            link.from_node == tex and link.to_node == bsdf and link.to_socket.name == "Base Color"
            for link in mat.node_tree.links
        )
    finally:
        bpy.data.materials.remove(mat)
        bpy.data.images.remove(img)


def test_step_bake_mlod_errors_when_output_path_missing() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    props.bake_mlod.enabled = True
    props.bake_mlod.step_save = True
    obj = _make_quad_object("BARREL_LOD0", ("UVMap0", "UVMap1"))
    state = batch_common.BatchState("SELECTED", [obj])
    try:
        res = batch_bake.step_bake_mlod(bpy.context, props, state)
        assert res.status == batch_common.STATUS_FAILED
        assert res.step_error and "output path" in res.step_error.lower()
    finally:
        _remove_object(obj)
        _reset_batch_props()


def test_step_rebake_texture_requires_source_bake() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    _remove_collection(batch_bake.SOURCE_BAKE_COLL)
    with tempfile.TemporaryDirectory() as tmp:
        props.bake_mlod.use_custom_bake_path = True
        props.bake_mlod.custom_bake_path = tmp
        res = batch_bake.step_rebake_texture(bpy.context, props)
        assert res.status == batch_common.STATUS_FAILED
        assert res.step_error and "Source Bake" in res.step_error
    _reset_batch_props()


def test_step_bake_mlod_creates_source_bake_material_and_removes_uv3() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    _remove_collection(batch_bake.SOURCE_BAKE_COLL)
    obj = _make_quad_object("CHAIR_LOD1", ("UVMap0", "UVMap1"))
    created_mat_name = "CHAIR_TEST_mlod"
    with tempfile.TemporaryDirectory() as tmp:
        props.bake_mlod.enabled = True
        props.bake_mlod.use_custom_name = True
        props.bake_mlod.custom_name = "CHAIR_TEST"
        props.bake_mlod.resolution = 16
        props.bake_mlod.use_custom_bake_path = True
        props.bake_mlod.custom_bake_path = tmp
        props.bake_mlod.step_uv_create = True
        props.bake_mlod.step_uv_unwrap = False
        props.bake_mlod.step_image_setup = True
        props.bake_mlod.step_bake = False
        props.bake_mlod.step_save = True
        props.bake_mlod.step_merge = True
        props.bake_mlod.step_remove_uv3 = True
        props.bake_mlod.step_create_material = True
        state = batch_common.BatchState("SELECTED", [obj])
        try:
            _select_only([obj])
            res = batch_bake.step_bake_mlod(bpy.context, props, state)
            assert res.step_error is None, res.step_error
            assert res.status == batch_common.STATUS_SUCCESS
            assert [layer.name for layer in obj.data.uv_layers] == ["UVMap0", "UVMap1"]
            sb = batch_bake.get_source_bake_objects(bpy.context.scene)
            assert len(sb) == 1
            assert len(sb[0].data.uv_layers) == 3
            assert os.path.isfile(os.path.join(tmp, "CHAIR_TEST_BCR.tif"))
            mat = bpy.data.materials.get(created_mat_name)
            assert mat is not None
            assert mat.name in obj.data.materials
        finally:
            _remove_collection(batch_bake.SOURCE_BAKE_COLL)
            _remove_object(obj)
            mat = bpy.data.materials.get(created_mat_name)
            if mat is not None:
                bpy.data.materials.remove(mat)
            for name in ("CHAIR_TEST_BaseColor", "CHAIR_TEST_Roughness", "CHAIR_TEST_BCR"):
                img = bpy.data.images.get(name)
                if img is not None:
                    bpy.data.images.remove(img)
            _reset_batch_props()


ALL_TESTS = (
    test_batch_registry_includes_s07,
    test_merge_bcr_pixels_packs_roughness_into_alpha,
    test_mlod_names_and_output_dir_validation,
    test_collect_bake_targets_picks_highest_lod_and_skips_colliders,
    test_bake_uv_layer_create_and_remove_preserves_uv0_uv1,
    test_build_basic_bcr_material_wires_principled_bsdf,
    test_step_bake_mlod_errors_when_output_path_missing,
    test_step_rebake_texture_requires_source_bake,
    test_step_bake_mlod_creates_source_bake_material_and_removes_uv3,
)
