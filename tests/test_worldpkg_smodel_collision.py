"""
Static-model collision travels in `clip_smodel_collision.json`, keyed by the
clipmap's own model index. A package dumped before the world Unlinker wrote it
must read as "not recorded", never as "no collision".
"""

from __future__ import annotations

import json

import pytest

from codport.formats.worldpkg import WorldPackage, WorldPackageError


def _package(tmp_path, *, side_car=True, text=None):
    manifest = {
        "codportWorldPackage": 1, "asset": "clipmap", "sourceGame": "T5",
        "name": "maps/mp/mp_test.d3dbsp", "models": ["p_crate", "p_barrel"],
    }
    if side_car:
        manifest["staticModelCollision"] = {"file": "clip_smodel_collision.json", "models": 1}
        body = text if text is not None else json.dumps({
            "codportWorldPackage": 1,
            "models": [{"name": "p_barrel", "index": 1, "contents": 1, "collSurfs": [],
                        "collmaps": [{"contents": 1, "geoms": []}]}],
        })
        (tmp_path / "clip_smodel_collision.json").write_text(body)
    (tmp_path / "clipmap.json").write_text(json.dumps(manifest))
    return WorldPackage.load(tmp_path)


def test_collision_is_read_by_clip_model_index(tmp_path):
    pkg = _package(tmp_path)
    assert pkg.clip_model_names == ["p_crate", "p_barrel"]
    collision = pkg.read_static_model_collision()
    assert list(collision) == [1]
    assert collision[1]["name"] == "p_barrel"


def test_a_package_without_the_side_car_records_nothing(tmp_path):
    assert _package(tmp_path, side_car=False).read_static_model_collision() == {}


def test_a_corrupt_side_car_is_an_error_not_an_empty_map(tmp_path):
    pkg = _package(tmp_path, text="{not json")
    with pytest.raises(WorldPackageError):
        pkg.read_static_model_collision()
