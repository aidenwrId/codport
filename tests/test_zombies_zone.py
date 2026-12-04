"""
The core weapons a zombies map cannot load without, and how they reach its zone.

Black Ops II falls back to `defaultweapon_mp` whenever a weapon asset it wants is missing. A zone
that cannot answer dies on the *fallback*, which reports the fallback's name and hides the real
cause::

    COM_ERROR (1)
    Could not load default asset 'defaultweapon_mp' for asset type 'weapon'

Regression, zombie_coast 2026-09-15: the weapons were *referenced*, which links, but none of them is
in a zone a custom zombies map loads -- only inside stock zombies map zones -- and the map died on
`death_self_zm`. They are now built from a stock zm_nuked dump; without one they stay referenced
and that is reported as an error. Multiplayer maps need none of this.
"""

from __future__ import annotations

from types import SimpleNamespace

from codport.bo2.schema import AssetType
from codport.bo2.zombies_weapons import WeaponDonor
from codport.bo2.zone_writer import ZoneFile
from codport.core.errors import FindingLog


def _pipeline(donor: WeaponDonor | None = None):
    from codport.convert.pipeline import Pipeline

    pipeline = Pipeline.__new__(Pipeline)
    pipeline.context = SimpleNamespace(scratch={})
    pipeline.result = SimpleNamespace(findings=FindingLog())
    if donor is not None:
        pipeline._zombies_weapon_donor = lambda: donor
    return pipeline


def declare(mode: str, pipeline=None) -> ZoneFile:
    """Run the rule under test against a fresh zone."""
    from codport.convert.pipeline import Pipeline

    zone = ZoneFile(zone_name="probe")
    zone.map_type = mode
    if mode == "ZM":
        Pipeline._declare_zombies_defaults(pipeline or Pipeline.__new__(Pipeline), zone)
    return zone


def weapon_entries(zone: ZoneFile) -> list:
    return [e for e in zone.entries if e.asset_type is AssetType.WEAPON]


class TestZombiesDefaults:
    def test_a_zombies_zone_declares_the_fallback_and_the_starting_loadout(self):
        names = [e.name for e in weapon_entries(declare("ZM"))]
        assert "defaultweapon_mp" in names
        assert "m1911_zm" in names and "frag_grenade_zm" in names
        assert "death_self_zm" in names

    def test_with_a_stock_donor_the_weapons_are_built_not_referenced(self, tmp_path):
        pipeline = _pipeline(WeaponDonor(path=tmp_path / "donors" / "zm_nuked"))
        zone = declare("ZM", pipeline)
        assert weapon_entries(zone) and not any(e.reference for e in weapon_entries(zone))
        text = zone.render()
        assert "weapon,defaultweapon_mp" in text and "weapon,,defaultweapon_mp" not in text
        assert pipeline.context.scratch["weapon_donor"] == str(tmp_path / "donors" / "zm_nuked")

    def test_without_a_donor_they_stay_referenced_and_the_failure_is_reported(self):
        pipeline = _pipeline(WeaponDonor(reason="no Unlinker is available to dump the stock zombies zone"))
        zone = declare("ZM", pipeline)
        assert all(e.reference for e in weapon_entries(zone))
        assert "weapon,,defaultweapon_mp" in zone.render()
        assert any(f.code == "ZM_WEAPONS_NOT_BUILT" for f in pipeline.result.findings)
        assert "weapon_donor" not in pipeline.context.scratch

    def test_a_multiplayer_zone_declares_no_weapon(self):
        assert weapon_entries(declare("MP")) == []

    def test_declaring_twice_lists_each_weapon_once_and_a_later_donor_builds_them(self, tmp_path):
        from codport.convert.pipeline import Pipeline

        zone = ZoneFile(zone_name="probe")
        Pipeline._declare_zombies_defaults(_pipeline(WeaponDonor(reason="none yet")), zone)
        before = len(weapon_entries(zone))
        Pipeline._declare_zombies_defaults(_pipeline(WeaponDonor(path=tmp_path)), zone)
        names = [e.name for e in weapon_entries(zone)]
        assert len(names) == before == len(set(names)), "a weapon must not be listed twice"
        assert not any(e.reference for e in weapon_entries(zone))

    def test_rumble_files_are_copied_to_zone_raw_and_declared_as_rawfiles(self, tmp_path):
        donor_dir = tmp_path / "donors" / "zm_nuked"
        (donor_dir / "rumble").mkdir(parents=True)
        (donor_dir / "rumble" / "smg_fire").write_bytes(b"RUMBLE_DEF")
        (donor_dir / "rumble" / "smg_fire_h.rmb").write_bytes(b"RUMBLE_CURVE")

        pipeline = _pipeline(WeaponDonor(path=donor_dir))
        pipeline.workspace = SimpleNamespace(zone_raw=tmp_path / "zone_raw")
        zone = declare("ZM", pipeline)

        # Rawfiles copied to workspace.zone_raw
        copied_def = tmp_path / "zone_raw" / "rumble" / "smg_fire"
        copied_curve = tmp_path / "zone_raw" / "rumble" / "smg_fire_h.rmb"
        assert copied_def.is_file() and copied_def.read_bytes() == b"RUMBLE_DEF"
        assert copied_curve.is_file() and copied_curve.read_bytes() == b"RUMBLE_CURVE"

        # Rawfiles registered in zone
        rawfiles = [e.name for e in zone.entries if e.asset_type is AssetType.RAWFILE]
        assert "rumble/smg_fire" in rawfiles
        assert "rumble/smg_fire_h.rmb" in rawfiles

    def test_detector_filters_mod_when_map_fastfile_present(self, tmp_path):
        from codport.detect.detector import detect

        (tmp_path / "mod.ff").write_bytes(b"IWffu100")
        (tmp_path / "zombie_pickles.ff").write_bytes(b"IWffu100")
        res = detect(tmp_path)
        assert res.map_name == "zombie_pickles"
        assert res.map_type == "zombies"
