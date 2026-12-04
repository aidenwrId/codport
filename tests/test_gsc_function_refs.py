"""
Function references and SetSavedDvar, the two script externals zombie_coast v29 still shipped.

* `register_clientflag_callback("actor", flag, clientscripts\\_zombiemode_ai_director::zombie_director_death)`
  passes a *reference*, which Black Ops II links at load exactly like a call. Only calls were gated,
  so two references into Black Ops' director script (which no zone provides) reached the fastfile.
* `SetSavedDvar` is not a builtin of Black Ops II's multiplayer or zombies script VM. It survived on
  the database's symbol set, learned partly from single-player scripts.
"""

from __future__ import annotations

from codport.gsc.translator import GscTranslator


class _FakeIndex:
    """A stand-in for the index built from the user's Black Ops II install."""

    def __init__(self, exports):
        self.exports = {k: {f.lower() for f in v} for k, v in exports.items()}
        self.animtrees = set()
        self.builtins = {"server": {"setdvar"}, "client": set()}

    def has_namespace(self, namespace):
        return namespace.replace("\\", "/").lower() in self.exports

    def has_function(self, namespace, name):
        return name.lower() in self.exports.get(namespace.replace("\\", "/").lower(), ())

    def has_animtree(self, name):
        return False

    def resolve(self, namespace, name):
        key = namespace.replace("\\", "/").lower()
        if key not in self.exports:
            return f"no script {key!r}"
        if name.lower() not in self.exports[key]:
            return f"{key!r} exports no {name!r}"
        return ""

    def declared_parameters(self, namespace, name):
        return None

    def is_builtin(self, name, instance="server"):
        return True

    def providers_of(self, name, instance="server"):
        return []

    def __bool__(self):
        return True


CLIENT = (
    "main()\n{\n"
    "\tregister_clientflag_callback( \"actor\", 3, clientscripts\\mp\\_zombiemode_ai_director::zombie_director_death );\n"
    "\tlevel.light_cb = clientscripts\\mp\\_zombiemode_ai_director::zombie_director_light_update;\n"
    "\tlevel.loop_cb = clientscripts\\mp\\_audio::playloopat;\n"
    "}\n"
)


def test_a_reference_into_a_missing_script_does_not_ship():
    translator = GscTranslator(script_index=_FakeIndex({"clientscripts/mp/_audio": {"playloopat"}}))
    result = translator.translate(CLIENT, "clientscripts/mp/zombie_coast.csc")

    code = "\n".join(line for line in result.output.splitlines() if not line.strip().startswith("//"))
    assert "_zombiemode_ai_director::" not in code, "only the explanatory comment may still name it"
    assert "level.light_cb = undefined;" in code
    assert any("_zombiemode_ai_director::zombie_director_light_update" in c for c in result.calls_unresolved)


def test_a_call_passing_a_missing_reference_is_removed_whole():
    translator = GscTranslator(script_index=_FakeIndex({"clientscripts/mp/_audio": {"playloopat"}}))
    result = translator.translate(CLIENT, "clientscripts/mp/zombie_coast.csc")

    assert "register_clientflag_callback(" not in result.output.replace("// codport: removed register_clientflag_callback()", "")
    assert "// codport: removed register_clientflag_callback()" in result.output


def test_a_reference_the_game_provides_is_kept():
    translator = GscTranslator(script_index=_FakeIndex({"clientscripts/mp/_audio": {"playloopat"}}))
    result = translator.translate(CLIENT, "clientscripts/mp/zombie_coast.csc")

    assert "clientscripts\\mp\\_audio::playloopat" in result.output


def test_setsaveddvar_becomes_setdvar():
    translator = GscTranslator(script_index=_FakeIndex({}))
    result = translator.translate(
        'main()\n{\n\tSetSavedDvar( "zombiemode_path_minz_bias", 17 );\n}\n', "maps/zombie_coast.gsc"
    )

    assert "setsaveddvar" not in result.output.lower()
    assert 'setdvar("zombiemode_path_minz_bias", 17)' in result.output


def test_a_renderer_poke_through_setsaveddvar_is_still_dropped():
    translator = GscTranslator(script_index=_FakeIndex({}))
    result = translator.translate(
        'main()\n{\n\tSetSavedDvar( "r_skyColorTemp", 6500 );\n}\n', "maps/createart/zombie_coast_art.gsc"
    )

    assert "setsaveddvar" not in result.output.lower()
    assert 'setdvar("r_skyColorTemp"' not in result.output


def test_the_light_grid_tweak_is_kept_as_stock_maps_set_it():
    """zm_transit_art and zm_nuked_art set these themselves; T6 applies them as Black Ops does."""
    translator = GscTranslator(script_index=_FakeIndex({}))
    result = translator.translate(
        'main()\n{\n\tSetSavedDvar( "r_lightGridIntensity", 1.7 );\n}\n', "maps/createart/zombie_coast_art.gsc"
    )
    assert 'setdvar("r_lightGridIntensity", 1.7)' in result.output
