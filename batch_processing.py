"""
batch_processing.py — Asynchronously processes a folder of .svg / .gcode files into
machine-ready pen-plotter archives and PNG previews using a multi-process worker pool.

Usage:
    uv run batch_processing.py
    uv run batch_processing.py ./artwork --profile dense --paper a4
    uv run batch_processing.py ./artwork -o ./custom_output --padding 3.0 --workers 4
"""

import argparse
import asyncio
import os
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from build_archive import build_plotter_archive

# ==========================================
# DEFAULT BATCH CONSTANTS
# ==========================================
DEFAULT_INPUT_DIR = "./artwork"
DEFAULT_OUTPUT_SUBDIR = "built"  # Creates <input_dir>/built/<artwork_stem>/ when -o is not passed
DEFAULT_EFFECT = "none"
DEFAULT_JOIN_STYLE = "spline"
DEFAULT_PADDING_MM = 2.0
DEFAULT_OPTIMIZE_ORDER: bool | None = None  # None -> inherits optimize_order from active profile in YAML
DEFAULT_MAX_WORKERS: int | None = None     # None -> uses all available CPU cores
SUPPORTED_EXTENSIONS = (".svg",)            # Add ".gcode" here if you also want to batch raw G-code
RECURSIVE_SEARCH = False
# ==========================================

def _process_single_worker(
    file_path: Path,
    target_out_base: Path,
    effect: str,
    join_style: str,
    padding_mm: float,
    optimize_order: bool | None,
    config_path: str | Path | None,
    template_path: str | Path | None,
    paper_preset: str | None,
    profile_name: str | None,
    backend: str | None,
) -> Path:
    """Top-level picklable worker executed in a separate process."""
    overrides: dict[str, dict[str, Any]] = {}
    if optimize_order is not None:
        overrides["svg"] = {
            "optimize_order": optimize_order,
            "merge_algo": "eulerian" if optimize_order else "vpype",
            "sort_algo": "morton" if optimize_order else "none",
        }

    artifacts = build_plotter_archive(
        input_path=file_path,
        effect=effect,
        join_style=join_style,
        padding_mm=padding_mm,
        output_dir=target_out_base,
        template_path=template_path,
        config_path=config_path,
        paper_preset=paper_preset,
        profile_name=profile_name,
        backend=backend,
        overrides=overrides,
        open_preview=False,
    )
    return artifacts["archive"]

async def run_batch_async(
    input_dir: str | Path = DEFAULT_INPUT_DIR,
    output_dir: str | Path | None = None,
    effect: str = DEFAULT_EFFECT,
    join_style: str = DEFAULT_JOIN_STYLE,
    padding_mm: float = DEFAULT_PADDING_MM,
    optimize_order: bool | None = DEFAULT_OPTIMIZE_ORDER,
    recursive: bool = RECURSIVE_SEARCH,
    config_path: str | Path | None = None,
    template_path: str | Path | None = None,
    paper_preset: str | None = None,
    profile_name: str | None = None,
    backend: str | None = None,
    max_workers: int | None = DEFAULT_MAX_WORKERS,
) -> tuple[list[Path], list[tuple[Path, Exception]]]:
    """Dispatches all matching artwork files concurrently across a ProcessPoolExecutor."""
    t_start = time.perf_counter()
    src_dir = Path(input_dir).resolve()
    if not src_dir.is_dir():
        raise NotADirectoryError(f"Input directory not found: {src_dir}")

    target_out_base = Path(output_dir).resolve() if output_dir else (src_dir / DEFAULT_OUTPUT_SUBDIR)

    pattern_iter = src_dir.rglob("*") if recursive else src_dir.iterdir()
    files = sorted(
        p for p in pattern_iter
        if p.is_file()
        and p.suffix.lower() in SUPPORTED_EXTENSIONS
        and target_out_base not in p.parents
    )

    if not files:
        print(f"No matching files ({', '.join(SUPPORTED_EXTENSIONS)}) found in {src_dir}")
        return [], []

    worker_count = max_workers or min(len(files), os.cpu_count() or 1)
    profile_label = profile_name or "default"
    print(
        f"Found {len(files)} file(s) in {src_dir}\n"
        f"Output folder: {target_out_base}\n"
        f"Profile: '{profile_label}' | Effect: '{effect}' (padding={padding_mm}mm) | Workers: {worker_count}\n"
    )

    loop = asyncio.get_running_loop()
    succeeded: list[Path] = []
    failed: list[tuple[Path, Exception]] = []

    with ProcessPoolExecutor(max_workers=worker_count) as pool:
        tasks = {
            asyncio.create_task(
                loop.run_in_executor(
                    pool,
                    _process_single_worker,
                    file_path,
                    target_out_base,
                    effect,
                    join_style,
                    padding_mm,
                    optimize_order,
                    config_path,
                    template_path,
                    paper_preset,
                    profile_name,
                    backend,
                )
            ): file_path
            for file_path in files
        }

        completed = 0
        for finished_task in asyncio.as_completed(tasks):
            completed += 1
            src_path = tasks[finished_task]
            try:
                archive_path = await finished_task
                succeeded.append(archive_path)
                print(f"[{completed}/{len(files)}] Done: {src_path.name} -> {archive_path.name}")
            except Exception as exc:
                failed.append((src_path, exc))
                print(f"[{completed}/{len(files)}] ERROR on {src_path.name}: {exc}")

    elapsed = time.perf_counter() - t_start
    print(f"\nAsync batch complete in {elapsed:.2f}s: {len(succeeded)} succeeded, {len(failed)} failed.")
    if failed:
        for path, err in failed:
            print(f"  Failed: {path.name} -> {err}")

    return succeeded, failed

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Asynchronously process a folder of SVG/G-code files into pen-plotter archives."
    )
    parser.add_argument(
        "input_dir",
        nargs="?",
        default=DEFAULT_INPUT_DIR,
        help=f"Folder containing artwork files (default: {DEFAULT_INPUT_DIR}).",
    )
    parser.add_argument(
        "-o", "--out-dir",
        default=None,
        help=f"Base output directory (default: <input_dir>/{DEFAULT_OUTPUT_SUBDIR}/).",
    )
    parser.add_argument(
        "--effect",
        default=DEFAULT_EFFECT,
        choices=["none", "box-border", "serpentine", "side-borders", "serpentine-box"],
        help=f"Effect to apply (default: {DEFAULT_EFFECT}).",
    )
    parser.add_argument(
        "--padding",
        type=float,
        default=DEFAULT_PADDING_MM,
        help=f"Border padding in mm (default: {DEFAULT_PADDING_MM}).",
    )
    parser.add_argument(
        "--paper",
        default=None,
        help="Paper preset name from plotter_config.yaml (e.g., 6x6, a4, letter).",
    )
    parser.add_argument(
        "--profile",
        default=None,
        help="Density profile from plotter_config.yaml (e.g., sparse, dense).",
    )
    parser.add_argument(
        "--backend",
        default=None,
        help="Machine backend override (e.g., bambu, generic).",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=DEFAULT_MAX_WORKERS,
        help="Number of parallel worker processes (default: CPU core count).",
    )
    opt_group = parser.add_mutually_exclusive_group()
    opt_group.add_argument("--optimize", action="store_true", help="Force-enable fast path optimization.")
    opt_group.add_argument("--no-optimize", action="store_true", help="Force-disable fast path optimization.")
    parser.add_argument(
        "-r", "--recursive",
        action="store_true",
        default=RECURSIVE_SEARCH,
        help="Scan subfolders recursively.",
    )
    parser.add_argument("-c", "--config", help="Path to plotter_config.yaml (optional).")
    parser.add_argument("-t", "--template", help="Path to machine archive template (optional).")
    args = parser.parse_args()

    opt_override: bool | None = None
    if args.optimize:
        opt_override = True
    elif args.no_optimize:
        opt_override = False

    asyncio.run(
        run_batch_async(
            input_dir=args.input_dir,
            output_dir=args.out_dir,
            effect=args.effect,
            padding_mm=args.padding,
            optimize_order=opt_override,
            recursive=args.recursive,
            config_path=args.config,
            template_path=args.template,
            paper_preset=args.paper,
            profile_name=args.profile,
            backend=args.backend,
            max_workers=args.workers,
        )
    )
