"""
tests/test_pipeline.py — Regression tests for the pen_plotter core pipeline and backends.

Run with:
    uv run pytest
"""

import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from backends import (
    BaseBackend,
    TOOLPATH_END_MARKER,
    TOOLPATH_START_MARKER,
    get_backend,
    get_backend_packager,
)
from backends.bambu import BambuBackend, build_footer
from backends.generic import GenericBackend
from backends.orca import OrcaBackend
from backends.prusaslicer import PrusaSlicerBackend
from common_tools import GCodeProfile, Stroke, get_paper_layout, load_plotter_config
from generate_gcode import _resolve_svg_pipeline, fast_parse_svg_polylines, generate_gcode_from_svg
from path_optimizers import fast_merge_strokes, fast_spatial_sort
from plotter_effects import format_effect_stem, infer_gcode_profile, parse_strokes


def test_config_profiles_and_paper_clamping():
    sparse = load_plotter_config(profile_name="sparse", paper_preset="a4")
    dense = load_plotter_config(profile_name="dense", paper_preset="6x6")

    assert sparse["motion"]["z_feedrate"] == 3600.0
    assert sparse["svg"]["merge_algo"] == "vpype"
    assert sparse["svg"]["sort_algo"] == "none"

    assert dense["motion"]["pen_up_z"] == 3.0
    assert dense["svg"]["merge_algo"] == "eulerian"
    assert dense["svg"]["sort_algo"] == "morton"

    # A4 height (297mm) must clamp to reachable Y (256 - 31.5 = 224.5mm)
    layout = get_paper_layout(sparse)
    assert layout["paper_w"] == pytest.approx(210.0)
    assert layout["paper_h"] == pytest.approx(224.5)


def test_format_effect_stem():
    assert format_effect_stem("art", "none", "spline") == "art"
    assert format_effect_stem("art", "box-border", "spline") == "art_box_border"
    assert format_effect_stem("art", "serpentine", "spline") == "art_serpentine_spline"
    assert format_effect_stem("art", "side-borders", "linear") == "art_side_borders_linear"


def test_fast_parse_falls_back_for_basic_shapes(tmp_path: Path):
    rect_svg = tmp_path / "rect.svg"
    rect_svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100">'
        '<rect x="10" y="10" width="80" height="80"/></svg>',
        encoding="utf-8",
    )
    assert fast_parse_svg_polylines(rect_svg) is None

    line_svg = tmp_path / "line.svg"
    line_svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100">'
        '<line x1="0" y1="0" x2="10" y2="10"/></svg>',
        encoding="utf-8",
    )
    polys = fast_parse_svg_polylines(line_svg)
    assert polys == [[(0.0, 0.0), (10.0, 10.0)]]


def test_resolve_svg_pipeline_option_a_and_explicit_overrides():
    # Option A: actual fit mode always forces vpype parser for physical SVG units
    parser, merge, sort = _resolve_svg_pipeline(
        {"parser": "fast", "merge_algo": "eulerian", "sort_algo": "morton"},
        fit_mode="actual",
    )
    assert (parser, merge, sort) == ("vpype", "eulerian", "morton")

    # Explicit merge_algo='vpype' must not be overridden by optimize_order=True
    assert _resolve_svg_pipeline(
        {"parser": "auto", "merge_algo": "vpype", "sort_algo": "morton", "optimize_order": True},
        fit_mode="fit",
    ) == ("auto", "vpype", "morton")


def test_fast_merge_and_spatial_sort():
    s1 = Stroke(points=[(0.0, 0.0), (10.0, 0.0)])
    s2 = Stroke(points=[(10.01, 0.0), (20.0, 0.0)])
    s3 = Stroke(points=[(0.0, 50.0), (10.0, 50.0)])

    merged = fast_merge_strokes([s1, s2, s3], tol_mm=0.05)
    assert len(merged) == 2

    sorted_strokes = fast_spatial_sort(merged)
    assert len(sorted_strokes) == 2


def test_backend_hierarchy_and_stubs():
    assert issubclass(BambuBackend, BaseBackend)
    assert issubclass(GenericBackend, BaseBackend)
    assert issubclass(OrcaBackend, BambuBackend)
    assert issubclass(PrusaSlicerBackend, BaseBackend)

    assert isinstance(get_backend("bambu"), BambuBackend)
    assert isinstance(get_backend("marlin"), GenericBackend)
    assert isinstance(get_backend("klipper"), GenericBackend)
    assert isinstance(get_backend("orca"), OrcaBackend)
    assert isinstance(get_backend("prusaslicer"), PrusaSlicerBackend)

    for stub in ("orca", "prusaslicer"):
        with pytest.raises(NotImplementedError):
            get_backend_packager(stub)(Path("in.gcode"), {}, Path("."), "t", "")


def test_bambu_footer_uses_park_y():
    footer = build_footer(
        {"pen_offset_x": 0.0, "pen_offset_y": -31.5, "park_y": 200.0, "pause_z_height": 30.0}
    )
    assert "Y168.50" in footer
    assert "nozzle at X10 Y200" in footer


def test_marker_aware_inference_and_z_feedrate_passthrough(tmp_path: Path):
    svg = tmp_path / "map.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="100mm" viewBox="0 0 100 100">'
        '<line x1="0" y1="10" x2="50" y2="10"/>'
        '<line x1="50" y1="10" x2="100" y2="10"/>'
        '<line x1="0" y1="50" x2="100" y2="50"/>'
        "</svg>",
        encoding="utf-8",
    )
    cfg = load_plotter_config(profile_name="dense")
    cfg["motion"]["z_feedrate"] = 1800.0  # verify wrapper does NOT clamp to 3600

    gcode_path, _, _ = generate_gcode_from_svg(
        svg_path=svg,
        output_path=tmp_path / "map.gcode",
        profile_name="dense",
        overrides={"motion": {"z_feedrate": 1800.0}},
    )
    archive = get_backend_packager("bambu")(
        gcode_path=gcode_path,
        machine_cfg=cfg["machine"],
        output_dir=tmp_path,
        stem_with_tag="map",
        gcode_text=gcode_path.read_text(encoding="utf-8"),
        motion_cfg=cfg["motion"],
    )
    wrapped = zipfile.ZipFile(archive).read("Metadata/plate_1.gcode").decode("utf-8")

    # Header/footer Z30 and startup safety Z6.00 must not pollute inferred profile
    prof = infer_gcode_profile(wrapped)
    assert prof.pen_down_z == pytest.approx(2.2)
    assert prof.pen_up_z == pytest.approx(3.0)
    assert prof.draw_feedrate == pytest.approx(3000.0)
    assert prof.travel_feedrate == pytest.approx(12000.0)
    assert prof.z_feedrate == pytest.approx(1800.0)

    strokes = parse_strokes(wrapped, (prof.pen_down_z + prof.pen_up_z) / 2.0)
    assert len(strokes) == 2

    assert TOOLPATH_START_MARKER in wrapped and TOOLPATH_END_MARKER in wrapped

    # Verify template Cube thumbnails/metadata were replaced with artwork data
    import io, json
    from PIL import Image
    with zipfile.ZipFile(archive) as z:
        plate_json = json.loads(z.read("Metadata/plate_1.json").decode("utf-8"))
        assert plate_json["bbox_objects"][0]["name"] == "map"
        assert plate_json["bbox_all"][2] > plate_json["bbox_all"][0]

        slice_xml = z.read("Metadata/slice_info.config").decode("utf-8")
        assert 'name="map"' in slice_xml
        assert 'layer_ranges="0 0"' in slice_xml

        thumb = Image.open(io.BytesIO(z.read("Metadata/plate_1.png")))
        assert thumb.size == (512, 512)
        assert thumb.getbbox() is not None  # non-empty rendered artwork thumbnail


def test_infer_gcode_profile_fallback():
    fallback = GCodeProfile(
        pen_down_z=1.5, pen_up_z=4.0, draw_feedrate=1500.0, travel_feedrate=5000.0, z_feedrate=2200.0
    )
    assert infer_gcode_profile("G1 X0 Y0\nG1 X10 Y10", default_profile=fallback) == fallback


def test_module_dependency_boundaries():
    out_vpype = subprocess.check_output(
        [
            sys.executable,
            "-c",
            "import sys, art_boundary_gcode, visualize_gcode; assert 'vpype' not in sys.modules; print('OK')",
        ]
    )
    assert out_vpype.strip() == b"OK"

    out_backends = subprocess.check_output(
        [
            sys.executable,
            "-c",
            "import sys, visualize_gcode, plotter_effects; "
            "assert 'vpype' not in sys.modules and 'backends' not in sys.modules; print('OK')",
        ]
    )
    assert out_backends.strip() == b"OK"
