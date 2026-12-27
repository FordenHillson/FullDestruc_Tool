r"""Headless Blender 5.2 test runner for FullDestruc_Tool.

Usage:
    blender.exe --factory-startup --background --python D:\backup\github\FullDestruc_Tool\tests\run_tests.py
"""

from __future__ import annotations

import importlib.util
import os
import sys
import traceback

import bpy

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(TESTS_DIR)
ADDON_DIR = os.path.join(REPO_ROOT, "addon")
ADDONS_DIR = r"C:\Users\saetanpee\AppData\Roaming\Blender Foundation\Blender\5.2\scripts\addons"

if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

if os.path.isfile(os.path.join(ADDON_DIR, "__init__.py")):
    spec = importlib.util.spec_from_file_location(
        "FullDestruc_Tool",
        os.path.join(ADDON_DIR, "__init__.py"),
        submodule_search_locations=[ADDON_DIR],
    )
    assert spec is not None and spec.loader is not None
    fdt = importlib.util.module_from_spec(spec)
    sys.modules["FullDestruc_Tool"] = fdt
    spec.loader.exec_module(fdt)
else:
    if ADDONS_DIR not in sys.path:
        sys.path.insert(0, ADDONS_DIR)
    import FullDestruc_Tool as fdt

fdt.register()

import test_apple_bite
import test_debris_clean
import test_batch_phase1
import test_batch_phase2
import test_batch_phase2_runner
import test_batch_phase3
import test_batch_phase3_runner
import test_batch_phase4
import test_batch_phase5
import test_batch_phase6
import test_batch_phase7
import test_damage
import test_gpu_material
import test_rebar
import test_rebar_debris
import test_rebar_generate
import test_rebar_state
import test_rebar_ops
import test_ui_redesign

SUITES = (
    ("apple_bite", test_apple_bite),
    ("debris_clean", test_debris_clean),
    ("batch_phase1", test_batch_phase1),
    ("batch_phase2", test_batch_phase2),
    ("batch_phase2_runner", test_batch_phase2_runner),
    ("batch_phase3", test_batch_phase3),
    ("batch_phase3_runner", test_batch_phase3_runner),
    ("batch_phase4", test_batch_phase4),
    ("batch_phase5", test_batch_phase5),
    ("batch_phase6", test_batch_phase6),
    ("batch_phase7", test_batch_phase7),
    ("damage", test_damage),
    ("gpu_material", test_gpu_material),
    ("rebar", test_rebar),
    ("rebar_debris", test_rebar_debris),
    ("rebar_generate", test_rebar_generate),
    ("rebar_state", test_rebar_state),
    ("rebar_ops", test_rebar_ops),
    ("ui_redesign", test_ui_redesign),
)


def main() -> int:
    passed = 0
    failed = 0
    print("=" * 60)
    print("FullDestruc_Tool Automated Test Suite (Blender 5.2)")
    print("=" * 60)
    for fn in [fn for _name, suite in SUITES for fn in suite.ALL_TESTS]:
        name = fn.__name__
        try:
            fn()
            print(f"[PASS] {name}")
            passed += 1
        except Exception as exc:
            print(f"[FAIL] {name}: {exc}")
            traceback.print_exc()
            failed += 1
    print("=" * 60)
    print(f"Summary: {passed} passed, {failed} failed")
    print("=" * 60)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
