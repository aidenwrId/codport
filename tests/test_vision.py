"""
A port must ship a vision file, and must not poke the renderer's dvars.

Both halves of the same failure, found by looking at a screenshot of the wrong
map. The map's `createart` script -- carried across from the source with the
rest of its scripts -- does this:

    SetDvar( "r_skyColorTemp", 8228.78 );
    VisionSetNaked( "mp_area51", 0 );
    SetDvar( "r_lightGridEnableTweaks", 1 );
    SetDvar( "r_lightGridIntensity", 1.94 );

`VisionSetNaked` names a rawfile the port never shipped, so the film pass runs
on unset constants: the world renders black and white with crushed shadows and
blown highlights while the HUD, composited afterwards, keeps its colour. The
dvars then retune Black Ops II's renderer with Black Ops values.

What made this expensive to find is that **neither effect stops at the map**.
Vision state and dvars are global and are not restored when the level unloads,
so after loading the port once, Black Ops II's own maps render the same broken
way for the rest of the session -- which reads as a damaged installation rather
than as a bad port.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from codport.convert import vision
from codport.core.errors import FindingLog
from codport.gsc.translator import SESSION_GLOBAL_RENDERER_DVARS, GscTranslator

#: A real Black Ops II grading, trimmed. `vc_FSM` carries the Rec.709 luma
#: weights that are the saturation term.
BO2_VISION = """r_filmEnable       "1"
vc_FSM "0.212585 0.715195 0.072220 0.880859"
vc_SMR "1.164402 0.000000 0.000000 0.002557"
vc_HMR "1.063636 0.000000 0.000000 0.002557"
vc_MMR "1.093493 0.000000 0.000000 0.002557"
"""

#: A Black Ops grading. Same purpose, no key in common -- which is exactly why
#: the source's look cannot be translated.
BO1_VISION = """r_filmEnable "1"
r_filmContrast "1.2"
r_bloomTint "1 1 1"
"""


class TestUsability:
    def test_a_black_ops_two_grading_is_usable(self):
        assert vision.is_usable(BO2_VISION)

    def test_a_black_ops_grading_is_not(self):
        # It would link and ship and grade nothing.
        assert not vision.is_usable(BO1_VISION)

    def test_an_empty_file_is_not(self):
        assert not vision.is_usable("")

    def test_the_saturation_term_is_required(self):
        # Without vc_FSM the film pass has no saturation, which is the whole
        # failure this module prevents.
        assert "vc_FSM" in vision.REQUIRED_KEYS
        assert not vision.is_usable(BO2_VISION.replace("vc_FSM", "vc_XXX"))


class TestWriting:
    def test_it_lands_where_the_script_asks_for_it(self, tmp_path):
        path = vision.write(tmp_path, "mp_area51", BO2_VISION)
        assert path == tmp_path / "vision" / "mp_area51.vision"
        assert path.read_text(encoding="utf-8") == BO2_VISION

    def test_the_asset_name_matches_the_path(self):
        assert vision.asset_name("mp_area51") == "vision/mp_area51.vision"

    def test_no_byte_order_mark(self, tmp_path):
        # The engine reads this as plain text; a BOM makes the first key
        # unparseable and the grading silently does nothing.
        path = vision.write(tmp_path, "mp_area51", BO2_VISION)
        assert path.read_bytes()[:3] != b"\xef\xbb\xbf"
        assert path.read_bytes().startswith(b"r_filmEnable")

    def test_no_installation_yields_nothing_rather_than_invented_constants(
        self, tmp_path, monkeypatch
    ):
        # A wrong grading is as visible as no grading, so the caller is told
        # plainly instead of being handed made-up numbers. The cache is pointed
        # at an empty directory: a grading recovered on an earlier run is a
        # legitimate source, and leaving the real one in place would mean this
        # passed or failed depending on whether a convert had been run before.
        monkeypatch.setattr(vision, "cache_path", lambda: tmp_path / "absent.txt")
        context = SimpleNamespace(toolchain=None, workspace=None)
        assert vision.recover(context) == ("", "")

    def test_a_cached_grading_is_reused(self, tmp_path, monkeypatch):
        cache = tmp_path / "bo2_vision.txt"
        cache.write_text(BO2_VISION, encoding="utf-8")
        monkeypatch.setattr(vision, "cache_path", lambda: cache)
        text, donor = vision.recover(SimpleNamespace(toolchain=None, workspace=None))
        assert text == BO2_VISION and donor == "cache"

    def test_a_cached_black_ops_grading_is_not_trusted(self, tmp_path, monkeypatch):
        # A cache written by an older build, or by hand, must still be checked.
        cache = tmp_path / "bo2_vision.txt"
        cache.write_text(BO1_VISION, encoding="utf-8")
        monkeypatch.setattr(vision, "cache_path", lambda: cache)
        assert vision.recover(SimpleNamespace(toolchain=None, workspace=None)) == ("", "")


def _translate(source: str):
    result = GscTranslator().translate(source, "maps/mp/createart/mp_area51_art.gsc")
    return result.output, [f.code for f in result.findings]


class TestRendererDvars:
    @staticmethod
    def _is_live(output: str, dvar: str) -> bool:
        """Does the dvar survive as code, rather than only inside a comment?"""
        return any(
            dvar.lower() in line.lower() and not line.strip().startswith("//")
            for line in output.splitlines()
        )

    def test_a_sky_tweak_is_removed(self):
        out, codes = _translate('main() { SetDvar( "r_skyColorTemp", 8228.78 ); }')
        assert not self._is_live(out, "r_skyColorTemp")
        assert "SCR_RENDERER_DVAR_DROPPED" in codes

    def test_the_removal_says_what_would_have_happened(self):
        # The generic "no such function" reason would be a lie here: setdvar
        # exists, and the damage is that it runs.
        out, _ = _translate('main() { SetDvar( "r_skyColorTemp", 8228.78 ); }')
        assert "no such function" not in out
        assert "after the map unloads" in out

    @pytest.mark.parametrize("dvar", ["r_skyColorTemp", "r_lightTweakSunLight", "r_exposureValue"])
    def test_every_art_dvar_the_source_sets(self, dvar):
        out, _ = _translate(f'main() {{ SetDvar( "{dvar}", 1 ); }}')
        assert not self._is_live(out, dvar)

    @pytest.mark.parametrize("dvar", ["r_lightGridEnableTweaks", "r_lightGridIntensity", "r_lightGridContrast"])
    def test_the_light_grid_tweak_survives(self, dvar):
        # Black Ops II applies it as Black Ops does and its own art scripts set it every load.
        out, codes = _translate(f'main() {{ SetDvar( "{dvar}", 1 ); }}')
        assert self._is_live(out, dvar)
        assert "SCR_RENDERER_DVAR_DROPPED" not in codes

    def test_the_match_is_case_insensitive(self):
        # Source scripts spell these inconsistently.
        out, codes = _translate('main() { setdvar( "R_SKYCOLORTEMP", 1 ); }')
        assert "SCR_RENDERER_DVAR_DROPPED" in codes

    def test_an_ordinary_gameplay_dvar_survives(self):
        # Dropping these would change how the map plays.
        out, codes = _translate('main() { setdvar( "compassmaxrange", "2100" ); }')
        assert self._is_live(out, "compassmaxrange")
        assert "SCR_RENDERER_DVAR_DROPPED" not in codes

    def test_a_wind_dvar_survives(self):
        out, _ = _translate('main() { SetDvar( "enable_global_wind", 1 ); }')
        assert self._is_live(out, "enable_global_wind")

    def test_a_computed_dvar_name_is_left_alone(self):
        # Only a literal can be judged; anything else is left to run.
        out, codes = _translate('main() { setdvar( name, 1 ); }')
        assert "SCR_RENDERER_DVAR_DROPPED" not in codes

    def test_the_list_is_lower_case(self):
        # `_gate_renderer_dvar` lowercases before comparing, so an upper-case
        # entry here would never match anything.
        assert all(d == d.lower() for d in SESSION_GLOBAL_RENDERER_DVARS)
