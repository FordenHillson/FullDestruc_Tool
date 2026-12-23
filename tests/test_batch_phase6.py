"""Phase 6 Batch tests: size grading, N-Panel Batch tab wiring & UI operators."""

from __future__ import annotations

import bpy

from FullDestruc_Tool.core import batch_size_grade
from FullDestruc_Tool.ui import panel_n

from test_batch_phase2 import _make_quad_object, _remove_object, _reset_batch_props, _select_only


def test_size_grade_color_ramps_and_sorting() -> None:
    report = batch_size_grade.build_size_report(
        [
            ("HugeWall", 6.0),
            ("TinyDebris", 0.01),
            ("IdealCrate", 0.8),
            ("SmallEdge", 0.04),
            ("LargeBeam", 2.5),
        ],
        size_min=0.05,
        size_max=2.0,
    )
    assert [item.object_name for item in report] == [
        "TinyDebris",
        "SmallEdge",
        "IdealCrate",
        "LargeBeam",
        "HugeWall",
    ]
    by_name = {item.object_name: item for item in report}
    assert by_name["IdealCrate"].category == batch_size_grade.CATEGORY_IDEAL
    assert by_name["IdealCrate"].color_rgba[1] > by_name["IdealCrate"].color_rgba[0]
    assert by_name["TinyDebris"].category == batch_size_grade.CATEGORY_SMALL
    assert by_name["TinyDebris"].color_rgba[2] > by_name["TinyDebris"].color_rgba[0]
    assert by_name["HugeWall"].category == batch_size_grade.CATEGORY_LARGE
    assert by_name["HugeWall"].color_rgba[0] > by_name["HugeWall"].color_rgba[2]
    summary = batch_size_grade.summarize_grades(report)
    assert summary == {"total": 5, "small": 2, "ideal": 1, "large": 2}


def test_panel_n_exposes_batch_tab_and_active_tool_enum() -> None:
    tab_ids = [tab[0] for tab in panel_n._TOOL_TABS]
    assert "BATCH" in tab_ids
    prop = bpy.context.scene.fdt_settings.bl_rna.properties["ui_active_tool"]
    enum_ids = [item.identifier for item in prop.enum_items]
    assert "BATCH" in enum_ids


def test_batch_ui_operators_registered_and_dst_workflow() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    props.fix_name.dst_components.clear()
    obj = _make_quad_object("UI_DST_TEST", ("UVMap0",))
    try:
        for idname in (
            "batch_select_object",
            "batch_toggle_size_overlay",
            "batch_assign_pre_gamemat",
            "batch_gamemat_scan",
            "batch_preset_save",
            "batch_preset_delete",
            "batch_dst_add_component",
            "batch_dst_remove_component",
            "batch_dst_assign_objects",
            "batch_meta_tag",
        ):
            assert hasattr(bpy.ops.fdt, idname), f"Missing operator fdt.{idname}"

        assert bpy.ops.fdt.batch_dst_add_component() == {"FINISHED"}
        assert len(props.fix_name.dst_components) == 1
        _select_only([obj])
        assert bpy.ops.fdt.batch_dst_assign_objects(role="DST") == {"FINISHED"}
        assert [item.object_name for item in props.fix_name.dst_components[0].dst_objects] == [
            "UI_DST_TEST"
        ]
        assert bpy.ops.fdt.batch_dst_remove_component() == {"FINISHED"}
        assert len(props.fix_name.dst_components) == 0
    finally:
        props.fix_name.dst_components.clear()
        _remove_object(obj)
        _reset_batch_props()


def test_size_overlay_never_modifies_object_color() -> None:
    props = bpy.context.scene.fdt_batch
    _reset_batch_props()
    obj = _make_quad_object("UI_COLOR_GUARD", ("UVMap0",))
    original_color = tuple(obj.color)
    try:
        assert bpy.ops.fdt.batch_toggle_size_overlay() == {"FINISHED"}
        assert props.prep.size_overlay_enabled is True
        assert tuple(obj.color) == original_color
        assert bpy.ops.fdt.batch_toggle_size_overlay() == {"FINISHED"}
        assert props.prep.size_overlay_enabled is False
        assert tuple(obj.color) == original_color
    finally:
        _remove_object(obj)
        _reset_batch_props()


ALL_TESTS = (
    test_size_grade_color_ramps_and_sorting,
    test_panel_n_exposes_batch_tab_and_active_tool_enum,
    test_batch_ui_operators_registered_and_dst_workflow,
    test_size_overlay_never_modifies_object_color,
)
