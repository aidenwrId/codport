"""
A script built from the zombies donor dump is not a missing script.

Regression for zombie_coast v30: the three stock core scripts are listed in the zone and linked from
the donor dump the Linker searches, the fastfile carried all three, and the conversion still stopped
on three FATAL `SCRIPT_FILE_MISSING` findings because only zone_raw was looked in.
"""

from __future__ import annotations

from types import SimpleNamespace

from codport.bo2.schema import AssetType
from codport.bo2.zone_writer import ZoneFile
from codport.validate.validators import ScriptAssetValidator

SCRIPT = "maps/mp/zombies/_zm_melee_weapon.gsc"


def _codes(tmp_path, donor=None):
    zone = ZoneFile(zone_name="zombie_coast")
    zone.add(AssetType.SCRIPT, SCRIPT)
    scratch = {"zone_file": zone}
    if donor is not None:
        scratch["weapon_donor"] = str(donor)
    context = SimpleNamespace(scratch=scratch, workspace=SimpleNamespace(zone_raw=tmp_path / "zone_raw"))
    return {finding.code for finding in ScriptAssetValidator().validate(context)}


def test_a_script_in_neither_zone_raw_nor_the_donor_is_missing(tmp_path):
    assert "SCRIPT_FILE_MISSING" in _codes(tmp_path)


def test_a_script_the_donor_dump_provides_is_not_missing(tmp_path):
    donor = tmp_path / "donors" / "zm_nuked"
    (donor / SCRIPT).parent.mkdir(parents=True)
    (donor / SCRIPT).write_bytes(b"\x80GSC\r\n\x00\x06" + b"\x00" * 64)
    assert "SCRIPT_FILE_MISSING" not in _codes(tmp_path, donor)
