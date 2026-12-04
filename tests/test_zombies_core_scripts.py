"""
A zombies map carries the stock scripts Black Ops II's runtime zombies scripts call into.

Regression for zombie_coast v29, which stopped at load on
`Unresolved external : "give_ballistic_knife" with 2 parameters in "maps/mp/zombies/_zm_powerups.gsc"`.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from codport.bo2.schema import AssetType
from codport.bo2.zombies_weapons import CORE_SCRIPTS, WeaponDonor
from codport.bo2.zone_writer import ZoneFile
from codport.core.errors import FindingLog


def _declare(donor: WeaponDonor) -> ZoneFile:
    from codport.convert.pipeline import Pipeline

    pipeline = Pipeline.__new__(Pipeline)
    pipeline.context = SimpleNamespace(scratch={})
    pipeline.result = SimpleNamespace(findings=FindingLog())
    pipeline._zombies_weapon_donor = lambda: donor
    zone = ZoneFile(zone_name="probe")
    zone.map_type = "ZM"
    Pipeline._declare_zombies_defaults(pipeline, zone)
    return zone


def test_the_core_scripts_are_built_from_a_ready_donor(tmp_path):
    zone = _declare(WeaponDonor(path=Path(tmp_path) / "donors" / "zm_nuked"))
    scripts = {e.name for e in zone.entries if e.asset_type is AssetType.SCRIPT and not e.reference}
    assert scripts == set(CORE_SCRIPTS)
    assert "script,maps/mp/zombies/_zm_melee_weapon.gsc" in zone.render()


def test_without_a_donor_no_script_is_declared():
    zone = _declare(WeaponDonor(reason="no donor"))
    assert not [e for e in zone.entries if e.asset_type is AssetType.SCRIPT]
