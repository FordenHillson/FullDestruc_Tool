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

---

## 7. อัปเกรด Web-Quality Rendering & Batch Stitch 1:1 Fidelity (`feat/gpu-ui-web-quality`)

> [!NOTE]
> บันทึกการปรับปรุงบน branch `feat/gpu-ui-web-quality` เพื่อแก้ปัญหาความชัดเจนของ UI POC ในหน้า Batch และปัญหาไอคอนขอบแตกเมื่อซูม โดยคงสถาปัตยกรรม native GPU N-Panel เดิม (ไม่ต้องใช้ WebView/Chromium)

### 7.1 ยกระดับ Renderer ให้คมระดับ Web (Option 1: TrueType Fonts + Material Symbols + SDF Fallback)
- **BLF Font Manager (`addon/ui/gpu_ui/fonts.py`)** + ชุดฟอนต์ใน `addon/resources/fonts/`:
  - โหลด `Inter-Regular.ttf` (400), `Inter-Medium.ttf` (500), `Inter-SemiBold.ttf` (600), `Inter-Bold.ttf` (700) และ `SourceCodePro-Medium.ttf` (`style="mono"` สำหรับตัวเลข, path, GUID, ชื่อ object) ผ่าน `blf.load()` พร้อม `unload_fonts()` ตอน `unregister()`
  - โหลด `MaterialSymbolsOutlined.ttf` และ map 44 Unicode codepoints ตรงกับ Stitch Project `5444072172022059116` เพื่อวาดไอคอนผ่าน FreeType (`blf`) ที่คมกริบทุกขนาด
- **SDF Anti-Aliased Capsule Fallback (`addon/ui/gpu_ui/icons_vec.py`)**:
  - เปลี่ยนจาก `UNIFORM_COLOR` โหมด `"LINES"` (ที่ไม่มี AA และขอบแตก) เป็น Custom SDF Capsule Shader (`sdSegment`) โหมด `"TRIS"` 1 draw call พร้อม batch cache สำหรับ spinner และกรณี fallback หากไฟล์ฟอนต์ไม่อยู่
- **Scissor Scroll Clipping (`addon/ui/gpu_ui/host.py`)**:
  - เพิ่ม `gpu.state.scissor_test_set(True)` ครอบพื้นที่ `_panel_bounds` ป้องกันเนื้อหาล้นออกนอกกรอบตอน scroll
- **Pixel-Accurate Text Truncation (`addon/ui/gpu_ui/widgets.py`)**:
  - เพิ่ม `_fit_text()` วัดความกว้างจริงด้วย `blf.dimensions()` เพื่อตัดข้อความด้วย `…` พอดีกับ `max_w` แทนการตัดด้วยจำนวนตัวอักษรตายตัว และเพิ่ม `checkbox_row()`, `variant="panel"`, `variant="danger_outline"`, `icon_right`, และ `dot_key` บน `segmented()`

### 7.2 การปรับรายละเอียดหน้า Batch ให้ตรง Stitch 1:1 (`gpu_batch_view.py`, `panel_gpu_demo.py`)
- **Hierarchy & Dividers:** ปรับหัวข้อ Tool Header เป็น `title_1` (18px) เพิ่มเส้นคั่น `border_default` (`#383E4A`) ใต้ Header, ใต้ Sticky Run Header, ระหว่าง Tool Rail กับเนื้อหา และกรอบนอก N-Panel
- **04 Batch — Pipeline (S1–S9):**
  - แยก Collapsed card (พื้น `bg_card` เรียบ) กับ Expanded card (มีขอบ `border_default` + เส้นคั่นภายในระหว่างหัวข้อกับคอนโทรล)
  - ปรับ Switch OFF ให้มีขอบ `border_default`, ปรับ Dropdown (`Mode`, `Resolution`) เป็นทรง `panel` มีลูกศร `dropdown`, กล่อง Game MAT (S4) กดเปิด modal ได้ทั้งกล่อง, และกล่อง Export Path (S8) รวมไอคอนโฟลเดอร์ด้านขวา
  - Sub-Tabs จัดไอคอน+ข้อความกึ่งกลางและวาง warning dot ชิด `Prep & DB`
- **04b Batch — Prep & DB:** แยกเป็น 3 การ์ดชัดเจน (`Prep`, `Game MAT DB`, `Advanced Presets`), ใช้ Checkbox สำหรับรายการเช็กลิสต์, แสดง Pre-game MAT เป็น sub-card (Swatch + Name + GUID + ปุ่ม `Assign` + Folder), จุดสี `S / Ideal / L` ใต้แถบสัดส่วน และ `Auto Update` แบบ dropdown
- **04c Batch — Results:** แยก KPI Bar (`OK`, `Warn`, `Fail`) เป็น 3 pill พร้อมไอคอน, การ์ดรายการออบเจกต์แบบ 2 บรรทัดพร้อมปุ่ม `my_location` และปุ่ม `Open Results` / `Hold to Clear` ด้านล่าง
- **04d Batch — Running Progress:** Progress bar 8px, ปุ่ม `Cancel Batch` แบบ `danger_outline`, และการ์ดขั้นที่กำลังรันเป็น `accent_soft` + `border_focus`

### 7.3 ผลทดสอบยืนยัน (Blender 5.2.2 LTS)
- `tests/test_gpu_ui.py`: ผ่าน **4/4** tests (`0.143s`)
- ตรวจโหลดฟอนต์ผ่าน **6/6** ไฟล์, ตรวจสอบ Material Symbols ผ่านครบ **44/44** glyphs (`Batch Pipeline` ใช้ font glyphs ครบ `35/35` และ `fallback_vec=0`)
- **ข้อสังเกตก่อน Merge เข้า `main`:** `MaterialSymbolsOutlined.ttf` ตัวเต็มมีขนาด ~10.7 MB สามารถ subset ให้เหลือเฉพาะ 46 glyphs ที่ใช้ (~30 KB) ได้หากต้องการลดขนาดแพ็กเกจ Extension

---

## 8. Batch Micro-Interactions, Native Interaction Behavior & Settings Menu (`v0.2.2`)

> [!NOTE]
> ออกแบบสเปกบน Stitch Project `5444072172022059116` ครบทั้ง 4 บอร์ด (`04f Batch — Micro-Interactions Spec`, `04g Batch — Interaction Behavior Spec`, `05a Settings Menu — Wireframe`, `05b Settings Menu — High-Fi UI & Micro-Interactions`) ก่อนลงมือเขียนโค้ดและปล่อย Release `v0.2.2`

### 8.1 Batch UI Micro-Interactions (8 จุด — On-Demand 60fps · 0% Idle CPU)
- **Animation & Pulse Engine (`addon/ui/gpu_ui/host.py`):** รองรับความเร็วแยกตาม key (`_anim_speeds`) และ one-shot quadratic ease-out decay pulses (`trigger_pulse()`), หยุด `bpy.app.timers` อัตโนมัติเมื่อ settle
- **8 Micro-Interactions (`widgets.py`, `gpu_batch_view.py`):**
  1. **Sliding Segmented Indicator** (`Scope Bar` & `Pipeline / Prep & DB / Results` tabs, `~140ms`)
  2. **Smooth Accordion Expand & Card Hover** (การ์ด S1–S9 ขยายความสูง `~180ms` พร้อม fade outline/divider คง 1 draw call)
  3. **Tactile Button Hover & Press Detent** (`~100ms` color cross-fade + `0.8px` inward press inset)
  4. **Mechanical Switch Mid-Travel Squish** (`+2.5px` horizontal pill squish + hover ring)
  5. **Checkbox Scale-Pop & Number Stepper Sage Flash** (`180ms` border pulse เมื่อคลิก `-`/`+`)
  6. **Preflight `Fix →` Arrow Nudge & Target Card Focus Pulse** (`+3px` hover nudge + `450ms` Sage border pulse บนการ์ด S2/S8)
  7. **Hold-to-Confirm Leading Edge & Smooth Rewind** (`120ms` rewind เมื่อปล่อยก่อนครบ + quick-tap pill hint `1.4s`)
  8. **Running Progress Shimmer & Active Step Breathing Border** (sheen ไหลผ่าน 8px bar + breathing `border_focus` + check fade-in)

### 8.2 Native Interaction Behavior (Zero Blender Popups)
- **Two-Layer Batched Overlay (`host.py`, `widgets.py`):** แยก Layer 2 (`overlay_renderer` + `_overlay_hits`) สำหรับ Floating Popover, Hold Hint Pill, และ Scrollbar Thumb พร้อม priority hit-testing และ dismiss เมื่อคลิกนอกกรอบ/`ESC`
- **Floating Dropdown Menu (`ui.dropdown`):** ใช้แทนการ cycle ค่าในทั้ง 4 จุด (`S4 Mode`, `S7 Resolution` 256–4096 px, `Auto Update`, `Advanced Presets`)
- **Direct Inline Text Input (`ui.text_input`):** พิมพ์ตรงในช่อง `S2 Input Name` และ `New Preset Name` พร้อม blinking caret, `Ctrl+A`/`Ctrl+C`/`Ctrl+V`, `Enter`/`ESC` โดยดักจับคีย์บอร์ดใน router ไม่ให้หลุดไปโดน Viewport shortcuts
- **Inline Number Edit + Drag Scrub (`ui.number_box`):** รองรับ `-`/`+`, ลากซ้าย-ขวา (`>= 4px`, `Shift` = fine 0.1×), และคลิกเดียวเพื่อพิมพ์เลขตรงๆ (`LOD` 1–4, `Stop` 10–5000, `Min`, `Max`)
- **Overlay Scrollbar Thumb:** แถบเลื่อนบาง `4px` มุมขวาเมื่อเนื้อหายาวเกินจอ รองรับทั้ง wheel fade-in และคลิกลากโดยตรง

### 8.3 Top-Right Settings Menu (Option A — Floating Popover)
- แทนที่ปุ่ม debug `1.15ms` / `Lime` มุมขวาบนของ `panel_gpu_demo.py` ด้วยปุ่ม **`[⚙]` (`hdr:settings`)** ที่กาง Floating Popover (`224px`) บน Layer 2 Overlay:
  - **Theme (`Dark | Light`):** เพิ่ม Editorial Low-Glare Light Palette ใน `theme.py` + ไอคอน `dark_mode`/`light_mode` ใน `fonts.py`
  - **UI Scale (`85% | 100% | 115% | 125%` + `Reset`):** ปรับขนาด UI จริงผ่าน `eff_scale = ui_scale * user_scale` พร้อม `Reset` เมื่อ `!= 100%`
  - **Version Strip Footer:** แถบป้าย `v0.2.2` (อ่านจาก `addon/blender_manifest.toml`) คู่กับวันที่ของเวอร์ชัน (`2026-12-27`)

### 8.4 ผลทดสอบยืนยัน (`v0.2.2` บน Blender 5.2.2 LTS)
- `tests/test_gpu_ui.py`: ผ่าน **7/7** tests (`0.391s`) ครอบคลุม micro-interactions, exhaustive click audit (> 50 widgets), floating dropdowns, direct inline typing, number drag scrub/clamping, และ Settings Popover (Dark/Light + Scale + Version Strip)
- แก้ bug ที่พบระหว่างเทส: Scope Bar enum (`ACTIVE_COLLECTION`), `S7 Resolution` (`IntProperty`), และ `S5 LOD` clamp (`1–4`)



