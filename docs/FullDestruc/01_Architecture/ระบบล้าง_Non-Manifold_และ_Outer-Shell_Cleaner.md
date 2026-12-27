---
title: ระบบล้าง Non-Manifold, Internal Faces และ Outer-Shell Cleaner (Rust Engine v2.2.1)
tags:
  - architecture
  - rust-engine
  - apple-bite
  - non-manifold
  - cleanup
updated: 2026-12-27
---

# ระบบล้าง Non-Manifold, Internal Faces และ Outer-Shell Cleaner (v2.2.1)

กลับไปที่ [[00_Home]] | [[Apple_Bite_v2]] | [[ระบบ_Rust_Engine_และ_GPU_Preview]] | [[ระบบปิดหน้าตัด_และ_ปิดผิวทะลุอัตโนมัติ]]

## ปัญหาที่ระบบนี้แก้ไข

เมื่อตัดโมเดลตึกที่มี **Non-Manifold Geometry** หรือ **Mesh หลายก้อนย่อยซ้อน/เสียบทะลุกันโดยไม่ได้แชร์ Vertex** (เช่น เสา/คิ้วเสียบเข้ากำแพง หรือ 2 กล่องวางชนกันโดยมี Shared Face) เดิมจะเกิดปัญหา 5 อย่าง:

1. **Internal / Hidden Faces ซ่อนอยู่ในก้อนเดียว:** ผนังส่วนที่จมอยู่ในอีกก้อน หรือ Shared Face ตรงรอยต่อยังคงเหลืออยู่ด้านในชิ้น Debris และตัวตึกหลัก
2. **Vertex ที่ทับกันด้วยตาเปล่าไม่ Merge:** `weld_vertices` เดิมเช็ก spatial hash แค่ 1 cell (มี bug ขอบ cell ทำให้จุดที่ห่างกันแค่ `1e-9` ตกคนละ cell แล้วไม่เชื่อมกัน) และใช้ `WELD_EPS = 1e-6` เล็กเกินไป
3. **หน้าตัดแหว่งเมื่อตัดผ่าน 2 ก้อนซ้อนกัน:** เส้นตัดจากผนังก้อนย่อยที่จมอยู่ด้านในส่ง `air_vote` / `hf < -0.12` เข้าไปในเนื้อตันของก้อนใหญ่ ทำให้ลบหน้าตัดบางส่วนทิ้ง
4. **ตัวตัดซ้อนกันหลายชั้น (Overlapping Cutters) เกิดแผ่นปลิ้น/รูแหว่ง:** ถ้าไม่ล้าง Source Mesh ก่อนตัด ตัวตัด #2 จะไปชนกับผนังจมภายในและหน้าตัดของตัวตัด #1
5. **เส้น Triangulation ส่วนเกิน, จุด Collinear บนขอบตรง และ Degenerate Needle/Sliver Face:** ทิ้งเส้นแบ่งสามเหลี่ยมบนหน้าเรียบ จุดค้างบนขอบ 90° และสามเหลี่ยมแบนบางพื้นที่เกือบศูนย์ (`altitude < 0.1 mm`)

---

## สถาปัตยกรรมและหลักการทำงาน

```mermaid
flowchart TD
    A["Vault Original Mesh (100% Untouched)"] --> B["Rust C-ABI v221: fdt_session_set_target_async_ex"]
    subgraph Rust ["Rust Background Worker Thread (ทำครั้งเดียวตอนโหลด Target — Live Preview ยัง 60-144 FPS)"]
        B --> C{"apply_clean_debris_shell &\npolys <= 50,000?"}
        C -- "Yes" --> D["shell_clean::clean_debris_shell()"]
        D --> D1["1. Pre-Weld (27-Neighbor Spatial Hash, eps = merge_distance)"]
        D1 --> D2["2. Self-Intersection Split (BVH + tri_tri_intersect + split_triangle)\nรักษา UV, Material, fdt_orig, Custom Split Normals 100%"]
        D2 --> D3["3. Outer-Shell Filter (Dual-Side Fast Winding Number)\nลบเฉพาะหน้าจม/shared (wn_pos > 0.35 && wn_neg > 0.75)\nใช้ poly_interior_point() เพื่อความปลอดภัยกับ Concave N-gon"]
        D3 --> D4["4. Final 27-Neighbor Weld + Precompute Edges"]
        C -- "No" --> E["ใช้ Base Mesh เดิมตรงๆ"]
    end
    D4 --> F["IslandTargetState (Live Preview & Multi-Cutter Boolean)\nboolean.rs ปกป้อง Location::Inside จาก air_vote ของผนังซ้อน"]
    E --> F
    F --> G["Apply: _postprocess_baked_mesh()"]
    G --> H["0. remove_doubles เชื่อมตะเข็บ island\n1. _remove_degenerate_sliver_faces (area < 1e-7 หรือ altitude < 0.1mm)\n2. _dissolve_cut_triangulation_in_bmesh (ยุบสามเหลี่ยม coplanar ทั้งหมด)\n3. Per-face collinear 2-way vertex dissolve (เก็บจุดเกินบนขอบมุม 90°)\n4. คืน sharp_edge, freestyle_edge, Custom Split Normals"]
```

---

## บทเรียนและสูตรคณิตศาสตร์สำคัญ (กันลืม)

### 1. Dual-Side Fast Winding Number สำหรับ Outer-Shell Filtering (`rust_engine/src/shell_clean.rs`)
ห้ามใช้ค่าเฉลี่ย `(wn_pos + wn_neg) / 2` เพราะตรง **หน้าตัดภายนอกที่ปิดทับ 2 ก้อนซ้อนกัน** ค่า `wn_pos ≈ 0.0` (อากาศ) แต่ `wn_neg ≈ 2.0` (ซ้อน 2 ก้อน) ค่าเฉลี่ยจะเป็น `1.0` แล้วเผลอลบหน้าตัดภายนอกทิ้ง!

เงื่อนไขที่ถูกต้องคือ **ลบเมื่อ BOTH `wn_pos > 0.35` AND `wn_neg > 0.75`** (ตรวจ 2 ระยะ `eps_probe` และ `0.25 * eps_probe`):

| ประเภทของ Face | `wn_pos` (`+n`) | `wn_neg` (`-n`) | ผลลัพธ์ |
| :--- | :---: | :---: | :--- |
| เปลือกนอกปกติ (1 ก้อน) | `0.0` | `1.0` | **เก็บไว้** |
| เปลือกนอกทับซ้อน 2 ก้อน | `0.0` | `2.0` | **เก็บไว้** |
| ผนังด้านในห้องกลวง (Hollow Room) | `0.0` | `1.0` | **เก็บไว้** |
| แผ่นบางชั้นเดียว (Open Sheet) | `<= 0.0` | `~0.5` | **เก็บไว้** |
| Shared Internal Partition (หน้าเดี่ยวแบ่ง 2 ก้อน) | `0.50` | `1.50` | **ลบทิ้ง** |
| หน้าจมภายในก้อนที่เสียบซ้อนกัน | `1.00` | `2.00` | **ลบทิ้ง** |

### 2. Concave N-gon Interior Point (`HybridMesh::poly_interior_point` ใน `mesh.rs`)
ห้ามใช้ `poly_centroid()` (ค่าเฉลี่ยจุดยอด) เป็นจุดสุ่มตรวจ Winding Number สำหรับ N-gon (`N >= 4`) เพราะหน้าเว้ารูปตัว L/C จะมีจุดศูนย์กลางเฉลี่ยตกอยู่นอกหน้า (เข้าไปในช่องเว้าหรือก้อนที่ยื่นออกมา) → ต้องใช้ **จุดกึ่งกลางของสามเหลี่ยมพื้นที่ใหญ่ที่สุดจาก `triangulate_poly()`** แทน

### 3. 27-Neighbor Spatial Hash Weld (`HybridMesh::weld_vertices_exact` ใน `mesh.rs`)
- เช็กครบทั้ง 27 ช่องข้างเคียง `(dx, dy, dz in -1..=1)` พร้อมเทียบระยะ Euclidean จริง (`dist_sq <= eps^2`) และยุบแบบ Union-Find แก้ปัญหาจุดห่างกัน `1e-9` ตกคนละขอบ cell
- ทำ Pre-weld ด้วย `merge_distance` เต็มจำนวน **ก่อน** Self-Intersection และ Winding Number เพื่อให้ 2 ก้อนที่ห่างกัน `< 1 mm` (ทับกันในตาเปล่า) เชื่อมติดกันก่อนแล้วลบหน้าซ้อนตรงกลางออกได้ทันที

### 4. การคง `UVMap0` (`CORNER FLOAT2`) ข้าม Rust Bridge (`addon/core/rust_bridge.py`)
`FDT_GN_CutFaceUV` เขียน `UVMap0` เป็น `CORNER FLOAT2` attribute ใน `mesh.attributes` ซึ่งบางกรณีไม่ได้อยู่ใน `mesh.uv_layers` — `_ordered_uv_sources()` จึงอ่านและคืนค่าทั้ง `mesh.uv_layers` และ `CORNER FLOAT2` attributes ทั้งหมด

### 5. Post-Process Clean Topology (`addon/core/apple_bite.py`)
- **Per-face 2-way Collinear Vertex Dissolve:** ตรวจความต่อเนื่องของ UV และ Custom Split Normal **ภายในแต่ละหน้าของตัวเอง** (เทียบกับ linear interpolation `va..vb`) แทนการเทียบข้ามหน้า ทำให้ลบจุดเกินบนขอบมุม 90°, UV Seam และขอบรอยตัดได้สะอาดโดยไม่เสีย UV/Shading
- **Degenerate Needle / Sliver Face Guard (`_remove_degenerate_sliver_faces`):** ลบทั้ง `area < 1e-7` และสามเหลี่ยมแบนบางที่ `altitude = 2 * area / max_edge < 0.0001 m` (0.1 mm) พร้อมเก็บ loose edges/verts ทั้งก่อนและหลัง dissolve

---

## ไฟล์ที่เกี่ยวข้องและชุดทดสอบ

- **Rust Engine v221:** `rust_engine/src/shell_clean.rs`, `rust_engine/src/mesh.rs`, `rust_engine/src/boolean.rs`, `rust_engine/src/lib.rs` → `addon/bin/fdt_bool_engine.dll`
- **Python Core & UI:** `addon/core/debris_clean.py`, `addon/core/rust_bridge.py`, `addon/core/apple_bite.py`, `addon/ops/apple_bite_ops.py` (`fdt.applebite_clean_debris_shell`), `addon/props.py` (`apply_clean_debris_shell`, `apply_debris_merge_distance`), `addon/ui/panel_n.py`, `addon/ui/qt_window.py`
- **Automated Tests:**
  - Rust `cargo test`: **14 / 14 PASS** (รวม 4 tests ใน `shell_clean.rs`)
  - Blender 5.2 `tests/test_debris_clean.py`: **7 / 7 PASS** (overlapping cubes, touching cubes 0.5mm gap, stepped overlap cut cap, 2 overlapping cutters on overlapping source, `Clean Debris -> Apple Bite` concave N-gons, degenerate needle sliver removal)
