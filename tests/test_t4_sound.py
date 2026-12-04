"""
World at War's sound aliases as Black Ops II alias rows (codport/convert/t4_sound.py), and the audio
builder reading World at War's files (codport/convert/source_audio.py) without changing Black Ops'.
"""

from __future__ import annotations

import csv
import json
import struct
import zipfile
from pathlib import Path

import pytest

from codport.convert import t4_sound as t
from codport.convert.source_audio import VERIFIED_ENGINES, SourceAudioBuilder


def _alias(**over):
    alias = {
        "aliasName": "zmb_door", "soundFile": {"exists": 1, "name": "sfx/door/open.wav", "type": 1},
        "flags": 0, "volMin": 1.0, "volMax": 1.0, "pitchMin": 1.0, "pitchMax": 1.0, "distMin": 120.0,
        "distMax": 1500.0, "distReverbMax": 2000.0, "reverbSend": 0.5, "centerPercentage": 0.0,
        "volumeFalloffCurve": 8, "volumeMinFalloffCurve": 9, "reverbFalloffCurve": 8,
        "reverbMinFalloffCurve": 9, "speakerMap": 5, "limitType": 0, "entityLimitType": 0,
        "randomizeType": 0, "probability": 1.0, "minPriority": 10.0, "maxPriority": 85.0,
        "minPriorityThreshold": 0.35, "maxPriorityThreshold": 0.8, "occlusionLevel": 0.1,
        "secondaryAliasName": "", "subtitle": "", "startDelay": 0, "moveTime": 0.0,
    }
    alias.update(over)
    return alias


def test_flags_decode_as_the_mod_tools_columns():
    # bus rfl_1st (8) at bits 22-27, 3d (bit 6), looping (bit 0), isbig (bit 12), loaded (bits 13-14).
    flags = (8 << 22) | (1 << 6) | 1 | (1 << 12) | (1 << 13)
    row = t.alias_row(_alias(flags=flags))
    assert row["PanType"] == "3d" and row["Looping"] == "looping" and row["IsBig"] == "yes"
    assert row["VolumeGroup"] == "grp_weapon" and row["Bus"] == "bus_fx" and row["DuckGroup"] == "snp_wpn_3p"
    assert row["Storage"] == "loaded" and row["FileSource"] == "sound/sfx/door/open.wav"
    two_d = t.alias_row(_alias(flags=(8 << 22)))
    assert two_d["PanType"] == "2d" and two_d["DuckGroup"] == "snp_wpn_1p" and two_d["Looping"] == "nonlooping"


def test_streamed_file_paths_keep_their_folder():
    alias = _alias(soundFile={"type": 2, "dir": "Stream\\Music\\death", "name": "mx_death_front_00.wav"})
    row = t.alias_row(alias)
    assert row["Storage"] == "streamed"
    assert row["FileSource"] == "sound/Stream/Music/death/mx_death_front_00.wav"


def test_units_are_black_ops_ii_columns():
    row = t.alias_row(_alias(flags=(8 << 22), volMin=0.5, pitchMin=2.0, pitchMax=0.5))
    # The player's rifle bus is the reference: its level is unchanged. 0.5 linear is ~94 dBSPL.
    assert abs(float(row["VolMin"]) - 93.9794) < 0.01
    assert row["PitchMin"] == "1200.0000" and row["PitchMax"] == "-1200.0000"


def test_curves_and_pans_resolve_by_name():
    # Curve indices are the curves sorted by name: 2 curve0, 8 default, 11 log1. log1 has no Black Ops II
    # namesake and maps by shape, as Black Ops' does.
    assert t.T4_CURVES[2] == "curve0" and t.T4_CURVES[8] == "default" and t.T4_CURVES[11] == "log1"
    assert t.T4_PANS[5] == "default" and t.T4_PANS[14] == "wpn_all"
    row = t.alias_row(_alias(volumeFalloffCurve=11, speakerMap=14))
    from codport.bo2.sound_curves import nearest_t6

    assert row["DryMaxCurve"] == nearest_t6("log1") and row["Pan"] == "wpn_all"


def test_bus_levels_are_relative_to_the_player_rifle():
    assert t.bus_level_db("rfl_1st") == pytest.approx(0.0)
    # Music sits at 0.92 like the rifle, but Black Ops II's music group is the weapon group's level too.
    assert t.bus_level_db("music") == pytest.approx(0.0, abs=1e-6)
    # Voice: Black Ops II's voice group is 5 dB above its weapons, World at War's voice bus 0.72 dB above.
    assert t.bus_level_db("voice") < 0


def test_alias_table_is_written_where_the_black_ops_path_reads_it(tmp_path):
    folder = tmp_path / "soundaliases"
    folder.mkdir()
    (folder / "door.w2bsnd.json").write_text(json.dumps({"aliases": [_alias(), _alias(soundFile={})]}),
                                            encoding="utf-8")
    result = t.write_alias_tables(tmp_path, "nuketown.all")
    assert result.rows == 1 and result.skipped == 1
    with (tmp_path / "soundbank" / "nuketown.all.aliases.csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert list(rows[0]) == list(t.ALIAS_COLUMNS) and rows[0]["Name"] == "zmb_door"


def test_the_builder_reads_world_at_war_files(tmp_path):
    assert "t5" in VERIFIED_ENGINES and "t4" in VERIFIED_ENGINES
    extraction = tmp_path / "extracted"
    (extraction / "sound" / "sfx").mkdir(parents=True)
    (extraction / "sound" / "sfx" / "gun.xwma").write_bytes(b"RIFF\x00\x00\x00\x00XWMA")
    raw = tmp_path / "modtools" / "raw" / "sound" / "sfx"
    raw.mkdir(parents=True)
    (raw / "step.wav").write_bytes(b"RIFF")
    iwd = tmp_path / "iw_15.iwd"
    riff = b"RIFF" + struct.pack("<I", 4) + b"WAVE"
    with zipfile.ZipFile(iwd, "w") as z:
        z.writestr("sound/Stream/Music/death/mx.wav", riff)
    builder = SourceAudioBuilder(Path("ffmpeg.exe"), extraction, tmp_path / "zone_raw", archives=[iwd])
    # Black Ops lookups never try World at War's layouts.
    assert builder.locate("sound/sfx/gun.wav") is None
    builder.t4_layout = True
    assert builder.locate("sound/sfx/gun.wav").path.name == "gun.xwma"
    # A plain T4 dump writes loaded audio without the `sound/` folder.
    (extraction / "sfx").mkdir()
    (extraction / "sfx" / "hit.wav").write_bytes(b"RIFF")
    assert builder.locate("sound/sfx/hit.wav").path == extraction / "sfx" / "hit.wav"
    assert builder.locate("sound/sfx/step.wav") is None
    builder.extra_roots = [tmp_path / "modtools" / "raw"]
    assert builder.locate("sound/sfx/step.wav").path == raw / "step.wav"
    streamed = builder.locate("sound/Stream/Music/death/mx.wav")
    assert streamed.kind == "archive"
    # A World at War archive entry is already a WAVE file and is passed to ffmpeg as it is.
    assert builder._wave_for(streamed, tmp_path / "t.wav") == (riff, 0)


def test_black_ops_streamed_entries_still_need_their_header(tmp_path):
    iwd = tmp_path / "iw_00.iwd"
    with zipfile.ZipFile(iwd, "w") as z:
        z.writestr("sound/music/x.wav", b"\x00" * 16)
    builder = SourceAudioBuilder(Path("ffmpeg.exe"), tmp_path, tmp_path / "zone_raw", archives=[iwd])
    source = builder.locate("sound/music/x.wav")
    assert builder._wave_for(source, tmp_path / "t.wav") == "unreadable streamed header"


def test_every_numeric_column_fits_black_ops_ii_loader():
    from codport.convert.t4_sound import T6_COLUMN_RANGES, fit_t6_columns

    row = {c: "999999" for c in T6_COLUMN_RANGES}
    row.update(DistMin="500000", DistMaxDry="12.6", PitchMin="-9000", VolMax="-3", Probability="nan")
    fitted = fit_t6_columns(row)
    assert fitted["DistMin"] == "65535" and fitted["DistMaxDry"] == "13"
    assert fitted["PitchMin"] == "-2400" and fitted["VolMax"] == "0" and fitted["Probability"] == "0"
    for column, (kind, low, high) in T6_COLUMN_RANGES.items():
        value = float(fitted[column])
        assert low <= value <= high
        if kind != "float":
            assert fitted[column].lstrip("-").isdigit()
