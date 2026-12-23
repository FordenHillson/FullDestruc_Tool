"""Step registry and pre-flight checks for the Batch pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from . import batch_bake, batch_cleanup, batch_convex, batch_export, batch_lod, batch_steps


@dataclass(frozen=True)
class StepDef:
    step_id: str
    label: str
    sub: str
    func: Callable


STEPS: tuple[StepDef, ...] = (
    StepDef("s01", "S1  Validate & Backup", "clean_scene", batch_steps.step_validate_backup),
    StepDef("s02", "S2  Rename", "fix_name", batch_steps.step_rename),
    StepDef("s03", "S3  Fix Geometry", "fix_geometry", batch_steps.step_fix_geometry),
    StepDef("s04", "S4  Generate Convex", "gen_convex", batch_convex.step_gen_convex),
    StepDef("s05", "S5  Generate LOD", "lod", batch_lod.step_generate_lod),
    StepDef("s06", "S6  Mesh Cleanup", "mesh_cleanup", batch_cleanup.step_mesh_cleanup),
    StepDef("s07", "S7  Bake MLOD", "bake_mlod", batch_bake.step_bake_mlod),
    StepDef("s08", "S8  Export", "export", batch_export.step_export),
    StepDef("s09", "S9  Meta Inspector", "meta_file", batch_export.step_meta_inspector),
)
STEP_BY_ID = {step.step_id: step for step in STEPS}


def step_enabled(props, step: StepDef) -> bool:
    return bool(getattr(getattr(props, step.sub, None), "enabled", False))


def enabled_steps(props) -> list[StepDef]:
    return [step for step in STEPS if step_enabled(props, step)]


# ---------------------------------------------------------------------------
# Pre-flight: only Input Name and the S7 bake path remain
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PreflightCheck:
    key: str
    label: str
    level: str
    ok: bool
    message: str

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "level": self.level,
            "ok": bool(self.ok),
            "message": self.message,
        }


def bake_output_path(props) -> str:
    bake = props.bake_mlod
    if bake.use_custom_bake_path and bake.custom_bake_path.strip():
        return bake.custom_bake_path.strip()
    return props.export.export_path.strip()


def preflight_checks(props) -> list[PreflightCheck]:
    checks: list[PreflightCheck] = []
    fix_name = props.fix_name
    if step_enabled(props, STEP_BY_ID["s02"]) and fix_name.mode in ("FDST", "DST"):
        name = fix_name.input_name.strip()
        checks.append(
            PreflightCheck(
                key="input_name",
                label="Input Name",
                level="ERROR",
                ok=bool(name),
                message=f"Input Name: {name}" if name else "Rename requires an Input Name first",
            )
        )
    if props.bake_mlod.enabled:
        custom = props.bake_mlod.use_custom_bake_path
        path = bake_output_path(props)
        if custom and not props.bake_mlod.custom_bake_path.strip():
            message = "Custom Bake MLOD Path is empty — baked textures will not be saved"
        elif path:
            message = f"Bake Path: {path}"
        else:
            message = "No Bake/Export folder set — baked textures will not be saved"
        checks.append(
            PreflightCheck(
                key="bake_path",
                label="Bake Path",
                level="WARNING",
                ok=bool(path),
                message=message,
            )
        )
    return checks


def blocking_messages(checks: list[PreflightCheck]) -> list[str]:
    return [check.message for check in checks if not check.ok and check.level == "ERROR"]
