"""
A zombies port builds a stock map's arsenal, not just the seven weapons that keep it alive.

Measured on zombie_coast, 2026-09-15: the map loaded and had no guns, no wall buys, no box
and no upgrades, and the console listed 135 distinct `Could not load weapon` names -- the
arsenal the shared zombies scripts precache. 134 of the 135 exist somewhere in Black Ops II.

The zones a custom zombies map loads contain **one** weapon between them, while every stock
zombies map's own zone carries 86 to 129 (zm_nuked 98, zm_transit 107, zm_highrise 108,
zm_buried 109, zm_tomb 129, zm_prison 86). Carrying an arsenal that size is what a stock map
does, so the donor dump's own weapon list is what a port carries.
"""

from __future__ import annotations

from pathlib import Path

from codport.bo2.zombies_weapons import WeaponDonor, resolve_weapon_zones
from codport.convert.pipeline import ZOMBIES_WEAPONS, Pipeline


class _Listing:
    def __init__(self, weapons):
        self._weapons = set(weapons)

    def contains(self, kind, name):
        return kind == "weapon" and name in self._weapons


class _Index:
    """Stands in for ZoneIndex: zone stem -> the weapons that zone contains."""

    def __init__(self, zones):
        self._zones = zones

    def listing(self, ff):
        return _Listing(self._zones.get(ff.stem, ()))


def _donor(tmp_path, weapons):
    folder = tmp_path / "zm_nuked"
    (folder / "weapons").mkdir(parents=True)
    for name in weapons:
        (folder / "weapons" / name).write_bytes(b"")
    return WeaponDonor(path=folder)


def test_the_arsenal_is_the_donor_zones_own_weapon_list(tmp_path):
    donor = _donor(tmp_path, ["ak74u_zm", "ak74u_upgraded_zm", "ray_gun_zm", "m1911_zm"])

    arsenal = Pipeline._zombies_arsenal(object(), donor)

    for core in ZOMBIES_WEAPONS:
        assert core in arsenal, f"{core} keeps the map from dying at load"
    assert "ray_gun_zm" in arsenal, "a port with no arsenal has nothing to buy or upgrade"
    assert "ak74u_upgraded_zm" in arsenal
    assert arsenal.count("m1911_zm") == 1, "a weapon in both lists must be declared once"


def test_without_a_donor_only_the_core_set_is_declared():
    arsenal = Pipeline._zombies_arsenal(object(), WeaponDonor(reason="no Unlinker"))
    assert arsenal == list(ZOMBIES_WEAPONS)


def test_a_weapon_is_taken_from_the_first_donor_zone_that_has_it(tmp_path):
    game = tmp_path / "game"
    (game / "zone" / "all").mkdir(parents=True)
    for zone in ("zm_nuked", "zm_tomb"):
        (game / "zone" / "all" / f"{zone}.ff").write_bytes(b"")
    index = _Index({"zm_nuked": {"m1911_zm"}, "zm_tomb": {"staff_fire_zm"}})

    found, missing = resolve_weapon_zones(["m1911_zm", "staff_fire_zm", "cz75_zm"], index, game)

    assert found == {"m1911_zm": "zm_nuked", "staff_fire_zm": "zm_tomb"}
    # Call of the Dead's own guns are in Black Ops only; they are reported, never guessed at.
    assert missing == ["cz75_zm"]


def test_donor_images_are_filled_from_another_zone_when_the_data_is_missing(tmp_path):
    """
    A weapon's material can name an image its own zone has no data for.

    zm_nuked's dump produced 1,419 images without `hud_mp_firerate_auto`, so
    `hk416_upgraded_zm` would not link -- and the HK416, LSAT and Ray Gun were each lost to a
    HUD icon. common_mp carries the data.
    """
    from codport.bo2.zombies_weapons import DONOR_IMAGE_FILL_ZONES, _fill_donor_images

    game = tmp_path / "game"
    (game / "zone" / "all").mkdir(parents=True)
    for zone in DONOR_IMAGE_FILL_ZONES:
        (game / "zone" / "all" / f"{zone}.ff").write_bytes(b"")

    staging = tmp_path / "donor"
    (staging / "images").mkdir(parents=True)
    (staging / "images" / "weapon_skin.iwi").write_bytes(b"from the donor zone")

    class _Runner:
        def run(self, argv, **kwargs):
            out = Path(argv[argv.index("-o") + 1]) / "images"
            out.mkdir(parents=True, exist_ok=True)
            (out / "hud_mp_firerate_auto.iwi").write_bytes(b"filled")
            (out / "weapon_skin.iwi").write_bytes(b"a different zone's copy")

    added = _fill_donor_images(Path("unlinker.exe"), _Runner(), game, staging)

    assert added == 1
    assert (staging / "images" / "hud_mp_firerate_auto.iwi").is_file()
    assert (staging / "images" / "weapon_skin.iwi").read_bytes() == b"from the donor zone", \
        "the donor zone's own copy of an image must win"
    assert not list(staging.parent.glob("*.fill-*")), "the scratch dump is cleaned up"
