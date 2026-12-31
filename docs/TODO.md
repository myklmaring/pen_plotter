# Bambu Lab A1 Pen Plotter — Project Roadmap & TODO

## 0. Repository Structure & Folder Organization
- [x] **Create `docs/` folder:** Move `ARCHITECTURE.md`, `PATH_OPTIMIZATION.md`, and `TODO.md` into `docs/` (keeping a short root `README.md` that links to them; `WORKFLOW.md` not yet created).
- [x] **Create `configs/` folder:** Move `plotter_config.yaml` and `a1_template.gcode.3mf` into `configs/` and update `DEFAULT_CONFIG_PATH` / template resolution across the scripts.
- [ ] **Create `effects/` package folder:** Organize post-processing and rendering modules into `effects/` (e.g., `effects/gcode_effects.py` for serpentine/border effects and `effects/raster_effects.py` for crosshatch/spiral/stipple image converters) *(held off for now; `plotter_effects.py` remains in root)*.

## 1. Performance Optimization for Dense Vector Maps (`generate_gcode.py`)
- [x] **Fast XML parser + `sparse`/`dense` profiles (`configs/plotter_config.yaml`):** Bypass heavy `vpype` DOM parsing on polyline SVGs (`fast_parse_svg_polylines`) and add `--profile dense` with tight Z-hops (`pen_up_z: 3.0`, `z_feedrate: 3600`) and intersection merging.
- [x] **Graph-based Eulerian trail stitching & `O(N log N)` spatial sort:** Replace `O(N²)` `linemerge`/`linesort` with 3×3 spatial-hash vertex clustering, angle-weighted Eulerian trail walking (`fast_merge_strokes`), and Morton Z-order sorting (`fast_spatial_sort`).
- [x] **Eliminate redundant G-code text round-trips:** Pass `Stroke` lists directly from `generate_gcode.py` into `plotter_effects.py` (`apply_effect_to_strokes`) inside `build_archive.py` instead of serializing and re-parsing tens of thousands of G-code lines.

## 2. Bambu Studio 3D Viewport Visualization (`backends/bambu.py`)
- [x] **Investigate Bambu Studio's `.gcode.3mf` preview parser:** Confirmed via A/B tests that Bambu Studio's `GCodeViewer` strictly requires `E > 0` extrusion moves to render 3D toolpaths or display the Preview legend (`E0`, comments, and metadata alone leave it blank; a single `E0.001` wakes the legend with faint travel lines).
- [x] **Embed real artwork thumbnails & job metadata:** Replaced the stale template `Cube` PNG thumbnails (`plate_1.png`, `plate_1_small.png`, `plate_no_light_1.png`, `top_1.png`, `pick_1.png`), `slice_info.config`, and `plate_1.json` in `backends/bambu.py` while keeping printable `.gcode.3mf` files strictly `E`-free.
- [x] **Standardize on `visualize_gcode.py` for toolpath previewing:** Use `visualize_gcode.py` (Matplotlib interactive viewer & PNG export) as the default viewer instead of adding fake `E` extrusion moves for Bambu Studio's 3D viewport.

## 3. Paper Centering & Alignment Routine (`art_boundary_gcode.py`)
- [x] **Build standalone `art_boundary_<preset>` generator (`art_boundary_gcode.py`):** Generate reusable hover-trace packages (`Z = 3.5 mm` with `G4 S2` corner dwells) across `6x6`, `a4`, and `letter` presets.
- [ ] **Test physical alignment workflow on A1:** Run `art_boundary_6x6.gcode.3mf` / `art_boundary_a4.gcode.3mf` on the A1 and verify corner alignment using the touchscreen's "Print Again" option.
- [ ] **Design physical bed alignment blocks/jigs:** Once paper presets are finalized, 3D-print corner registration guides that clip onto the A1 build plate for repeatable zero-setup paper placement.

## 4. Raster-to-Vector Rendering Effects Pipeline
- [ ] **Build image-to-SVG preprocessing (`image_to_svg.py`):** Take raster images (`.png`, `.jpg`) and convert them into plotter-ready vector paths using:
  - Crosshatching / multi-angle density shading
  - Spiral / wavy scanline modulation (brightness-to-amplitude)
  - Stippling / TSP (Traveling Salesperson) single-line art
  - Contour / edge tracing (`vpype` / OpenCV / `hatched` / `linedraw`)
- [ ] **Wire into `build_archive.py`:** Allow passing `.png`/`.jpg` directly into `build_archive.py` alongside `.svg` and `.gcode`.

## 5. Multi-Color Manual Toolchanger Workflow (Software + Hardware)
- [ ] **Layer / Color-Grouped SVG Parsing (`generate_gcode.py`):** Preserve SVG `<g>` layers or distinct `stroke` hex colors as separate `StrokeGroup` layers instead of flattening everything into one `LineCollection`.
- [ ] **Tool-Change Pause Injection (`backends/bambu.py`):** Lift to `PAUSE_Z_HEIGHT` (`30 mm`), park at `(PARK_X, PARK_Y)`, and insert an `M400 U1` pause between color layers (plus render distinct colors per layer in `visualize_gcode.py`).
- [ ] **Pre-Calibrated Quick-Swap Pen Cartridges (Hardware):** Design modular collet/chuck pen sleeves with a fixed height stop collar so each color pen is pre-set to the exact same tip stick-out—allowing fast, repeatable tool swaps during `M400 U1` without re-measuring with a gauge block every color change.

## 6. Pen Holder Hardware Redesign (CAD / Mechanical)
- [ ] **Collet + Chuck Pen Grip:** Replace the current clamp with a self-centering 3D-printed collet and threaded chuck nut to hold varying pen barrel diameters concentrically without wobble or recalibrating X/Y offsets.
- [ ] **Sliding Bolt / Quick-Release Carriage:** Add a smooth vertical linear slide/bolt mechanism for fast, repeatable pen insertion and gauge-block height setting.
- [ ] **Stretch Goal — Bi-Stable Click Mechanism (Retractable Pen Style):** Engineer a compliant or cam-track "double-press" push-push mechanism that toggles the pen between **Stowed/High** (clears bed during `G28` homing) and **Deployed/Low** (calibrated `Z = 2.2 mm` plotting height).
- [ ] **Super Stretch Goal — Automated Filament-Cutter Actuator:** Link the push-push toggle lever to the A1 toolhead's existing **filament cutter arm / pusher block** (triggered by moving to the right-side cutter bumper, e.g., `X = 256+` / Bambu's built-in cutter macro) to deploy and retract the pen automatically—eliminating the `M400 U1` manual pause completely.
