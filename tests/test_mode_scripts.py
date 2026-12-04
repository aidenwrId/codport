"""
A zombies map built for multiplayer keeps only its effects scripts (codport/gsc/mode_scripts.py).

The user's MP build of Coast translated its whole `_zombiemode` main script for multiplayer, which never
calls `_load::main` and names `_zm` scripts no multiplayer game loads.
"""

from __future__ import annotations

from codport.bo2.native_world import _mp_main_script
from codport.gsc.mode_scripts import multiplayer_skip_reason


def test_a_zombies_map_built_for_multiplayer_keeps_only_its_effects_scripts():
    keep = ["maps/mp/zombie_coast_fx.gsc", "clientscripts/mp/zombie_coast_fx.csc",
            "maps/mp/createfx/zombie_coast_fx.gsc", "maps/mp/createart/zombie_coast_art.gsc"]
    drop = ["maps/mp/zombie_coast.gsc", "maps/mp/zombie_coast_amb.gsc", "maps/mp/zombie_coast_eggs.gsc",
            "clientscripts/mp/zombie_coast.csc", "maps/mp/_zombiemode_weap_sickle.gsc"]
    for name in keep:
        assert multiplayer_skip_reason(name, "zombie_coast", "zombies", "mp") == ""
    for name in drop:
        assert multiplayer_skip_reason(name, "zombie_coast", "zombies", "mp")


def test_zombies_and_multiplayer_builds_keep_every_script():
    assert multiplayer_skip_reason("maps/mp/zombie_coast_eggs.gsc", "zombie_coast", "zombies", "zm") == ""
    assert multiplayer_skip_reason("maps/mp/mp_nuked_amb.gsc", "mp_nuked", "multiplayer", "mp") == ""


def test_the_dropped_entry_is_the_standard_multiplayer_one():
    body = _mp_main_script("maps/mp/zombie_coast.gsc", "zombie_coast", None)
    assert r"maps\mp\_load::main();" in body
    assert r"maps\mp\zombie_coast_fx::main();" in body
    assert "_zm" not in body


def test_a_port_under_its_own_name_calls_the_source_maps_effects():
    # A zombies map built for multiplayer beside its zombies port (build.output_map): the entry is the
    # port's own, the effects scripts were translated under the source's name.
    body = _mp_main_script("maps/mp/mp_coast.gsc", "mp_coast", None, "zombie_coast")
    assert r"maps\mp\zombie_coast_fx::main();" in body
    assert r"maps\mp\mp_coast_amb::main();" in body
    client = _mp_main_script("clientscripts/mp/mp_coast.csc", "mp_coast", None, "zombie_coast")
    assert r"clientscripts\mp\zombie_coast_fx::main();" in client


def test_the_output_name_defaults_to_the_source_maps():
    from codport.core.workspace import ProjectConfig

    config = ProjectConfig(source_map="zombie_coast")
    assert config.output_map_name() == "zombie_coast"
    config.build.output_map = "mp_coast"
    assert config.output_map_name() == "mp_coast"
    assert ProjectConfig.from_dict(config.to_dict()).build.output_map == "mp_coast"
