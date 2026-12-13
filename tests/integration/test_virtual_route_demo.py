import importlib.util
import json
import re
from pathlib import Path

import ezdxf

SCRIPT = Path(__file__).resolve().parents[2] / "examples" / "virtual_route_demo.py"


def _load_demo():
    spec = importlib.util.spec_from_file_location("virtual_route_demo", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_virtual_route_demo_builds_relabelled_standalone_page(tmp_path):
    demo = _load_demo()
    page = demo.build_demo(tmp_path / "site")

    text = page.read_text(encoding="utf-8")
    config = json.loads(re.search(r'<script id="routegis-config" type="application/json">(.*?)</script>', text, re.S).group(1))
    layers = {item["id"]: item for item in config["layers"]}
    assert config["title"] == demo.PAGE_TITLE
    assert f"<title>{demo.PAGE_TITLE}</title>" in text
    assert set(layers) == {"linework", "route_buffer", "ecology_nature", "land_ownership",
                           "heritage_protection", "power_line", "power_support", "river_area"}
    assert all(item["status"] == "success" and item["count"] > 0 for item in layers.values())
    # Synthetic layers must never be credited to a real publisher.
    for item in layers.values():
        assert item["metadata"] in ({}, {"name": item["name"], "publisher": "RouteGIS AutoBuilder 데모",
                                         "attribution": demo.SAMPLE_NOTE})
    assert "OpenStreetMap contributors" not in text and "국립생태원" not in text
    assert str(tmp_path) not in text

    drawing = page.parent / "virtual_route.dxf"
    layer_names = {entity.dxf.layer for entity in ezdxf.readfile(drawing).modelspace()}
    assert layer_names == {"CENTER", "ROAD_EDGE", "STA"}
