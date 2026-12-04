"""Black Ops' setVolFogForClient becomes Black Ops II's client fog builtins, fade and all."""

from __future__ import annotations

from codport.bo2.script_index import ScriptIndex
from codport.gsc import client_fog
from codport.gsc.translator import GscTranslator

CSC = """
lighthouse_fog_change(ent_player)
{
	time = 10;
	setVolFogForClient(ent_player GetLocalClientNumber(), 251.982, 700, 697.379, 1000.6, 0.235294, 0.290196,
		0.337255, 10, 0.760784, 0.796079, 0.807843, -0.862899, 0.264579, 0.430586, 0, 0, time, 0.97);
}
"""


def test_a_client_script_call_becomes_the_helper_written_into_the_script():
    result = GscTranslator().translate(CSC, "clientscripts/zombie_coast_fx.csc")
    assert result.helpers_added == [client_fog.SOURCE_NAME]
    assert result.calls_unresolved == []
    out = result.output
    assert "codport_setvolfogforclient(ent_player GetLocalClientNumber(), 251.982" in out
    assert "\tsetVolFogForClient(" not in out    # no call left; the helper's comment names it
    # The helper, once, applying each step with the two builtins t6zm.exe has.
    assert out.count("\ncodport_setvolfogforclient( localclientnum") == 1
    assert "setclientvolumetricfog( v[0]" in out and "switchtoclientvolumetricfog( localclientnum )" in out


def test_a_script_without_the_call_gets_no_helper():
    result = GscTranslator().translate("main()\n{\n\twait 1;\n}\n", "clientscripts/zombie_coast.csc")
    assert result.helpers_added == []
    assert "codport_setvolfogforclient" not in result.output


def test_the_fog_builtins_count_as_client_builtins():
    index = ScriptIndex()
    for name in ("setclientvolumetricfog", "switchtoclientvolumetricfog", "switchtoservervolumetricfog",
                 "setworldfogactivebank"):
        assert index.is_builtin(name, "client")
        assert not index.is_builtin(name, "server")
