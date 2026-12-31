"""
visualize_gcode.py — Matplotlib-based G-code viewer for 2D pen plotting.

Renders pen-down drawing strokes and pen-up travel moves using LineCollection
(for fast rendering on dense maps) over the configured build plate and paper
boundary, with interactive pan/zoom, live millimeter cursor readouts, and PNG export.

Usage:
    uv run visualize_gcode.py <path/to/file.gcode_or_.gcode.3mf>
    uv run visualize_gcode.py <path/to/file.gcode_or_.gcode.3mf> --paper a4
"""

import argparse
import math
import re
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import matplotlib.patches as mpatches
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.lines import Line2D

from common_tools import extract_toolpath_body, get_paper_layout, load_plotter_config

# Color palette (Catppuccin Mocha inspired)
COLOR_BG = "#18181c"
COLOR_FIG = "#1e1e24"
COLOR_BED = "#6c7086"
COLOR_GRID = "#282832"
COLOR_PAPER = "#a6e3a1"
COLOR_DRAW = "#89b4fa"
COLOR_TRAVEL = "#f38ba8"
COLOR_TEXT = "#cdd6f4"
COLOR_DIM = "#94e2d5"
COLOR_TIME = "#f9e2af"


@dataclass
class PlotStats:
    draw_lines: list[tuple[tuple[float, float], tuple[float, float]]]
    travel_lines: list[tuple[tuple[float, float], tuple[float, float]]]
    pen_down_z: float
    pen_up_z: float
    draw_dist_mm: float
    travel_dist_mm: float
    est_plot_sec: float
    art_w_mm: float
    art_h_mm: float


def format_duration(seconds: float) -> str:
    """Formats seconds into a compact human-readable string (e.g., '3m 42s' or '0.18s')."""
    if seconds < 1.0:
        return f"{seconds:.2f}s"
    total_sec = int(round(seconds))
    mins, secs = divmod(total_sec, 60)
    hrs, mins = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs}h {mins}m {secs}s"
    if mins > 0:
        return f"{mins}m {secs}s"
    return f"{seconds:.1f}s"


def load_gcode_text(file_path: Path) -> str:
    """Reads raw .gcode or extracts Metadata/plate_1.gcode from a .gcode.3mf archive."""
    if file_path.suffix.lower() == ".3mf" or file_path.name.lower().endswith(".gcode.3mf"):
        with zipfile.ZipFile(file_path, "r") as zf:
            return zf.read("Metadata/plate_1.gcode").decode("utf-8", errors="replace")
    return file_path.read_text(encoding="utf-8", errors="replace")


def analyze_gcode(raw_gcode: str, motion_cfg: dict[str, Any]) -> PlotStats:
    """Parses G0/G1 moves, bounding dimensions, distances, and plot duration from explicit motion config."""
    pen_down_z = float(motion_cfg["pen_down_z"])
    pen_up_z = float(motion_cfg["pen_up_z"])
    default_travel_feed = float(motion_cfg["travel_feedrate"])

    assert pen_down_z < pen_up_z, (
        f"Invalid motion config: pen_down_z ({pen_down_z}) must be strictly less than pen_up_z ({pen_up_z})."
    )
    assert default_travel_feed > 0, "travel_feedrate must be positive."

    body = extract_toolpath_body(raw_gcode)

    z_threshold = (pen_down_z + pen_up_z) / 2.0
    move_re = re.compile(r"^\s*G0?[01]\b", re.IGNORECASE)
    x_re = re.compile(r"X(-?\d+(?:\.\d+)?)", re.IGNORECASE)
    y_re = re.compile(r"Y(-?\d+(?:\.\d+)?)", re.IGNORECASE)
    z_re = re.compile(r"Z(-?\d+(?:\.\d+)?)", re.IGNORECASE)
    f_re = re.compile(r"F(\d+(?:\.\d+)?)", re.IGNORECASE)

    curr_x: float | None = None
    curr_y: float | None = None
    curr_z: float = pen_up_z
    modal_f: float = default_travel_feed

    draw_lines: list[tuple[tuple[float, float], tuple[float, float]]] = []
    travel_lines: list[tuple[tuple[float, float], tuple[float, float]]] = []
    draw_xs: list[float] = []
    draw_ys: list[float] = []
    draw_dist = 0.0
    travel_dist = 0.0
    total_minutes = 0.0

    for line in body.splitlines():
        if not move_re.match(line):
            continue

        f_m = f_re.search(line)
        if f_m:
            modal_f = float(f_m.group(1))

        z_m = z_re.search(line)
        if z_m:
            next_z = float(z_m.group(1))
            dz = abs(next_z - curr_z)
            if dz > 0 and modal_f > 0:
                total_minutes += dz / modal_f
            curr_z = next_z

        x_m = x_re.search(line)
        y_m = y_re.search(line)
        if x_m or y_m:
            next_x = float(x_m.group(1)) if x_m else curr_x
            next_y = float(y_m.group(1)) if y_m else curr_y

            if curr_x is not None and curr_y is not None and next_x is not None and next_y is not None:
                dist = math.hypot(next_x - curr_x, next_y - curr_y)
                if dist > 0:
                    seg = ((curr_x, curr_y), (next_x, next_y))
                    if curr_z <= z_threshold:
                        draw_lines.append(seg)
                        draw_dist += dist
                        draw_xs.extend((curr_x, next_x))
                        draw_ys.extend((curr_y, next_y))
                    else:
                        travel_lines.append(seg)
                        travel_dist += dist
                    if modal_f > 0:
                        total_minutes += dist / modal_f

            curr_x, curr_y = next_x, next_y

    art_w = (max(draw_xs) - min(draw_xs)) if draw_xs else 0.0
    art_h = (max(draw_ys) - min(draw_ys)) if draw_ys else 0.0

    return PlotStats(
        draw_lines=draw_lines,
        travel_lines=travel_lines,
        pen_down_z=pen_down_z,
        pen_up_z=pen_up_z,
        draw_dist_mm=draw_dist,
        travel_dist_mm=travel_dist,
        est_plot_sec=total_minutes * 60.0,
        art_w_mm=art_w,
        art_h_mm=art_h,
    )

def _build_preview_figure(
    raw_gcode: str,
    title: str,
    config_path: str | Path | None = None,
    paper_preset: str | None = None,
    profile_name: str | None = None,
    proc_time_sec: float | None = None,
) -> plt.Figure:
    """Constructs the Matplotlib figure with LineCollections, legend, dimensions, and timing."""
    t0 = time.perf_counter()
    cfg = load_plotter_config(config_path, paper_preset=paper_preset, profile_name=profile_name)
    layout = get_paper_layout(cfg)
    stats = analyze_gcode(raw_gcode, cfg["motion"])

    bed_w, bed_h = layout["bed_w"], layout["bed_h"]
    paper_w, paper_h = layout["paper_w"], layout["paper_h"]
    ox, oy = layout["origin_x"], layout["origin_y"]

    fig, ax = plt.subplots(figsize=(8.2, 8.8), facecolor=COLOR_FIG)
    ax.set_facecolor(COLOR_BG)
    ax.set_aspect("equal", adjustable="box")
    ax.set_xlim(-6, bed_w + 6)
    ax.set_ylim(-6, bed_h + 6)

    # 1. Build plate border & 20 mm grid
    bed_rect = mpatches.Rectangle(
        (0, 0), bed_w, bed_h, fill=False, edgecolor=COLOR_BED, linewidth=1.8, zorder=1
    )
    ax.add_patch(bed_rect)
    ax.set_xticks(range(0, int(bed_w) + 1, 20))
    ax.set_yticks(range(0, int(bed_h) + 1, 20))
    ax.grid(True, color=COLOR_GRID, linewidth=0.7, zorder=0)
    ax.tick_params(colors="#a6adc8", labelsize=8)
    ax.set_xlabel("X (mm)", color="#a6adc8", fontsize=9)
    ax.set_ylabel("Y (mm)", color="#a6adc8", fontsize=9)
    for spine in ax.spines.values():
        spine.set_visible(False)

    # 2. Configured paper boundary
    paper_rect = mpatches.Rectangle(
        (ox, oy), paper_w, paper_h, fill=False, edgecolor=COLOR_PAPER, linestyle="--", linewidth=1.4, zorder=2
    )
    ax.add_patch(paper_rect)

    # 3. Fast batch rendering via LineCollection (handles 50,000+ segments effortlessly)
    if stats.travel_lines:
        travel_lc = LineCollection(
            stats.travel_lines, colors=COLOR_TRAVEL, linewidths=0.7, linestyles="dashed", alpha=0.85, zorder=3
        )
        ax.add_collection(travel_lc)

    if stats.draw_lines:
        draw_lc = LineCollection(
            stats.draw_lines, colors=COLOR_DRAW, linewidths=0.95, linestyles="solid", zorder=4
        )
        ax.add_collection(draw_lc)

    # 4. Color Legend
    legend_handles = [
        Line2D([0], [0], color=COLOR_DRAW, lw=2.0, label=f"Draw (Z={stats.pen_down_z:g}mm, {len(stats.draw_lines)} segs)"),
        Line2D([0], [0], color=COLOR_TRAVEL, lw=1.5, ls="--", label=f"Travel (Z={stats.pen_up_z:g}mm, {len(stats.travel_lines)} segs)"),
        Line2D([0], [0], color=COLOR_PAPER, lw=1.5, ls="--", label=f"Paper ({paper_w:g}x{paper_h:g}mm)"),
        Line2D([0], [0], color=COLOR_BED, lw=1.8, label=f"Bed ({bed_w:g}x{bed_h:g}mm)"),
    ]
    leg = ax.legend(
        handles=legend_handles,
        loc="upper center",
        bbox_to_anchor=(0.5, 1.13),
        ncol=2,
        frameon=True,
        facecolor=COLOR_BG,
        edgecolor=COLOR_BED,
        fontsize=8.5,
    )
    for text in leg.get_texts():
        text.set_color(COLOR_TEXT)

    # 5. Dimensions & Timing Header
    display_proc_sec = proc_time_sec if proc_time_sec is not None else (time.perf_counter() - t0)
    dims_str = f"Art: {stats.art_w_mm:.1f} x {stats.art_h_mm:.1f} mm  |  Paper: {paper_w:g} x {paper_h:g} mm  |  Bed: {bed_w:g} x {bed_h:g} mm"
    time_str = (
        f"Est. Plot Time: {format_duration(stats.est_plot_sec)}  |  "
        f"Draw: {stats.draw_dist_mm / 1000.0:.2f}m  |  "
        f"Travel: {stats.travel_dist_mm / 1000.0:.2f}m  |  "
        f"Proc Time: {format_duration(display_proc_sec)}"
    )
    fig.suptitle(title, color=COLOR_TEXT, fontsize=11, fontweight="bold", y=0.985)
    fig.text(0.5, 0.945, dims_str, ha="center", color=COLOR_DIM, fontsize=9, fontweight="bold")
    fig.text(0.5, 0.922, time_str, ha="center", color=COLOR_TIME, fontsize=9, fontweight="bold")
    fig.tight_layout(rect=(0.02, 0.02, 0.98, 0.84))
    return fig


def show_gcode_viewer(
    raw_gcode: str,
    title: str = "Plotter Preview",
    config_path: str | Path | None = None,
    paper_preset: str | None = None,
    profile_name: str | None = None,
    proc_time_sec: float | None = None,
) -> None:
    """Opens an interactive Matplotlib window with pan/zoom and live millimeter coordinates."""
    _build_preview_figure(
        raw_gcode=raw_gcode,
        title=title,
        config_path=config_path,
        paper_preset=paper_preset,
        profile_name=profile_name,
        proc_time_sec=proc_time_sec,
    )
    plt.show()

def save_gcode_preview_png(
    raw_gcode: str,
    png_path: str | Path,
    config_path: str | Path | None = None,
    paper_preset: str | None = None,
    profile_name: str | None = None,
    size_px: int = 800,
    proc_time_sec: float | None = None,
) -> Path:
    """Saves the Matplotlib toolpath preview directly to a PNG file."""
    fig = _build_preview_figure(
        raw_gcode=raw_gcode,
        title=Path(png_path).stem.replace("_preview", ""),
        config_path=config_path,
        paper_preset=paper_preset,
        profile_name=profile_name,
        proc_time_sec=proc_time_sec,
    )
    out = Path(png_path)
    dpi = max(int(round(size_px / 8.2)), 100)
    fig.savefig(out, dpi=dpi, facecolor=fig.get_facecolor())
    plt.close(fig)
    return out


if __name__ == "__main__":
    t_start = time.perf_counter()
    parser = argparse.ArgumentParser(description="Visualize pen-plotter .gcode or .gcode.3mf files.")
    parser.add_argument("input_file", help="Path to .gcode or .gcode.3mf file.")
    parser.add_argument("-c", "--config", help="Path to plotter_config.yaml (optional).")
    parser.add_argument("--paper", help="Paper preset name from plotter_config.yaml (e.g., 6x6, a4, letter).")
    parser.add_argument("--profile", help="Density profile from plotter_config.yaml (e.g., sparse, dense).")
    args = parser.parse_args()

    target = Path(args.input_file).resolve()
    gcode_data = load_gcode_text(target)
    elapsed = time.perf_counter() - t_start

    show_gcode_viewer(
        gcode_data,
        title=f"Preview — {target.name}",
        config_path=args.config,
        paper_preset=args.paper,
        profile_name=args.profile,
        proc_time_sec=elapsed,
    )
