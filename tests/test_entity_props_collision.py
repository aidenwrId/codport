"""
Only the source clipmap's own static models may become static collision.

Regression for mp_area51 v20: 30 props that were script_model entities in the source
(doors, barrels, crates) were placed as static props, their models carried collision
surfaces, and the collision pass turned every placement into a clipmap static model --
two barriers on routes the source leaves clear.
"""

from __future__ import annotations

from types import SimpleNamespace

from codport.bo2.native_world import Vec3, WorldGltfBuilder
from codport.codir.entity import EntityRole


def _builder() -> WorldGltfBuilder:
    builder = WorldGltfBuilder("mp_test", "wc/test")
    builder.collision = SimpleNamespace(positions=[(0.0, 0.0, 0.0), (64.0, 0.0, 0.0), (0.0, 64.0, 0.0)],
                                        indices=[0, 1, 2])
    return builder


def _entity(model: str) -> SimpleNamespace:
    return SimpleNamespace(role=EntityRole.STATIC_MODEL, model=model, is_brush_model=False,
                           transform=SimpleNamespace(origin=Vec3(10.0, 20.0, 0.0), angles=Vec3(0.0, 90.0, 0.0)))


def _xmodels(document) -> list[str]:
    return [n["extras"]["xmodel"] for n in document["nodes"] if "xmodel" in (n.get("extras") or {})]


def test_entity_props_are_drawn_but_kept_out_of_the_collision_document():
    builder = _builder()
    builder.nodes.append({"name": "xm_world", "mesh": 1, "translation": [0, 0, 0], "extras": {"xmodel": "p_world_crate"}})
    builder.add_static_models([_entity("p_rus_door_white_left")], available={"p_rus_door_white_left"})

    drawn = [n["extras"]["xmodel"] for n in builder.nodes if "xmodel" in (n.get("extras") or {})]
    assert drawn == ["p_world_crate", "p_rus_door_white_left"]

    document = builder.build_collision()
    assert _xmodels(document) == ["p_world_crate"]
    assert any("not static collision" in note for note in builder.notes)


def test_world_placements_still_reach_the_collision_document():
    builder = _builder()
    builder.nodes.append({"name": "xm_world", "mesh": 1, "translation": [0, 0, 0], "extras": {"xmodel": "p_world_crate"}})
    assert _xmodels(builder.build_collision()) == ["p_world_crate"]
