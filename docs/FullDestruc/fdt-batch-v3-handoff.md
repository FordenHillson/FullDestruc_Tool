# FullDestruc Batch v3 — Context Handoff (สำหรับ /compact)

## สถานะล่าสุด (2026-12-23)
- Gate 1 = อนุมัติแล้ว, Gate 2 = ผ่านแล้ว, **Stage 2B: Phase 1–7 เสร็จสมบูรณ์** (ยังไม่ commit Phase 4–7, รอรัน headless Blender 5.2 tests สำหรับ Phase 4–7 บนเครื่องที่มี Blender)
- 工作计划/Progress ledger: `docs/FullDestruc/fdt-batch-v3-plan.md`
- Stage 2A: ไม่มี `gallery.config.json` → Tier A เก็บเป็นโมดูลใน addon ก่อน
- **ขั้นถัดไป: Phase 8** — Isolated Audit (Stage 3) + Tests (headless Blender) + เอกสาร Obsidian (Stage 4)

## Repo / Target
- Repo: `D:\backup\github\FullDestruc_Tool` (branch main, HEAD `10f839d`)
- Blender 5.2.0 LTS: `C:\Program Files\Blender Foundation\Blender 5.2\blender.exe`
- Extension manifest: `addon/blender_manifest.toml` (id `full_destruc_tool`, min 5.2.0)
- Batch เดิมถูกลบที่ commit `38eea3f` — อ่านโค้ดเก่าอ้างอิงได้ด้วย `git show 38eea3f^:addon/core/batch*.py`, `git show 38eea3f^:addon/ops/batch_ops.py`, `git show 38eea3f^:addon/props_tools.py` (โค้ด repo เอง แต่ต้องล้าง keyword ต้องห้าม)
- Skill: `C:\Users\saetanpee\.agents\skills\blender-addon-studio\` (`references/development.md`, `blender-standards.md`, `scripts/audit_check.py`)
- **Invariants**: ห้าม keyword ต้องห้าม (Redpanda/Enfusion/EBT/`RP` เป็น prefix) ในโค้ด/คอมเมนต์/ชื่อไฟล์/เทส/เอกสาร → ใช้คำกลาง "external exporter", "game mat", "engine tool"; ห้าม `except: pass`/bare except; ห้าม patch clone `_v2`/`_new`; ไฟล์ ≤500 บรรทัด (hard 1000); ห้าม hardcode user path; `Panel.draw()` ต้องไม่ block; clean-room
- สื่อสารไทยสั้น ๆ + ขึ้นต้น `[Stage: 2B] ...` เมื่อรายงาน

## ข้อกำหนด LOCKED (จาก Gdoc + สัมภาษณ์)
- Pipeline step-major ทั้ง scope: Prep (manual) → S1 Validate & Backup → S2 Rename (FDST + DST) → S3 Fix Geometry → S4 Convex (internal convex builder เท่านั้น ตัด external collider maker) → S5 LOD (ตัด engine UV-QEM) → S6 Mesh Cleanup (remove dup mats, unused slots, smooth by angle + weighted normal) → S7 Bake MLOD → Export + Meta Inspector
- ตัด Preflight ทั้งหมด (เหลือตรวจ `Custom Bake MLOD S7 Path` + `Input Name`), ตัด LOD Visibility, ตัด Re-Make LOD (เหลือ Re-Bake TEXTURE จาก Source Bake)
- S1: backup `.blend` copy `<jobname>_backup_<timestamp>.blend` ข้าง `.blend` (ไม่ทับไฟล์ batch) เก็บทุกเวอร์ชัน; ตรวจ UV channels > 2, ชื่อ `UVMap0`/`UVMap1`, color attributes -> เก็บชื่อคุณสมบัติ
- S2: mode DEFAULT/FDST/DST; DST component แต่ละตัวมี `dst_objects` + `dbr_objects` (multi-object); `[Input]_dst_[NN]` เช่น `BOX_dst_01`, `[Input]_dst_[NN]_dbr_[NN]` เช่น `BOX_dst_01_dbr_01`; เพิ่ม component ตามลำดับ, object นอกรายการข้าม/คงชื่อ
- S3: clear unused mats, apply transform + origin center, merge by distance 0.001, triangulate, reset custom normal, smooth by angle + weighted normal, apply all modifiers
- S4: ใช้ Game MAT ใหม่ + Usage Layer preset คงอยู่
- S5: คงระบบเดิม ตัด UV-QEM
- S7: ตัด external API/material registration; flow เดิม LOD0 → UV channel 3 → smart unwrap → duplicate selected → merge เป็น `Source Bake` → bake 2 texture ไป Output → merge BCR → ลบ UV channel 3 (ยกเว้น Source Bake); ใหม่: สร้าง Principled BSDF + BCR image node; Re-Bake เฉพาะ TEXTURE
- Game MAT: scan `.gamemat.meta` recursive → JSON DB user config, ปุ่ม Scan/Update + auto interval (`OFF`/`STARTUP`/`3H`/`1D`), material ชื่อ `[material name]_[GUID]` (GUID 16 hex uppercase จาก `Name "{GUID}path"`), parse name จาก filename stem
- Size Inspector: overlay สีชั่วคราวใน viewport (ห้ามแตะ `Object.color` ถาวร), default Min 0.05m / Max 2.00m; เขียว=ideal, เล็ก=cyan→deep blue, ใหญ่=orange→deep red; คลิกเลือก object ได้
- Checklist 2 ข้อ (debris material, non-manifold/self-intersect) เก็บใน Scene
- Preset เฉพาะ Advanced settings แยกไฟล์ผู้ใช้ (ข้าม field เฉพาะโปรเจกต์)
- PySide6 Batch Result window singleton (`addon/ui/qt_bridge.py`), เปิดเมื่อเสร็จ/error, run ใหม่ refresh in-place, fallback N-Panel
- Orchestrator: `bpy.app.timers` state machine, ไม่ล็อก modal, Cancel ได้, progress ต่อ step/object, `try/finally` คืน state, backup ก่อนเริ่ม
- Output path: Bake path (S7) แยก Export path (S8)
- Meta Inspection: เทียบชื่อไฟล์ `<Output>/<collection>.xob.meta` กับ collection + ปุ่ม Tag เฉพาะที่ขาด (รอ Phase 5); auto-tag Simplygon/Export Scene Hierarchy

## Phase 1 — เสร็จแล้ว (ไฟล์ที่สร้าง/แก้)
1. `addon/core/batch_common.py` (ใหม่, ~500 บรรทัด)
   - `ObjectResult`, `StepResult` (`add`, `warn`, `info`, `finish`, `.status`, `.counts`, `.summary`), `BatchState` (targets/surviving/exclude/insert/add_targets/drop/append, begin_step/advance progress_cb), `BatchReport` (to_dict/to_json/.ok/.counts)
   - `store_report(scene, report)` / `load_report(scene)` — ใช้ `scene.fdt_batch.report_json` (fallback `scene["fdt_batch_report_json"]`), `MAX_REPORT_OBJECTS = 400` + `truncated`
   - `resolve_scope(context, scope)` — SCENE/SELECTED/ACTIVE_COLLECTION (ใช้ `context.selected_ids` collection หรือ active layer collection), กรอง `zone_shield.is_protected_object` (vault) และ dedupe, เฉพาะ `type == "MESH"`
   - statuses: `SUCCESS`/`WARNING`/`FAILED`/`SKIPPED`
2. `addon/core/batch_presets.py` (ใหม่)
   - Path: user config `full_destruc_tool/batch_presets/advanced_presets.json` (override ได้ด้วย `preset_dir_override`)
   - `ADVANCED_SUBS` = clean_scene, fix_name, fix_geometry, gen_convex, lod, mesh_cleanup, bake_mlod, rebake, export, meta_file (ไม่รวม prep/game_mat)
   - `PRESET_SKIP_FIELDS`: fix_name.input_name, bake_mlod.use_custom_name/custom_name/use_custom_bake_path/custom_bake_path, export.export_path
   - API: `collect_advanced(props)`, `apply_data(props, data) -> (applied, issues)`, `apply_preset(props, name) -> (ok, msg)`, `save_user_preset(props, name, desc)`, `delete_user_preset`, `find_preset`, `enum_items`, `reload_presets/invalidate_cache`, `NONE_ID="__NONE__"`
3. `addon/core/batch_gamemat.py` (ใหม่)
   - `GameMatEntry(name, guid, resource_path, source_file)` normalize guid uppercase ใน `__post_init__`; `.material_name` = `[name]_[GUID]`
   - `GUID_RE = r'Name\s+"\{([0-9A-Fa-f]+)\}([^"]*)"'`, `META_SUFFIX=".gamemat.meta"`
   - DB path: user config `full_destruc_tool/batch_gamemat_db.json` (override `database_path_override`); `read_database/write_database/load_database/database_info`, `db = {version, scan_folder, scanned_at, entries}`
   - `parse_meta_text/parse_meta_file`, `scan_folder(directory, path=None, save=True, recursive=True) -> dict(ok, folder, scanned, parsed, skipped, errors, entries, saved, scanned_at, message)`, `scan_and_update(settings, directory=None)`
   - Auto: `AUTO_UPDATE_ITEMS` (OFF/STARTUP/3H/1D), `is_auto_update_due(mode, last_scan, now, folder, session_scanned=False)`, `maybe_auto_update(settings, now=None, force=False)`, `reset_session_flags()`
   - Material: `material_name_for(name, guid, max_length=63)`, `get_or_create_material(entry)` (Principled BSDF, custom props `fdt_gamemat_name/guid/resource/key`), `assign_game_material(obj, entry, replace_all=True)` (copy mesh ถ้า users>1, ตั้ง obj props), `find_entry(key_or_name, guid=None)`
4. `addon/props_batch.py` (ใหม่) — `Scene.fdt_batch` type `FDT_BatchSettings`
   - root: `scope` (enum `SCOPE_ITEMS`), `abort_on_error=True`
   - `prep`: size_min 0.05, size_max 2.0, size_overlay_enabled, checklist_debris_material, checklist_non_manifold, pre_gamemat
   - `clean_scene`: enabled, backup_enabled, backup_folder, check_uv_channels, max_uv_channels=2, check_uv_names, uv_name_0="UVMap0", uv_name_1="UVMap1", check_color_attributes
   - `fix_name`: enabled, mode enum DEFAULT/FDST/DST (default FDST), input_name, `dst_components` CollectionProperty (`FDT_BatchDSTComponent`: label, dst_objects/dbr_objects CollectionProperty `FDT_BatchObjectItem.object_name`, dst_index/dbr_index), dst_component_index
   - `fix_geometry`: enabled, clear_unused_materials, apply_transforms, origin_to_center, merge_by_distance, merge_distance 0.001, triangulate, reset_custom_normals, smooth_by_angle, smooth_angle 30, weighted_normal, apply_modifiers
   - `gen_convex`: enabled, convex_mode SMART/LOD_CONVEX, use_smart_mode, dissolve_angle 5, collapse_ratio 0.9, use_gamemat, gamemat, use_layer_preset, layer_preset, create_com
   - `lod`: enabled, lod_count 2, lod_face_stop 80, engine enum LOD_TOOL/BLENDER, lod1_ratio .40 / lod2 .20 / lod3 .10 / lod4 .05, reduction_ratio .4, clean_material, max_concurrent 2, use_collections
   - `mesh_cleanup`: enabled, remove_duplicate_materials, remove_unused_slots, smooth_by_angle, smooth_angle 30, weighted_normal
   - `bake_mlod`: enabled, resolution 512, uv_margin, uv_channel_name "MLOD_UV", uv_channel_index 3, use_custom_name, custom_name, name_suffix, use_tag_name, tag_name, step_uv_create/uv_unwrap/image_setup/bake/save/merge/remove_uv3/create_material, step_remove_materials, use_custom_bake_path, custom_bake_path, keep_source_bake_image
   - `rebake`: enabled, last_lod_ratio .05, use_custom_texture_name, texture_name
   - `export`: enabled, export_path, non_compound, export_scene_hierarchy, com_autocenter
   - `meta_file`: enabled, auto_tag_simplygon
   - `game_mat`: scan_folder, auto_update OFF/STARTUP/3H/1D, last_scan_time, entry_count, last_status
   - presets: `active_preset` (dynamic enum `_preset_enum_items`, update `_on_preset_selected` guard `PRESET_LOADING`), `preset_name`, `preset_description`, `preset_status`
   - UI: show_prep/show_presets/show_game_mat/show_advanced/show_results + show_step_* (clean_scene/rename/geometry/convex/lod/mesh_cleanup/bake/export/meta)
   - transient SKIP_SAVE: is_running, progress_step/label/current/total, last_error; persisted: `report_json`
   - register/unregister ครบ (`CLASSES` tuple), เพิ่มใน `addon/__init__.py` แล้ว (import, `_RELOAD_ORDER` ก่อน `core`: `core.batch_common`, `core.batch_presets`, `core.batch_gamemat`, props_batch หลัง props_damage, register/unregister ตามลำดับ)
5. `tests/test_batch_phase1.py` (ใหม่) — 10 tests: props defaults/DST lists, report model/store/truncation, BatchState progress, presets roundtrip+skip fields, gamemat parse/scan/DB, material naming/assign, auto update interval, scope exclude vault
   - เพิ่มใน `tests/run_tests.py` แล้ว (`import test_batch_phase1`, SUITES `("batch_phase1", test_batch_phase1)`)

## Phase 2 — เสร็จแล้ว (ไฟล์ที่สร้าง/แก้)
1. `addon/core/batch_naming.py` (94 บรรทัด) — pure helpers: `build_fdst_name`, `shorten_input_for_fdst`, `is_fdst_name_ready`, `dbr_counter_from_name`, `has_lod_suffix`, `default_rename_target`, `build_dst_name`, `build_dst_part_name`
2. `addon/core/batch_geometry.py` (219 บรรทัด) — `ensure_object_mode`, `_operate_on_objects`, `apply_transforms`, `origin_to_bounds_center`, `remove_unused_material_slots`, `clean_mesh_data` (merge doubles + triangulate BEAUTY), `clear_custom_normals` (ลบ attr `custom_normal`), `smooth_by_angle`, `add_weighted_normal`, `apply_all_modifiers` (depsgraph `new_from_object` + ตั้งชื่อ mesh เดิม)
3. `addon/core/batch_steps.py` (344 บรรทัด) — `create_backup_copy` (`save_as_mainfile(copy=True)`, `%Y%m%d_%H%M%S` + collision suffix, รองรับ `backup_folder`), `step_validate_backup` (S1), `step_rename` (S2: DEFAULT/FDST/DST, two-phase temp rename, `fdt_batch_full_name`, DST list duplicates/missing/protected → warnings), `step_fix_geometry` (S3)
4. `addon/core/batch.py` (498 บรรทัด) — `StepDef`, `STEPS` (s01/s02/s03), `STEP_BY_ID`, `enabled_steps`, `preflight_checks` (`input_name` ERROR, `bake_path` WARNING), `bake_output_path`, `BatchRunner` (`start/tick/request_cancel/_finalize`, context snapshot/restore, progress → props + callback, report store, finished callback), `run_sync`, `start_async`, `_timer_tick`, `cancel_active`, `active_runner`, `add/remove_finished_callback`
5. `addon/ops/batch_ops.py` (98 บรรทัด) — `FDT_OT_batch_run` (`fdt.batch_run`), `FDT_OT_batch_cancel` (`fdt.batch_cancel`), `FDT_OT_batch_clear_report` (`fdt.batch_clear_report`)
6. Wiring: `addon/ops/__init__.py` เพิ่ม `batch_ops` register/unregister; `addon/__init__.py` `_RELOAD_ORDER` เพิ่ม `core.batch_naming`, `core.batch_geometry`, `core.batch_steps`, `core.batch`, `ops.batch_ops`
7. `addon/core/batch_common.py` — `BatchState.backup_path`, `BatchState.color_attributes`; `BatchReport.preflight` ใน `to_dict()`
8. `tests/test_batch_phase2.py` (357 บรรทัด, 7 tests) — naming builders, S1 UV/color validation, backup copy, S2 FDST/DEFAULT/DST, S3 geometry
   `tests/test_batch_phase2_runner.py` (5 tests) — runner timer/cancel, preflight, step-major order, abort_on_error, ops
   เพิ่มใน `tests/run_tests.py`: `batch_phase2`, `batch_phase2_runner`

## Phase 3 — เสร็จแล้ว (ไฟล์ที่สร้าง/แก้)
1. `addon/core/batch_naming.py` (140 บรรทัด) — เพิ่ม `COLLIDER_PREFIXES`, `get_base_name`, `is_collider_name`, `get_lod_index`, `lod_strip` (คงพฤติกรรมเดิม)
2. `addon/core/batch_geometry.py` (280 บรรทัด) — เพิ่ม `flat_shade`, `get_or_create_collection`, `unique_object_name`, `decimate_collapse_mesh(context, obj, ratio, triangulate_first=...)`
3. `addon/core/batch_convex.py` (355 บรรทัด) — S4 `step_gen_convex`: internal hull (`SMART`/`LOD_CONVEX`, smart thickness/ratio, dissolve), `UCX_<base>` collider object (ไม่ผูก external collider maker/API ใด ๆ), `COM_<base>` empty, Game MAT ผ่าน `batch_gamemat.find_entry`/`assign_game_material` (key จาก `source[PRE_GAMEMAT_PROP]` หรือ `gen_convex.gamemat`), Usage Layer preset self-contained (`acronym_from_value`, `rename_with_usage_code`, `apply_layer_preset` → `usage` prop + rename เช่น `UCX_BOX` → `UCX_D_BOX`), missing Game MAT → WARNING, error ต่อ object → FAILED `can_continue=False`
4. `addon/core/batch_lod.py` (179 บรรทัด) — S5 `step_generate_lod`: `collect_lod0`, `lod_plan` (face budget เดิม), `generate_lods` (COPY เมื่อ faces < face_stop; ไม่งั้น Decimate collapse + triangulate-first ตาม ratio), collection `<base>_LODs` (ถ้า `use_collections`), `smooth_by_angle(30)`, matrix_world คงไว้; **ไม่มี UV-QEM / external engine** (`engine` LOD_TOOL/BLENDER ใช้ built-in Decimate; ค่าอื่น → ValueError); ไม่มี LOD0 → `step_error` ชัดเจน
5. `addon/core/batch_cleanup.py` (127 บรรทัด) — S6 `step_mesh_cleanup`: `find_related_objects` (seed + LOD + collider ตาม base/prefix), duplicate materials (`cleanup.fix_duplicated_materials` + `merge_duplicate_slots`), unused slots (`batch_geometry.remove_unused_material_slots`), smooth by angle + Weighted Normal (`add_weighted_normal` + `apply_all_modifiers`)
6. `addon/core/batch_registry.py` (104 บรรทัด) — ย้าย `StepDef`/`STEPS` (s01–s06)/`STEP_BY_ID`/`step_enabled`/`enabled_steps` + preflight (`PreflightCheck`, `bake_output_path`, `preflight_checks`, `blocking_messages`) ออกจาก `batch.py`; `batch.py` (414 บรรทัด) re-export ชื่อเดิมทั้งหมด
7. `addon/core/batch_common.py` — เพิ่ม `PRE_GAMEMAT_PROP = "fdt_pre_gamemat"`
8. `addon/props_batch.py` — ปรับ description `lod.engine` เป็น internal Decimate
9. `addon/__init__.py` — `_RELOAD_ORDER` เพิ่ม `core.batch_convex`, `core.batch_lod`, `core.batch_cleanup`, `core.batch_registry` (ก่อน `core.batch`)
10. Tests: `tests/test_batch_phase3.py` (345 บรรทัด, 6 tests) + `tests/test_batch_phase3_runner.py` (181 บรรทัด, 4 tests); เพิ่มใน `tests/run_tests.py` (`batch_phase3`, `batch_phase3_runner`)
    - ปรับ `tests/test_batch_phase2.py` `_reset_batch_props` และ `tests/test_batch_phase2_runner.py` ให้ปิด s04–s06 ในเทสต์ Phase 2
    - หมายเหตุ: Step IDs = s01 Validate & Backup, s02 Rename, s03 Fix Geometry, s04 Convex, s05 LOD, s06 Mesh Cleanup (s07 Bake, s08 Export ยังไม่เพิ่มใน registry)

## ผลทดสอบ / Audit (ล่าสุด)
- Batch tests: **32/32 PASS** (Phase 1 10 + Phase 2 12 + Phase 3 10; รันด้วย `blender.exe --factory-startup --background --python "C:\Users\saetanpee\AppData\Local\Temp\opencode\run_batch_phase123.py"`)
- Full suite: **195 passed, 4 failed** — fail เดิม unrelated: `test_3_apply_with_excluded_vault_and_blender52_attributes` (UVMap0 missing), `test_7_cutter_spawns...` (center z 3.26 vs 2), `test_e10_debris_tooltips_are_plain_language`, `test_e12_panel_exposes_debris_toggle_and_details` — **ยังไม่แก้** (ไม่ใช่ของ Batch)
- Audit `audit_check.py --target addon --quick`: **ไม่มี finding ในไฟล์ batch ใหม่** (filter `batch` แล้วไม่มีรายการ; finding เดิมทั่ว repo เช่น `except ...: pass`, keyword ในโค้ดเก่า — ห้ามเพิ่มใหม่ในไฟล์ที่เราสร้าง)
- พิกัด float ของ Blender properties ต้องเทียบแบบ tolerance (`abs(x - 0.001) < 1e-6`) เพราะ float32
- หมายเหตุ Blender 5.2: `bmesh.ops.convex_hull` `geom_interior/geom_unused` อาจมี BMVert ซ้ำ → ต้อง dedupe ด้วย set ก่อน `bmesh.ops.delete` ไม่งั้นได้ `ValueError: geom found the same ... used multiple times`
- ไฟล์ทั้งหมด ≤500 บรรทัด (`batch_common` 426, `batch.py` 414, `props_batch` 489, `batch_convex` 355, test phase3 345)

## หมายเหตุสำคัญสำหรับ Phase 4 (S7 Bake MLOD + Re-Bake TEXTURE)
- เพิ่ม step s07 ใน `addon/core/batch_registry.py` (`StepDef("s07", ..., "bake_mlod", batch_bake.step_bake_mlod)`), สร้าง `addon/core/batch_bake.py` (และถ้าต้องมี helper merge BCR → `addon/core/batch_image.py` Tier A) — ระวังไฟล์ ≤500 บรรทัด
- Preflight `bake_path` ใน `batch_registry.preflight_checks` มีอยู่แล้ว (WARNING) — Phase 4 ต้องบังคับ error ชัดเจนตอน bake จริงถ้าไม่มี output path (requirement: ถ้าไม่มี path ต้อง error ชัดเจน) และใช้ `bake_output_path(props)` (custom path ก่อน แล้ว export.export_path)
- S7 flow: เลือก LOD0 / LOD สุดท้ายตามชื่อ → สร้าง UV channel 3 (`uv_channel_index`/`uv_channel_name`) → Smart UV Project (setting เดิมใน `props_batch.bake_mlod`) → duplicate + join เป็น `Source Bake` → bake 2 texture (BaseColor + Roughness) ไป Output → merge BCR → ลบ UV channel 3 ออกจากทุก object ยกเว้น Source Bake → สร้าง Blender basic material (Principled BSDF + Image node ต่อ BCR) แทน external material registration
- Re-Bake: เฉพาะโหมด TEXTURE จาก `Source Bake` (`props.rebake`: enabled, last_lod_ratio, use_custom_texture_name, texture_name) — ไม่มี Re-Make LOD
- ข้อมูลอ้างอิงพฤติกรรมเดิม: `C:\Users\saetanpee\AppData\Local\Temp\opencode\oldbatch\batch_bake.py`, `batch_common.py` (clean-room rewrite ห้าม keyword ต้องห้าม)
- `BatchState.append` auto-exclude object ที่ `can_continue=False`; orchestrator เช็ค `state.cancelled`, `abort_on_error`, progress fields, `store_report`, restore context แล้ว
- `batch_finished_callback` (`batch.add_finished_callback`) พร้อมสำหรับ Phase 7 Result window
- Phase 5: Export adapter + Meta Inspector; Phase 6: N-Panel Batch tab + Prep (Size Inspector, checklist, Pre-game MAT ใช้ `PRE_GAMEMAT_PROP = "fdt_pre_gamemat"` ใน `batch_common` เพื่อให้ S4 อ่าน override), presets UI; Phase 7: PySide6 Result window
- ระวัง audit: ห้าม `except: pass`/bare except, ห้าม keyword ต้องห้ามตาม `audit_check.py` ในโค้ด/คอมเมนต์/เทส/เอกสาร, ห้ามไฟล์เกิน 500 บรรทัด (hard 1000)

## Checklist ก่อนรายงานผู้ใช้ทุกครั้ง
- รัน batch tests + full suite (รายงาน fail เดิมแยก), audit ไฟล์ใหม่, อัปเดต checkbox/บันทึกใน `C:\Users\saetanpee\.opencode\plan\fdt-batch-v3-plan.md`, อัปเดต handoff นี้ถ้าจบ phase
