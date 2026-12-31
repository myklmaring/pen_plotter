"""
build_archive.py — End-to-end orchestrator for pen-plotter jobs.

Accepts either an .svg or a .gcode file, applies border/stitching effects from
effects/gcode_effects.py, packages the output through the configured machine backend
(e.g., Bambu .gcode.3mf or generic .gcode), and generates a PNG preview.

Usage:
    uv run build_archive.py artwork/drawing.svg --preview
    uv run build_archive.py artwork/drawing.svg serpentine --join-style spline --preview
    uv run build_archive.py artwork/drawing.svg --paper a4 --backend bambu
    uv run build_archive.py artwork/drawing.svg --backend generic
"""

import argparse
import time
from pathlib import Path
from typing import Any

from backends import get_backend_packager
from common_tools import load_plotter_config, profile_from_motion_cfg
from generate_gcode import generate_gcode_from_svg
from effects.gcode_effects import (
    add_effect_subparsers,
    apply_border_effect,
    apply_effect_to_strokes,
    format_effect_stem,
)
from visualize_gcode import load_gcode_text, save_gcode_preview_png, show_gcode_viewer


def build_plotter_archive(
    input_path: str | Path,
    effect: str | None = None,
    join_style: str | None = None,
    padding_mm: float | None = None,
    output_dir: str | Path | None = None,
    template_path: str | Path | None = None,
    config_path: str | Path | None = None,
    paper_preset: str | None = None,
    profile_name: str | None = None,
    backend: str | None = None,
    overrides: dict[str, Any] | None = None,
    open_preview: bool = False,
) -> dict[str, Path]:
    """
    Runs the complete SVG/G-code -> Effect -> Backend Package + PNG preview pipeline.
    Returns a dict of generated artifact paths.
    """
    t_start = time.perf_counter()
    src_file = Path(input_path).resolve()
    if not src_file.exists():
        raise FileNotFoundError(f"Input file not found: {src_file}")

    cfg = load_plotter_config(config_path, paper_preset=paper_preset, profile_name=profile_name)

    if overrides:
        for section, values in overrides.items():
            if section in cfg and isinstance(values, dict):
                cfg[section].update(values)

    effects_cfg = cfg["effects"]
    active_effect = effect or str(effects_cfg.get("default_effect", "none"))
    active_join = join_style or str(effects_cfg.get("default_join_style", "spline"))
    active_padding = (
        float(padding_mm)
        if padding_mm is not None
        else float(effects_cfg.get("default_padding_mm", 2.0))
    )
    max_connect_dist = float(effects_cfg.get("max_connect_dist_mm", 150.0))
    y_tol = float(effects_cfg.get("row_y_tolerance_mm", 0.5))

    # Always create a dedicated <artwork_stem> subfolder inside the target base directory
    if output_dir:
        base_dir = Path(output_dir).resolve()
    elif cfg.get("output_dir"):
        base_dir = Path(cfg["output_dir"]).resolve()
    else:
        base_dir = src_file.parent

    out_folder = base_dir / src_file.stem
    out_folder.mkdir(parents=True, exist_ok=True)

    artifacts: dict[str, Path] = {}

    # Step 1 & 2: Convert SVG -> in-memory Strokes -> Effect (or parse raw .gcode input)
    if src_file.suffix.lower() == ".svg":
        base_gcode_path = out_folder / f"{src_file.stem}.gcode"
        _, base_strokes, profile = generate_gcode_from_svg(
            svg_path=src_file,
            output_path=base_gcode_path,
            config_path=config_path,
            paper_preset=paper_preset,
            profile_name=profile_name,
            overrides=overrides,
        )
        artifacts["base_gcode"] = base_gcode_path

        processed_gcode, _ = apply_effect_to_strokes(
            strokes=base_strokes,
            profile=profile,
            effect=active_effect,
            join_style=active_join,
            padding_mm=active_padding,
            max_connect_dist=max_connect_dist,
            y_tol=y_tol,
        )
    elif src_file.suffix.lower() == ".gcode":
        base_gcode_path = src_file
        artifacts["base_gcode"] = base_gcode_path

        raw_gcode = base_gcode_path.read_text(encoding="utf-8", errors="replace")
        processed_gcode, profile = apply_border_effect(
            raw_gcode=raw_gcode,
            effect=active_effect,
            join_style=active_join,
            padding_mm=active_padding,
            max_connect_dist=max_connect_dist,
            y_tol=y_tol,
            default_profile=profile_from_motion_cfg(cfg["motion"]),
        )
    else:
        raise ValueError(f"Unsupported input format '{src_file.suffix}'. Expected .svg or .gcode.")

    stem_with_tag = format_effect_stem(src_file.stem, active_effect, active_join)

    if active_effect != "none":
        effect_gcode_path = out_folder / f"{stem_with_tag}.gcode"
        effect_gcode_path.write_text(processed_gcode, encoding="utf-8")
        artifacts["effect_gcode"] = effect_gcode_path

    # Step 3: Package using the configured machine backend ("bambu", "generic", etc.)
    backend_name = backend or str(cfg["machine"].get("backend", "bambu"))
    packager = get_backend_packager(backend_name)
    archive_path = packager(
        gcode_path=base_gcode_path,
        machine_cfg=cfg["machine"],
        output_dir=out_folder,
        stem_with_tag=stem_with_tag,
        gcode_text=processed_gcode,
        template_path=template_path,
        motion_cfg=cfg["motion"],
    )
    artifacts["archive"] = archive_path

    # Step 4: Save PNG preview
    preview_png_path = out_folder / f"{stem_with_tag}_preview.png"
    wrapped_gcode = load_gcode_text(archive_path)
    elapsed_sec = time.perf_counter() - t_start

    save_gcode_preview_png(
        raw_gcode=wrapped_gcode,
        png_path=preview_png_path,
        config_path=config_path,
        paper_preset=paper_preset,
        profile_name=profile_name,
        proc_time_sec=elapsed_sec,
    )
    artifacts["preview_png"] = preview_png_path

    print(
        f"Backend: {backend_name} | Profile: Z=({profile.pen_down_z} / {profile.pen_up_z}), "
        f"Feed=(draw={profile.draw_feedrate:g}, travel={profile.travel_feedrate:g}, z={profile.z_feedrate:g})"
    )
    for label, path in artifacts.items():
        print(f"  {label:<12} -> {path}")

    if open_preview:
        show_gcode_viewer(
            raw_gcode=wrapped_gcode,
            title=f"Preview — {archive_path.name}",
            config_path=config_path,
            paper_preset=paper_preset,
            profile_name=profile_name,
            proc_time_sec=elapsed_sec,
        )

    return artifacts


if __name__ == "__main__":
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-o", "--out-dir", help="Base output directory (creates <out-dir>/<artwork_stem>/).")
    common.add_argument("-t", "--template", help="Path to machine archive template (optional).")
    common.add_argument("-c", "--config", help="Path to plotter_config.yaml (optional).")
    common.add_argument("--paper", help="Paper preset name from plotter_config.yaml (e.g., 6x6, a4, letter).")
    common.add_argument("--profile", help="Density profile from plotter_config.yaml (e.g., sparse, dense).")
    common.add_argument("--backend", help="Machine backend override (e.g., bambu, generic).")
    common.add_argument("--paper-width", type=float, help="Override paper width in mm.")
    common.add_argument("--paper-height", type=float, help="Override paper height in mm.")
    common.add_argument("--margin", type=float, help="Override inner paper margin in mm.")
    common.add_argument("--optimize", action="store_true", help="Enable fast Z-order spatial travel optimization.")
    common.add_argument("--preview", action="store_true", help="Open interactive Matplotlib preview window.")

    common_args, remaining = common.parse_known_args()

    parser = argparse.ArgumentParser(
        parents=[common],
        description="Build a machine-ready pen-plotter package and preview from an .svg or .gcode file.",
    )
    parser.add_argument("input_file", help="Path to input .svg or .gcode file.")
    add_effect_subparsers(parser)
    args = parser.parse_args(remaining, namespace=common_args)

    cli_overrides: dict[str, dict[str, Any]] = {"paper": {}, "svg": {}}
    if args.paper_width is not None:
        cli_overrides["paper"]["width_mm"] = args.paper_width
    if args.paper_height is not None:
        cli_overrides["paper"]["height_mm"] = args.paper_height
    if args.margin is not None:
        cli_overrides["paper"]["margin_mm"] = args.margin
    if args.optimize:
        cli_overrides["svg"]["optimize_order"] = True
        cli_overrides["svg"]["merge_algo"] = "eulerian"
        cli_overrides["svg"]["sort_algo"] = "morton"

    build_plotter_archive(
        input_path=args.input_file,
        effect=args.effect,
        join_style=getattr(args, "join_style", None),
        padding_mm=getattr(args, "padding", None),
        output_dir=args.out_dir,
        template_path=args.template,
        config_path=args.config,
        paper_preset=args.paper,
        profile_name=args.profile,
        backend=args.backend,
        overrides=cli_overrides,
        open_preview=args.preview,
    )
