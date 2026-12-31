# Open Pen Plotter Pipeline

An open-source, modular Python pipeline for converting vector artwork (`.svg`) and toolpaths (`.gcode`) into machine-ready pen-plotter jobs across multiple firmware backends (`bambu`, `generic` Marlin/Klipper/GRBL).

## Features
* **Machine-Agnostic Core:** Separates vector geometry, path optimization, and previewing from firmware-specific G-code wrappers (`backends/bambu.py`, `backends/generic.py`).
* **Fast Dense-Map Optimization (`--profile dense`):** Combines a fast XML polyline parser, O(N) spatial-hash Eulerian trail stitching across intersections, and \(O(N \log N)\) Morton Z-order spatial sorting to collapse 100k+ segment street maps in seconds.
* **Geometric Effects (`effects/gcode_effects.py`):** Supports `serpentine` zig-zag stitching (with cubic Bézier U-turns), `side-borders`, `box-border`, and `serpentine-box`.
* **Paper Presets & Reachable Bed Clamping:** Configures named paper presets (`6x6`, `a4`, `letter`, `a5`, `4x6`) in `configs/plotter_config.yaml` and automatically clamps oversized dimensions to the toolhead's physical pen-tip reach.
* **Interactive & PNG Toolpath Previews (`visualize_gcode.py`):** Renders pen-down draw moves, pen-up travel moves, paper/bed boundaries, dimensions, and estimated plot duration (`Draw + Travel + Z`) via Matplotlib.
* **Async Multi-Core Batch Processing (`batch_processing.py`):** Processes entire folders of SVGs concurrently using `ProcessPoolExecutor`.

---

## Quick Start

```bash
# 1. Install dependencies with uv
uv sync

# 2. Build and preview a single SVG using default settings (sparse profile, 6x6 paper)
uv run build_archive.py artwork/drawing.svg --preview

# 3. Build a dense vector map with Eulerian trail merging & Z-order spatial sorting
uv run build_archive.py artwork/seattle.svg --profile dense --preview

# 4. Apply a serpentine spline stitch or box border
uv run build_archive.py artwork/lines.svg serpentine --join-style spline --preview
uv run build_archive.py artwork/drawing.svg box-border --padding 2.0 --preview

# 5. Switch paper presets or target a generic Marlin/Klipper/GRBL plotter
uv run build_archive.py artwork/drawing.svg --paper a4 --backend generic

# 6. Asynchronously batch-process an entire folder of SVGs
uv run batch_processing.py artwork --profile dense

# 7. Generate a standalone hover-trace boundary job to align & tape paper on the bed
uv run art_boundary_gcode.py --paper a4
```

---

## Project Layout

```text
pen_plotter/
├── README.md                     # Project overview & quick-start commands
├── common_tools.py               # Shared types, markers, YAML config loader & paper-layout helpers
├── path_optimizers.py            # Pluggable stroke merge & travel-order sort registries
├── generate_gcode.py             # SVG -> Stroke / base .gcode converter (pluggable parser/merge/sort)
├── effects/
│   ├── __init__.py               # Public exports for geometric & future raster effects
│   ├── gcode_effects.py          # Geometric post-processing effects & marker-aware G-code inference
│   └── raster_effects.py         # Raster-to-vector effects stub (crosshatch/spiral/stipple)
├── visualize_gcode.py            # Matplotlib interactive GUI & PNG preview renderer
├── build_archive.py              # Single-file pipeline orchestrator
├── batch_processing.py           # Async multi-core folder batch processor
├── art_boundary_gcode.py         # Standalone hover-trace paper alignment generator
├── backends/
│   ├── __init__.py               # Backend registry & toolpath delimiter marker re-exports
│   ├── base.py                   # BaseBackend ABC & shared G-code sanitization/wrapping
│   ├── bambu.py                  # Bambu Lab A1 firmware wrapper & .gcode.3mf packager
│   ├── generic.py                # Standard .gcode wrapper for Marlin / Klipper / GRBL
│   ├── orca.py                   # OrcaSlicer .gcode.3mf backend stub
│   └── prusaslicer.py            # PrusaSlicer .gcode backend stub
├── configs/
│   ├── plotter_config.yaml       # Machine, paper presets, density profiles, and effect defaults
│   └── a1_template.gcode.3mf     # Base 3MF archive template for Bambu Studio / A1 firmware
└── docs/
    ├── ARCHITECTURE.md           # Core vs. machine-backend architecture & extension guide
    ├── PATH_OPTIMIZATION.md      # Spatial hashing, Eulerian trail walking & Z-order sort notes
    └── TODO.md                   # Upcoming software and hardware roadmap
```

---

## Documentation
* **[System Architecture](docs/ARCHITECTURE.md)** — How the generic core interacts with pluggable firmware backends.
* **[Path Optimization](docs/PATH_OPTIMIZATION.md)** — Algorithm deep dive and references for Eulerian trail stitching and spatial hashing.
* **[Roadmap & TODO](docs/TODO.md)** — Planned features including Bambu Studio 3D previewing, raster crosshatching, multi-color tool changes, and mechanical pen-holder redesigns.
