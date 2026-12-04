"""
A Black Ops map's fog comes from its createart script and must reach Black Ops II's baked fog.

Regression for mp_area51 / mp_nuked v25 (2026-09-15): GfxWorld fog shipped switched off (opacity 0)
while every stock Black Ops II map surveyed ships it on, and both source maps set fog with
`setVolFog` in `maps/mp/createart/<map>_art.gsc`.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from codport.convert.fog import parse_volfog, volfog_keys, volfog_worldspawn_keys

#: mp_area51's own art script, as extracted.
AREA51_ART = """
main()
{
	level.tweakfile = true;
	start_dist = 406;
	half_dist = 3201.78;
	half_height = 3799.33;
	base_height = 1.59365;
	fog_r = 0.647059;
	fog_g = 0.686275;
	fog_b = 1;
	fog_scale = 6.12107;
	sun_col_r = 1;
	sun_col_g = 0.921569;
	sun_col_b = 0.607843;
	sun_dir_x = -0.0316319;
	sun_dir_y = -0.770649;
	sun_dir_z = 0.636474;
	sun_start_ang = 1.57151;
	sun_stop_ang = 50.367;
	time = 0;
	max_fog_opacity = 0.624002;
	setVolFog(start_dist, half_dist, half_height, base_height, fog_r, fog_g, fog_b, fog_scale, sun_col_r, sun_col_g, sun_col_b, sun_dir_x, sun_dir_y, sun_dir_z, sun_start_ang, sun_stop_ang, time, max_fog_opacity);
	VisionSetNaked("mp_area51", 0);
}
"""


def test_the_art_scripts_locals_are_read():
    fog = parse_volfog(AREA51_ART)
    assert fog is not None
    assert fog["start_dist"] == 406 and fog["half_dist"] == pytest.approx(3201.78)
    assert fog["max_fog_opacity"] == pytest.approx(0.624002)


def test_fog_maps_onto_black_ops_two_fields_by_name():
    keys = volfog_keys(parse_volfog(AREA51_ART))
    r, g, b = (float(v) for v in keys["fogcolor"].split())
    assert (r, g, b) == pytest.approx((0.647059 * 6.12107, 0.686275 * 6.12107, 6.12107), rel=1e-4)
    assert float(keys["fogopacity"]) == pytest.approx(0.624002)
    assert float(keys["sunfogopacity"]) == pytest.approx(0.624002)
    assert float(keys["fognear"]) == 406
    assert float(keys["foghalfdist"]) == pytest.approx(3201.78)
    assert float(keys["foghalfheight"]) == pytest.approx(3799.33)
    assert float(keys["fogbaseheight"]) == pytest.approx(1.59365)
    assert float(keys["sunfoginner"]) == pytest.approx(1.57151)
    assert float(keys["sunfogouter"]) == pytest.approx(50.367)
    # sun_dir points up and toward -y: a negative pitch (above the horizon), yaw near 268.
    assert float(keys["sunfogpitch"]) == pytest.approx(-39.54, abs=0.05)
    assert float(keys["sunfogyaw"]) == pytest.approx(267.65, abs=0.05)


def test_literal_arguments_are_accepted_and_computed_ones_are_not():
    literal = "setVolFog(150, 2000, 500, 0, 1, 1, 1, 2, 1, 1, 1, 0, 0, 1, 0, 90, 0, 0.5);"
    assert parse_volfog(literal)["fog_scale"] == 2
    computed = "a = 1; setVolFog(a * 2, 2000, 500, 0, 1, 1, 1, 2, 1, 1, 1, 0, 0, 1, 0, 90, 0, 0.5);"
    assert parse_volfog(computed) is None
    assert parse_volfog("VisionSetNaked(\"x\", 0);") is None


def test_the_maps_own_art_script_is_preferred():
    scripts = {
        "maps/mp/createart/mp_other_art.gsc": SimpleNamespace(source=AREA51_ART.replace("start_dist = 406", "start_dist = 1")),
        "maps/mp/createart/mp_area51_art.gsc": SimpleNamespace(source=AREA51_ART),
        "maps/mp/mp_area51.gsc": SimpleNamespace(source="main() { maps\\mp\\createart\\mp_area51_art::main(); }"),
    }
    assert volfog_worldspawn_keys(scripts, "mp_area51")["fognear"] == "406"
    assert volfog_worldspawn_keys({}, "mp_area51") == {}


# ---- the fog Black Ops actually applies ----------------------------------------------------------

from codport.convert.fog import applied_fog

_ART_UNCALLED = """
main()
{
	//level thread fog_settings();
}

fog_settings()
{
	start_dist = 80; half_dist = 200; half_height = 700; base_height = 976;
	fog_r = 0.1; fog_g = 0.2; fog_b = 0.3; fog_scale = 4;
	sun_col_r = 1; sun_col_g = 1; sun_col_b = 1; sun_dir_x = 1; sun_dir_y = 0; sun_dir_z = 0;
	sun_start_ang = 0; sun_stop_ang = 0; time = 10; max_fog_opacity = 0.97;
	setVolFog(start_dist, half_dist, half_height, base_height, fog_r, fog_g, fog_b, fog_scale,
		sun_col_r, sun_col_g, sun_col_b, sun_dir_x, sun_dir_y, sun_dir_z, sun_start_ang,
		sun_stop_ang, time, max_fog_opacity);
}
"""

_CLIENT = """
lighthouse_fog_change(ent_player)
{
	setVolFogForClient(0, 1, 2, 3, 4, 0.5, 0.5, 0.5, 10, 1, 1, 1, 1, 0, 0, 0, 0, 1, 1);
}

exterior_fog_change(ent_player)
{
	start_dist = 120; half_dist = 250; half_height = 700; base_height = 976;
	fog_r = 0.13; fog_g = 0.19; fog_b = 0.23; fog_scale = 7;
	sun_col_r = 0.7; sun_col_g = 0.7; sun_col_b = 0.8; sun_dir_x = -0.8; sun_dir_y = 0.2; sun_dir_z = 0.4;
	sun_start_ang = 0; sun_stop_ang = 0; time = 10; max_fog_opacity = 1;
	setVolFogForClient(ent_player GetLocalClientNumber(),start_dist, half_dist, half_height, base_height, fog_r, fog_g, fog_b, fog_scale,
		sun_col_r, sun_col_g, sun_col_b, sun_dir_x, sun_dir_y, sun_dir_z, sun_start_ang,
		sun_stop_ang, time, max_fog_opacity);
}
"""


def test_an_uncalled_createart_fog_is_not_the_one_shown():
    """zombie_coast: fog_settings() is never threaded; the client exterior trigger fogs the map."""
    fog, where = applied_fog(_ART_UNCALLED, {"clientscripts/zombie_coast_fx.csc": _CLIENT})
    assert "exterior_fog_change" in where
    assert fog["half_dist"] == 250 and fog["fog_scale"] == 7


def test_a_called_createart_fog_wins():
    art = _ART_UNCALLED.replace("//level thread fog_settings();", "level thread fog_settings();")
    fog, where = applied_fog(art, {"x.csc": _CLIENT})
    assert where == "createart fog_settings()"
    assert fog["half_dist"] == 200


def test_a_sun_lobe_black_ops_does_not_draw_takes_the_fog_colour():
    fog, _ = applied_fog("", {"x.csc": _CLIENT})
    keys = volfog_keys(fog)
    assert keys["sunfogcolor"] == keys["fogcolor"]


def test_no_fog_anywhere():
    assert applied_fog("main() { }", {}) == (None, "")
