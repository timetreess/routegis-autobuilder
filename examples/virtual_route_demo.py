"""Build the public web-map demo from a fictional route drawing.

Run from the repository root after installing the package:

    python examples/virtual_route_demo.py --output site

The script writes a fictional DXF (``virtual_route.dxf``) and fictional spatial
layers, runs the normal project build offline through ``FixtureProvider`` and
copies the standalone HTML web map to ``<output>/index.html``. No company
drawing, API key or network access is used. Every surrounding layer is synthetic
and its source label is rewritten so the page never credits a real publisher.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import re
import shutil
import tempfile
from pathlib import Path

import ezdxf
from shapely import affinity
from shapely.geometry import LineString, MultiLineString, MultiPoint, MultiPolygon, Point, Polygon, mapping
from shapely.ops import unary_union

from routegis.app.project_service import ProjectService
from routegis.cli import FixtureProvider
from routegis.config import load_profile
from routegis.models import ProjectConfig
from routegis.web_map import _script_json

CRS = "EPSG:5186"
# Arbitrary origin in central Korea. The route and every layer are invented.
ORIGIN_X, ORIGIN_Y = 266900.0, 472600.0
PROJECT_NAME = "가상노선 데모"
PAGE_TITLE = "가상 노선 데모 · 실제 사업·공간정보 아님"
SAMPLE_NOTE = "가상 샘플 데이터(실제 공간정보 아님)"
BUFFER_M = 500.0

# Tangent - circular curve (R = 2,000 m) - tangent, about 5.7 km long.
TANGENT_A = ((-2800.0, -400.0), (-700.0, -400.0))
CURVE_CENTER, CURVE_RADIUS, CURVE_START, CURVE_END = (-700.0, 1600.0), 2000.0, 270.0, 300.0
TANGENT_B_LENGTH = 2600.0


def _absolute(x: float, y: float) -> tuple[float, float]:
    return ORIGIN_X + x, ORIGIN_Y + y


def _curve_point(angle: float) -> tuple[float, float]:
    radians = math.radians(angle)
    return (CURVE_CENTER[0] + CURVE_RADIUS * math.cos(radians),
            CURVE_CENTER[1] + CURVE_RADIUS * math.sin(radians))


def _centerline() -> LineString:
    curve = [_curve_point(CURVE_START + (CURVE_END - CURVE_START) * step / 40) for step in range(41)]
    end = curve[-1]
    heading = math.radians(CURVE_END + 90)
    tangent_b = (end[0] + TANGENT_B_LENGTH * math.cos(heading), end[1] + TANGENT_B_LENGTH * math.sin(heading))
    points = [TANGENT_A[0], *curve, tangent_b]
    return LineString([_absolute(*point) for point in points])


def write_drawing(path: Path) -> LineString:
    """Write a small R2010 DXF: centerline, road edges and station labels."""
    centerline = _centerline()
    document = ezdxf.new("R2010", setup=True)
    document.header["$INSUNITS"] = 6  # metres
    document.layers.add("CENTER", color=1)
    document.layers.add("ROAD_EDGE", color=8)
    document.layers.add("STA", color=3)
    model = document.modelspace()

    start, curve_start = (_absolute(*point) for point in TANGENT_A)
    model.add_lwpolyline([start, curve_start], dxfattribs={"layer": "CENTER"})
    model.add_arc(_absolute(*CURVE_CENTER), CURVE_RADIUS, CURVE_START, CURVE_END, dxfattribs={"layer": "CENTER"})
    model.add_lwpolyline(list(centerline.coords)[-2:], dxfattribs={"layer": "CENTER"})

    for offset in (-10.0, 10.0):
        edge = centerline.offset_curve(offset)
        model.add_lwpolyline(list(edge.coords), dxfattribs={"layer": "ROAD_EDGE"})

    for station in range(0, int(centerline.length) + 1, 500):
        point = centerline.interpolate(station)
        label = f"STA.{station // 1000}+{station % 1000:03d}"
        model.add_text(label, height=12, dxfattribs={"layer": "STA"}).set_placement((point.x + 20, point.y + 20))

    path.parent.mkdir(parents=True, exist_ok=True)
    document.saveas(path)
    return centerline


def _feature(feature_id: str, geometry, **properties) -> dict:
    return {"type": "Feature", "id": feature_id, "geometry": mapping(geometry),
            "properties": {**properties, "비고": SAMPLE_NOTE}}


def _ellipse(x: float, y: float, width: float, height: float, angle: float) -> Polygon:
    shape = affinity.scale(Point(_absolute(x, y)).buffer(1, quad_segs=24), width / 2, height / 2)
    return affinity.rotate(shape, angle)


def _parcels(centerline: LineString) -> list[dict]:
    """Jittered grid parcels within 300 m of the centerline."""
    rng = random.Random(20261214)
    labels = ("개인", "개인", "개인", "국유지", "도유지", "군유지", "법인", "종중")
    min_x, min_y, max_x, max_y = centerline.buffer(400).bounds
    width, height = 140.0, 100.0
    columns, rows = int((max_x - min_x) // width) + 1, int((max_y - min_y) // height) + 1
    vertex = {(column, row): (min_x + column * width + rng.uniform(-25, 25), min_y + row * height + rng.uniform(-20, 20))
              for column in range(columns + 1) for row in range(rows + 1)}
    features = []
    for column in range(columns):
        for row in range(rows):
            cell = Polygon([vertex[(column, row)], vertex[(column + 1, row)],
                            vertex[(column + 1, row + 1)], vertex[(column, row + 1)]])
            if cell.centroid.distance(centerline) > 300:
                continue
            number = len(features) + 1
            features.append(_feature(f"virtual-parcel-{number}", MultiPolygon([cell]),
                                     data_id="dt_d160", pnu=f"가상-{number:04d}", lbl=rng.choice(labels)))
    return features


def write_spatial_fixture(path: Path, centerline: LineString) -> Path:
    """Write fictional layers for the basic_route profile in FixtureProvider format."""
    grade1 = _ellipse(-1900, 150, 520, 300, 15)
    grade2 = _ellipse(-1850, 130, 1000, 620, 15)
    grade3 = _ellipse(-1700, 50, 1700, 1050, 10)
    grade3_east = _ellipse(2300, 300, 900, 600, -20)
    ecology = [
        _feature("virtual-eczm-1", MultiPolygon([grade1]), eczm_grad="1"),
        _feature("virtual-eczm-2", MultiPolygon([grade2.difference(grade1)]), eczm_grad="2"),
        _feature("virtual-eczm-3", MultiPolygon([grade3.difference(grade2)]), eczm_grad="3"),
        _feature("virtual-eczm-4", MultiPolygon([grade3_east]), eczm_grad="3"),
    ]

    heritage_site = affinity.rotate(Polygon([_absolute(1320, 790), _absolute(1580, 790),
                                             _absolute(1580, 960), _absolute(1320, 960)]), 30)
    heritage = [
        _feature("virtual-heritage-1", MultiPolygon([heritage_site]), data_id="lt_c_uo301", name="가상 유적 지정구역"),
        _feature("virtual-heritage-2", MultiPolygon([heritage_site.buffer(200, join_style=2).difference(heritage_site)]),
                 data_id="lt_c_uo301", name="가상 유적 보호구역"),
    ]

    power_route = LineString([_absolute(-2600, 900), _absolute(-1350, -400), _absolute(-100, -1700)])
    power_line = [_feature("virtual-way-1", MultiLineString([power_route]), type="way", id="virtual-1",
                           tags={"power": "line", "voltage": "154000", "name": "가상 154kV 선로"})]
    supports = [
        _feature(f"virtual-node-{index + 1}", MultiPoint([power_route.interpolate(distance)]), type="node", id=f"virtual-{index + 1}",
                 tags={"power": "tower", "ref": f"No.{index + 1}"})
        for index, distance in enumerate(range(0, int(power_route.length) + 1, 350))
    ]

    river_axis = LineString([_absolute(*point) for point in
                             ((1050, -1300), (1300, -800), (1150, -100), (1400, 600), (1250, 1400), (1450, 1900))])
    river = unary_union([river_axis.buffer(45, quad_segs=8)])
    river_area = [_feature("virtual-river-1", MultiPolygon([river]), type="way", id="virtual-river-1",
                           tags={"natural": "water", "water": "river", "name": "가상천"})]

    payload = {"crs": CRS, "layers": {
        "ecology_nature": {"type": "FeatureCollection", "features": ecology},
        "land_ownership": {"type": "FeatureCollection", "features": _parcels(centerline)},
        "heritage_protection": {"type": "FeatureCollection", "features": heritage},
        "power_line": {"type": "FeatureCollection", "features": power_line},
        "power_support": {"type": "FeatureCollection", "features": supports},
        "river_area": {"type": "FeatureCollection", "features": river_area},
    }}
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _relabel_as_sample(html_path: Path) -> None:
    """Replace real publisher/license labels with the sample-data notice."""
    text = html_path.read_text(encoding="utf-8")
    pattern = re.compile(r'(<script id="routegis-config" type="application/json">)(.*?)(</script>)', re.S)
    match = pattern.search(text)
    if match is None:
        raise RuntimeError("웹 지도 설정을 찾을 수 없습니다.")
    config = json.loads(match.group(2))
    config["title"] = PAGE_TITLE
    for entry in config["layers"]:
        if entry.get("metadata"):
            entry["metadata"] = {"name": entry["metadata"].get("name", entry["name"]),
                                 "publisher": "RouteGIS AutoBuilder 데모", "attribution": SAMPLE_NOTE}
    text = text[:match.start(2)] + _script_json(config) + text[match.end(2):]
    text = text.replace("<title>RouteGIS 웹 지도</title>", f"<title>{PAGE_TITLE}</title>", 1)
    html_path.write_text(text, encoding="utf-8")


def build_demo(output: Path) -> Path:
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="routegis-demo-") as directory:
        work = Path(directory)
        drawing = work / "virtual_route.dxf"
        centerline = write_drawing(drawing)
        fixture = write_spatial_fixture(work / "virtual_spatial.json", centerline)
        config = ProjectConfig(
            project_name=PROJECT_NAME, source_drawing=drawing, source_layers=(), source_crs=CRS,
            output_crs=CRS, buffer_distance=BUFFER_M, selected_layers=tuple(load_profile("basic_route")),
            output_directory=work / "projects", project_type="non_linear",
        )
        result = ProjectService().build(config, provider=FixtureProvider(fixture), use_native_project=False)
        page = output / "index.html"
        shutil.copyfile(result.web_map_html, page)
        shutil.copyfile(drawing, output / drawing.name)
    _relabel_as_sample(page)
    return page


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="가상 노선 DXF로 공개 데모용 단일 HTML 웹 지도를 만듭니다.")
    parser.add_argument("--output", type=Path, default=Path("site"), help="index.html과 가상 DXF를 쓸 폴더")
    args = parser.parse_args(argv)
    print(build_demo(args.output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
