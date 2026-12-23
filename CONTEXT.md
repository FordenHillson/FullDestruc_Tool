# FullDestruc_Tool — Context & Glossary

This file is the shared vocabulary for Apple Bite cutting and Concrete Rebar workflows.

## Glossary

| Term | Meaning | Stored / shown |
| --- | --- | --- |
| **Cutter Name** | Free-form user-facing name on each Apple Bite cutter (default `Cut_01`, `Cut_02`, …; `+ Mesh` keeps its existing name). Used verbatim as the baked piece name on Apply for 1 target, or `<orig>_<cutter_name>` for multi-target sessions. | `Object.name`, `fdt_cutter_label`, `session.cutters[].label` |
| **Cutter ID (`cid`)** | Stable per-cutter identity (`c_<8hex>`). Never changes on rename, so Outliner `F2` renames never detach a cutter from its session. | `fdt_cutter_id`, `session.cutters[].cid` |
| **Active Brush Color** | Painting-style Scene RGBA color applied to newly created cutters. Clicking an existing cutter does not overwrite it; explicitly picking a color sets Active Brush Color and paints all selected cutters. | `Scene.fdt_settings.active_cutter_color` |
| **Cutter Color** | Per-cutter RGBA color driving cutter wireframe, Cut Grid overlay, Hole+Wire preview, Gear Gizmo highlight, and baked Final piece `Object.color`. | `fdt_cutter_color`, `session.cutters[].color`, `Object.color` |
| **Cut Grid** | Tri-planar world-space colored grid projected onto cut areas in the cutter's color. | `show_zone_grid` (UI: "Cut Grid"), `zone_grid_size` |
| **Rebar Generator** | One set of demolition-style rebars. Its identity is a stable `sid`, never its Outliner name. | `fdt_rebar_registry_json` (Scene), `fdt_rebar_id` (Object) |
| **Rebar Label** | User-editable cosmetic Outliner label, e.g. `ID-A_VIS-!B#A`. Renaming it detaches nothing. | `Object.name` / registry `label` |
| **Rebar Tag** | Per-host integer group marking which faces belong to a generator. | `fdt_rebar_group` (INT face attribute on host mesh) |
| **Rebar Buffer** | Scene-level live parameter buffer shown in mm in the N-Panel; generators store metres. | `Scene.fdt_rebar_settings` |
| **Rebar Bake** | Deliberate commit step: freezes params, tags the generator baked and moves it to its collection. No auto-bake timer exists. | `fdt.rebar_bake` |
| **Concrete Debris** | Optional Red Panda-style concrete chunks clinging to the exposed bars. Lives inside the same generator mesh, never a separate object. | `enable_debris` + `debris_*` in `Scene.fdt_rebar_settings` |
| **Bend Spec** | The per-bar random shape of the exposed rebar: dominant bend direction, lateral wobble direction, amplitude (Bend Amount), wavelength (Bend Scale), three wave phases, two wave scales and the signed tip twist. Drawn from the bar's seeded RNG, so a fixed seed reproduces every bar's shape exactly. | `rebar_spline.BendSpec` (in memory; frozen into geometry at Bake) |
| **Bend Scale** | Wavelength of the bend wave in metres; the spacing of the bend rhythm along the bar. UI is “Bend Scale (mm)”, 50–1000, default 200. | `bend_scale` (m, generator params) / `bend_scale_mm` (Scene buffer) |
| **Twist** | Signed axial rotation at the bar tip in radians, ramped linearly from 0 at the concrete surface. Has no slider of its own: `twist_limit = min(π, bend_amount / 0.32 · π)`, drawn per bar from the seeded RNG. | 3rd element of the spline tuple `(points, subdivisions, twist)`; frame rotation at bake |
| **Damage ID (`did`)** | Stable identity (`d_<8hex>`) linking a concrete mesh, its protected original backup, and its Stamp helpers to `fdt_damage_registry_json`. | `Object.fdt_damage_id`, `Scene.fdt_damage_registry_json` |
| **Concrete Fracture Engine** | Direct BMesh Noise-Driven Edge/Corner Bevel Fracture + Voronoi Surface Peel & Crack Strips (`apply_direct_concrete_damage`, zero round-blob booleans). | `addon/core/damage_concrete.py` |
| **Damage Target Material** | Optional material filter restricting fracture/peel exclusively to concrete faces while leaving non-concrete parts (metal frames, wood) untouched. | `Scene.fdt_damage.target_material` |
| **Damage Stamp** | Movable/rotatable/scalable wireframe fracture volume (`CRATER`, `CHIP`, `CRACK`) placed via Click-to-Stamp and subtracted after procedural batches. | `_FDT_Damage_Stamps`, `fdt_damage_stamp_id` |
| **Damage Backup Vault** | Protected hidden collection holding untouched original concrete meshes during live damage editing (and after Bake if `Keep Original Backup` is enabled). | `FDT_Vault_Damage_Backup` (`zone_shield`) |

## Invariants

1. **No Zone Registry.** Cutters own their own free-form name and RGBA color directly. The tool never forces `_FDST_ID-` prefixes or A–Z restrictions.
2. **Cutter identity is `cid`.** Renaming a cutter via UI or Outliner `F2` keeps its session entry, working pieces, and GPU preview attached via `fdt_cutter_id`.
3. **Zero `.001` collision on Apply / Re-edit / Pause.** Before baking, cutters are parked in `_FDT_History` as `_FDT_Cutter_<cid>` while preserving their user name in `label`, freeing exact names for Final pieces. Re-edit stashes Final piece names and restores cutter names; Pause without Apply reverses the swap cleanly.
4. **Multi-target naming rule.** Single-target Apply uses the cutter name verbatim; multi-target Apply uses `<orig>_<cutter_name>` (clamped to 63 chars). Main cut mesh uses `<orig>_Cut`.
5. **Painting color model.** New cutters inherit `active_cutter_color`. Selecting an existing cutter displays its color without changing `active_cutter_color`; explicitly picking a color updates `active_cutter_color` and paints all selected cutters. Baked Final pieces inherit `Object.color` from their cutter.
6. **Piece Only filters by selected cutters.** In `PIECES` view mode, only pieces belonging to the currently selected cutter(s) are shown (or all pieces when no cutter is selected).
7. **Legacy `.blend` fallback.** Old sessions storing a legacy `zone` letter without `color`/`cid` automatically map to a fallback palette color and generate a `cid` on load.
8. **Vault protection.** `addon/core/zone_shield.py` guards `FDT_Vault_*` backups from visibility/cutting tools.
9. **Rebar identity is `sid`.** The Outliner label is cosmetic; lookups, edits, deletes and stale-marking use `sid` plus `fdt_rebar_id`.
10. **Rebar faces are a tagged set.** Generation uses `selected faces ∩ faces whose material matches Target Material`, falling back to all matching faces when nothing is selected. The face-tag attribute is the authority, not polygon indices.
11. **Rebar commits only on Bake.** Property changes only schedule a debounced live preview (GPU lines during a fast drag); no timer ever bakes.
12. **Rebar stale is manual.** An Apple Bite re-cut marks affected generators `stale` only; the user must press Re-apply then Bake. Nothing auto-heals them.
13. **Rebar defaults mirror Red Panda.** Fresh buffers use 400 mm spacing, 50 mm sink, 100–500 mm random length and Ø40 mm bars (`bar_size=CUSTOM`, equal to RP `bevel_depth=0.02` radius); the friendly density dropdown starts at `SPARSE`.
14. **Rebar delete guard.** A generator cannot be deleted while its face tags remain on the host; Clear Faces must run first.
15. **Debris is part of the set.** Concrete debris is appended to the generator's single mesh on face-material slot 1. There is no second object, no name-prefix cleanup and no separate identity — Bake, Re-apply, delete guard and `sid` authority all apply unchanged.
16. **Debris is off by default.** It follows Red Panda's defaults (density 0.5, 5–40 mm, irregularity 0.4, concentration 0.7) but only appears when the user explicitly enables `Concrete Debris`.
17. **Rebar shape is per-bar reproducible.** Each bar draws its bend/twist from its own seeded stream keyed by `(seed, index)` — a *string* seed, because string seeds are SHA-512-mixed inside the random module and stay deterministic across processes and Python versions (int tuples are rejected by newer CPython). A fixed seed reproduces the identical set, and bar *n*'s shape never depends on the bars before it.
18. **Twist is derived from Bend Amount.** Allowed axial twist grows linearly with Bend Amount and saturates at a half turn (π rad) at 320 mm of bend; a zero-bend bar is perfectly straight and untwisted. There is no independent twist parameter.
19. **Direct Noise Edge Fracture + Target Material Guard.** Corner Breaks and Edge Chips bevel sharp concrete edges directly (`bmesh.ops.bevel`) and shape rim/ridge vertices with 3D Voronoi Crackle + Terraced FBM noise (clamped by `BVHTree` wall thickness), while Surface Peel & Crack Strips clip strictly inside host concrete face polygons. When `target_material` is set, non-matching faces/edges are never touched.
20. **Outer Concrete UVs & Low-Poly Preservation.** Affine outer UV projection on rim slide + damaged-zone-only finalize (`damage_finalize.py`, with `use_collapse_triangulate=False` Decimate) never alters untouched outer face UVs, outer materials, or outer quad topology, while baking `UVMap0` box UVs, sharp fracture rims, and `WEIGHTED_NORMAL` cleanly.
21. **Damage Vault Protection & Clean Bake.** Original backups inside `FDT_Vault_Damage_Backup` are marked protected via `zone_shield`. On `fdt.damage_bake`, Stamps and backups are removed to leave a zero-modifier game-ready mesh unless `keep_original_backup` is enabled.

## Code map

- `addon/core/session.py` — session state machine, `CutterEntry(name, cid, color, label, ...)`, Outliner F2 rename reconciliation, legacy color fallback.
- `addon/core/apple_bite.py` — per-cutter naming/coloring, park/stash round-trip, boolean evaluation, Apply/Re-edit/Pause.
- `addon/core/zone_shield.py` — Vault backup protection shield.
- `addon/ops/apple_bite_ops.py` — Apple Bite operators including `fdt.applebite_pick_palette_color` and `fdt.cutter_name_color_popup`.
- `addon/props.py` — `active_cutter_color`, `selected_cutter_color`, `selected_cutter_name`, `FDT_CutterLayerItem`.
- `addon/ui/*` — N-Panel (`FDT_PT_popover_palette`), Viewport Dock, Radial Wheel, Quick Popup, Cutter Gizmo, Draw Overlay, PySide6 Window.
- `tests/test_apple_bite.py` — end-to-end Apple Bite tests including naming, color painting, F2 rename, Re-edit round-trip, and legacy fallback.
- `addon/core/rebar_spline.py`, `rebar_generate.py`, `rebar_debris.py`, `rebar_state.py`, `rebar_overlay.py` — rebar geometry, face/BVH generation, concrete debris, registry and GPU-line preview.
- `addon/ops/rebar_ops.py` — rebar operators, mm↔m conversion and material resolution.
- `addon/ui/panel_n.py` — main N-Panel with a Zen UV-style tool rail on the left (Apple Bite / Rebar / Fracture / Damage / Brick / Naming / Cleanup icons) and the selected tool's detail on the right. Switching tools goes through `fdt.set_active_tool` → `fdt_settings.ui_active_tool`. The boolean Engine selector belongs to the Apple Bite detail only; it is not drawn above the other tool tabs.
- `addon/ui/panel_rebar.py` — Rebar detail rendered inside that right-hand area. Its `draw(..., force_open=True)` variant skips the standalone "Concrete Rebars" header so the rail tab opens straight into the settings.
- `tests/test_rebar*.py` — rebar geometry, generation, state and operator tests.
- `addon/core/damage_state.py`, `damage_concrete.py`, `damage_engine.py`, `damage_finalize.py` — Concrete Damage Tool vault/state, Direct Noise-Driven Edge/Corner Fracture + Voronoi Surface Peel, evaluation and game-ready Bake pass.
- `addon/props_damage.py`, `addon/ops/damage_ops.py`, `addon/ui/panel_damage.py` — Concrete Damage mm buffer, operators/Click-to-Stamp modal, and N-Panel tab.
- `tests/test_damage.py` — automated Concrete Damage Tool tests.
