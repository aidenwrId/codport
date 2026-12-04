"""
A Black Ops light entity is not a Black Ops II light entity.

Both games spell the class `light`, so it passes every name-based check, and
both carry `radius`, `_color` and `intensity`. What differs is the part that
matters: Black Ops II builds the light from a `gfxlightdef` named by the `def`
key, and keeps almost every one of those inside an individual map's fastfile.
`white_light` and `gobo_fluorescent_light` are in `mp_dockside.ff`; the only
definition in an always-loaded zone is `light_dynamic`, in code_post_gfx_mp/zm.

A light whose definition will not be loaded does not render dimly. The engine
cannot run `makelight` on it, and the script that follows up dies:

    MakeMixerLight can only be called on ents that have been turned into lights
    using the 'makelight' command.  Failed light is at (-1707.00, 1471.00, -247.00)

followed by 0xC0000005 during level init -- after the map has loaded and the
player has joined. That is the crash this file exists to prevent, seen on
mp_area51, whose single BO1 light names `white_light`.

Two separate mistakes produced it, and both are covered here: `def` was in
DISCARD_KEYS, so the key never reached the output at all; and nothing checked
whether the definition was reachable even when it did.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from codport.codir.entity import CodirEntity, CodirEntityList
from codport.convert.entities import DISCARD_KEYS, EntityConverter

#: The only light definition Black Ops II loads for every map.
ALWAYS_LOADED = "light_dynamic"
#: Real name from mp_area51's BO1 mapents; in Black Ops II it is inside
#: mp_dockside.ff and so unreachable from a custom map.
MAP_LOCAL = "white_light"


def _light(lightdef: str | None, origin: str = "-1707 1471 -247") -> CodirEntity:
    keys = {
        "classname": "light",
        "origin": origin,
        "radius": "700",
        "intensity": "20",
        "_color": "0.25098 0.666667 0.917647",
        "targetname": "fire_flicker",
        # Black Ops spells a spot light with these; Black Ops II does not use them.
        "fov_outer": "120",
        "fov_inner": "60",
        "superellipse": "0.55 1 0.55 1",
        "spawnflags": "134",
    }
    if lightdef is not None:
        keys["def"] = lightdef
    return CodirEntity(index=0, classname="light", keys=keys)


def _context(lightdefs: set[str] | None):
    database = None
    if lightdefs is not None:
        database = SimpleNamespace(
            entity_classnames={"light", "script_model"},
            linkable_lightdefs=set(lightdefs),
        )
    return SimpleNamespace(
        bo2db=database,
        config=SimpleNamespace(ignored_assets=set()),
        is_ignored=lambda name: False,
    )


def _convert(entity: CodirEntity, lightdefs: set[str] | None):
    entities = CodirEntityList(entities=[entity])
    return EntityConverter().convert(entities, _context(lightdefs))


class TestTheDiscardedKey:
    def test_def_is_no_longer_thrown_away(self):
        # It names the gfxlightdef. Black Ops II's own light entities carry it.
        assert "def" not in DISCARD_KEYS

    def test_a_supportable_light_keeps_its_definition(self):
        result = _convert(_light(ALWAYS_LOADED), {ALWAYS_LOADED})
        assert len(result.value.entities) == 1
        assert result.value.entities[0].keys["def"] == ALWAYS_LOADED


class TestUnreachableDefinitions:
    def test_a_light_naming_a_map_local_definition_is_dropped(self):
        result = _convert(_light(MAP_LOCAL), {ALWAYS_LOADED})

        assert result.value.entities == []
        assert result.value.dropped_lights == 1

    def test_the_drop_is_reported_with_what_is_available(self):
        result = _convert(_light(MAP_LOCAL), {ALWAYS_LOADED})

        found = [f for f in result.findings if f.code == "ENT_LIGHT_NO_LIGHTDEF"]
        assert len(found) == 1
        assert MAP_LOCAL in found[0].summary
        assert ALWAYS_LOADED in found[0].likely_cause
        assert found[0].detail["available"] == [ALWAYS_LOADED]

    def test_a_light_with_no_definition_at_all_is_dropped(self):
        # Nothing for makelight to build from, so the same crash.
        result = _convert(_light(None), {ALWAYS_LOADED})
        assert result.value.entities == []
        assert result.value.dropped_lights == 1

    def test_the_origin_is_reported_so_it_can_be_found_in_radiant(self):
        result = _convert(_light(MAP_LOCAL, origin="12 34 56"), {ALWAYS_LOADED})
        found = [f for f in result.findings if f.code == "ENT_LIGHT_NO_LIGHTDEF"]
        assert "12" in found[0].summary


class TestDegradedDatabase:
    def test_no_database_keeps_the_light(self):
        # Nothing to check against. Refusing every light because the database is
        # missing would be a worse failure than the one being prevented.
        result = _convert(_light(MAP_LOCAL), None)
        assert len(result.value.entities) == 1

    def test_an_empty_lightdef_set_keeps_the_light(self):
        # An empty set means the database was built without reading a zone that
        # carries light definitions, not that none exist.
        result = _convert(_light(MAP_LOCAL), set())
        assert len(result.value.entities) == 1


class TestOtherEntitiesAreUntouched:
    @pytest.mark.parametrize("classname", ["script_model", "trigger_multiple", "light_1"])
    def test_only_the_light_class_is_gated(self, classname):
        entity = CodirEntity(
            index=0,
            classname=classname,
            keys={"classname": classname, "origin": "0 0 0", "def": MAP_LOCAL},
        )
        result = _convert(entity, {ALWAYS_LOADED})
        assert len(result.value.entities) == 1
        assert result.value.dropped_lights == 0


# ---------------------------------------------------------------------------
# dangling model references
# ---------------------------------------------------------------------------


def _model_context(converted: set[str], linkable: set[str]):
    """A context where exactly these xmodels can be resolved."""
    return SimpleNamespace(
        bo2db=SimpleNamespace(
            entity_classnames={"script_model", "script_struct"},
            linkable_models=set(linkable),
            linkable_lightdefs={ALWAYS_LOADED},
        ),
        config=SimpleNamespace(ignored_assets=set()),
        is_ignored=lambda name: False,
        scratch={"model_converter": SimpleNamespace(
            converted={n: object() for n in converted}
        )},
    )


def _prop(model: str, classname: str = "script_model") -> CodirEntity:
    return CodirEntity(
        index=0,
        classname=classname,
        keys={"classname": classname, "origin": "10 20 30",
              "targetname": "prop", "model": model},
    )


def _run(entity: CodirEntity, converted=frozenset(), linkable=frozenset()):
    entities = CodirEntityList(entities=[entity])
    return EntityConverter().convert(entities, _model_context(converted, linkable))


class TestDanglingModels:
    """
    A model name nothing provides is a crash, not a missing prop.

    Black Ops II stores the unresolved lookup as a null `XModel*` and the
    renderer reads `XModel::radius` at offset 0xA8 during culling -- so the
    access violation lands the first time the player turns to face it, long
    after the map loaded. Three Black Ops models that never converted put
    fifteen of these into mp_area51.
    """

    def test_a_model_this_port_converted_is_kept(self):
        result = _run(_prop("dest_a51_fueltank_01_d0"),
                      converted={"dest_a51_fueltank_01_d0"})
        assert result.value.entities[0].keys["model"] == "dest_a51_fueltank_01_d0"

    def test_a_model_black_ops_two_supplies_is_kept(self):
        # mp_flag_neutral and tag_origin are real Black Ops II models.
        result = _run(_prop("mp_flag_neutral"), linkable={"mp_flag_neutral"})
        assert result.value.entities[0].keys["model"] == "mp_flag_neutral"

    def test_a_model_nothing_provides_is_stripped(self):
        result = _run(_prop("t5_weapon_briefcase_bomb_world"),
                      converted={"something_else"}, linkable={"tag_origin"})
        entity = result.value.entities[0]
        assert "model" not in entity.keys
        assert result.value.dropped_models == {"t5_weapon_briefcase_bomb_world": 1}

    def test_the_entity_survives_so_scripts_still_find_it(self):
        # Deleting it would change the map; invisible is the honest outcome.
        result = _run(_prop("dest_rus_console_box_A_d0"), converted={"x"})
        entity = result.value.entities[0]
        assert entity.keys["targetname"] == "prop"
        assert entity.keys["origin"] == "10 20 30"

    def test_it_is_reported_with_the_name_and_class(self):
        result = _run(_prop("dest_rus_console_box_A_d0"), converted={"x"})
        found = [f for f in result.findings if f.code == "ENT_MODEL_UNRESOLVABLE"]
        assert len(found) == 1
        assert found[0].detail["model"] == "dest_rus_console_box_A_d0"
        assert found[0].detail["classname"] == "script_model"

    def test_a_brush_model_index_is_not_a_name(self):
        # `*3` indexes the map's own brush geometry; there is nothing to look up.
        result = _run(_prop("*3", classname="script_brushmodel"), converted={"x"})
        assert result.value.entities[0].keys["model"] == "*3"
        assert not result.value.dropped_models

    def test_an_entity_with_no_model_is_untouched(self):
        entity = CodirEntity(
            index=0, classname="script_struct",
            keys={"classname": "script_struct", "origin": "0 0 0"},
        )
        result = _run(entity, converted={"x"})
        assert not result.value.dropped_models

    def test_nothing_is_stripped_when_nothing_is_known(self):
        # With no converted set and no database, stripping every model would
        # empty the map on the strength of no evidence at all.
        entities = CodirEntityList(entities=[_prop("anything")])
        context = SimpleNamespace(
            bo2db=None,
            config=SimpleNamespace(ignored_assets=set()),
            is_ignored=lambda name: False,
            scratch={},
        )
        result = EntityConverter().convert(entities, context)
        assert result.value.entities[0].keys["model"] == "anything"


class TestUnbuildableDestructibles:
    """
    A destructibledef nothing provides is a crash, not an unbreakable prop.

    Black Ops II reads the definition's model without checking the definition
    itself exists -- `mov eax, [eax+4]`, `DestructibleDef::model` -- so an
    unresolved name faults the moment the player nears the prop. mp_area51
    named fifteen definitions across 103 entities and shipped none of them;
    Black Ops II keeps every one inside an individual map's fastfile and
    OpenAssetTools has no T6 loader to build one.
    """

    @staticmethod
    def _prop(defname: str) -> CodirEntity:
        return CodirEntity(
            index=0, classname="script_model",
            keys={"classname": "script_model", "origin": "1 2 3",
                  "model": "ok_model", "destructibledef": defname},
        )

    def test_an_unbuildable_definition_is_stripped(self):
        result = _run(self._prop("dest_a51_fueltank_01"), converted={"ok_model"})
        entity = result.value.entities[0]
        assert "destructibledef" not in entity.keys
        assert result.value.dropped_destructibles == {"dest_a51_fueltank_01": 1}

    def test_the_prop_keeps_its_model_and_place(self):
        result = _run(self._prop("dest_a51_fueltank_01"), converted={"ok_model"})
        entity = result.value.entities[0]
        assert entity.keys["model"] == "ok_model"
        assert entity.keys["origin"] == "1 2 3"

    def test_it_is_reported(self):
        result = _run(self._prop("dest_xray_cabinet_01"), converted={"ok_model"})
        found = [f for f in result.findings
                 if f.code == "ENT_DESTRUCTIBLE_UNBUILDABLE"]
        assert len(found) == 1
        assert found[0].detail["destructibledef"] == "dest_xray_cabinet_01"

    def test_an_entity_without_one_is_untouched(self):
        result = _run(_prop("ok_model"), converted={"ok_model"})
        assert not result.value.dropped_destructibles

    def test_a_definition_that_could_be_provided_is_kept(self):
        # Nothing can today, but the set is consulted rather than assumed
        # empty, so this stops stripping the day they can be built.
        entities = CodirEntityList(entities=[self._prop("dest_buildable")])
        context = _model_context({"ok_model"}, set())
        context.scratch["destructibledefs"] = {"dest_buildable"}
        result = EntityConverter().convert(entities, context)
        assert result.value.entities[0].keys["destructibledef"] == "dest_buildable"
