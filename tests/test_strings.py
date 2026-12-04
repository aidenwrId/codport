"""String keys the map's scripts use are carried from the source game when Black Ops II lacks them."""

from pathlib import Path
from types import SimpleNamespace

from codport.core.errors import FindingLog
from codport.core.toolchain import GameInstall, Toolchain
from codport.core.workspace import ProjectConfig
from codport.convert import strings
from codport.convert.strings import (
    build_strings,
    read_entries,
    render,
    resolve,
    script_keys,
    source_shared_zones,
    target_runtime_zones,
)


def _str(entries):
    return render(entries.items(), "test")


def test_entries_keep_quotes_and_escapes_and_round_trip():
    text = _str({"A_KEY": '"Hold ^3[{+activate}]^7 to \\"ride\\""', "B": '"x"'})
    assert read_entries(text) == {"A_KEY": '"Hold ^3[{+activate}]^7 to \\"ride\\""', "B": '"x"'}


def test_keys_come_from_original_and_translated_text():
    scripts = [SimpleNamespace(source='x sethintstring(&"ZOMBIE_A"); y = "&NOT";', translated=""),
               SimpleNamespace(source="", translated='iprintln(&"ZOMBIE_B_2");')]
    assert script_keys(scripts) == {"ZOMBIE_A", "ZOMBIE_B_2"}


def test_defined_keys_are_left_alone_and_the_first_source_wins():
    added, missing = resolve(
        {"STOCK", "OWN", "SHARED", "NOWHERE"},
        {"STOCK"},
        [("map", {"OWN": '"own"'}), ("shared", {"OWN": '"other"', "SHARED": '"s"'})],
    )
    assert added == [("OWN", '"own"', "map"), ("SHARED", '"s"', "shared")]
    assert missing == ["NOWHERE"]


def _touch(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"ff")
    return path


def test_runtime_english_zones_follow_the_runtime_zone_list(tmp_path):
    game, storage = tmp_path / "bo2", tmp_path / "pluto"
    for name in ("patch_zm", "common_zm", "ui_zm"):
        _touch(game / "zone" / "all" / f"{name}.ff")
    for name in ("en_patch_zm", "en_common_zm", "en_ui_zm", "en_zm_transit"):
        _touch(game / "zone" / "english" / f"{name}.ff")
    _touch(storage / "zone" / "plutonium_zm.ff")
    _touch(storage / "zone" / "en_plutonium_zm.ff")
    names = [p.name for p in target_runtime_zones(game, "zm", storage)]
    # ui_zm is unloaded before the map runs; en_zm_transit only loads with Tranzit
    assert names == ["en_patch_zm.ff", "en_common_zm.ff", "en_plutonium_zm.ff"]


def test_source_shared_zones_rank_the_mode_first(tmp_path):
    game = tmp_path / "bo1"
    for name in ("en_common_mp", "en_patch", "en_common_zombie", "en_zombie_coast", "en_mp_nuked"):
        _touch(game / "zone" / "English" / f"{name}.ff")
    assert [p.stem for p in source_shared_zones(game, "zm")] == ["en_common_zombie", "en_patch", "en_common_mp"]
    assert [p.stem for p in source_shared_zones(game, "mp")][0] == "en_common_mp"


class _Runner:
    """Stands in for the Unlinker: writes each zone's strings where it would."""

    def __init__(self, zones):
        self.zones = zones
        self.calls = 0

    def run(self, argv, **_):
        self.calls += 1
        out, zone = Path(argv[2]), Path(argv[-1])
        entries = self.zones.get(zone.stem)
        if entries is not None:
            path = out / "english" / "localizedstrings" / f"{zone.stem}.str"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(_str(entries), encoding="latin-1")
        return SimpleNamespace(ok=True)


def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr("codport.bo2.db.default_cache_path", lambda: tmp_path / "cache" / "db.json")
    bo2, bo1 = tmp_path / "bo2", tmp_path / "bo1"
    _touch(bo2 / "zone" / "all" / "patch_zm.ff")
    _touch(bo2 / "zone" / "english" / "en_patch_zm.ff")
    _touch(bo2 / "zone" / "english" / "en_zm_transit.ff")
    _touch(bo1 / "zone" / "English" / "en_common_zombie.ff")
    runner = _Runner({
        "en_patch_zm": {"ZOMBIE_STOCK": '"bo2 text"'},
        "en_common_zombie": {"ZOMBIE_SHARED": '"bo1 shared"', "ZOMBIE_STOCK": '"bo1 text"'},
        "en_zm_transit": {"WEAPON_BO2_GUN": '"Gun"'},
    })
    tc = Toolchain(runner=runner)
    tc.unlinker.path = _touch(tmp_path / "Unlinker.exe")
    tc.games = {"t6": GameInstall("t6", "BO2", bo2), "t5": GameInstall("t5", "BO1", bo1)}
    extracted = tmp_path / "extracted"
    (extracted / "english" / "localizedstrings").mkdir(parents=True)
    (extracted / "english" / "localizedstrings" / "en_map.str").write_text(
        _str({"ZOMBIE_MAP_HINT": '"map hint"'}), encoding="latin-1")
    config = ProjectConfig(source_game="t5", source_map="zombie_map", source_map_type="zm")
    config.build.package_as = "usermap"
    workspace = SimpleNamespace(config=config, extracted=extracted, zone_raw=tmp_path / "zone_raw",
                                path=lambda *p: tmp_path.joinpath("scratch", *p))
    return SimpleNamespace(toolchain=tc, workspace=workspace, scratch={}), runner


class _Zone:
    def __init__(self):
        self.entries = []

    def add(self, kind, name, **_):
        self.entries.append((kind.value, name))


def test_missing_text_is_added_from_the_source_game_and_listed(tmp_path, monkeypatch):
    context, runner = _setup(tmp_path, monkeypatch)
    script = SimpleNamespace(source=" ".join(f'&"{k}"' for k in (
        "ZOMBIE_STOCK", "ZOMBIE_SHARED", "ZOMBIE_MAP_HINT", "WEAPON_BO2_GUN", "ZOMBIE_NOWHERE")), translated="")
    zone, findings = _Zone(), FindingLog()
    result = build_strings(SimpleNamespace(scripts={"s": script}), context, zone, findings)

    assert zone.entries == [("localize", "zombie_map")]
    written = read_entries((tmp_path / "zone_raw" / "english" / "localizedstrings" / "zombie_map.str")
                           .read_text(encoding="latin-1"))
    assert written == {"ZOMBIE_SHARED": '"bo1 shared"', "ZOMBIE_MAP_HINT": '"map hint"', "WEAPON_BO2_GUN": '"Gun"'}
    assert result.missing == ["ZOMBIE_NOWHERE"]
    assert {f.code for f in findings} == {"STR_SOURCE_TEXT_ADDED", "STR_KEYS_UNDEFINED"}

    # a second build reads every zone from the cache
    calls = runner.calls
    build_strings(SimpleNamespace(scripts={"s": script}), context, _Zone(), FindingLog())
    assert runner.calls == calls


def test_nothing_is_added_when_black_ops_ii_text_cannot_be_read(tmp_path, monkeypatch):
    context, _ = _setup(tmp_path, monkeypatch)
    context.toolchain.unlinker.path = None
    zone, findings = _Zone(), FindingLog()
    build_strings(SimpleNamespace(scripts={"s": SimpleNamespace(source='&"ZOMBIE_SHARED"', translated="")}),
                  context, zone, findings)
    assert zone.entries == []
    assert [f.code for f in findings] == ["STR_TARGET_UNKNOWN"]


def test_keys_match_without_regard_to_case_as_the_engine_does():
    """zombie_coast v52: ZOMBIE_WEAPON_BERETTA93r was reported undefined though en_patch_zm has ...93R."""
    from codport.convert.strings import resolve

    added, missing = resolve({"ZOMBIE_WEAPON_BERETTA93r", "coast_key", "NOWHERE"}, {"ZOMBIE_WEAPON_BERETTA93R"},
                             [("source map", {"COAST_KEY": '"Text"'})])
    assert added == [("coast_key", '"Text"', "source map")]
    assert missing == ["NOWHERE"]
