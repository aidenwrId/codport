"""
Black Ops' snapshots shipped as Black Ops II ducks (codport/convert/source_audio.py carry_ducks, and the
fork's SndBankDumperT5 WriteDucks).

zombie_coast v74 cleared every alias's `Duck` and shipped no duck: story dialogue did not quiet the
world (`plot_dialog`), the egg song played under everything (`zmb_coast_egg`), the Scavenger's blast
ducked nothing (`zmb_ubersniper_explo`). Black Ops' snapshot ids are Black Ops II's hash of the name.
"""

from __future__ import annotations

import json

from codport.bo2.donor_sounds import snd_hash
from codport.convert.source_audio import carry_ducks, clear_hash_columns


def _duck(root, name):
    folder = root / "soundbank" / "ducks"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.duk").write_text(json.dumps({"fadeIn": 1.0, "values": []}), encoding="utf-8")


def test_hash_columns_keep_duck_names_and_ids_but_not_raw_numbers():
    row = {"Duck": "zmb_coast_egg", "ContextType": "12345", "ContextValue": "6"}
    assert clear_hash_columns(row) == {"Duck": "zmb_coast_egg", "ContextType": "", "ContextValue": ""}
    assert clear_hash_columns({"Duck": "@7a1f8521"})["Duck"] == "@7a1f8521"
    assert clear_hash_columns({"Duck": "2048886049"})["Duck"] == ""  # a dump from before ducks


def test_ducks_are_resolved_shipped_and_listed_in_the_all_bank(tmp_path):
    own, shared, out = tmp_path / "coast", tmp_path / "code_post_gfx", tmp_path / "zone_raw" / "soundbank"
    out.mkdir(parents=True)
    for name in ("zmb_coast_egg", "zmb_coast_interior"):
        _duck(own, name)
    for name in ("plot_dialog", "whizby_duck"):
        _duck(shared, name)
    assert snd_hash("plot_dialog") == 0x7A1F8521
    banks = {
        "zmb_coast.all": [{"Name": "mus_egg", "Duck": "zmb_coast_egg"}, {"Name": "x", "Duck": ""}],
        "zmb_coast.english": [{"Name": "vox_a", "Duck": "@7a1f8521"}, {"Name": "vox_b", "Duck": "@deadbeef"}],
    }
    result = carry_ducks(banks, [own, shared], [own], out)

    assert banks["zmb_coast.english"][0]["Duck"] == "plot_dialog"
    assert banks["zmb_coast.english"][1]["Duck"] == "" and result["cleared"] == 1
    # the map's own snapshots ship even if no alias names them (scripts can apply them); an unused
    # shared one does not
    assert result["ducks"] == ["plot_dialog", "zmb_coast_egg", "zmb_coast_interior"]
    assert (out / "zmb_coast.all.ducklist.csv").read_text(encoding="utf-8").splitlines() == \
        ["name", "plot_dialog", "zmb_coast_egg", "zmb_coast_interior"]
    assert sorted(p.name for p in (out / "ducks").iterdir()) == \
        ["plot_dialog.duk", "zmb_coast_egg.duk", "zmb_coast_interior.duk"]
    assert not (out / "zmb_coast.english.ducklist.csv").exists()


def test_no_ducks_writes_no_list(tmp_path):
    out = tmp_path / "soundbank"
    out.mkdir()
    result = carry_ducks({"a.all": [{"Duck": "@12345678"}]}, [tmp_path / "none"], [], out)
    assert result == {"ducks": [], "cleared": 1}
    assert not any(out.iterdir())


def test_audit_gate_on_duck_references(tmp_path):
    from codport.validate.output_audit import check_duck_references

    folder = tmp_path / "soundbank"
    _duck(tmp_path, "plot_dialog")
    (folder / "zmb_coast.all.ducklist.csv").write_text("name\nplot_dialog\nzmb_coast_egg\n", encoding="utf-8")
    (folder / "zmb_coast.english.aliases.csv").write_text("Name,Duck\nvox_a,plot_dialog\nvox_b,whizby_duck\nvox_c,\n",
                                                          encoding="utf-8")
    result = check_duck_references(tmp_path)
    assert not result["ok"] and result["unlisted"] == ["whizby_duck"] and result["missing_files"] == ["zmb_coast_egg"]
    (folder / "zmb_coast.english.aliases.csv").write_text("Name,Duck\nvox_a,plot_dialog\n", encoding="utf-8")
    (folder / "zmb_coast.all.ducklist.csv").write_text("name\nplot_dialog\n", encoding="utf-8")
    assert check_duck_references(tmp_path)["ok"]


def test_a_shared_duck_is_weighed_by_the_aliases_the_port_ships(tmp_path):
    # plot_dialog is defined in code_post_gfx's UI bank; weighed there, ambience came out untouched
    # where Black Ops took it (snapshot group 27, ambience) to 0.85 under story dialogue.
    shared, out = tmp_path / "code_post_gfx", tmp_path / "zone_raw" / "soundbank"
    out.mkdir(parents=True)
    raw = [1.0] * 64
    raw[27], raw[40] = 0.85, 0.5
    folder = shared / "soundbank" / "ducks"
    folder.mkdir(parents=True)
    (folder / "plot_dialog.duk").write_text(json.dumps({
        "fadeIn": 0.001,
        "values": [{"attenuation": 1.0, "duckGroup": "snp_ambience", "filter": 1.0},
                   {"attenuation": 0.9, "duckGroup": "snp_music", "filter": 1.0}],
        "t5": {"attenuation": raw},
    }), encoding="utf-8")
    coast = tmp_path / "coast"
    (coast / "soundbank").mkdir(parents=True)
    (coast / "soundbank" / "zmb_coast.all.sndpkg.json").write_text(json.dumps({"aliases": [
        {"name": "amb_wind", "t5": {"snapshotGroup": 27}},
        {"name": "amb_wind_ext", "t5": {"snapshotGroup": 27}},
        {"name": "amb_surf", "t5": {"snapshotGroup": 40}},
    ]}), encoding="utf-8")
    banks = {"zmb_coast.all": [
        {"Name": "amb_wind", "DuckGroup": "snp_ambience", "Duck": ""},
        {"Name": "amb_wind_ext", "DuckGroup": "snp_ambience", "Duck": ""},
        {"Name": "amb_surf", "DuckGroup": "snp_ambience", "Duck": ""},
        {"Name": "vox_story", "DuckGroup": "snp_voice", "Duck": "@7a1f8521"},
    ]}
    carry_ducks(banks, [coast, shared], [coast], out)
    duck = json.loads((out / "ducks" / "plot_dialog.duk").read_text(encoding="utf-8"))
    values = {v["duckGroup"]: v["attenuation"] for v in duck["values"]}
    assert abs(values["snp_ambience"] - (0.85 * 2 + 0.5) / 3) < 1e-6
    assert values["snp_music"] == 0.9  # no shipped alias in it: the dumper's value stands
