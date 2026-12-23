"""Headless Blender 5.2+ tests for Tier A gpu_ui and Tier B panel_gpu_demo."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bpy  # noqa: E402

from addon.core.batch_gamemat import GameMatEntry  # noqa: E402
from addon.ops.batch_gamemat_picker import filter_gamemat_entries  # noqa: E402
from addon.ui import gpu_batch_view, panel_gpu_demo  # noqa: E402
from addon.ui.gpu_ui.shader import SDFBatchRenderer  # noqa: E402
from addon.ui.gpu_ui.theme import hex_to_rgba, load_design_tokens  # noqa: E402
from addon.ui.gpu_ui.widgets import Rect, UIBuilder  # noqa: E402


class TestGPUUI(unittest.TestCase):
    def test_load_design_tokens_from_json(self) -> None:
        sage = load_design_tokens("sage")
        lime = load_design_tokens("lime")
        self.assertTrue(sage.source_path.endswith("design_tokens.json"))
        self.assertEqual(sage.accent_mode, "sage")
        self.assertEqual(lime.accent_mode, "lime")
        self.assertNotEqual(sage.accent_primary, lime.accent_primary)
        self.assertEqual(hex_to_rgba("#121316"), (18 / 255, 19 / 255, 22 / 255, 1.0))

    def test_widget_builder_hits_and_batches(self) -> None:
        tokens = load_design_tokens("sage")
        renderer = SDFBatchRenderer()
        ui = UIBuilder(tokens=tokens, renderer=renderer, scale=1.0)
        clicked: list[str] = []
        dragged: list[float] = []

        r_btn = ui.button("btn1", 10, 100, 120, 30, "Start Cut", variant="primary", on_click=lambda: clicked.append("ok"))
        r_sw = ui.switch_row("sw1", 10, 60, 200, 24, "Backup", True, on_toggle=lambda: clicked.append("sw"))
        r_sl = ui.slider("sl1", 10, 20, 200, 34, "Corner", "45 mm", 0.5, on_drag=lambda v: dragged.append(v))
        ui.segmented("seg", 10, 140, 200, 26, [("A", "A"), ("B", "B")], "A")

        self.assertTrue(r_btn.contains(50, 115))
        self.assertFalse(r_btn.contains(5, 115))
        self.assertTrue(r_sw.contains(100, 72))
        self.assertTrue(r_sl.contains(110, 30))
        self.assertGreaterEqual(len(renderer._pos), 24)
        self.assertEqual(len(ui.hits), 5)

        ui.hits[0].on_click()
        ui.hits[2].on_drag(0.75)
        self.assertEqual(clicked, ["ok"])
        self.assertEqual(dragged, [0.75])

    def test_register_unregister_and_all_8_tools_layout(self) -> None:
        import addon

        addon.register()
        try:
            tokens = load_design_tokens("sage")
            renderer = SDFBatchRenderer()
            for tid, _code, _title in panel_gpu_demo._TOOLS:
                bpy.context.scene.fdt_settings.ui_active_tool = tid
                renderer.clear()
                ui = UIBuilder(tokens=tokens, renderer=renderer, scale=1.0)
                used_h = panel_gpu_demo._draw_poc_layout(ui, bpy.context, 8.0, 294.0, 596.0, 0.0)
                self.assertGreater(used_h, 100.0, f"Tool {tid} produced empty height")
                self.assertGreater(len(ui.hits), 8, f"Tool {tid} missing interactive hits")
        finally:
            addon.unregister()

    def test_gamemat_picker_filter_and_batch_4_views(self) -> None:
        import addon

        sample = [
            GameMatEntry(name="Concrete_Raw", guid="9A4F2C10", resource_path="Materials/Concrete/Walls"),
            GameMatEntry(name="Brick_Old", guid="BB112233", resource_path="Materials/Brick/Exterior"),
            GameMatEntry(name="Steel_Rebar", guid="CC445566", resource_path="Materials/Metal/Bars"),
        ]
        self.assertEqual(len(filter_gamemat_entries(sample, "", "ALL")), 3)
        self.assertEqual(len(filter_gamemat_entries(sample, "", "CONCRETE")), 1)
        self.assertEqual(len(filter_gamemat_entries(sample, "9a4f", "ALL")), 1)
        self.assertEqual(len(filter_gamemat_entries(sample, "brick", "METAL")), 0)

        addon.register()
        try:
            tokens = load_design_tokens("sage")
            renderer = SDFBatchRenderer()
            bpy.context.scene.fdt_settings.ui_active_tool = "BATCH"
            props = bpy.context.scene.fdt_batch
            for tab in ("PIPELINE", "PREP", "RESULTS"):
                gpu_batch_view.set_batch_sub_tab(tab)
                props.is_running = False
                renderer.clear()
                ui = UIBuilder(tokens=tokens, renderer=renderer, scale=1.0)
                used_h = panel_gpu_demo._draw_poc_layout(ui, bpy.context, 8.0, 294.0, 720.0, 0.0)
                self.assertGreater(used_h, 150.0, f"Batch sub-tab {tab} height too small")
                self.assertGreater(len(ui.hits), 10, f"Batch sub-tab {tab} missing hits")

            # Verify Running Progress state
            props.is_running = True
            props.progress_total = 9
            props.progress_current = 6
            props.progress_label = "S5 Generate LOD"
            renderer.clear()
            ui = UIBuilder(tokens=tokens, renderer=renderer, scale=1.0)
            used_h = panel_gpu_demo._draw_poc_layout(ui, bpy.context, 8.0, 294.0, 720.0, 0.0)
            self.assertGreater(used_h, 150.0)
            props.is_running = False
        finally:
            addon.unregister()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestGPUUI)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
