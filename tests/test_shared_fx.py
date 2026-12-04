"""
Effects the map's scripts load from the source game's shared zones (codport/convert/shared_fx.py).

Regression for zombie_coast (2026-09-25): the box flare (`fx_zombie_coast_marker_fl`, common_zombie)
was dropped and `env/weather/fx_lightning_flash_single` -- in no zone Coast loads -- became a
first-person rifle muzzle flash.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from codport.convert.fx import convert_effects
from codport.convert.shared_fx import flat, merge_shared_effects, script_effects
from codport.core.errors import FindingLog


def _effect(root: Path, name: str, material: str = "", child: str = "") -> None:
    folder = root / "fxpkg" / flat(name)
    folder.mkdir(parents=True)
    elements = []
    if material:
        elements.append({"index": 0, "elemTypeName": "sprite", "visuals": {"kind": "material", "names": [material]}})
    if child:
        elements.append({"index": 1, "elemTypeName": "runner", "visuals": {"kind": "effect", "names": [child]}})
    (folder / "effect.json").write_text(json.dumps({"codportFxPackage": 1, "name": name, "elements": elements}))


def test_the_scripts_effects_are_read_without_comments(tmp_path: Path):
    (tmp_path / "maps").mkdir()
    (tmp_path / "maps" / "m_fx.gsc").write_text(
        'main()\n{\n\ta = loadfx( "maps/zombie/fx_a" );\n\t// b = loadfx( "maps/zombie/fx_b" );\n'
        '\t/* c = LoadFX("fx_c"); */\n\td = LoadFX("env/fx_d");\n}\n')
    assert script_effects(tmp_path) == {"maps/zombie/fx_a", "env/fx_d"}


def test_a_shared_effect_is_merged_with_its_children_and_materials_and_an_absent_one_is_reported(tmp_path: Path):
    extracted, shared = tmp_path / "map", tmp_path / "common_zombie"
    _effect(extracted, "maps/zombie/fx_own")
    _effect(shared, "maps/zombie/fx_zombie_coast_marker_fl", material="mc/gfx_flare", child="misc/fx_spark")
    _effect(shared, "misc/fx_spark")
    (shared / "materials" / "mc").mkdir(parents=True)
    (shared / "materials" / "mc" / "gfx_flare.json").write_text(json.dumps({"techniqueSet": "effect_add"}))
    (shared / "techniquesets").mkdir()
    (shared / "techniquesets" / "effect_add.json").write_text("{}")
    in_zone = {"common_zombie": {"maps/zombie/fx_zombie_coast_marker_fl", "misc/fx_spark"}}
    report = merge_shared_effects(
        extracted, {"maps/zombie/fx_own", "maps/zombie/fx_zombie_coast_marker_fl", "env/weather/fx_lightning_flash_single"},
        ["patch", "common_zombie"], lambda zone, fx: fx in in_zone.get(zone, set()),
        lambda zone: shared if zone == "common_zombie" else None)
    assert report.merged == {"maps/zombie/fx_zombie_coast_marker_fl": "common_zombie", "misc/fx_spark": "common_zombie"}
    assert report.absent == ["env/weather/fx_lightning_flash_single"]
    assert (extracted / "fxpkg" / "maps@zombie@fx_zombie_coast_marker_fl" / "effect.json").is_file()
    assert (extracted / "materials" / "mc" / "gfx_flare.json").is_file()
    assert (extracted / "techniquesets" / "effect_add.json").is_file()


def test_an_effect_absent_from_the_source_gets_no_guess_only_a_namesake():
    database = SimpleNamespace(stock_fx={"weapon/muzzleflashes/fx_muz_ar_flash_1p_4_arc_mb", "misc/fx_zombie_eye_single"},
                               linkable_models=set())
    context = SimpleNamespace(bo2db=database, scratch={})
    summary = convert_effects({"env/weather/fx_lightning_flash_single", "misc/fx_zombie_eye_single"}, context,
                              FindingLog(), {}, absent_in_source={"env/weather/fx_lightning_flash_single",
                                                                  "misc/fx_zombie_eye_single"})
    assert "env/weather/fx_lightning_flash_single" not in summary.rewrites
    assert summary.rewrites.get("misc/fx_zombie_eye_single") == "misc/fx_zombie_eye_single"


def test_black_ops_perk_lights_are_carried_from_its_shared_zones():
    # Black Ops' shared perk script loads them, no map script does: without them the lights were Black Ops
    # II's donor copies, twice as bright (zombie_coast v160, "overall perk lighting is too bright").
    from codport.bo2.zombies_perks import PERK_LIGHT_FX
    from codport.convert.shared_fx import shared_script_effects

    wanted = shared_script_effects("T5", "zm")
    assert "misc/fx_zombie_cola_jugg_on" in wanted and "misc/fx_zombie_cola_revive_on" in wanted
    assert wanted == set(PERK_LIGHT_FX)
    assert shared_script_effects("t5", "mp") == set() and shared_script_effects("iw5", "zm") == set()
