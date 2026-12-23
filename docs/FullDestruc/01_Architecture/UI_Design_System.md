# FullDestruc_Tool — N-Panel UI Design System (Design-First Spec)

> [!IMPORTANT]
> เอกสารนี้คือ **Single Source of Truth** สำหรับการออกแบบ Custom GPU N-Panel UI ของ `FullDestruc_Tool` (Blender 5.2+)
> ทุกค่าสี, ระยะห่าง, มุมโค้ง และ Typography ถูกซิงก์ตรงกันระหว่าง **Figma ↔ `design_tokens.json` ↔ `preview.html` ↔ Python `gpu_ui`** เพื่อไม่ให้มีการเดาพิกเซลขณะเขียนโค้ด

---

## 1. แหล่งอ้างอิงหลัก (Source Links)

| แหล่งข้อมูล | ตำแหน่ง | หน้าที่ |
| :--- | :--- | :--- |
| **Figma Design System** | [FullDestruc_Tool — N-Panel Design System](https://www.figma.com/design/0x4UYghRJ2iOUXp0B3vxVu) | ออกแบบ Visual, ปรับสี/Layout/Component และรีวิวภาพก่อนเขียนโค้ด |
| **Google Stitch Project** | [N-Panel Design System Redesign](https://stitch.google.com/projects/5444072172022059116) | `DESIGN.md` + 5 หน้าจอ Batch Pipeline (Icon-First + Poka-Yoke Audited) |
| **Design Tokens (JSON)** | `docs/ui_spec/design_tokens.json` | ไฟล์กลาง (v1.1.0) ที่ **Python `gpu_ui`** โหลดไปใช้วาดจริงใน Blender |
| **Interactive HTML Preview** | `docs/ui_spec/preview.html` | เปิดในเบราว์เซอร์เพื่อทดลองคลิก, ลาก Slider, Hold-to-Confirm และสลับธีม Sage/Lime แบบ Offline |

---

## 2. โครงสร้างหน้าใน Figma (`0x4UYghRJ2iOUXp0B3vxVu`)

1. **`01 — Foundations & Tokens`** (`node 1:70`, `320×596`) — Typography Ramp (7 ระดับ), Color Swatches (10 สีหลัก), Spacing & Radii Tokens
2. **`02 — Controls Showcase (320px)`** (`node 1:122`, `320×812`) — Button Variants (Primary/Secondary/Soft/Outline/Ghost/Danger/Success), Hero Pill, Direct Blender Operators (`Cube`/`Sphere`/`Light`/`Camera`), Hold-to-Confirm, Pills & Chips, Status Badges, iOS Toggle Switch, Slider, Segmented Control, Input Fields (Default/Focused)
3. **`03 — FullDestruc N-Panel (320px)`** — แสดง 4 หน้าจอเรียงคู่กันพร้อม **Left Tool Rail ครบทั้ง 8 เครื่องมือ** (`AB` Apple Bite · `FR` Fracture · `DM` Damage · `BK` Brick · `RB` Rebar · `NM` Naming · `CL` Cleanup · `BT` Batch):
   - `01 Apple Bite` (`node 5:2`, `320×345`)
   - `02 Concrete Damage` (`node 5:55`, `320×375`)
   - `03 Rebar` (`node 5:117`, `320×345`)
   - `04 Batch Pipeline` (`node 5:173`, `320×345`)

---

## 3. Design Tokens Summary (ซิงก์กับ Figma Variables)

### 3.1 Colors (Dark Mode)
| Token | Hex | การใช้งาน |
| :--- | :--- | :--- |
| `color/bg/panel` | `#121316` | พื้นหลังหลักของ N-Panel |
| `color/bg/card` | `#181A1F` | การ์ดกลุ่มเครื่องมือ (Section Card) |
| `color/bg/elevated` | `#1F2228` | กล่องย่อย, ช่อง Input, แถบ Segmented |
| `color/bg/control` | `#262A32` | ปุ่ม Secondary, พื้นหลัง Switch OFF, Slider Track |
| `color/border/subtle` | `#262A32` | เส้นขอบการ์ดและ Input ปกติ |
| `color/border/default` | `#383E4A` | เส้นขอบปุ่ม Outline และ Swatch |
| `color/border/focus` | `#9CC29B` | เส้นขอบ Input ตอนโฟกัส / Chip ที่เลือก |
| `color/accent/primary` | `#9CC29B` | Accent หลัก (Sage) — ปุ่ม Primary, Hero, Switch ON, Slider Fill |
| `color/accent/vivid` | `#B6FF1A` | Accent ทางเลือก (Lime) — สำหรับโหมด High-Contrast |
| `color/text/primary` | `#F2F4F8` | ข้อความหลัก |
| `color/text/secondary` | `#B5BCC9` | ข้อความรอง |
| `color/text/muted` | `#8D95A5` | Caption, Placeholder, คำอธิบายย่อย |
| `color/status/danger` | `#E56B6F` / `#361E22` | ปุ่มลบ, Hold-to-Confirm, สถานะ Failed |
| `color/status/success` | `#52C48A` / `#1B3126` | สถานะ Live / สำเร็จ |
| `color/status/warning` | `#E5A94C` / `#352A1A` | สถานะ Pending / Stale |
| `color/status/info` | `#5EA2F5` / `#1C2A3D` | สถานะ Baked / Beta |

### 3.2 Typography (`Inter`)
| Style | Size | Line Height | Weight |
| :--- | :---: | :---: | :---: |
| `FDT/Large Title` | 24 px | 30 px | Bold (700) |
| `FDT/Title 1` | 18 px | 24 px | Bold (700) |
| `FDT/Title 2` | 15 px | 20 px | Semi Bold (600) |
| `FDT/Headline` | 13 px | 18 px | Semi Bold (600) |
| `FDT/Body` | 12 px | 17 px | Regular (400) |
| `FDT/Subhead` | 11 px | 15 px | Medium (500) |
| `FDT/Caption` | 10 px | 14 px | Regular (400) |

### 3.3 Spacing & Radii
- **Spacing:** `xs=4`, `sm=8`, `md=12`, `lg=16` px
- **Radii:** `sm=6`, `md=8`, `lg=12`, `pill=999` px
- **Target N-Panel Width:** `320 px` (`min 260 px`, คูณ `bpy.context.preferences.system.ui_scale` อัตโนมัติสำหรับ HiDPI)

---

## 4. สถาปัตยกรรม Performance Guardrails (Blender 5.2+)

เพื่อให้ Custom GPU N-Panel ไม่กระทบ FPS ของ 3D Viewport:
1. **Dirty-Only Region Redraw:** ใช้ `ui_region.tag_redraw()` เฉพาะตอน state เปลี่ยนจริง ห้ามเรียก `context.area.tag_redraw()` ใน `MOUSEMOVE`
2. **Batched SDF Shaders + Cached Layout:** Compile SDF shader (`gpu.types.GPUShaderCreateInfo`) ครั้งเดียวและรวม Quads ลง Batch เดียว
3. **On-Demand Timer Only:** เปิด timer เฉพาะช่วงกดค้าง (`Hold-to-confirm`) หรือ animation สั้น ๆ แล้วปิดทันทีเมื่อจบ

---

## 5. ขั้นตอนการแก้ไขและซิงก์ (Edit & Sync Workflow)

1. ปรับแก้สี / Typography / Layout ใน **Figma** (`https://www.figma.com/design/0x4UYghRJ2iOUXp0B3vxVu`)
2. อัปเดตค่าตรงกันลง `docs/ui_spec/design_tokens.json` (หรือสั่ง Antigravity ดึงจาก Figma มาอัปเดตให้)
3. เปิด `docs/ui_spec/preview.html` เพื่อเช็ก Interactive behavior
4. โค้ด `addon/ui/gpu_ui/theme.py` จะโหลดค่าจาก `design_tokens.json` อัตโนมัติเมื่อเปิด Blender 5.2

---

## 6. ผลตรวจรับจริงบน Blender 5.2.2 LTS (Verified POC Architecture)

> [!TIP]
> ทดสอบจริงใน Blender 5.2.2 LTS GUI แล้ว (**0.24–0.28 ms/draw** — ไม่กระทบ FPS ของ 3D Viewport)

### โครงสร้างโมดูลที่สร้างจริง
- **Tier A — Reusable GPU UI Core (`addon/ui/gpu_ui/`):**
  - `theme.py` — โหลด Design Tokens จาก `docs/ui_spec/design_tokens.json` (รองรับสลับธีม Sage / Lime + `linearize_tokens()` แปลง sRGB → Linear RGB สำหรับ `'WINDOW'` framebuffer)
  - `shader.py` — Single-Batch SDF Rounded Rect / Border / Pill Shader ผ่าน `gpu.types.GPUShaderCreateInfo` (รองรับ `prepend=True` สำหรับ auto-height backdrop)
  - `icons_vec.py` — Single-Batch 2D Vector Line Icon Renderer + `add_spinner` (270° rotating arc)
  - `widgets.py` — `UIBuilder`, `button` (icon/align/ghost), `hold_button`, `switch_row` (120ms ease-out), `slider`, `number_box`, `segmented`, `progress_bar`, `stacked_bar`, `blf` text batch
  - `host.py` — `GPUNPanelHost` (`SpaceView3D.draw_handler_add(..., 'UI', 'POST_PIXEL')`), `UIAnimator` (60fps on-demand), และ `FDT_OT_gpu_ui_router`
- **Tier B — Batch GPU UI & Custom Modal:**
  - `addon/ui/panel_gpu_demo.py` — แท็บแยก **`FDT UI POC`** ไม่กระทบ `panel_n.py` เดิม พร้อม Left Tool Rail 8 เครื่องมือ (Vector Icons) และ native invisible spacer ครอบความสูงเต็มเพื่อให้ลากขยายขอบซ้ายได้ทุกจุดในโหมด `Region Overlap`
  - `addon/ui/gpu_batch_view.py` — 4 หน้าจอ Batch ตรง Stitch 1:1: Sticky Run Header (3-icon Scope + Smart clickable Preflight `Fix ->` + Guarded `Run Batch`), Sub-Tabs (`Pipeline` / `Prep` / `Results`), Step Cards `S1–S9` พร้อม inline controls ครบทุกค่า, และ Running Progress พร้อม Spinner + Smooth Progress Bar
  - `addon/ui/gpu_gamemat_modal.py` — Custom GPU SDF Game MAT Picker Modal (`fdt.gpu_gamemat_modal`) วาดบน `'WINDOW'` ด้วย Linearized Tokens, ค้นหาสดผ่านคีย์บอร์ด, คลิกโฟกัสช่องค้นหาได้ + เคอร์เซอร์ `|` กระพริบ (`0.5s` timer) + เมาส์ `TEXT` (I-Beam) + ปุ่มล้างข้อความ `×` + `↑`/`↓` เลื่อนรายการ + Category Chips + Auto-Reopen หลังเลือกโฟลเดอร์ DB
  - `addon/ops/batch_gamemat_picker.py` — Native fallback picker (`Browse DB` ใน `panel_batch.py`), Folder Picker (`GAMEMAT` / `EXPORT` / `BAKE`), Inline Text/Number Editors
- **Tier C — Zero-Block S7 Bake MLOD Architecture:**
  - `addon/core/batch_bake.py` (`AsyncBakeSession`) + `addon/core/batch_bake_worker.py` — ย้าย UV Unwrap + Cycles Bake + TIFF Save + BCR Merge ออกไปรันใน Headless Blender Subprocess (`--factory-startup --background`) โดยส่งเฉพาะ Target Meshes ผ่าน `bpy.data.libraries.write` (~2ms) และซิงก์พิกัด UV กลับผ่าน NumPy `.npy` (`foreach_set`, <2ms) ทำให้ Main Thread ลื่น 60fps และกด `Cancel Batch` หยุด Worker ได้ทันที

```mermaid
flowchart LR
  A["BatchRunner.tick (Main Thread)"] --> B["PREPARE: Highlight S7 + Spin"]
  B --> C["SPAWN: libraries.write (~2ms)"]
  C --> D["Subprocess: blender --factory-startup --background"]
  D --> E["batch_bake_worker.py: UV Unwrap + Cycles Bake + BCR"]
  E --> F["POLL: Load .npy UV + BCR.tif + Assign Material"]
```

### กติกาความเสถียรที่ยืนยันแล้วจากการทดสอบจริง
1. **ไม่บังแถบแท็บ Addon ด้านขวา:** เว้นระยะขวา `26.0 * ui_scale` px สำหรับแถบแท็บแนวตั้งของ Blender
2. **ลากขยายขอบซ้ายได้ตลอดความสูง:** เว้นขอบซ้าย `10.0 * ui_scale` px ส่ง `PASS_THROUGH` + วาง native invisible spacer สูงเท่า `_content_h`
3. **สีตรง 1:1 ระหว่าง `'UI'` และ `'WINDOW'`:** แปลง sRGB → Linear RGB ผ่าน `linearize_tokens()` ทุกครั้งที่วาดบน `'WINDOW'` region
4. **Auto-Fit ความสูงตามเนื้อหาจริง & ไม่บล็อก Reload Scripts:** `FDT_OT_gpu_ui_router` จะ auto-exit (`FINISHED`) ทันทีเมื่อเปลี่ยนแท็บ, ปิด N-Panel, กด `F3`, หรือเลื่อนเมาส์ออกจาก 3D Viewport
5. **Zero-Block S7 Bake:** `AsyncBakeSession` ไม่บล็อก Main Thread และยกเลิกได้ทันทีเมื่อกด `Cancel Batch`
6. **Automated Tests:** `tests/test_gpu_ui.py` ผ่าน **4/4** บน Blender 5.2.2 LTS (`0.138s`), E2E Subprocess Bake Test ผ่าน (`53` non-blocking polls), และ `audit_check.py` ผ่าน `0 BLOCKER` ทุกโมดูล

