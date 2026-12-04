"""
A client script's animations must exist in the server's copy of the tree
(codport/convert/pipeline.py `_reference_client_animations`, output_audit).

Regression for zombie_coast v58 (2026-09-25), in game: `Client Script uses anim 'pb_zombie_zipline_loop'
from tree 'zombie_coast' that doesn't exist on the server` -- the zipline's client script travelled,
its server half was rebuilt without the tree, so only the flinger's animations were on the server.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from codport.convert.pipeline import Pipeline
from codport.core.errors import FindingLog
from codport.validate.output_audit import client_animations_missing_on_server

SERVER = ('#using_animtree( "zombie_coast" );\nflinger_init()\n{\n\tlevel.a = %pb_rifle_stand_flinger_flail;\n}\n')
CLIENT = ('#using_animtree("zombie_coast");\nzipline_init()\n{\n\tlevel.b = %pb_zombie_zipline_loop;\n'
          '\tlevel.c = %pb_rifle_stand_flinger_flail;\n}\n')


def _raw(tmp_path: Path) -> Path:
    raw = tmp_path / "zone_raw"
    (raw / "animtrees").mkdir(parents=True)
    (raw / "animtrees" / "zombie_coast.atr").write_text("pb_zombie_zipline_loop\npb_rifle_stand_flinger_flail\n")
    (raw / "maps" / "mp").mkdir(parents=True)
    (raw / "maps" / "mp" / "zombie_coast.gsc").write_text("main()\n{\n}\n")
    (raw / "maps" / "mp" / "zombie_coast_flinger.gsc").write_text(SERVER)
    (raw / "clientscripts" / "mp").mkdir(parents=True)
    (raw / "clientscripts" / "mp" / "zombie_coast_player_zipline.csc").write_text(CLIENT)
    return raw


def test_a_client_only_animation_blocks(tmp_path: Path):
    assert client_animations_missing_on_server(_raw(tmp_path), {"zombie_coast"}) == {"zombie_coast": ["pb_zombie_zipline_loop"]}


def test_the_missing_references_are_added_to_the_main_server_script(tmp_path: Path):
    raw = _raw(tmp_path)
    stub = SimpleNamespace(workspace=SimpleNamespace(zone_raw=raw, config=SimpleNamespace(source_map="zombie_coast")),
                           result=SimpleNamespace(findings=FindingLog()), context=SimpleNamespace(findings=FindingLog()))
    Pipeline._reference_client_animations(stub)
    main = (raw / "maps" / "mp" / "zombie_coast.gsc").read_text()
    assert '#using_animtree( "zombie_coast" );' in main and "dummy_anim_ref = %pb_zombie_zipline_loop;" in main
    assert main.index("main()") < main.index("#using_animtree")          # governs only the added function
    assert client_animations_missing_on_server(raw, {"zombie_coast"}) == {}


def test_a_previous_builds_script_the_zone_does_not_ship_is_not_checked(tmp_path):
    raw = _raw(tmp_path)
    shipped = {p.relative_to(raw).as_posix().lower() for p in raw.rglob("*.gsc")}
    assert client_animations_missing_on_server(raw, {"zombie_coast"}, shipped) == {}
