# FullDestruc — Batch Pipeline v3 : แผนงานและบันทึกความคืบหน้า

> เอกสารนี้เป็นบันทึกความคืบหน้า (progress ledger) ของงานออกแบบ/พัฒนา Batch Pipeline v3
> อ้างอิงข้อกำหนดจาก `Gdoc.html` และผลสำรวจระบบเดิม/addon ต้นแบบ (clean-room: ดูเฉพาะพฤติกรรม ไม่คัดลอกโค้ด)

## สถานะปัจจุบัน

| ขั้น | รายการ | สถานะ |
| --- | --- | --- |
| Stage 0 | สำรวจ repo, ประวัติ git, UI/โครงสร้าง addon | [x] เสร็จ |
| Stage 1 | อ่าน addon ต้นแบบ (Batching V2) + `Gdoc.html` + research Tier 1–2 | [x] เสร็จ |
| Gate 1 | ผู้ใช้อนุมัติแผนแล้ว (`อนุมัติ`) | [x] ผ่าน |
| Gate 2 | ผู้ใช้สั่งเริ่ม Phase 1 แล้ว | [x] ผ่าน |
| Stage 2A | Shared Gallery check / sync | [x] ไม่มี `gallery.config.json` → เก็บ Tier A ใน addon ก่อน |
| Stage 2B | พัฒนาโค้ดตามเฟส | [x] Phase 1–7 เสร็จแล้ว (รอเทส Blender 5.2 จริงสำหรับ Phase 4–7) |
| Stage 3 | Isolated Audit | [~] `PENDING_USER_CHECK` (`TIER_3_STATIC_ONLY`: 31/31 Batch files exit 0, 0 BLOCKER) |
| Stage 4 | อัปเดตเอกสาร Obsidian | [ ] Hold รอผลยืนยันเทสต์ใน Blender 5.2 จริง |

## ผลสำรวจระบบเดิม (Recon)

- Commit `38eea3f` ลบ Batch pipeline เดิมออกทั้งหมด: `addon/core/batch*.py`, `addon/ops/batch_ops.py`, `addon/resources/Batching_V2_Presets.json` และส่วน Batch ใน `props_tools.py` / `panel_tools.py` — ปัจจุบัน repo ไม่มีโค้ด Batch เหลืออยู่
- Commit `10f839d` ปรับเทสต์/ไอคอนให้สอดคล้องกับการลบ Batch แล้ว
- โครงสร้างที่ใช้ต่อได้: N-Panel tool rail (`addon/ui/panel_n.py`), `addon/ui/qt_bridge.py` (singleton PySide6 window + `bpy.app.timers` pump), `addon/core/cleanup.py`, `addon/core/zone_shield.py`, `addon/props_tools.py`
- ไม่พบ `gallery.config.json` ใน repo → Shared Gallery ยังไม่ได้ตั้งค่า (Tier A จะเก็บเป็นโมดูลใน addon ก่อน แล้วค่อยย้ายเข้า gallery เมื่อมี path)

## หลักฐาน Research

- Tier 1 (Blender 5.2.0 LTS CLI introspection): `uv.smart_project` มีพารามิเตอร์ `angle_limit, margin_method, rotate_method, island_margin, correct_aspect, scale_to_bounds`; `object.bake` รองรับ `type, pass_filter, margin, use_clear, uv_layer`; `wm.save_as_mainfile` มี `copy`; `object.shade_smooth_by_angle` / `shade_auto_smooth` มีอยู่; `View3DShading.color_type` มี `OBJECT`; รูปแบบ `TIFF` มีอยู่
- Tier 2 (repo + addon ต้นแบบ): ระบบเดิมทำงานเป็น step-major อยู่แล้ว (loop steps → loop objects) แต่ผูก API ภายนอกตรงใน S4/S7/S8; `qt_bridge.py` ใช้ singleton window + timer pump; `CONTEXT.md` invariant 5 กำหนดให้ `Object.color` เป็นสีของ cutter/piece ของระบบ Apple Bite
- Tier 3–4: ยังไม่ได้ตรวจเอกสาร API ภายนอก (external exporter / game material provider) → จัดเป็นจุดที่ต้องยืนยัน

## สรุปข้อกำหนดจาก Gdoc → แผนดำเนินการ

### A. สิ่งที่ต้องตัดออก
- [x] ตัด Pre-flight ทั้งหมด เหลือเฉพาะ check `Custom Bake MLOD S7 Path` และ `Input Name` (Phase 2: `batch.preflight_checks`)
- [x] ตัด LOD Visibility system (ไม่มีใน schema ใหม่ตั้งแต่ Phase 1)
- [x] ตัด Re-Make LOD (เหลือ Re-Bake แบบ TEXTURE จาก Source Bake — โครงสร้าง schema พร้อมแล้ว, implementation Phase 4)
- [x] ตัด engine UV-QEM (pymeshlab lap) จาก S5 (Phase 3: `batch_lod.py` ใช้ built-in Decimate เท่านั้น)
- [ ] ตัดขั้นตอน register external material ใน S7 และการเรียก API ภายนอกตรงใน S4/S7 (S4 ใช้ convex builder ภายในทั้งหมด — S4 เสร็จ Phase 3; S7 อยู่ Phase 4)
- [ ] ตัดปุ่มเช็ค manual ของ Tags Simplygon / Export Scene Hierarchy (เปลี่ยนเป็น inspector + ปุ่ม Tag)

### B. Pipeline และ Orchestrator
- [ ] เรียงลำดับ: Prep (manual) → S1 Validate & Backup → S2 Rename → S3 Fix Geometry → S4 Generate Convex → S5 Generate LOD → S6 Mesh Cleanup → S7 Bake MLOD → Export + Meta Inspector
- [ ] ทำงานแบบ step-major: ทำ 1 step ให้ครบทุก object ในชุด แล้วค่อยไป step ถัดไป (ไม่ใช่ object หนึ่งวนทุก step)
- [x] Orchestrator แบบ timer state machine (ไม่ล็อก modal), ยกเลิกได้, รายงานความคืบหน้าต่อ step/object ไปยังหน้าต่างผลลัพธ์ (Phase 2: `core/batch.py` + `ops/batch_ops.py`)
- [ ] Preset สำหรับ Advanced setting (บันทึก/โหลด/ลบ preset ของค่าขั้นสูงแยกจาก UI พื้นฐาน)

### C. Prep (manual)
- [x] Size Inspector: คำนวณขนาด object, แสดงรายการเรียงตามขนาด คลิกเลือก object ได้, แสดงสีแบบไล่ระดับ: พอดี = เขียว / เล็กไป = ฟ้า→น้ำเงินเข้ม / ใหญ่ไป = ส้ม→แดงเข้ม (Phase 6: `batch_size_grade.py`, `batch_size_overlay.py`, `panel_batch.py`)
- [x] ไม่เขียนทับ `Object.color` ถาวร (ขัด invariant 5) → ใช้ GPU overlay ชั่วคราวใน viewport (Phase 6: `batch_size_overlay.py`)
- [x] Checklist ของผู้ใช้ 2 ข้อ (material ของ debris, mesh ทะลุ/non-manifold) แบบติ๊กถูกและบันทึกใน Scene (Phase 6: `panel_batch.py`)
- [x] Pre-game MAT: ใช้ Game MAT system ใหม่ (Phase 6: `fdt.batch_assign_pre_gamemat`)

### D. S1–S6
- [x] S1 Validate & Backup: บันทึก backup `.blend` แบบ copy (ไม่เซฟทับไฟล์ที่ Batch แล้ว) + รายงานผลตรวจ UV channel > 2, ชื่อ UVMap0/UVMap1, vertex color/color attributes เดิม (Phase 2)
- [x] S2 Rename: คงโหมด FDST เดิม + เพิ่มโหมด DST (Component dst หลายตัว แต่ละตัวมี 2 รายการ object แบบเลือกหลาย object ได้: `[Input]_dst_[NN]` และ `[Input]_dst_[NN]_dbr_[NN]`, ปุ่ม Assign และลบรายการ) (Phase 2)
- [x] S3 Fix Geometry: ล้าง unused material, apply transform + origin to center, merge by distance (default 0.001), triangulate, reset custom normal, smooth by angle + weighted normal, apply all modifiers (Phase 2)
- [x] S4 Generate Convex: internal convex builder (`SMART`/`LOD_CONVEX`) + Game MAT + Usage Layer preset + COM (`batch_convex.py`, Phase 3)
- [x] S5 Generate LOD: คงระบบเดิม ตัดเฉพาะ engine UV-QEM (Phase 3: `batch_lod.py`)
- [x] S6 Mesh Cleanup: หลัง LOD ทำ 3 อย่าง: remove duplicate materials, remove unused material slots, smooth by angle + weighted normal (Phase 3: `batch_cleanup.py`)

### E. Game MAT System (ใหม่)
- [x] ฐานข้อมูล game material: record `{material name, GUID, resource path}` เก็บเป็น JSON (Phase 1)
- [x] Scan / Update แบบกดเอง + auto update interval (Startup / 3h / 1d / Off) (Phase 1)
- [x] name pattern `[material name]_[GUID]` (Phase 1)
- [ ] ใช้ใน S4 (Generate Convex) ร่วมกับ Usage Layer preset และ Prep (Pre-game MAT) — S4 เสร็จ Phase 3; Prep UI Phase 6
- [x] S4 ใช้ convex builder ภายในเท่านั้น (ตัดการเรียก external collider maker ออกจาก S4 ตาม Q8) (Phase 3)
- [x] สร้าง/ผูก Blender material ชื่อ `[material name]_[GUID]`; ไม่กลืน exception (Phase 1 + ใช้ใน S4 Phase 3)

### F. S7 Bake MLOD (ใหม่)
- [x] เลือก object ที่มี LOD0 / LOD สุดท้ายตามชื่อ → สร้าง UV channel 3 → Smart UV Project (setting เดิม) → duplicate + join เป็น Source Bake (Phase 4: `batch_bake.py`)
- [x] Bake 2 texture (BaseColor + Roughness) → บันทึกที่ Output (ถ้าไม่มี path ต้อง error ชัดเจน) → รวมเป็น BCR (Phase 4: `batch_bake.py` + `batch_image.py`)
- [x] ลบ UV channel 3 ออกจากทุก object ยกเว้น Source Bake (คง UV0/UV1 เดิม) (Phase 4)
- [x] สร้าง Blender basic material (Principled BSDF + Image Node ต่อ BCR) แทนการ register material ภายนอก (Phase 4)
- [x] Re-Bake เหลือเฉพาะโหมด TEXTURE จาก Source Bake (Phase 4: `batch_bake.step_rebake_texture`)

### G. Export + Meta Inspector
- [x] ตรวจ `<Output>/<collection name>.xob.meta` เทียบชื่อไฟล์กับ collection (Phase 5: `batch_meta.py`)
- [x] แสดงสถานะ Tag (Simplygon / Export Scene Hierarchy) และปุ่ม Tag เฉพาะไฟล์ที่ยังขาด (Phase 5: `batch_meta.py`, `fdt.batch_meta_tag`; UI ใน Phase 6)
- [x] Export ผ่าน external exporter adapter (ไม่ผูก API ตรง) (Phase 5: `batch_export.py`)

### H. Batch Result หน้าต่างภายนอก
- [x] PySide6 external window (singleton แบบ `qt_bridge.py`) แสดงผลรวม/ราย step/ราย object/error details/คัดลอก error (Phase 7: `batch_result_window.py`)
- [x] เปิดอัตโนมัติเมื่อ Batch เสร็จหรือเกิด error (Phase 7: `batch.add_finished_callback(on_batch_finished)`)
- [x] ถ้าเปิด batch ใหม่ขณะหน้าต่างยังเปิด → refresh ข้อมูลในหน้าต่างเดิม (ไม่เปิดซ้ำ) (Phase 7: `show_batch_result` singleton)
- [x] Fallback เป็น N-Panel report ถ้า PySide6 ไม่พร้อม (Phase 6–7: `panel_batch.py` + `fdt.batch_open_results`)

## Module Plan (Tier A / Tier B)

- Tier A (reusable, เก็บใน addon ก่อน): `core/batch_common.py` (report model, name utilities), `core/batch_naming.py` (FDST/DST builders), `core/batch_size_grade.py` (size report + color ramp pure functions), `core/batch_image.py` (BCR merge), `core/batch_presets.py`
- Tier B (addon glue): `props_batch.py`, `core/batch.py`, `core/batch_steps.py`, `core/batch_bake.py`, `core/batch_gamemat.py`, `core/batch_export.py`, `ops/batch_ops.py`, `ui/panel_batch.py`, `ui/batch_result_window.py`
- UI integration: เพิ่มแท็บ Batch ใน `_TOOL_TABS` ของ `ui/panel_n.py` (ต้องมี icon/fallback icon)

## ลำดับการพัฒนา (Phases)

- [x] Phase 1: props + report model + preset store + Game MAT DB/scan service
  - `addon/props_batch.py` — Scene.fdt_batch + sub-groups ครบ + preset enum + progress fields
  - `addon/core/batch_common.py` — ObjectResult/StepResult/BatchState/BatchReport + store/load report + resolve_scope
  - `addon/core/batch_presets.py` — advanced preset JSON user-file (save/apply/delete + skip project fields)
  - `addon/core/batch_gamemat.py` — parse `.gamemat.meta`, scan → JSON DB, auto interval, material `[name]_[GUID]`
  - `tests/test_batch_phase1.py` — 10 tests ผ่านทั้งหมด (รวมใน `tests/run_tests.py` แล้ว)
  - หมายเหตุ: full suite มี 4 fail เดิมที่ไม่เกี่ยวข้อง (apple_bite UV/center, rebar tooltip/panel) — ไม่ได้แก้ในPhase นี้
- [x] Phase 2: orchestrator timer state machine + S1/S2/S3 (รวม DST)
  - `addon/core/batch_naming.py` — FDST builder/shorten/ready-skip + DST builders (`_dst_NN`, `_dst_NN_dbr_NN`, `_part_NN`)
  - `addon/core/batch_geometry.py` — object-mode/selection helper, transform apply, origin bounds center, unused material slot cleanup, bmesh merge/triangulate, custom-normal clear, smooth-by-angle, weighted normal, modifier stack bake
  - `addon/core/batch_steps.py` — S1 Validate & Backup (backup copy timestamped, UV/color warnings), S2 Rename (DEFAULT/FDST/DST two-phase rename + `fdt_batch_full_name`), S3 Fix Geometry
  - `addon/core/batch.py` — `StepDef`/`STEPS` registry (s01–s03), preflight (`input_name` ERROR / `bake_path` WARNING), `BatchRunner` (`start/tick/request_cancel/_finalize`, context snapshot restore, report store, finished callbacks), `run_sync`, `start_async`, timer `_timer_tick`
  - `addon/ops/batch_ops.py` — `fdt.batch_run`, `fdt.batch_cancel`, `fdt.batch_clear_report` + register wiring (`ops/__init__.py`, `__init__.py` `_RELOAD_ORDER`)
  - `BatchState` เพิ่ม `backup_path`, `color_attributes`; `BatchReport` เพิ่ม `preflight`
  - tests: `tests/test_batch_phase2.py` (7 tests: naming, S1/S2/S3) + `tests/test_batch_phase2_runner.py` (5 tests: runner state machine/cancel, step-major order, abort_on_error, preflight, ops) — 22/22 Batch PASS รวม Phase 1
- [x] Phase 3: S4 internal convex builder + S5 (ตัด UV-QEM) + S6 Mesh Cleanup
  - `addon/core/batch_naming.py` — เพิ่ม `get_base_name`, `is_collider_name`, `get_lod_index`, `lod_strip`, `COLLIDER_PREFIXES`
  - `addon/core/batch_geometry.py` — เพิ่ม `flat_shade`, `get_or_create_collection`, `unique_object_name`, `decimate_collapse_mesh` (COLLAPSE + triangulate-first)
  - `addon/core/batch_convex.py` — S4: internal convex hull (`SMART`/`LOD_CONVEX`, smart thickness/ratio), `UCX_` creation, `COM_` empty, Game MAT assignment ผ่าน `batch_gamemat` (ใช้ `fdt_pre_gamemat` override หรือ `gen_convex.gamemat`), self-contained Usage Layer preset (`usage` prop + acronym rename), missing Game MAT → WARNING, error ต่อ object → FAILED
  - `addon/core/batch_lod.py` — S5: `collect_lod0`, `lod_plan` face budget เดิม, `generate_lods` ด้วย built-in Decimate/COPY, collection `<base>_LODs`, smooth 30°, ไม่มี UV-QEM/external engine
  - `addon/core/batch_cleanup.py` — S6: `find_related_objects`, duplicate materials (`cleanup.fix_duplicated_materials` + `merge_duplicate_slots`), unused slots, smooth by angle + Weighted Normal (apply modifiers) ครอบ seed + LOD + collider
  - `addon/core/batch_registry.py` — ย้าย `StepDef`/`STEPS` (s01–s06)/`STEP_BY_ID`/`enabled_steps` + preflight (`PreflightCheck`, `preflight_checks`, `blocking_messages`, `bake_output_path`) ออกจาก `batch.py`; `batch.py` re-export เพื่อ backward-compat (414 บรรทัด)
  - `addon/core/batch_common.py` — เพิ่ม `PRE_GAMEMAT_PROP = "fdt_pre_gamemat"`
  - `addon/props_batch.py` — ปรับ description `lod.engine` เป็น internal Decimate
  - `addon/__init__.py` — `_RELOAD_ORDER` เพิ่ม `core.batch_convex`, `core.batch_lod`, `core.batch_cleanup`, `core.batch_registry`
  - tests: `tests/test_batch_phase3.py` (6 tests: naming helpers, S4 SMART+GameMAT+layer, S4 LOD_CONVEX+warning+COM+skip, lod_plan, S5 LOD/COPY/skip, S6 cleanup) + `tests/test_batch_phase3_runner.py` (4 tests: registry, step-major progress s04–s06, S4 empty-mesh failure, S5 no-LOD0 error) — Batch tests รวม Phase 1–3 **32/32 PASS**
  - ปรับ `tests/test_batch_phase2.py` reset helper และ `test_batch_phase2_runner.py` ให้ปิด s04–s06 สำหรับเทสต์ Phase 2
- [x] Phase 4: S7 Bake refactor (ไม่มี external material registration) + Re-Bake TEXTURE
  - `addon/core/batch_image.py` (Tier A candidate, 90 บรรทัด) — `merge_bcr_pixels`, `new_bake_image`, `save_image_tiff`, `merge_bcr_images`
  - `addon/core/batch_bake.py` (538 บรรทัด) — S7 `step_bake_mlod` + `step_rebake_texture` (Source Bake only), output path validation (`resolve_bake_output_dir`), UV3 Smart UV Project/remove, basic Principled BSDF + BCR material
  - `addon/core/batch_registry.py` — เพิ่ม `s07` (`S7  Bake MLOD`)
  - `addon/__init__.py` — `_RELOAD_ORDER` เพิ่ม `core.batch_image`, `core.batch_bake`
  - `tests/test_batch_phase4.py` (9 tests) + ลงทะเบียนใน `tests/run_tests.py` + isolate `bake_mlod.enabled = False` ใน Phase 2/3 runner tests
  - Verification: `py_compile` PASS, `audit_check.py --quick` 0 findings ในไฟล์ batch และ `test_batch_phase4.py` (`PASS`); headless Blender 5.2 tests รอรันบนเครื่องที่มี Blender (VM นี้ไม่มี `blender`/`numpy`)
- [x] Phase 5: Export adapter + Meta Inspector
  - `addon/core/batch_meta.py` (Tier A candidate, 199 บรรทัด) — `has_tag`, `inject_tag_text`, `inject_tag_file`, `inspect_meta_file`, `inspect_collections`, `tag_missing`
  - `addon/core/batch_export.py` (258 บรรทัด) — pluggable `register_exporter_adapter`/`unregister_exporter_adapter`/`get_exporter_adapter`, S8 `step_export`, S9 `step_meta_inspector` (auto-tag Simplygon เมื่อ S5 ผ่าน), `tag_collection_meta`
  - `addon/core/batch_registry.py` — เพิ่ม `s08` (`S8  Export`) และ `s09` (`S9  Meta Inspector`)
  - `addon/ops/batch_ops.py` — เพิ่ม `fdt.batch_meta_tag`
  - `addon/__init__.py` — `_RELOAD_ORDER` เพิ่ม `core.batch_meta`, `core.batch_export`
  - `tests/test_batch_phase5.py` (6 tests) + ลงทะเบียนใน `tests/run_tests.py` + isolate `export`/`meta_file` ใน Phase 2/3 runner tests
  - Verification: `py_compile` PASS, pure-Python `batch_meta` test PASS, `audit_check.py --quick` PASS (0/0/0) ทุกไฟล์ Phase 5; headless Blender 5.2 tests รอรันบนเครื่องที่มี Blender
- [x] Phase 6: N-Panel Batch tab + Prep (size inspector, checklist, pre-game MAT) + presets UI
  - `addon/core/batch_size_grade.py` (Tier A candidate, 102 บรรทัด) — `grade_size`, `build_size_report`, `summarize_grades`
  - `addon/ui/batch_size_overlay.py` (97 บรรทัด) — temporary GPU wireframe bbox overlay (`UNIFORM_COLOR`, ไม่แตะ `Object.color`)
  - `addon/ops/batch_ui_ops.py` (255 บรรทัด) — `batch_select_object`, `batch_toggle_size_overlay`, `batch_assign_pre_gamemat`, `batch_gamemat_scan`, `batch_preset_save`, `batch_preset_delete`, `batch_dst_add_component`, `batch_dst_remove_component`, `batch_dst_assign_objects`
  - `addon/ui/panel_batch.py` (312 บรรทัด) — declarative N-Panel Batch tab (Run/Cancel, Prep, Game MAT DB, Presets, S1–S9 + Meta Inspector tags, Results fallback)
  - Wiring: `addon/props.py` (`BATCH` enum index 7), `addon/ui/panel_n.py` (`_TOOL_TABS`, `set_active_tool`, dispatch), `addon/ops/__init__.py`, `addon/ui/__init__.py`, `addon/__init__.py`
  - `tests/test_batch_phase6.py` (4 tests) + ลงทะเบียนใน `tests/run_tests.py`
  - Verification: `py_compile` PASS, pure-Python `batch_size_grade` test PASS, `audit_check.py --quick` PASS (0/0/0) ทุกไฟล์ Phase 6; headless Blender 5.2 tests รอรันบนเครื่องที่มี Blender
- [x] Phase 7: PySide6 Batch Result window + refresh-in-place
  - `addon/ui/batch_result_window.py` (258 บรรทัด) — singleton PySide6 window, `extract_error_lines`, `format_report_summary`, `format_error_clipboard`, `show_batch_result`, `on_batch_finished`, `fdt.batch_open_results`
  - Wiring: `addon/ui/panel_batch.py` (ปุ่ม Open Results), `addon/ui/__init__.py` (register/unregister), `addon/__init__.py` (`_RELOAD_ORDER`)
  - `tests/test_batch_phase7.py` (3 tests) + ลงทะเบียนใน `tests/run_tests.py`
  - Verification: `py_compile` PASS, `audit_check.py --quick` PASS (0/0/0) ทุกไฟล์ Phase 7; headless Blender 5.2 tests รอรันบนเครื่องที่มี Blender
- [~] Phase 8: Tests (headless Blender), Audit (static/AST/IP/modularity), เอกสาร Obsidian
  - Static Audit (full mode): **31/31 Batch v3 files PASS (0 BLOCKER)**; แก้ `BLOCKER` 2 จุดใน `tests/test_batch_phase1.py` (line 211, 293) แล้วผ่าน 0/0/0
  - Noted `MAJOR`: `batch_steps.py:30` (`create_backup_copy` — false positive จากคำว่า `copy`), `batch_bake.py` (538 บรรทัด > 500 soft target, < 1000 hard limit)
  - Pure-Python checks: `batch_meta`, `batch_size_grade`, `batch_result_window` formatting → **PASS**
  - รอ `PENDING_USER_CHECK`: รัน `tests/run_tests.py` + ตรวจ UI/Overlay/PySide6 window ใน Blender 5.2 จริง ก่อนเข้า Stage 4 (Obsidian docs)

## ข้อสรุปจากการสัมภาษณ์ (LOCKED — Gate 1)

- Ecosystem Opt-in: รวมทั้ง 3 ข้อ (progress ต่อ step/object + Cancel, preset แยกไฟล์ผู้ใช้, fallback N-Panel)
- Q1: ทำงานแบบ step-major ทั้ง scope — ทุก object ในขอบเขต Batch ทำครบทีละ step
- Q2a: Game MAT DB สแกนจากโฟลเดอร์ `.gamemat.meta` ที่ผู้ใช้ตั้ง → เก็บ JSON (manual Scan/Update + auto interval Startup/3h/1d/Off)
- Q2b: Assign Game MAT = สร้าง/ผูก Blender material ชื่อ `[material name]_[GUID]`
- Q3a: Size Inspector ใช้ overlay สีชั่วคราวใน viewport ไม่แตะ `Object.color` ถาวร
- Q3b: เกณฑ์ขนาด default Min 0.05 m / Max 2.00 m แก้ได้ใน UI
- Q4: DST `dst_01, dst_02...` ตามลำดับ Component ที่เพิ่ม; `dbr_01...` ตามลำดับในรายการ
- Q4b: object ที่ไม่อยู่ในรายการ DST → ข้าม/คงชื่อเดิม
- Q5: Backup S1 = copy `<ชื่องาน>_backup_<timestamp>.blend` ข้างไฟล์ `.blend` เก็บทุกเวอร์ชัน
- Q6: แยก Bake path (S7) / Export path (S8) เหมือนระบบเดิม
- Q7: ยังไม่มี `gallery.config.json` → Tier A เก็บเป็นโมดูลใน addon ก่อน
- Q8: ตัดการเรียก external collider maker ออกจาก S4 ทั้งหมด → ใช้ convex builder ภายใน + สร้าง material ตาม Game MAT + Usage Layer preset แบบ self-contained

## คำถามเดิม (ตอบครบแล้ว — ดูข้อสรุปด้านบน)
