"""Pipeline steps S1-S3: validate/backup, rename (FDST/DST) and geometry fix."""

from __future__ import annotations

import os
from datetime import datetime

import bpy

from . import batch_geometry, batch_naming, zone_shield
from .batch_common import (
    STATUS_FAILED,
    STATUS_SKIPPED,
    STATUS_SUCCESS,
    STATUS_WARNING,
    StepResult,
    is_alive,
)

S01_LABEL = "S1  Validate & Backup"
S02_LABEL = "S2  Rename"
S03_LABEL = "S3  Fix Geometry"


# ---------------------------------------------------------------------------
# S1 Validate & Backup
# ---------------------------------------------------------------------------


def create_backup_copy(settings) -> str:
    """Save a timestamped copy of the current .blend without moving the original."""
    source = str(bpy.data.filepath or "")
    if not source:
        raise FileNotFoundError("Current .blend has not been saved yet")
    folder = str(getattr(settings, "backup_folder", "") or "").strip()
    if folder:
        target_dir = os.path.abspath(bpy.path.abspath(folder))
    else:
        target_dir = os.path.dirname(source)
    if not target_dir:
        raise RuntimeError(f"Cannot resolve backup folder for {source}")
    os.makedirs(target_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(source))[0]
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = os.path.join(target_dir, f"{stem}_backup_{stamp}.blend")
    suffix = 1
    while os.path.exists(backup_path):
        backup_path = os.path.join(target_dir, f"{stem}_backup_{stamp}_{suffix:02d}.blend")
        suffix += 1
    result = bpy.ops.wm.save_as_mainfile(filepath=backup_path, copy=True)
    if "FINISHED" not in result or not os.path.isfile(backup_path):
        raise RuntimeError(f"Backup save did not finish: {sorted(result)}")
    return backup_path


def step_validate_backup(context, props, state) -> StepResult:
    p = props.clean_scene
    result = StepResult("s01", S01_LABEL)
    objects = [obj for obj in state.surviving() if obj.type == "MESH"]
    state.begin_step("s01", S01_LABEL, len(objects))

    if p.backup_enabled:
        if not bpy.data.filepath:
            result.warn("Backup skipped: the .blend file has not been saved yet")
        else:
            try:
                state.backup_path = create_backup_copy(p)
                result.info(f"Backup saved: {state.backup_path}")
            except (OSError, RuntimeError, ValueError) as exc:
                result.step_error = f"Backup failed: {exc}"
                return result

    for obj in objects:
        try:
            mesh = obj.data
            warnings: list[str] = []
            notes: list[str] = []
            uv_names = [layer.name for layer in mesh.uv_layers]
            if p.check_uv_channels and len(uv_names) > int(p.max_uv_channels):
                warnings.append(
                    f"UV channels {len(uv_names)} > {int(p.max_uv_channels)} ({', '.join(uv_names)})"
                )
            if p.check_uv_names:
                expected = (p.uv_name_0, p.uv_name_1)
                for index, expected_name in enumerate(expected):
                    if index >= len(uv_names):
                        warnings.append(f"Missing UV channel {index + 1} ('{expected_name}')")
                    elif uv_names[index] != expected_name:
                        warnings.append(
                            f"UV channel {index + 1} name '{uv_names[index]}' != '{expected_name}'"
                        )
            if p.check_color_attributes:
                color_names = [attribute.name for attribute in mesh.color_attributes]
                state.color_attributes[obj.name] = list(color_names)
                notes.append("Colors: " + (", ".join(color_names) if color_names else "none"))
            message = "; ".join(warnings + notes) if warnings or notes else "Validated"
            result.add(obj.name, STATUS_WARNING if warnings else STATUS_SUCCESS, message)
        except Exception as exc:
            result.add(obj.name, STATUS_FAILED, str(exc), can_continue=False)
        finally:
            state.advance(obj.name)
    return result


# ---------------------------------------------------------------------------
# S2 Rename
# ---------------------------------------------------------------------------


def _apply_rename_entries(entries: list) -> None:
    """Rename planned objects in two passes so swaps never collide."""
    pending = [entry for entry in entries if entry[0].name != entry[2] and is_alive(entry[0])]
    active = []
    for index, entry in enumerate(pending):
        obj, _old_name, _target, result_entry = entry
        try:
            obj.name = f"__fdt_batch_tmp_{index:04d}"
        except (RuntimeError, ReferenceError) as exc:
            result_entry.status = STATUS_FAILED
            result_entry.can_continue = False
            result_entry.message = f"Rename failed: {exc}"
            continue
        active.append(entry)
    for obj, old_name, target, result_entry in active:
        try:
            obj.name = target
            actual = obj.name
            if actual != target:
                result_entry.status = STATUS_WARNING
                result_entry.message = f"→ {actual} (requested {target} was taken)"
            else:
                result_entry.status = STATUS_SUCCESS
                result_entry.message = f"→ {actual}"
        except (RuntimeError, ReferenceError) as exc:
            try:
                obj.name = old_name
            except (RuntimeError, ReferenceError):
                obj.name = "__fdt_batch_restore_failed_" + obj.name
            result_entry.status = STATUS_FAILED
            result_entry.can_continue = False
            result_entry.message = f"Rename failed: {exc}"


def _rename_fdst(p, state, result: StepResult, objects: list) -> StepResult:
    input_name = p.input_name.strip()
    shortened = batch_naming.shorten_input_for_fdst(input_name, [obj.name for obj in objects])
    taken: set[int] = set()
    for obj in objects:
        if batch_naming.is_fdst_name_ready(obj.name, shortened):
            counter = batch_naming.dbr_counter_from_name(obj.name)
            if counter is not None:
                taken.add(counter)
    next_index = 1
    plans = []
    for obj in objects:
        old_name = obj.name
        try:
            if batch_naming.is_fdst_name_ready(old_name, shortened):
                result.add(old_name, STATUS_SKIPPED, "Already has correct format")
                continue
            while next_index in taken:
                next_index += 1
            target = batch_naming.build_fdst_name(old_name, shortened, next_index)
            full_name = batch_naming.build_fdst_name(old_name, input_name, next_index)
            taken.add(next_index)
            next_index += 1
            obj["fdt_batch_full_name"] = full_name
            entry = result.add(old_name, STATUS_SUCCESS, f"→ {target}")
            plans.append((obj, old_name, target, entry))
        except Exception as exc:
            result.add(old_name, STATUS_FAILED, str(exc))
        finally:
            state.advance(old_name)
    _apply_rename_entries(plans)
    return result


def _rename_default(state, result: StepResult, objects: list) -> StepResult:
    plans = []
    for obj in objects:
        old_name = obj.name
        try:
            if batch_naming.has_lod_suffix(old_name):
                result.add(old_name, STATUS_SKIPPED, "Already has LOD suffix")
                continue
            target = batch_naming.default_rename_target(old_name)
            obj["fdt_batch_full_name"] = target
            entry = result.add(old_name, STATUS_SUCCESS, f"→ {target}")
            plans.append((obj, old_name, target, entry))
        except Exception as exc:
            result.add(old_name, STATUS_FAILED, str(exc))
        finally:
            state.advance(old_name)
    _apply_rename_entries(plans)
    return result


def _build_dst_plan(p, objects: list) -> list[tuple]:
    base = p.input_name
    entries: list[tuple] = []
    assigned: set[str] = set()

    def add_entry(name: str, target: str, note: str) -> None:
        clean_name = str(name or "").strip()
        if not clean_name:
            return
        if clean_name in assigned:
            entries.append(
                (None, clean_name, "", STATUS_WARNING, f"Duplicate entry skipped ({note}); first kept")
            )
            return
        assigned.add(clean_name)
        obj = bpy.data.objects.get(clean_name)
        if obj is None:
            entries.append((None, clean_name, "", STATUS_WARNING, f"Object not found ({note})"))
            return
        if zone_shield.is_protected_object(obj):
            entries.append((None, clean_name, "", STATUS_WARNING, f"Protected object skipped ({note})"))
            return
        entries.append((obj, clean_name, target, STATUS_SUCCESS, ""))

    for component_index, component in enumerate(p.dst_components, start=1):
        part_index = 0
        for item in component.dst_objects:
            part_index += 1
            target = (
                batch_naming.build_dst_name(base, component_index)
                if part_index == 1
                else batch_naming.build_dst_part_name(base, component_index, part_index)
            )
            add_entry(item.object_name, target, f"component {component_index}")
        dbr_index = 0
        for item in component.dbr_objects:
            dbr_index += 1
            target = batch_naming.build_dst_name(base, component_index, dbr_index)
            add_entry(item.object_name, target, f"component {component_index} dbr")
    for obj in objects:
        if obj.name not in assigned:
            entries.append((obj, obj.name, obj.name, STATUS_SKIPPED, "Not in DST list; name unchanged"))
    return entries


def _rename_dst(p, state, result: StepResult, objects: list) -> StepResult:
    entries = _build_dst_plan(p, objects)
    state.begin_step("s02", S02_LABEL, len(entries))
    plans = []
    for obj, name, target, status, message in entries:
        try:
            if obj is None or status == STATUS_SKIPPED:
                result.add(name, status, message)
                continue
            old_name = obj.name
            obj["fdt_batch_full_name"] = target
            entry = result.add(old_name, STATUS_SUCCESS, f"→ {target}")
            plans.append((obj, old_name, target, entry))
        except Exception as exc:
            result.add(name, STATUS_FAILED, str(exc))
        finally:
            state.advance(name)
    _apply_rename_entries(plans)
    return result


def step_rename(context, props, state) -> StepResult:
    p = props.fix_name
    result = StepResult("s02", S02_LABEL)
    objects = sorted((obj for obj in state.surviving() if obj.type == "MESH"), key=lambda o: o.name)
    if p.mode == "DST":
        return _rename_dst(p, state, result, objects)
    state.begin_step("s02", S02_LABEL, len(objects))
    if p.mode == "FDST":
        return _rename_fdst(p, state, result, objects)
    return _rename_default(state, result, objects)


# ---------------------------------------------------------------------------
# S3 Fix Geometry
# ---------------------------------------------------------------------------


def step_fix_geometry(context, props, state) -> StepResult:
    p = props.fix_geometry
    result = StepResult("s03", S03_LABEL)
    objects = [obj for obj in state.surviving() if obj.type == "MESH"]
    state.begin_step("s03", S03_LABEL, len(objects))
    if not objects:
        return result

    early_messages: dict[int, str] = {}
    if p.clear_unused_materials:
        for obj in objects:
            try:
                removed = batch_geometry.remove_unused_material_slots(obj)
                if removed:
                    early_messages[obj.as_pointer()] = f"removed {removed} unused material slot(s)"
            except Exception as exc:
                early_messages[obj.as_pointer()] = f"clear unused materials failed: {exc}"

    try:
        batch_geometry.ensure_object_mode(context)
        if p.apply_transforms:
            transformed = batch_geometry.apply_transforms(context, objects)
            missing = [obj.name for obj in objects if obj not in transformed]
            if missing:
                result.warn(f"Transforms skipped for hidden/unselectable: {', '.join(missing)}")
        if p.origin_to_center:
            center_objects = [
                obj for obj in objects
                if is_alive(obj) and obj.type == "MESH" and len(obj.data.vertices) > 0
            ]
            if center_objects:
                batch_geometry.origin_to_bounds_center(context, center_objects)
    except Exception as exc:
        result.step_error = f"Transform/Origin failed: {exc}"
        return result

    merge_distance = float(p.merge_distance) if p.merge_by_distance else None
    for obj in objects:
        obj_name = obj.name if is_alive(obj) else "?"
        try:
            if not is_alive(obj):
                result.add(obj_name, STATUS_SKIPPED, "Object removed")
                continue
            batch_geometry.clean_mesh_data(
                obj,
                merge_distance=merge_distance,
                triangulate=bool(p.triangulate),
            )
            if p.reset_custom_normals:
                batch_geometry.clear_custom_normals(context, obj)
            if p.smooth_by_angle:
                batch_geometry.smooth_by_angle(obj, p.smooth_angle)
            if p.weighted_normal:
                batch_geometry.add_weighted_normal(obj)
                batch_geometry.apply_all_modifiers(context, obj)
            elif p.apply_modifiers:
                batch_geometry.apply_all_modifiers(context, obj)
            note = early_messages.get(obj.as_pointer(), "")
            result.add(obj_name, STATUS_WARNING if "failed" in note else STATUS_SUCCESS, note)
        except Exception as exc:
            result.add(obj_name, STATUS_FAILED, str(exc), can_continue=False)
        finally:
            state.advance(obj_name)
    return result
