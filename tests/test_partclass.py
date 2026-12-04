"""A built zone always gets a bone -> hit location table, source models' own entries first."""

import json
from pathlib import Path

from codport.bo2.partclass import DEFAULT, write_table


def test_table_merges_source_models_over_default(tmp_path: Path):
    a = tmp_path / "a.json"
    b = tmp_path / "b.json"
    a.write_text(json.dumps({"partClassification": {"J_Head": "neck", "j_custom": "gun", "j_spine4": "none"}}))
    b.write_text(json.dumps({"partClassification": {"j_head": "neck", "j_custom": "gun", "tag_x": "not_a_hitloc"}}))

    path, rows, measured = write_table(tmp_path / "zone", [a, b, tmp_path / "missing.json"])

    table = dict(line.split(",") for line in path.read_text().splitlines())
    assert table["j_head"] == "neck"          # a source model overrides the default
    assert table["j_custom"] == "gun"         # and adds bones the default lacks
    assert "tag_x" not in table               # unknown hit locations are ignored
    assert table["j_spine4"] == dict(DEFAULT)["j_spine4"]  # "none" does not override
    assert measured == 2
    assert rows == len(set(dict(DEFAULT)) | {"j_custom"})


def test_default_alone_classifies_the_head(tmp_path: Path):
    path, _, measured = write_table(tmp_path, [])
    table = dict(line.split(",") for line in path.read_text().splitlines())
    assert measured == 0 and table["j_head"] == "head"
