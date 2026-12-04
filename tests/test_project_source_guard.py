"""A run stops on a source it cannot read, and a project converts one map only.

An unreadable Xbox 360 Mob of the Dead pointed at an old zombie_coast project rebuilt zombie_coast for an hour:
the project's saved game and map stood in for the failed detection (2026-10-04).
"""

from types import SimpleNamespace

import codport.convert.pipeline as pipeline_module
from codport.convert.pipeline import Pipeline
from codport.core.workspace import Workspace


def _detection(engine: str, map_name: str):
    return SimpleNamespace(
        engine=engine, map_name=map_name, map_type="zombies", confidence=0.99 if engine else 0.0,
        warnings=[], input_kind="zone_folder", label=engine or "Unknown",
        supported_reason=lambda: "" if engine else "no engine identified",
        to_dict=lambda: {"engine": engine, "map": map_name},
    )


def _pipeline(tmp_path, monkeypatch, engine, map_name, saved_map="zombie_coast"):
    ws = Workspace.create(tmp_path / "project")
    ws.config.source_game = "t5"
    ws.config.source_map = saved_map
    ws.save()
    monkeypatch.setattr(pipeline_module, "detect", lambda source: _detection(engine, map_name))
    return Pipeline(ws, toolchain=SimpleNamespace())


def _codes(result):
    return [f.code for f in result.findings.all()] if hasattr(result.findings, "all") else \
        [f.code for f in result.findings]


def test_an_unreadable_source_stops_even_in_a_project_with_a_saved_map(tmp_path, monkeypatch):
    p = _pipeline(tmp_path, monkeypatch, "", "zm_prison")
    result = p.analyse(tmp_path)
    assert "DETECT_FAILED" in _codes(result)
    assert p.context.package is None


def test_a_project_refuses_another_map(tmp_path, monkeypatch):
    p = _pipeline(tmp_path, monkeypatch, "t5", "zombie_pentagon")
    result = p.analyse(tmp_path)
    assert "PROJECT_OTHER_MAP" in _codes(result)
    assert p.context.package is None
