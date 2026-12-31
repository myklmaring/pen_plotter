"""
effects/raster_effects.py — Placeholder for raster-to-vector conversion effects
(crosshatching, wavy scanline / spiral modulation, stippling / TSP, contour tracing).
"""

from pathlib import Path
from typing import Any

from common_tools import Stroke


def image_to_strokes(
    image_path: str | Path,
    effect: str = "crosshatch",
    **options: Any,
) -> list[Stroke]:
    """Stub converter from raster image (.png/.jpg) to plotter Stroke paths."""
    raise NotImplementedError(
        "effects.raster_effects is stubbed out and not yet implemented."
    )
