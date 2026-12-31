"""
effects/__init__.py — Geometric G-code effects and future raster-to-vector converters.
"""

from typing import Any

__all__ = [
    "add_box_border",
    "add_effect_subparsers",
    "add_side_borders",
    "apply_border_effect",
    "apply_effect_to_strokes",
    "format_effect_stem",
    "infer_gcode_profile",
    "parse_strokes",
    "stitch_serpentine",
    "strokes_to_gcode",
]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from effects import gcode_effects
        return getattr(gcode_effects, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
