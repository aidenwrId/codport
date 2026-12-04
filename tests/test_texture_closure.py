"""
Every missing material image is recovered before the first link, not one per repair pass.

Regression for zombie_coast v26 (2026-09-15): 57 bound images were missing, all in Black Ops'
`iw_01.iwd` / `iw_04.iwd`. The Linker stops at the first failing material, so the repair loop found
one per pass, spent its four-pass budget and produced no fastfile.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from codport.bo2.schema import AssetType
from codport.bo2.zone_writer import ZoneFile
from codport.convert.texture_closure import missing_material_images, recover_missing_material_images
from codport.core.errors import FindingLog


def _material(raw, name, *images):
    path = raw / "materials" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"textures": [{"name": "colorMap", "image": i} for i in images]}), encoding="utf-8")


@pytest.fixture
def project(tmp_path, monkeypatch):
    import codport.convert.images as images
    import codport.convert.map_shell as map_shell

    raw = tmp_path / "zone_raw"
    (raw / "images").mkdir(parents=True)
    (raw / "images" / "already_built.iwi").write_bytes(b"IWi")
    zone = ZoneFile(zone_name="zombie_coast")
    _material(raw, "gfx_fxt_env_water_mist", "fxt_env_water_mist", "$white")
    _material(raw, "mc/mtl_wall", "already_built", "stock_image")
    _material(raw, "gfx_fxt_lost", "fxt_nowhere")
    zone.add(AssetType.MATERIAL, "gfx_fxt_env_water_mist")
    zone.add(AssetType.MATERIAL, "mc/mtl_wall")
    zone.add(AssetType.MATERIAL, "gfx_fxt_lost")
    zone.add(AssetType.IMAGE, "stock_image", reference=True)

    in_archives = {"fxt_env_water_mist"}

    def recover(name, archives, scratch, ctx):
        if name not in in_archives:
            return None
        dds = tmp_path / f"{name}.dds"
        dds.write_bytes(b"DDS ")
        return dds

    class FakeConverter:
        def convert(self, image, ctx):
            out = raw / "images" / f"{image.name}.iwi"
            out.write_bytes(b"IWi")
            return SimpleNamespace(value=SimpleNamespace(iwi_path=str(out)), findings=[])

    monkeypatch.setattr(map_shell, "source_archives", lambda ctx: [tmp_path / "iw_04.iwd"])
    monkeypatch.setattr(map_shell, "recover_source_image", recover)
    monkeypatch.setattr(images, "ImageConverter", FakeConverter)

    context = SimpleNamespace(
        workspace=SimpleNamespace(zone_raw=raw, path=lambda *p: tmp_path.joinpath(*p), config=SimpleNamespace(source_game="t5"))
    )
    return SimpleNamespace(raw=raw, zone=zone, context=context)


def test_only_images_neither_built_nor_referenced_count_as_missing(project):
    missing = missing_material_images(project.zone, project.raw)
    assert missing == {"fxt_env_water_mist": ["gfx_fxt_env_water_mist"], "fxt_nowhere": ["gfx_fxt_lost"]}


def test_all_recoverable_images_are_built_in_one_sweep_and_the_rest_reported(project):
    findings = FindingLog()
    assert recover_missing_material_images(project.context, project.zone, findings) == 1
    entry = next(e for e in project.zone.entries if e.name == "fxt_env_water_mist")
    assert entry.asset_type is AssetType.IMAGE and not entry.reference
    codes = {f.code for f in findings}
    assert codes == {"IMG_RECOVERED_FROM_ARCHIVES", "IMG_NOT_IN_ARCHIVES"}


def test_a_second_sweep_finds_nothing_new_to_recover(project):
    recover_missing_material_images(project.context, project.zone, FindingLog())
    assert recover_missing_material_images(project.context, project.zone, FindingLog()) == 0


def test_an_image_a_black_ops_ii_dump_holds_is_not_recovered_from_black_ops(project):
    # v157: impact_concrete02_nml, renamed off the stock name, came straight back from Black Ops' archives
    # for Black Ops II's own impact mark, and replaced Black Ops II's image again.
    missing = missing_material_images(project.zone, project.raw, {"FXT_ENV_WATER_MIST"})
    assert missing == {"fxt_nowhere": ["gfx_fxt_lost"]}
