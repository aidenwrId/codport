"""
A material's missing image is rebuilt from the source game's own loose archives.

Regression for zombie_coast v25 (2026-09-15): the link failed on four effect materials whose images
(`fxt_env_snow_flake_cloud_01`, `fxt_env_water_drip_pcloud_03/04`, `fxt_env_water_plume_dense`) are
not in zombie_coast.ff. All four are in Black Ops' `main/iw_04.iwd`. The repair rules only knew how
to reference a stock Black Ops II image or drop the material.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from codport.bo2.schema import AssetType
from codport.bo2.zone_writer import ZoneFile
from codport.core.errors import Category, Finding, RepairOutcome, Severity
from codport.validate.repair import RULES, RecoverTextureFromSourceArchives, ReferenceUnresolvedTexture

IMAGE = "fxt_env_snow_flake_cloud_01"
MATERIAL = "gfx_fxt_env_snow_flake_cloud_01"


def _finding(image=IMAGE):
    return Finding(
        code="MAT_TEXTURE_UNRESOLVED",
        category=Category.MATERIAL,
        severity=Severity.ERROR,
        summary=f'material "{MATERIAL}" binds image "{image}", which the zone does not provide',
        detail={"name": MATERIAL, "image": image},
    )


@pytest.fixture
def context(tmp_path):
    zone_source = tmp_path / "zone_source"
    zone_source.mkdir()
    zone = ZoneFile(zone_name="zombie_coast")
    return SimpleNamespace(
        scratch={"zone_file": zone},
        workspace=SimpleNamespace(
            path=lambda *parts: tmp_path.joinpath(*parts),
            zone_source=zone_source,
            config=SimpleNamespace(source_game="t5"),
        ),
        iteration=1,
    )


@pytest.fixture
def archives(monkeypatch, tmp_path):
    """The source archives hold IMAGE; the converter turns any DDS into an IWI."""
    import codport.convert.images as images
    import codport.convert.map_shell as map_shell

    dds = tmp_path / f"{IMAGE}.dds"
    dds.write_bytes(b"DDS ")

    def recover(name, found_in, scratch, ctx):
        return dds if name == IMAGE and found_in else None

    class FakeConverter:
        def convert(self, image, ctx):
            return SimpleNamespace(value=SimpleNamespace(iwi_path=str(tmp_path / f"{image.name}.iwi")), findings=[])

    monkeypatch.setattr(map_shell, "source_archives", lambda ctx: [tmp_path / "iw_04.iwd"])
    monkeypatch.setattr(map_shell, "recover_source_image", recover)
    monkeypatch.setattr(images, "ImageConverter", FakeConverter)


def test_an_image_in_the_source_archives_is_built_into_the_zone(context, archives):
    finding = _finding()
    assert RecoverTextureFromSourceArchives().repair(finding, context)
    entry = next(e for e in context.scratch["zone_file"].entries if e.name == IMAGE)
    assert entry.asset_type is AssetType.IMAGE and not entry.reference
    assert finding.repaired


def test_an_image_in_no_archive_is_declined_and_nothing_changes(context, archives):
    finding = _finding("fxt_not_anywhere")
    assert not RecoverTextureFromSourceArchives().repair(finding, context)
    assert context.scratch["zone_file"].entries == []
    assert finding.repair_history[-1].outcome is RepairOutcome.NOT_POSSIBLE


def test_engine_images_are_left_to_the_reference_rule(context, archives):
    finding = _finding("$white")
    assert not RecoverTextureFromSourceArchives().repair(finding, context)
    assert finding.repair_history == []


def test_a_referenced_image_becomes_built(context, archives):
    zone = context.scratch["zone_file"]
    zone.add(AssetType.IMAGE, IMAGE, reference=True)
    assert RecoverTextureFromSourceArchives().repair(_finding(), context)
    assert not next(e for e in zone.entries if e.name == IMAGE).reference


def test_a_material_whose_image_was_just_recovered_is_not_dropped_in_the_same_pass(context, archives):
    from codport.validate.repair import DropMissingZoneAsset

    zone = context.scratch["zone_file"]
    zone.add(AssetType.MATERIAL, MATERIAL)
    assert RecoverTextureFromSourceArchives().repair(_finding(), context)
    load_failed = Finding(
        code="LINK_ASSET_LOAD_FAILED",
        category=Category.ZONE,
        severity=Severity.ERROR,
        summary=f'material "{MATERIAL}" could not be loaded',
        detail={"name": MATERIAL, "type": "material"},
    )
    assert not DropMissingZoneAsset().repair(load_failed, context)
    assert any(e.name == MATERIAL for e in zone.entries)
    context.iteration += 1
    assert DropMissingZoneAsset().repair(load_failed, context), "a later pass may still drop it"


def test_recovery_is_offered_before_referencing_or_dropping():
    names = [type(rule).__name__ for rule in RULES]
    assert names.index("RecoverTextureFromSourceArchives") < names.index("ReferenceUnresolvedTexture")
    assert names.index("RecoverTextureFromSourceArchives") < names.index("DropUnresolvableMaterial")
    assert isinstance(RULES[names.index("ReferenceUnresolvedTexture")], ReferenceUnresolvedTexture)
