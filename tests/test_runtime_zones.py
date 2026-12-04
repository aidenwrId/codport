"""
Technique sets must exist in a zone the game has loaded when the map runs.

Regression for the mp_area51 black world: all fourteen `wpc_` world technique
sets, the sky's and the minimap's were shipped as references, and no zone a
multiplayer map runs with contains any of them -- only stock map fastfiles do.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codport.bo2.runtime_zones import (
    TechsetDumper,
    ZoneIndex,
    ZoneListing,
    audit_references,
    copy_techset,
    donor_zone_paths,
    parse_listing,
    resolve_techsets,
    runtime_zone_paths,
    shader_files_for,
)
from codport.bo2.schema import AssetType
from codport.bo2.zone_writer import ZoneFile
from codport.core.errors import FindingLog, Severity

WORLD = "wpc_lit_sm_r0c0n0s0_1zzj1138"
PROP = "mc_lit_sm_r0c0s0_986ezzjq"


class FakeIndex(ZoneIndex):
    def __init__(self, listings: dict[str, ZoneListing]) -> None:
        self.listings = listings
        self.unlinker = None
        self._dirty = False

    def listing(self, ff):
        return self.listings.get(Path(ff).stem)

    def save(self):
        pass


def _listing(stem: str, techsets: list[str]) -> ZoneListing:
    return ZoneListing(path=stem, contained={"techniqueset": set(techsets)})


def _techset_json(name: str, vs: str, ps: str) -> dict:
    return {
        "name": name,
        "worldVertFormat": 0,
        "techniques": [
            {},
            {"name": "t", "passArray": [{"vertexShader": {"name": vs}, "pixelShader": {"name": ps}}]},
        ],
    }


@pytest.fixture
def donor_dump(tmp_path: Path) -> Path:
    root = tmp_path / "cache" / "mp_bridge"
    (root / "techniquesets").mkdir(parents=True)
    (root / "shader_bin").mkdir()
    (root / "techniquesets" / f"{WORLD}.json").write_text(
        json.dumps(_techset_json(WORLD, "pimp_shader_lmap_b89a2252.hlsl", "pimp_shader_lmap_353f0d80.hlsl"))
    )
    (root / "shader_bin" / "vs_pimp_shader_lmap_b89a2252.hlsl.cso").write_bytes(b"DXBCvs")
    (root / "shader_bin" / "ps_pimp_shader_lmap_353f0d80.hlsl.cso").write_bytes(b"DXBCps")
    return root


class StaticDumper(TechsetDumper):
    def __init__(self, root: Path) -> None:
        self.root = root

    def dump_dir(self, zone):
        return self.root


class TestListingParser:
    def test_contained_and_referenced_are_told_apart(self):
        lines = [
            "\x1b[37m0 SearchPaths\x1b[0m",
            "\x1b[37mZone 'common_mp' (T6)\x1b[0m",
            "\x1b[37mtechniqueset, ,trivial_9z33feqw\x1b[0m",
            "\x1b[37mtechniqueset, sw4_2d_alphafont_3q76z816\x1b[0m",
            "image, ,$white",
            "material, mc/foo",
        ]
        listing = parse_listing(lines)
        assert listing.contains("techniqueset", "sw4_2d_alphafont_3q76z816")
        assert not listing.contains("techniqueset", "trivial_9z33feqw")
        assert "trivial_9z33feqw" in listing.referenced["techniqueset"]
        assert listing.contains("material", "mc/foo")
        assert "$white" in listing.referenced["image"]


class TestZoneSets:
    def test_multiplayer_runtime_never_includes_zombies_zones(self, tmp_path):
        zone_all = tmp_path / "zone" / "all"
        zone_all.mkdir(parents=True)
        for stem in ("common_mp", "common_zm", "code_post_gfx_mp", "code_post_gfx_zm", "ui_mp", "patch_mp"):
            (zone_all / f"{stem}.ff").write_bytes(b"x")
        stems = [p.stem for p in runtime_zone_paths(tmp_path, "mp")]
        assert "common_mp" in stems and "patch_mp" in stems and "code_post_gfx_mp" in stems
        assert "common_zm" not in stems and "code_post_gfx_zm" not in stems
        # ui_mp is unloaded before the map loads.
        assert "ui_mp" not in stems

    def test_donors_rank_same_mode_maps_then_other_maps_then_shared_zones(self, tmp_path):
        zone_all = tmp_path / "zone" / "all"
        zone_all.mkdir(parents=True)
        for stem in ("zm_transit", "mp_raid", "mp_bridge", "mp_raid_patch", "dlc1_load_mp",
                     "common_mp", "code_post_gfx_zm"):
            (zone_all / f"{stem}.ff").write_bytes(b"x")
        runtime = runtime_zone_paths(tmp_path, "mp")
        assert [p.stem for p in donor_zone_paths(tmp_path, "mp", exclude=runtime)] == [
            "mp_bridge", "mp_raid", "mp_raid_patch", "zm_transit", "code_post_gfx_zm",
        ]
        assert [p.stem for p in donor_zone_paths(tmp_path, "zm")][0] == "zm_transit"

    def test_a_zombies_only_shared_zone_is_a_donor_for_multiplayer_but_not_for_zombies(self, tmp_path):
        # Regression: flamethrowerfx_color_distort_overlay_bloom_* exists only in
        # code_post_gfx_zm, which a multiplayer map never loads.
        zone_all = tmp_path / "zone" / "all"
        zone_all.mkdir(parents=True)
        for stem in ("code_post_gfx_zm", "code_post_gfx_mp", "common_mp"):
            (zone_all / f"{stem}.ff").write_bytes(b"x")
        mp = [p.stem for p in donor_zone_paths(tmp_path, "mp", exclude=runtime_zone_paths(tmp_path, "mp"))]
        zm = [p.stem for p in donor_zone_paths(tmp_path, "zm", exclude=runtime_zone_paths(tmp_path, "zm"))]
        assert "code_post_gfx_zm" in mp and "code_post_gfx_mp" not in mp
        assert "code_post_gfx_zm" not in zm and "code_post_gfx_mp" in zm

    def test_zombies_runtime_is_the_set_its_log_records(self, tmp_path):
        # console_zm.log for `devmap zombie_coast`: no common_patch_zm exists, the
        # dlc0/dlc0dd/seasonpass load zones do load, and ui_zm is unloaded first.
        zone_all = tmp_path / "zone" / "all"
        zone_all.mkdir(parents=True)
        for stem in ("code_pre_gfx_zm", "patch_zm", "code_post_gfx_zm", "common_zm", "ui_zm",
                     "dlc0_load_zm", "dlc0dd_load_zm", "seasonpass_load_zm", "common_patch_zm",
                     "common_mp", "patch_mp"):
            (zone_all / f"{stem}.ff").write_bytes(b"x")
        stems = [p.stem for p in runtime_zone_paths(tmp_path, "zm")]
        assert stems == ["code_pre_gfx_zm", "patch_zm", "code_post_gfx_zm", "common_zm",
                         "dlc0_load_zm", "dlc0dd_load_zm", "seasonpass_load_zm"]

    def test_plutonium_patch_zone_is_found_by_version_glob_for_its_own_mode(self, tmp_path):
        storage = tmp_path / "storage"
        (storage / "zone").mkdir(parents=True)
        for name in ("plutonium_mp", "plutonium_zm", "ffotd_tu17_mp_147", "ffotd_tu17_zm_147"):
            (storage / "zone" / f"{name}.ff").write_bytes(b"x")
        mp = [p.stem for p in runtime_zone_paths(None, "mp", storage)]
        zm = [p.stem for p in runtime_zone_paths(None, "zm", storage)]
        assert mp == ["plutonium_mp", "ffotd_tu17_mp_147"]
        assert zm == ["plutonium_zm", "ffotd_tu17_zm_147"]


class TestShaderFiles:
    def test_names_follow_oat_shader_bin_convention(self):
        files = shader_files_for(_techset_json(WORLD, "vsname.hlsl", "psname.hlsl"))
        assert files == ["shader_bin/vs_vsname.hlsl.cso", "shader_bin/ps_psname.hlsl.cso"]


class TestResolve:
    def _zone(self, *names: str) -> ZoneFile:
        zone = ZoneFile(zone_name="mp_area51")
        for name in names:
            zone.add(AssetType.TECHNIQUE_SET, name, reference=True)
        return zone

    def test_world_techset_only_in_map_zones_is_embedded_with_its_shaders(self, tmp_path, donor_dump):
        zone = self._zone(WORLD, PROP)
        index = FakeIndex({"common_mp": _listing("common_mp", [PROP]), "mp_bridge": _listing("mp_bridge", [WORLD, PROP])})
        findings = FindingLog()
        raw = tmp_path / "zone_raw"
        result = resolve_techsets(
            zone, index=index, runtime_zones=[Path("common_mp.ff")], donor_zones=[Path("mp_bridge.ff")],
            dumper=StaticDumper(donor_dump), zone_raw=raw, findings=findings,
        )
        entries = {e.name: e for e in zone.entries}
        assert result.embedded == {WORLD: "mp_bridge"}
        assert entries[WORLD].reference is False
        assert entries[PROP].reference is True, "a runtime-contained techset must stay a reference"
        assert (raw / "techniquesets" / f"{WORLD}.json").is_file()
        assert (raw / "shader_bin" / "ps_pimp_shader_lmap_353f0d80.hlsl.cso").read_bytes() == b"DXBCps"
        assert not findings.blocking()

    def test_a_runtime_techset_is_never_embedded_even_when_a_donor_has_it(self, tmp_path, donor_dump):
        zone = self._zone(WORLD)
        index = FakeIndex({"patch_mp": _listing("patch_mp", [WORLD]), "mp_bridge": _listing("mp_bridge", [WORLD])})
        result = resolve_techsets(
            zone, index=index, runtime_zones=[Path("patch_mp.ff")], donor_zones=[Path("mp_bridge.ff")],
            dumper=StaticDumper(donor_dump), zone_raw=tmp_path / "raw", findings=FindingLog(),
        )
        assert result.referenced == {WORLD: "patch_mp"}
        assert zone.entries[0].reference is True
        assert not (tmp_path / "raw" / "techniquesets").exists()

    def test_a_techset_nobody_has_is_fatal(self, tmp_path, donor_dump):
        zone = self._zone("wpc_does_not_exist_00000000")
        index = FakeIndex({"common_mp": _listing("common_mp", [PROP]), "mp_bridge": _listing("mp_bridge", [WORLD])})
        findings = FindingLog()
        result = resolve_techsets(
            zone, index=index, runtime_zones=[Path("common_mp.ff")], donor_zones=[Path("mp_bridge.ff")],
            dumper=StaticDumper(donor_dump), zone_raw=tmp_path / "raw", findings=findings,
        )
        assert result.unresolved == ["wpc_does_not_exist_00000000"]
        assert any(f.code == "TECHSET_NOT_AVAILABLE_AT_RUNTIME" and f.severity is Severity.FATAL for f in findings)

    def test_no_runtime_listing_is_reported_not_silently_passed(self, tmp_path, donor_dump):
        zone = self._zone(WORLD)
        findings = FindingLog()
        result = resolve_techsets(
            zone, index=FakeIndex({}), runtime_zones=[Path("common_mp.ff")], donor_zones=[],
            dumper=StaticDumper(donor_dump), zone_raw=tmp_path / "raw", findings=findings,
        )
        assert result.unverified
        assert any(f.code == "RUNTIME_ZONES_UNAVAILABLE" for f in findings)


class TestCopy:
    def test_a_different_shader_with_the_same_name_is_a_conflict_not_an_overwrite(self, tmp_path, donor_dump):
        raw = tmp_path / "raw"
        (raw / "shader_bin").mkdir(parents=True)
        existing = raw / "shader_bin" / "vs_pimp_shader_lmap_b89a2252.hlsl.cso"
        existing.write_bytes(b"something else")
        problems = copy_techset(donor_dump, WORLD, raw)
        assert problems and "different bytes" in problems[0]
        assert existing.read_bytes() == b"something else"


class TestReferenceAudit:
    def test_flags_references_no_runtime_zone_contains(self):
        index = FakeIndex({"common_mp": ZoneListing("common_mp", contained={"image": {"tv_lookup"}, "techniqueset": {PROP}})})
        zone_text = "\n".join([
            ">game,T6",
            "image,,tv_lookup",
            "image,,$identitynormalmap  // engine generated",
            f"techniqueset,,{PROP}",
            f"techniqueset,,{WORLD}  // resolved from the game's own fastfiles",
            f"techniqueset,{WORLD}",
            "material,,mc/only_in_common_zm",
        ])
        missing = audit_references(zone_text, index, [Path("common_mp.ff")])
        assert ("techniqueset", WORLD) in missing
        assert ("material", "mc/only_in_common_zm") in missing
        assert ("image", "tv_lookup") not in missing
        assert all(name != "$identitynormalmap" for _, name in missing)
