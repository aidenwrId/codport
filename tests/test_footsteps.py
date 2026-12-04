"""The stock footstep tables are staged for the map's zone."""

import json

from codport.bo2.footsteps import MARKER, TABLE_BYTES, TABLES, VERSION, ensure_footstep_tables, stage_footstep_tables


def test_cached_tables_are_used_and_staged(tmp_path):
    folder = tmp_path / "donors" / "zm_nuked_footsteps"
    (folder / "footsteptable").mkdir(parents=True)
    for name in TABLES:
        (folder / "footsteptable" / name).write_bytes(bytes(TABLE_BYTES))
    (folder / MARKER).write_text(json.dumps({"version": VERSION}), encoding="utf-8")
    tables = ensure_footstep_tables(None, None, None, tmp_path)
    assert tables == folder / "footsteptable"
    staged = stage_footstep_tables(tables, tmp_path / "zone_raw")
    assert staged == list(TABLES)
    assert (tmp_path / "zone_raw" / "footsteptable" / "default_1st_person").stat().st_size == TABLE_BYTES


def test_incomplete_cache_is_not_used(tmp_path):
    folder = tmp_path / "donors" / "zm_nuked_footsteps"
    (folder / "footsteptable").mkdir(parents=True)
    (folder / "footsteptable" / "default_1st_person").write_bytes(bytes(10))
    (folder / MARKER).write_text(json.dumps({"version": VERSION}), encoding="utf-8")
    # No Unlinker to dump with: nothing, rather than a short table the linker would refuse.
    assert ensure_footstep_tables(None, None, None, tmp_path) is None


def test_black_ops_footsteps_use_black_ops_ii_footstep_pan():
    from codport.convert.source_audio import announcer_unlimited, footsteps_front

    assert footsteps_front({"Name": "fly_step_run_plr_metal", "Pan": "fly_foot_all"})["Pan"] == "front"
    assert footsteps_front({"Name": "fly_dtp_collide_plr", "Pan": "fly_foot_all"})["Pan"] == "fly_foot_all"
    assert announcer_unlimited({"Name": "zmb_vox_ann_maxammo", "VoiceLimit": "yes"})["VoiceLimit"] == "no"


def test_flat_black_ops_aliases_get_a_reach():
    from codport.convert.source_audio import flat_alias_reach

    row = flat_alias_reach({"Name": "fly_step_run_plr_metal", "PanType": "2d", "DistMaxDry": "0", "DistMaxWet": "0"})
    assert row["DistMaxDry"] == "5000" and row["DistMaxWet"] == "5000"
    spatial = {"Name": "amb_x", "PanType": "3d", "DistMaxDry": "0", "DistMaxWet": "0"}
    assert flat_alias_reach(spatial) == spatial
    kept = flat_alias_reach({"Name": "x", "PanType": "2d", "DistMaxDry": "800", "DistMaxWet": "800"})
    assert kept["DistMaxDry"] == "800"
