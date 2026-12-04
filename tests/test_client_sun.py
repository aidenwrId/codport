"""
Black Ops' SetSunLight / ResetSunLight on Black Ops II's sun dvar (codport/gsc/client_sun.py).

Regression for zombie_coast (2026-09-25): the 25 calls that flash the sun when the power comes on and
with each lightning strike were deleted, so neither flashed.
"""

from __future__ import annotations

from codport.bo2.script_index import ScriptIndex
from codport.gsc.client_sun import sun_reference
from codport.gsc.translator import GscTranslator

SOURCE = "flash()\n{\n\tSetSunLight( 2, 2, 2 );\n\twait .1;\n\tResetSunLight();\n}\n"


def test_the_source_sun_colour_is_read_even_with_black_ops_missing_space():
    assert abs(sun_reference({"suncolor": ".567 .613.653"}) - 0.611) < 1e-9
    assert abs(sun_reference({"suncolor": "1.0 0.5 0.25"}) - 1.75 / 3) < 1e-9
    assert sun_reference({}) == 1.0


def test_client_calls_become_helpers_scaling_the_sun_dvar_relative_to_the_source_sun():
    result = GscTranslator(script_index=ScriptIndex(exports={"x": {"y"}}), sun_reference=0.611) \
        .translate(SOURCE, "clientscripts/zombie_coast.csc")
    out = result.output
    assert "codport_setsunlight(2, 2, 2);" in out and "codport_resetsunlight();" in out
    assert 'getdvarfloat( #"r_lightTweakSunLight" )' in out
    assert "( ( r + g + b ) / 3 ) / 0.6110;" in out
    # zombie_coast v59: 11 x 2/.611 = 36 was refused ("Domain is any number from 0 to 32").
    assert "if ( value > 32 )" in out and 'setsaveddvar( "r_lightTweakSunLight", value );' in out
    assert out.count("codport_setsunlight( r, g, b )") == 1


def test_a_server_script_is_left_to_the_ordinary_gates():
    result = GscTranslator(script_index=ScriptIndex(exports={"x": {"y"}})).translate(SOURCE, "maps/m.gsc")
    assert "codport_setsunlight" not in result.output


def test_the_helper_compiles_as_a_client_script(tmp_path):
    import shutil
    import subprocess
    from pathlib import Path

    tool = Path(__file__).resolve().parents[1] / "tools" / "gsc-tool" / "gsc-tool.exe"
    if not tool.is_file() or shutil.which("cmd") is None:
        return
    out = GscTranslator(script_index=ScriptIndex(exports={"x": {"y"}}), sun_reference=0.611) \
        .translate(SOURCE, "clientscripts/zombie_coast.csc").output
    src = tmp_path / "in" / "clientscripts" / "mp"
    src.mkdir(parents=True)
    (src / "t.csc").write_text(out)
    subprocess.run([str(tool), "-m", "comp", "-g", "t6", "-s", "pc", "-i", "client", "-w", "in", "in"],
                   cwd=tmp_path, capture_output=True, timeout=120)
    assert any(tmp_path.rglob("compiled/**/t.csc"))
