"""
A zombies map's spawns are script structs, not spawn classes.

Regression for zombie_coast v27: the build stopped on MAPENTS_NO_SPAWNS although the shipped
entities hold four `initial_spawn_points` structs, which is what Black Ops II's zombies gametype
spawns players on.
"""

from __future__ import annotations

from types import SimpleNamespace

from codport.validate.validators import MapEntsValidator

BASE = '{\n"classname" "worldspawn"\n}\n{\n"classname" "mp_global_intermission"\n}\n'


def _codes(monkeypatch, ents: str) -> set[str]:
    monkeypatch.setattr(MapEntsValidator, "_compiled_ents", staticmethod(lambda context: ents))
    return {finding.code for finding in MapEntsValidator().validate(SimpleNamespace())}


def test_initial_spawn_points_count_as_spawns(monkeypatch):
    ents = BASE + '{\n"classname" "script_struct"\n"targetname" "initial_spawn_points"\n}\n'
    assert "MAPENTS_NO_SPAWNS" not in _codes(monkeypatch, ents)


def test_multiplayer_spawn_classes_still_count(monkeypatch):
    assert "MAPENTS_NO_SPAWNS" not in _codes(monkeypatch, BASE + '{\n"classname" "mp_tdm_spawn"\n}\n')


def test_a_map_with_neither_is_still_reported(monkeypatch):
    assert "MAPENTS_NO_SPAWNS" in _codes(monkeypatch, BASE)
