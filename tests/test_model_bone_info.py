"""The source model's per-bone hit boxes ride into the Black Ops II model."""

import json
from types import SimpleNamespace

from codport.convert.models import ModelConverter


def _model(tmp_path, data):
    path = tmp_path / "c_zom_body.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return SimpleNamespace(source_path=str(path))


def test_bone_boxes_carried_by_name(tmp_path):
    model = _model(tmp_path, {"boneInfo": {
        "j_head": {"min": [-1.0, -4.7, -3.5], "max": [7.8, 4.0, 3.5], "offset": [3.4, -0.35, 0.0],
                   "radiusSquared": 34.6, "collmap": 0},
        "j_spine4": {"min": [0, 0, 0], "max": [0, 0, 0], "offset": [0, 0, 0], "radiusSquared": 0.0, "collmap": 0},
    }})
    out = ModelConverter._source_bone_info(model)
    assert out["j_head"] == {"min": [-1.0, -4.7, -3.5], "max": [7.8, 4.0, 3.5], "offset": [3.4, -0.35, 0.0],
                             "radiusSquared": 34.6}
    # An empty box is the source's own "no box here", not a gap for the linker to fill.
    assert out["j_spine4"]["radiusSquared"] == 0.0


def test_malformed_or_missing_boxes_skipped(tmp_path):
    model = _model(tmp_path, {"boneInfo": {"j_neck": {"min": [1, 2], "max": [0, 0, 0], "offset": [0, 0, 0],
                                                      "radiusSquared": 1.0},
                                           "j_knee_le": {"min": [0, 0, 0]}}})
    assert ModelConverter._source_bone_info(model) == {}
    assert ModelConverter._source_bone_info(SimpleNamespace(source_path="")) == {}
    assert ModelConverter._source_bone_info(_model(tmp_path, {})) == {}


def test_audit_flags_models_without_source_boxes(tmp_path):
    from codport.validate.output_audit import check_model_bone_boxes

    port, source = tmp_path / "port", tmp_path / "source"
    port.mkdir(); source.mkdir()
    box = {"min": [0, 0, 0], "max": [1, 1, 1], "offset": [0.5, 0.5, 0.5], "radiusSquared": 0.75}
    (source / "a.json").write_text(json.dumps({"boneInfo": {"j_head": box}}), encoding="utf-8")
    (source / "b.json").write_text(json.dumps({"boneInfo": {"j_head": box}}), encoding="utf-8")
    (port / "a.json").write_text(json.dumps({"boneInfo": {"j_head": box}}), encoding="utf-8")
    (port / "b.json").write_text(json.dumps({}), encoding="utf-8")
    result = check_model_bone_boxes(port, source)
    assert result["compared"] == 2 and result["missing"] == ["b"] and not result["ok"]
