"""
HUD icons a map script precaches are built from the source game's archives.

Regression for zombie_coast v27: SCR_MISSING_MATERIAL for `zom_hud_icon_fuse`, `zom_hud_icon_bottle`
and `zom_hud_icon_vril`. Call of the Dead precaches them for its Easter egg; they are in no
fastfile of either game, only as images in Black Ops' `main/iw_29.iwd`.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from codport.bo2.schema import AssetType
from codport.bo2.zone_writer import ZoneFile
from codport.core.errors import FindingLog

SCRIPT = (
    'main()\n{\n'
    '\tprecacheshader( "zom_hud_icon_fuse" );\n'
    '\tprecacheshader("hud_stock_icon");\n'
    '\tprecacheshader("zom_hud_icon_nowhere");\n'
    '}\n'
)


@pytest.fixture
def context(tmp_path):
    zone_raw = tmp_path / "zone_raw"
    return SimpleNamespace(
        package=SimpleNamespace(scripts={"maps/zombie_coast.gsc": SimpleNamespace(source=SCRIPT)}),
        scratch={},
        bo2db=SimpleNamespace(linkable_materials={"hud_stock_icon"}, techsets={}),
        toolchain=SimpleNamespace(games={}),
        workspace=SimpleNamespace(
            config=SimpleNamespace(source_map="zombie_coast", source_game="t5"),
            zone_raw=zone_raw,
            path=lambda *parts: tmp_path.joinpath(*parts),
        ),
    )


@pytest.fixture
def archives(monkeypatch, tmp_path):
    """Only `zom_hud_icon_fuse` is in the archives; any DDS converts."""
    import codport.convert.images as images
    import codport.convert.map_shell as map_shell

    dds = tmp_path / "zom_hud_icon_fuse.dds"
    dds.write_bytes(b"DDS ")

    def recover(name, found_in, scratch, ctx, engine):
        return dds if name == "zom_hud_icon_fuse" else None

    class FakeConverter:
        def convert(self, image, ctx):
            return SimpleNamespace(value=SimpleNamespace(iwi_path=str(tmp_path / f"{image.name}.iwi")), findings=[])

    monkeypatch.setattr(map_shell, "_recover_image", recover)
    monkeypatch.setattr(images, "ImageConverter", FakeConverter)


def test_a_precached_icon_in_the_archives_is_built(context, archives):
    from codport.convert.map_shell import build_shell_assets

    zone = ZoneFile(zone_name="zombie_coast")
    result = build_shell_assets(context, zone, FindingLog())

    assert "zom_hud_icon_fuse" in result.built
    built = {(e.asset_type, e.name) for e in zone.entries if not e.reference}
    assert (AssetType.MATERIAL, "zom_hud_icon_fuse") in built
    assert (AssetType.IMAGE, "zom_hud_icon_fuse") in built
    assert (context.workspace.zone_raw / "materials" / "zom_hud_icon_fuse.json").is_file()


def test_a_stock_icon_and_an_unrecoverable_one_are_left_alone(context, archives):
    from codport.convert.map_shell import build_shell_assets

    zone = ZoneFile(zone_name="zombie_coast")
    result = build_shell_assets(context, zone, FindingLog())

    assert "hud_stock_icon" not in result.built
    assert "zom_hud_icon_nowhere" not in result.built
    assert not any(e.name in ("hud_stock_icon", "zom_hud_icon_nowhere") for e in zone.entries)


def test_a_zombies_map_carries_the_downed_players_icon_the_engine_draws(context, archives, monkeypatch, tmp_path):
    # Black Ops II's engine draws `waypoint_revive` over a downed player in zombies, and no zombies zone has it
    # (v162: "No Revive symbol in co op"); Black Ops' own is in its localized archive.
    import codport.convert.map_shell as map_shell
    from codport.convert.map_shell import build_shell_assets

    dds = tmp_path / "waypoint_revive.dds"
    dds.write_bytes(b"DDS ")
    monkeypatch.setattr(map_shell, "_recover_image",
                        lambda name, found_in, scratch, ctx, engine: dds if name == "waypoint_revive" else None)
    context.workspace.config.gamemode = lambda: "zm"
    zone = ZoneFile(zone_name="zombie_coast")
    result = build_shell_assets(context, zone, FindingLog())
    assert "waypoint_revive" in result.built
    assert (context.workspace.zone_raw / "materials" / "waypoint_revive.json").is_file()

    context.workspace.config.gamemode = lambda: "mp"
    zone = ZoneFile(zone_name="mp_test")
    assert "waypoint_revive" not in build_shell_assets(context, zone, FindingLog()).built
