"""An asset the linker builds from a stock zone dump is not reported as missing."""

from types import SimpleNamespace

from codport.bo2.schema import AssetType
from codport.bo2.zone_writer import ZoneFile
from codport.core.workspace import ProjectConfig
from codport.validate.validators import ZoneValidator, donor_paths


def _context(tmp_path, donors):
    zone_raw = tmp_path / "zone_raw"
    (zone_raw / "materials").mkdir(parents=True)
    (zone_raw / "materials" / "own_material.json").write_text("{}")
    zone = ZoneFile("zombie_test")
    zone.add(AssetType.MATERIAL, "own_material")
    zone.add(AssetType.MATERIAL, "specialty_juggernaut_zombies")
    zone.add(AssetType.MATERIAL, "nowhere_material")
    config = ProjectConfig(source_map="zombie_test")
    config.build.package_as = "usermap"
    workspace = SimpleNamespace(zone_raw=zone_raw, config=config)
    scratch = {"zone_file": zone}
    if donors:
        donor = tmp_path / "donor"
        (donor / "materials").mkdir(parents=True)
        (donor / "materials" / "specialty_juggernaut_zombies.json").write_text("{}")
        scratch["weapon_donor"] = str(donor)
    return SimpleNamespace(workspace=workspace, scratch=scratch)


def _missing(findings):
    return sorted(f.source_asset for f in findings if f.code == "ZONE_ASSET_NOT_WRITTEN")


def test_donor_assets_count_as_written(tmp_path):
    context = _context(tmp_path, donors=True)
    assert [p.name for p in donor_paths(context)] == ["donor"]
    assert _missing(ZoneValidator().validate(context)) == ["nowhere_material"]


def test_without_a_donor_the_donor_asset_is_missing(tmp_path):
    context = _context(tmp_path, donors=False)
    assert _missing(ZoneValidator().validate(context)) == ["nowhere_material", "specialty_juggernaut_zombies"]
