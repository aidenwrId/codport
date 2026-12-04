"""
A script_model stays an entity, carrying its model and every source key.

Regression for mp_nuked and mp_area51 v26 (reported 2026-09-15): S&D bomb stacks, HQ crates and
CTF flags stood on the map in every game mode. They are script_models with a
`script_gameobjectname`, and Black Ops II's `_gameobjects::main` deletes each one whose names do
not include the running gametype -- but the port baked every script_model into the world as a
visual-only prop, which no script can find or delete and nothing collides with.
"""

from __future__ import annotations

from types import SimpleNamespace

from codport.bo2.native_world import WorldGltfBuilder
from codport.codir.common import Vec3
from codport.codir.entity import CodirEntity, EntityRole, Transform

BOMB = {
    "model": "p_glo_bomb_stack",
    "script_gameobjectname": "bombzone",
    "targetname": "bombzone_a",
    "script_exploder": "3",
}


def _entity(classname: str, keys: dict[str, str]) -> CodirEntity:
    entity = CodirEntity(classname=classname, keys=dict(keys), role=EntityRole.STATIC_MODEL)
    entity.transform = Transform(origin=Vec3(10.0, 20.0, 0.0))
    return entity


def _script_model_nodes(builder: WorldGltfBuilder) -> list[dict]:
    return [n for n in builder.nodes if (n.get("extras") or {}).get("classname") == "script_model"]


def _world_props(builder: WorldGltfBuilder) -> list[str]:
    return [n["extras"]["xmodel"] for n in builder.nodes if "xmodel" in (n.get("extras") or {})]


def test_a_script_model_becomes_an_entity_keeping_its_model_and_gametype_names():
    builder = WorldGltfBuilder("mp_test", "wc/test")
    bomb = _entity("script_model", BOMB)

    builder.add_static_models([bomb], available={"p_glo_bomb_stack"})
    assert _world_props(builder) == [], "a script_model must not be baked into the world"

    builder.add_entities([bomb])
    [node] = _script_model_nodes(builder)
    assert node["extras"]["model"] == "p_glo_bomb_stack"
    assert node["extras"]["script_gameobjectname"] == "bombzone"
    assert node["extras"]["targetname"] == "bombzone_a"
    assert node["extras"]["script_exploder"] == "3"


def test_the_entity_reaches_the_collision_document_the_compiler_reads_entities_from():
    builder = WorldGltfBuilder("mp_test", "wc/test")
    builder.collision = SimpleNamespace(positions=[(0.0, 0.0, 0.0), (64.0, 0.0, 0.0), (0.0, 64.0, 0.0)],
                                        indices=[0, 1, 2])
    bomb = _entity("script_model", BOMB)
    builder.add_static_models([bomb], available={"p_glo_bomb_stack"})
    builder.add_entities([bomb])

    nodes = builder.build_collision()["nodes"]
    assert [n["extras"]["model"] for n in nodes if (n.get("extras") or {}).get("classname") == "script_model"] == [
        "p_glo_bomb_stack"
    ]


def test_a_script_model_whose_model_did_not_convert_is_dropped_not_shipped():
    builder = WorldGltfBuilder("mp_test", "wc/test")
    crate = _entity("script_model", {"model": "p_missing_crate", "targetname": "hq_crate"})

    builder.add_static_models([crate], available=set())
    builder.add_entities([crate])

    assert _script_model_nodes(builder) == []
    assert any("script_models were dropped" in note for note in builder.notes)


def test_a_misc_model_is_still_placed_as_a_world_prop():
    builder = WorldGltfBuilder("mp_test", "wc/test")
    prop = _entity("misc_model", {"model": "p_glo_crate"})

    builder.add_static_models([prop], available={"p_glo_crate"})
    builder.add_entities([prop])

    assert _world_props(builder) == ["p_glo_crate"]
    assert _script_model_nodes(builder) == []


def test_a_script_model_naming_a_model_a_runtime_zone_holds_is_kept():
    # mp_area51 v27 dropped both CTF flags: `mp_flag_neutral` lives in Black Ops II's common zones,
    # not in the map's converted set.
    builder = WorldGltfBuilder("mp_test", "wc/test")
    flag = _entity("script_model", {"model": "mp_flag_neutral", "script_gameobjectname": "ctf",
                                    "targetname": "ctf_flag_allies"})

    builder.add_static_models([flag], available=set(), entity_models={"mp_flag_neutral"})
    builder.add_entities([flag])

    assert [n["extras"]["model"] for n in _script_model_nodes(builder)] == ["mp_flag_neutral"]
