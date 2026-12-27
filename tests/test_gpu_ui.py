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

            # Verify Running Progress state (shimmer bar + active step breathing)
            props.is_running = True
            props.progress_total = 9
            props.progress_current = 6
            props.progress_label = "S5 Generate LOD"
            renderer.clear()
            ui = UIBuilder(tokens=tokens, renderer=renderer, scale=1.0, anim_phase=1.25)
            used_h = panel_gpu_demo._draw_poc_layout(ui, bpy.context, 8.0, 294.0, 720.0, 0.0)
            self.assertGreater(used_h, 150.0)
            props.is_running = False
        finally:
            addon.unregister()

    def test_batch_micro_interactions_primitives_and_accordion(self) -> None:
        import addon

        addon.register()
        try:
            tokens = load_design_tokens("sage")
            renderer = SDFBatchRenderer()
            fired_pulses: list[tuple[str, float]] = []

            # 1. Stepper flash pulse + hold rewind + sliding segmented + switch squish + checkbox pop
            ui = UIBuilder(
                tokens=tokens,
                renderer=renderer,
                scale=1.0,
                hovered_id="bt:run",
                pressed_id="bt:run",
                anim_values={"hold:bt:clear_res": 0.45, "sw:s1": 0.5, "chk:c1": 0.6},
                pulses={"num:bt:s5_lod": 0.8},
                trigger_pulse=lambda k, d: fired_pulses.append((k, d)),
            )
            ui.button("bt:run", 10, 200, 200, 38, "Run Batch", variant="primary")
            ui.hold_button("bt:clear_res", 10, 160, 200, 32, "Hold to Clear")
            ui.switch_row("s1", 10, 120, 200, 24, "S1", True)
            ui.checkbox_row("c1", 10, 90, 200, 22, "Debris", True)
            ui.number_box("bt:s5_lod", 10, 50, 140, 28, "LOD", "2", on_dec=lambda: None, on_inc=lambda: None)
            ui.segmented("bt:subtab", 10, 10, 240, 32, [("PIPELINE", "Pipeline"), ("PREP", "Prep")], "PREP")

            self.assertEqual(ui.anim_targets.get("seg:bt:subtab"), 1.0)
            self.assertEqual(ui.anim_speeds.get("seg:bt:subtab"), 18.0)
            self.assertEqual(ui.anim_targets.get("hold:bt:clear_res"), 0.0)
            self.assertAlmostEqual(ui.pulse("num:bt:s5_lod"), 0.8)

            # Click '+' stepper -> fires num:bt:s5_lod pulse
            inc_hit = next(h for h in ui.hits if h.widget_id == "bt:s5_lod:inc")
            inc_hit.on_click()
            self.assertEqual(fired_pulses, [("num:bt:s5_lod", 0.18)])

            # 2. Batch accordion smooth height interpolation (0.0 < 0.5 < 1.0) + focus pulse
            bpy.context.scene.fdt_settings.ui_active_tool = "BATCH"
            props = bpy.context.scene.fdt_batch
            gpu_batch_view.set_batch_sub_tab("PIPELINE")
            props.show_step_convex = True

            heights: list[float] = []
            for open_val in (0.0, 0.5, 1.0):
                renderer.clear()
                b = UIBuilder(
                    tokens=tokens,
                    renderer=renderer,
                    scale=1.0,
                    anim_values={"bt:acc:S4": open_val},
                    pulses={"bt:focus:S4": 0.75},
                )
                heights.append(panel_gpu_demo._draw_poc_layout(b, bpy.context, 8.0, 294.0, 900.0, 0.0))
            self.assertLess(heights[0], heights[1])
            self.assertLess(heights[1], heights[2])

            # 3. Exhaustive click audit across ALL Batch non-modal widgets (Pipeline S1-S9 expanded, Prep, Results)
            for _, sp, _, _, _ in gpu_batch_view._STEP_SPECS:
                setattr(props, sp, True)
            props.bake_mlod.use_custom_bake_path = True
            props.fix_name.mode = "FDST"
            props.export.enabled = True
            skip_ops = {
                "bt:run", "bt:cancel", "bt:s4_mat_box", "bt:s4_browse",
                "bt:s8_folder", "bt:s2_input", "bt:s7_folder",
                "bt:prep_mat_box", "bt:prep_assign", "bt:prep_browse",
                "bt:size_ov", "bt:db_scan", "bt:db_folder",
                "bt:preset_save", "bt:preset_del", "bt:preset_name",
                "bt:open_res", "bt:clear_res",
                "bt:s5_lod:val", "bt:s5_stop:val", "bt:sz_min:val", "bt:sz_max:val",
            }
            clicked_count = 0
            for tab in ("PIPELINE", "PREP", "RESULTS"):
                gpu_batch_view.set_batch_sub_tab(tab)
                renderer.clear()
                b_all = UIBuilder(tokens=tokens, renderer=renderer, scale=1.0)
                panel_gpu_demo._draw_poc_layout(b_all, bpy.context, 8.0, 294.0, 900.0, 0.0)
                for hit in b_all.hits:
                    if not hit.widget_id.startswith("bt:") or hit.widget_id in skip_ops or hit.widget_id.startswith("bt:res:"):
                        continue
                    if hit.on_click is not None and hit.enabled:
                        hit.on_click()
                        clicked_count += 1
            self.assertGreaterEqual(clicked_count, 50)
        finally:
            addon.unregister()

    def test_native_dropdown_inline_text_and_number_scrub(self) -> None:
        import addon

        addon.register()
        try:
            tokens = load_design_tokens("sage")
            renderer = SDFBatchRenderer()
            overlay = SDFBatchRenderer()
            bpy.context.scene.fdt_settings.ui_active_tool = "BATCH"
            props = bpy.context.scene.fdt_batch
            for _, sp, _, _, _ in gpu_batch_view._STEP_SPECS:
                setattr(props, sp, True)
            props.fix_name.mode = "FDST"
            gpu_batch_view.set_batch_sub_tab("PIPELINE")

            # 1. Floating Dropdown: open bt:s7_res -> click "2048" on overlay_hits -> updates resolution & closes
            closed = []
            b_dd = UIBuilder(
                tokens=tokens,
                renderer=renderer,
                overlay_renderer=overlay,
                scale=1.0,
                open_dropdown_id="bt:s7_res",
                close_dropdown=lambda: closed.append(True),
            )
            panel_gpu_demo._draw_poc_layout(b_dd, bpy.context, 8.0, 294.0, 900.0, 0.0)
            opt_2048 = next(h for h in b_dd.overlay_hits if h.widget_id == "bt:s7_res:opt:2048")
            opt_2048.on_click()
            self.assertEqual(int(props.bake_mlod.resolution), 2048)
            self.assertEqual(len(closed), 1)
            self.assertGreater(len(overlay._pos), 0)

            # 2. Direct Inline Text Input: click bt:s2_input -> begin_input -> commit updates props.fix_name.input_name
            started_inputs = []
            renderer.clear()
            b_txt = UIBuilder(
                tokens=tokens,
                renderer=renderer,
                scale=1.0,
                active_input_id="bt:s2_input",
                input_buffer="Wall_Concrete",
                input_cursor=13,
                input_select_all=True,
                begin_input=lambda wid, init, num, cb: started_inputs.append((wid, init, num, cb)),
            )
            panel_gpu_demo._draw_poc_layout(b_txt, bpy.context, 8.0, 294.0, 900.0, 0.0)
            inp_hit = next(h for h in b_txt.hits if h.widget_id == "bt:s2_input")
            self.assertEqual(inp_hit.kind, "text_input")
            inp_hit.on_click()
            self.assertEqual(started_inputs[0][0], "bt:s2_input")
            started_inputs[0][3]("  Pillar_01  ")
            self.assertEqual(props.fix_name.input_name, "Pillar_01")

            # 3. Number Box: Drag Scrub + Inline Numeric Commit with clamping
            lod_hit = next(h for h in b_txt.hits if h.widget_id == "bt:s5_lod:val")
            self.assertEqual(lod_hit.kind, "number_scrub")
            props.lod.lod_count = 2
            lod_hit.on_scrub(20.0, False)
            self.assertGreaterEqual(int(props.lod.lod_count), 3)
            # Single-click enters numeric inline edit -> commit clamps 99 -> 4
            started_inputs.clear()
            lod_hit.on_click()
            self.assertTrue(started_inputs[0][2])  # numeric=True
            started_inputs[0][3]("99")
            self.assertEqual(int(props.lod.lod_count), 4)

            # 4. Prep tab: Auto Update dropdown + Preset Name inline input + Delete Preset hint_text
            gpu_batch_view.set_batch_sub_tab("PREP")
            renderer.clear()
            overlay.clear()
            b_prep = UIBuilder(
                tokens=tokens,
                renderer=renderer,
                overlay_renderer=overlay,
                scale=1.0,
                open_dropdown_id="bt:gm_auto",
                close_dropdown=lambda: None,
            )
            panel_gpu_demo._draw_poc_layout(b_prep, bpy.context, 8.0, 294.0, 900.0, 0.0)
            auto_opt = next(h for h in b_prep.overlay_hits if h.widget_id == "bt:gm_auto:opt:3H")
            auto_opt.on_click()
            self.assertEqual(props.game_mat.auto_update, "3H")
            del_hit = next(h for h in b_prep.hits if h.widget_id == "bt:preset_del")
            self.assertIn("Hold", del_hit.hint_text)
        finally:
            addon.unregister()

    def test_settings_popover_theme_scale_and_version_strip(self) -> None:
        import addon
        from addon.ui.gpu_ui import fonts, get_active_host

        dark = load_design_tokens(theme_mode="dark")
        light = load_design_tokens(theme_mode="light")
        self.assertEqual(dark.theme_mode, "dark")
        self.assertEqual(light.theme_mode, "light")
        self.assertNotEqual(dark.bg_panel, light.bg_panel)
        self.assertNotEqual(dark.text_primary, light.text_primary)

        for icon_name in ("settings", "dark_mode", "light_mode"):
            self.assertIsNotNone(fonts.get_icon_glyph(icon_name))

        addon.register()
        try:
            host = get_active_host()
            self.assertIsNotNone(host)
            bpy.context.scene.fdt_settings.ui_active_tool = "BATCH"
            renderer = SDFBatchRenderer()
            overlay = SDFBatchRenderer()
            ui = UIBuilder(
                tokens=host.tokens,
                renderer=renderer,
                overlay_renderer=overlay,
                scale=1.0,
                open_dropdown_id="hdr:settings",
                close_dropdown=host.close_dropdown,
            )
            panel_gpu_demo._draw_poc_layout(ui, bpy.context, 8.0, 294.0, 900.0, 0.0)

            # Switch to Light theme + 115% scale via overlay hits
            light_hit = next(h for h in ui.overlay_hits if h.widget_id == "hdr:theme:light")
            scale_115 = next(h for h in ui.overlay_hits if h.widget_id == "hdr:scale:1.15")
            light_hit.on_click()
            scale_115.on_click()
            self.assertEqual(host.theme_mode, "light")
            self.assertEqual(host.tokens.theme_mode, "light")
            self.assertAlmostEqual(host.user_scale, 1.15)

            # Re-render at 115% -> Reset button appears & works; version + date present in overlay text
            renderer.clear()
            overlay.clear()
            ui2 = UIBuilder(
                tokens=host.tokens,
                renderer=renderer,
                overlay_renderer=overlay,
                scale=1.15,
                open_dropdown_id="hdr:settings",
            )
            panel_gpu_demo._draw_poc_layout(ui2, bpy.context, 8.0, 294.0, 900.0, 0.0)
            reset_hit = next(h for h in ui2.overlay_hits if h.widget_id == "hdr:scale:reset")
            reset_hit.on_click()
            self.assertAlmostEqual(host.user_scale, 1.0)

            overlay_labels = [cmd.text for cmd in ui2.overlay_texts]
            self.assertTrue(any(lbl.startswith("v") for lbl in overlay_labels))
            self.assertIn(panel_gpu_demo._VERSION_DATE, overlay_labels)
        finally:
            addon.unregister()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestGPUUI)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
