"""
Black Ops' sound falloff curves onto Black Ops II's by shape (codport/bo2/sound_curves.py).

The two games' same-named curves differ: Black Ops' `default` holds the volume up where Black Ops II's
falls off steeply, and Black Ops' `curve*`/`log*` reached the CSV as `default` (2026-10-01).
"""

from __future__ import annotations

import json

from codport.bo2.sound_curves import T5_CURVES, T6_CURVES, apply_t5_curves, nearest_t6
from codport.convert.source_audio import alias_t5_records, t5_record


def test_black_ops_default_is_black_ops_ii_cosdelay_not_its_default():
    assert nearest_t6("default") == "cosdelay"
    # Shapes both games share keep their names.
    for name in ("allon", "alloff", "rcurve0", "rcurve1", "rcurve2", "cos"):
        assert nearest_t6(name) == name
    assert nearest_t6("no_such_curve") is None


def test_every_black_ops_curve_maps_to_one_black_ops_ii_has():
    for name in T5_CURVES:
        assert nearest_t6(name) in T6_CURVES


def test_rows_take_their_aliases_own_curves(tmp_path):
    pkg = tmp_path / "bank.sndpkg.json"
    pkg.write_text(json.dumps({"aliases": [
        {"name": "zmb_a", "file": "sound/a.wav",
         "t5": {"dryCurve": "default", "dryMinCurve": "allon", "wetCurve": "log1", "wetMinCurve": "rdefault"}},
    ]}), encoding="utf-8")
    records = alias_t5_records(pkg)
    row = {"Name": "ZMB_A", "FileSource": "sound\\a.wav", "DryMinCurve": "allon", "DryMaxCurve": "default",
           "WetMinCurve": "allon", "WetMaxCurve": "default"}
    out = apply_t5_curves(row, t5_record(records, row))
    assert out == {**row, "DryMaxCurve": "cosdelay", "WetMaxCurve": "steep", "WetMinCurve": "rcurve3"}
    # A dump without the curves (an older cache) leaves the row alone.
    assert apply_t5_curves(row, {"group": "ambience"}) == row
    assert apply_t5_curves(row, None) == row


def test_volumes_move_by_the_group_level_difference():
    from codport.bo2.sound_levels import apply_t5_level, level_gain_db

    # Relative to the player's guns, which keep their level (v155: the guns drowned under the world).
    assert abs(level_gain_db("wpn_aslt_plr", "grp_weapon")) < 0.05
    assert abs(level_gain_db("voice", "grp_voice") + 2.0) < 0.1
    assert abs(level_gain_db("event", "grp_hdrfx") - 1.0) < 0.1
    row = {"VolumeGroup": "grp_hdrfx", "VolMin": "90.0000", "VolMax": "99.5000"}
    out, clipped = apply_t5_level(row, {"group": "event"})
    assert abs(float(out["VolMin"]) - 91.0) < 0.1 and out["VolMax"] == "100.0000" and clipped
    # Quieter in Black Ops: the volume comes down.
    out, clipped = apply_t5_level({"VolumeGroup": "grp_weapon", "VolMin": "95", "VolMax": "95"}, {"group": "wpn_decay"})
    assert abs(float(out["VolMax"]) - 89.0) < 0.1 and not clipped
    # Nothing recorded: the row is untouched.
    assert apply_t5_level(row, None) == (row, False)


def test_shared_and_own_rows_take_the_same_black_ops_mix():
    # v150: the shared aliases carried into the map's banks skipped the curves and levels.
    from codport.convert.source_audio import SourceAudioResult, _black_ops_mix

    records = {("chr_death", ""): {"dryCurve": "default", "dryMinCurve": "allon", "wetCurve": "default",
                                   "wetMinCurve": "rdefault", "group": "event"}}
    result = SourceAudioResult()
    row = {"Name": "chr_death", "FileSource": "", "DryMinCurve": "allon", "DryMaxCurve": "default",
           "WetMinCurve": "allon", "WetMaxCurve": "default", "VolumeGroup": "grp_hdrfx",
           "VolMin": "90", "VolMax": "90"}
    out = _black_ops_mix(row, records, result)
    assert out["DryMaxCurve"] == "cosdelay" and abs(float(out["VolMax"]) - 91.0) < 0.1
    assert result.levelled == 1 and result.uncurved == 0
    _black_ops_mix(row, {("chr_death", ""): {"group": "event"}}, result)
    assert result.uncurved == 1
