"""
The stock zombies weapon donor: built once, only trusted when complete, rebuilt when stale.

Background (2026-09-15): a custom zombies map loads no zone that contains the core zombies weapons,
so they are built into the map from a dump of a stock zombies zone. The dump must use IWI images and
include physics presets -- both found by linking the core set against zm_nuked. It must also carry
the three stock scripts patch_zm calls into (zombie_coast v29: `give_ballistic_knife` unresolved), in
their patch-zone versions (zombie_coast v30: `_zm_melee_weapon::add_stub` unresolved).
"""

from __future__ import annotations

import json
from pathlib import Path

from codport.bo2.zombies_weapons import (
    CORE_SCRIPTS,
    DONOR_ASSET_TYPES,
    MARKER,
    donor_folder,
    donor_ready,
    ensure_weapon_donor,
)


class FakeRunner:
    def __init__(self, produce=True, animations=True, scripts=True):
        self.calls = []
        self.produce = produce
        self.animations = animations
        self.scripts = scripts

    def run(self, argv, timeout=None, label=None):
        self.calls.append([str(a) for a in argv])
        out = Path(argv[argv.index("-o") + 1])
        patch_dump = str(argv[-1]).endswith("_patch.ff")
        if self.produce and not patch_dump:
            (out / "weapons").mkdir(parents=True, exist_ok=True)
            (out / "weapons" / "m1911_zm").write_text("WEAPONFILE", encoding="utf-8")
            (out / "images").mkdir(parents=True, exist_ok=True)
            (out / "images" / "hud_icon.iwi").write_bytes(b"IWi")
            if self.animations:
                (out / "xanim").mkdir(parents=True, exist_ok=True)
                (out / "xanim" / "viewmodel_m1911_idle.cpxa").write_bytes(b"CPXA")
        if self.produce and self.scripts:
            for script in CORE_SCRIPTS:
                (out / script).parent.mkdir(parents=True, exist_ok=True)
                (out / script).write_bytes(b"PATCH" if patch_dump else b"BASE")


def _install(tmp_path: Path, patch: bool = True) -> tuple[Path, Path]:
    game = tmp_path / "bo2"
    (game / "zone" / "all").mkdir(parents=True)
    (game / "zone" / "all" / "zm_nuked.ff").write_bytes(b"ff")
    if patch:
        (game / "zone" / "all" / "zm_nuked_patch.ff").write_bytes(b"ff")
    unlinker = tmp_path / "Unlinker.exe"
    unlinker.write_bytes(b"exe")
    return game, unlinker


def test_the_donor_is_dumped_with_iwi_images_and_every_weapon_dependency_type(tmp_path):
    game, unlinker = _install(tmp_path)
    runner = FakeRunner()
    donor = ensure_weapon_donor(unlinker, runner, game, tmp_path / "cache")
    assert donor.ready and donor.built and donor.path == donor_folder(tmp_path / "cache")
    argv = runner.calls[0]
    assert argv[argv.index("--image-format") + 1] == "IWI"
    types = argv[argv.index("--include-assets") + 1].split(",")
    assert {"weapon", "xanim", "xmodel", "physpreset", "image", "script"} <= set(types)
    assert json.loads((donor.path / MARKER).read_text())["asset_types"] == list(DONOR_ASSET_TYPES)


def test_the_core_scripts_are_the_patch_zones_copies(tmp_path):
    game, unlinker = _install(tmp_path)
    runner = FakeRunner()
    donor = ensure_weapon_donor(unlinker, runner, game, tmp_path / "cache")
    assert runner.calls[1][-1].endswith("zm_nuked_patch.ff")
    assert runner.calls[1][runner.calls[1].index("--include-assets") + 1] == "script"
    assert all((donor.path / script).read_bytes() == b"PATCH" for script in CORE_SCRIPTS)


def test_without_a_patch_zone_the_base_scripts_are_used(tmp_path):
    game, unlinker = _install(tmp_path, patch=False)
    runner = FakeRunner()
    donor = ensure_weapon_donor(unlinker, runner, game, tmp_path / "cache")
    assert donor.ready and len(runner.calls) == 1
    assert all((donor.path / script).read_bytes() == b"BASE" for script in CORE_SCRIPTS)


def test_the_core_scripts_are_the_ones_patch_zm_calls_into():
    assert set(CORE_SCRIPTS) == {
        "maps/mp/zombies/_zm_melee_weapon.gsc",
        "maps/mp/zombies/_zm_weap_ballistic_knife.gsc",
        "maps/mp/zombies/_zm_weap_claymore.gsc",
    }


def test_a_ready_donor_is_reused_without_dumping_again(tmp_path):
    game, unlinker = _install(tmp_path)
    ensure_weapon_donor(unlinker, FakeRunner(), game, tmp_path / "cache")
    again = FakeRunner()
    donor = ensure_weapon_donor(unlinker, again, game, tmp_path / "cache")
    assert donor.ready and not donor.built and not again.calls


def test_a_dump_without_weapons_is_not_trusted(tmp_path):
    game, unlinker = _install(tmp_path)
    donor = ensure_weapon_donor(unlinker, FakeRunner(produce=False), game, tmp_path / "cache")
    assert not donor.ready and "no weapons" in donor.reason
    assert not donor_ready(donor_folder(tmp_path / "cache"))


def test_a_dump_without_the_core_scripts_is_not_trusted(tmp_path):
    game, unlinker = _install(tmp_path)
    donor = ensure_weapon_donor(unlinker, FakeRunner(scripts=False), game, tmp_path / "cache")
    assert not donor.ready and "scripts" in donor.reason


def test_a_hand_made_donor_is_not_trusted_and_not_touched(tmp_path):
    game, unlinker = _install(tmp_path)
    hand_made = donor_folder(tmp_path / "cache")
    (hand_made / "weapons").mkdir(parents=True)
    (hand_made / "images").mkdir()
    (hand_made / "images" / "x.dds").write_bytes(b"DDS")  # no marker, DDS only
    runner = FakeRunner()
    donor = ensure_weapon_donor(unlinker, runner, game, tmp_path / "cache")
    # rebuilt beside it: another build may link against the hand-made one
    assert donor.built and runner.calls and donor_ready(donor.path)
    assert donor.path != hand_made and (hand_made / "images" / "x.dds").read_bytes() == b"DDS"


def test_an_older_donor_version_is_rebuilt(tmp_path):
    game, unlinker = _install(tmp_path)
    folder = donor_folder(tmp_path / "cache")
    FakeRunner().run(["x", "-o", str(folder), "zm_nuked.ff"])
    (folder / MARKER).write_text(json.dumps({"version": 2, "asset_types": list(DONOR_ASSET_TYPES)}))
    runner = FakeRunner()
    donor = ensure_weapon_donor(unlinker, runner, game, tmp_path / "cache")
    assert donor.built and runner.calls
    assert all((folder / script).read_bytes() == b"PATCH" for script in CORE_SCRIPTS)


def test_a_dump_from_an_unlinker_without_the_animation_passthrough_is_not_trusted(tmp_path):
    game, unlinker = _install(tmp_path)
    donor = ensure_weapon_donor(unlinker, FakeRunner(animations=False), game, tmp_path / "cache")
    assert not donor.ready and "animations" in donor.reason


def test_a_missing_stock_zone_is_reported(tmp_path):
    unlinker = tmp_path / "Unlinker.exe"
    unlinker.write_bytes(b"exe")
    donor = ensure_weapon_donor(unlinker, FakeRunner(), tmp_path / "no_game", tmp_path / "cache")
    assert not donor.ready and "zm_nuked.ff" in donor.reason
