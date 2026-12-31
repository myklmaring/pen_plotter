# System Architecture — Open Pen Plotter Pipeline

## 1. Design Philosophy & Architectural Boundary

This codebase converts 2D vector artwork (`.svg`) and raw toolpaths (`.gcode`) into machine-ready pen-plotter jobs. To keep the project portable across different CNC/3D-printer motion controllers (Bambu Lab, Klipper, Marlin, GRBL), the system enforces a strict boundary between **Machine-Agnostic Core Geometry** and **Firmware-Specific Backends**:

```text
+-------------------------------------------------------------------------+

|                   CONFIGURATION (configs/plotter_config.yaml)             |
|  - machine.backend ("bambu" | "generic")                                |
|  - machine bed dimensions, pen offsets, Z heights, feedrates            |
|  - paper presets (6x6, a4, letter, a5, 4x6) & margins                   |
|  - vpype tolerances & effect defaults                                   |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+

|                    LAYER 1: MACHINE-AGNOSTIC CORE                       |
|                                                                         |
|  [generate_gcode.py]                                                    |
|   - Parses SVG via fast XML parser (with vpype fallback) -> scales mm   |
|   - Applies Eulerian trail stitching & O(N log N) Morton Z-order sort   |
|   - Emits canonical Stroke objects & standard G90/G21/G1 G-code         |
|                                                                         |
|  [effects/gcode_effects.py]                                             |
|   - Operates purely on 2D Stroke coordinates (X, Y)                     |
|   - Effects: none, serpentine, side-borders, box-border, serpentine-box |
|                                                                         |
|  [visualize_gcode.py]                                                   |
|   - Parses G0/G1 moves between TOOLPATH_START_MARKER & END_MARKER       |
|   - Renders interactive Matplotlib preview + PNG with dimensions/timing |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+

|                 LAYER 2: ORCHESTRATION & BATCH RUNNERS                  |
|                                                                         |
|  [build_archive.py]    ---> Single-job orchestrator (.svg / .gcode)     |
|  [batch_processing.py] ---> Async multi-process folder batch runner     |
+------------------------------------+------------------------------------+
                                     |
                      get_backend_packager(backend)
                                     |
                 +-------------------+-------------------+

                 |                                       |
                 v                                       v
+---------------------------------+     +---------------------------------+

|   BACKEND: bambu                |     |   BACKEND: generic              |
|   (backends/bambu.py)           |     |   (backends/generic.py)         |
|                                 |     |                                 |
| - Sanitizes unsafe M/G codes    |     | - Wraps with standard G90/G21   |
| - Injects Bambu startup/footer  |     |   start/end park sequences      |
| - Adds M400 U1 setup pause      |     | - Emits plain *_ready.gcode     |
| - Applies G92 pen X/Y offset    |     |   for Marlin / Klipper / GRBL   |
| - Packages into .gcode.3mf ZIP  |     |                                 |
|   with updated MD5 checksum     |     |                                 |
+---------------------------------+     +---------------------------------+
```

### Architectural Rules for Contributors & Future Agents
1. **No Firmware Logic in Core Modules:** `generate_gcode.py`, `effects/`, `visualize_gcode.py`, and `batch_processing.py` must never emit proprietary M-codes (e.g., `M400 U1`, `M106 P2`, `M412`) or manipulate `.3mf` ZIP archives directly.
2. **Canonical Data Structures & Shared Utilities:** `common_tools.py` holds `Point`, `Stroke`, `GCodeProfile`, `TOOLPATH_START_MARKER`, `TOOLPATH_END_MARKER`, config loading (`load_plotter_config`), and paper-layout clamping (`get_paper_layout`), keeping geometry/preview/boundary scripts decoupled from `vpype` and firmware backends.
3. **Explicit Delimiter Markers:** Wrapped G-code files delimit core toolpaths using `TOOLPATH_START_MARKER` and `TOOLPATH_END_MARKER` (defined in `common_tools.py` and re-exported from `backends/__init__.py`) so the visualizer and effect inference can inspect any packaged archive without knowing backend-specific header syntax.
4. **Reachable Workspace Clamping:** All coordinate transformations account for physical pen mount offsets (`pen_offset_x`, `pen_offset_y`) relative to the nozzle carriage, clamping toolpaths to `[max(0, off_x), min(bed_w, bed_w + off_x)]` and `[max(0, off_y), min(bed_h, bed_h + off_y)]` so oversized paper presets (e.g., A4 on a 256x256 mm bed) never exceed physical axis limits.

---

## 2. Directory Structure

```text
pen_plotter/
├── README.md                     # Project overview & quick-start commands
├── common_tools.py               # Shared types, markers, config loader & paper-layout helpers
├── path_optimizers.py            # Pluggable merge & travel-order sort algorithm registries
├── generate_gcode.py             # SVG -> Stroke / base .gcode converter (pluggable parser/merge/sort)
├── effects/
│   ├── __init__.py               # Public exports for geometric & future raster effects
│   ├── gcode_effects.py          # Geometric post-processing effects & marker-aware profile inference
│   └── raster_effects.py         # Raster-to-vector effects stub (crosshatch/spiral/stipple)
├── visualize_gcode.py            # Matplotlib interactive GUI viewer & PNG preview renderer
├── build_archive.py              # Single-file pipeline orchestrator
├── batch_processing.py           # Async ProcessPoolExecutor batch processor
├── art_boundary_gcode.py         # Standalone hover-trace paper alignment archive generator
├── backends/
│   ├── __init__.py               # Backend registry & TOOLPATH_START/END re-exports
│   ├── base.py                   # BaseBackend ABC & shared G-code sanitization/wrapping
│   ├── bambu.py                  # BambuBackend (.gcode.3mf ZIP + MD5 packager)
│   ├── generic.py                # GenericBackend (plain .gcode for Marlin / Klipper / GRBL)
│   ├── orca.py                   # OrcaBackend stub (subclasses BambuBackend)
│   └── prusaslicer.py            # PrusaSlicerBackend stub (subclasses BaseBackend)
├── configs/
│   ├── plotter_config.yaml       # Single source of truth for machine, paper, motion, svg, and effects
│   └── a1_template.gcode.3mf     # Base 3MF archive template required by Bambu Studio / A1 firmware
└── docs/
    ├── ARCHITECTURE.md           # Core vs. machine-backend architecture & extension guide
    ├── PATH_OPTIMIZATION.md      # Spatial hashing, Eulerian trail walking & Z-order sort notes
    └── TODO.md                   # Upcoming software and hardware roadmap
```

---

## 3. Data Flow & Execution Pipeline

### Single-Job Execution (`build_archive.py`)
1. **Configuration Resolution:** `load_plotter_config()` parses `configs/plotter_config.yaml`, resolves `paper.active_preset` (or `--paper` CLI override) into `width_mm` and `height_mm`, resolves `active_profile` (or `--profile` CLI override), and applies any CLI parameter overrides.
2. **Vector Ingestion (`generate_gcode.py` + `path_optimizers.py`):**
   - Runs three pluggable stages configured via `svg.parser` (`auto`/`fast`/`vpype`), `svg.merge_algo` (`vpype`/`eulerian`/`none`), and `svg.sort_algo` (`none`/`morton`).
   - In `auto` mode, uses `fast_parse_svg_polylines()` when `merge_algo != "vpype"` and `fit_mode != "actual"`, falling back to `vpype` for curves, basic shapes, transforms, clip paths, or physical-unit `actual` scaling.
   - Geometry is pre-scaled to physical millimeter dimensions before stroke-level merging/sorting so tolerances (`0.05 mm` in `sparse`, `0.20 mm` in `dense`) operate at physical plot scale rather than raw SVG `viewBox` units.
   - Registers new optimizers in `path_optimizers.py` (`MERGE_ALGORITHMS` / `SORT_ALGORITHMS`) without changing the pipeline orchestrator.
3. **Geometric Effects (`effects/gcode_effects.py`):**
   - Applies the selected effect (`none`, `serpentine`, `side-borders`, `box-border`, `serpentine-box`).
   - For horizontal scanline art, `_merge_and_sort_rows()` groups fragmented same-row segments within `row_y_tolerance_mm` before alternating row directions and generating linear or cubic Bezier U-turns.
4. **Backend Packaging (`backends/<backend>.py`):**
   - `build_archive.py` resolves the backend via `get_backend_packager(cfg["machine"]["backend"])`.
   - **Bambu Backend (`backends/bambu.py`):** Strips unsafe heating/homing commands, prevents early Z plunges below `safe_travel_z`, injects the A1 startup header (bare-nozzle `G28`, `Z30` presentation, `M400 U1` pause, `G92` pen offset shift, `; CHANGE_LAYER` / `; FEATURE: Outer wall` markers), injects the parking footer, writes `Metadata/plate_1.gcode` and `Metadata/plate_1.gcode.md5` into a copy of `configs/a1_template.gcode.3mf`, and outputs `<stem>_<effect>.gcode.3mf`.
   - **Generic Backend (`backends/generic.py`):** Wraps toolpaths with standard `G90`/`G21` start/park headers and outputs `<stem>_<effect>_ready.gcode`.
5. **Preview Generation (`visualize_gcode.py`):**
   - Extracts toolpaths between `TOOLPATH_START_MARKER` and `TOOLPATH_END_MARKER`, computes exact artwork bounding dimensions (`art_w_mm` x `art_h_mm`), travel/draw distances, and estimated plot duration from modal feedrates, and writes `<stem>_<effect>_preview.png`.

### Async Batch Execution (`batch_processing.py`)
- Scans the target directory for `.svg` (or `.gcode`) files while excluding the output directory (`<input_dir>/built/`).
- Dispatches each file as an independent job across a `concurrent.futures.ProcessPoolExecutor` managed by `asyncio.as_completed()`, isolating each job's outputs into `<output_dir>/<artwork_stem>/`.

---

## 4. How to Add a New Machine Backend

To add support for another plotter firmware (e.g., `klipper` or `grbl`):
1. Create `backends/<firmware_name>.py` implementing:
   ```python
   def package_job(
       gcode_path: str | Path,
       machine_cfg: dict[str, Any],
       output_dir: str | Path,
       stem_with_tag: str,
       gcode_text: str,
       template_path: str | Path | None = None,
       motion_cfg: dict[str, Any] | None = None,
   ) -> Path:
       ...
   ```
2. Wrap `gcode_text` with `TOOLPATH_START_MARKER` and `TOOLPATH_END_MARKER` so `visualize_gcode.py` can parse the resulting file.
3. Register the backend name in `backends/__init__.py` inside `get_backend_packager()`.
4. Set `machine.backend: "<firmware_name>"` in `configs/plotter_config.yaml`.
