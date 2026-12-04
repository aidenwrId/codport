"""
Tests for the substitution subsystems: FX, sound and collision.

These three share a principle worth protecting with tests: when nothing is a
good match, they must produce **nothing** rather than something plausible. A
wrong effect or a wrong sound at a scripted moment reads as deliberate and is
far harder to diagnose than an absent one.
"""

from __future__ import annotations

import pytest

from codport.codir.common import Bounds, Transform, Vec3
from codport.codir.entity import CodirEntity, EntityRole
from codport.codir.model import CodirModel
from codport.convert.collision import (
    ClipPrimitive,
    CollisionGenerator,
    CollisionSummary,
    choose_primitive,
    parse_primitives,
)
from codport.convert.fx import FxMatcher
from codport.convert.sound import SoundMatcher

# ---------------------------------------------------------------------------
# FX
# ---------------------------------------------------------------------------

BO2_FX = {
    "env/fire/fx_fire_zombie_md",
    "env/electrical/fx_elec_sparking_oneshot",
    "env/dirt/fx_dust_impact_plume_small",
    "impacts/fx_flesh_hit_splat",
    "weapon/bullet/fx_flesh_gib_fatal_01",
}


def test_fx_exact_path_wins():
    """Effect paths genuinely survived between generations."""
    match = FxMatcher(BO2_FX).match("impacts/fx_flesh_hit_splat")
    assert match.exact
    assert match.score == 1.0
    assert match.target == "impacts/fx_flesh_hit_splat"


def test_fx_matches_by_concept():
    match = FxMatcher(BO2_FX).match("destructibles/fx_dest_fire_vert")
    assert match.resolved
    assert "fire" in match.target


def test_fx_electrical_concept():
    match = FxMatcher(BO2_FX).match("env/electrical/fx_elec_short_oneshot")
    assert match.target == "env/electrical/fx_elec_sparking_oneshot"
    assert match.score > 0.7


def test_fx_unrelated_effect_is_left_unresolved():
    """A wrong effect is worse than a missing one."""
    match = FxMatcher(BO2_FX).match("maps/zombie/fx_transporter_pad_start")
    assert not match.resolved
    assert match.reasons


def test_fx_empty_catalogue_resolves_nothing():
    match = FxMatcher(set()).match("anything/fx_thing")
    assert not match.resolved


# ---------------------------------------------------------------------------
# sound
# ---------------------------------------------------------------------------

BO2_SOUNDS = {
    "zmb_laugh_child",
    "amb_gas_fire",
    "amb_int_power_hum",
    "evt_helicopter_hit",
    "wpn_hunter_ignite",
    "zmb_ui_map_level_select",
}


def test_sound_exact_alias_wins():
    match = SoundMatcher({"zmb_laugh"} | BO2_SOUNDS).match("zmb_laugh")
    assert match.exact and match.score == 1.0


def test_sound_matches_related_alias():
    match = SoundMatcher(BO2_SOUNDS).match("zmb_laugh")
    assert match.target == "zmb_laugh_child"
    assert match.score > 0.7


def test_sound_namespace_prefix_is_not_a_concept():
    """
    Nearly every Black Ops II zombies alias starts `zmb_`. Treating that as a
    'zombie' concept made everything match everything -- an electrical effect
    was landing on a menu click.
    """
    match = SoundMatcher(BO2_SOUNDS).match("elec_jib_zombie")
    assert match.target != "zmb_ui_map_level_select"


def test_sound_unmatched_alias_stays_silent():
    match = SoundMatcher(BO2_SOUNDS).match("teleporter_active")
    assert not match.resolved


def test_sound_ubiquity_breaks_ties_only():
    """Ubiquity nudges between equals; it must not beat a better match."""
    stock = {"amb_gas_fire", "wpn_hunter_ignite"}
    everywhere = {"wpn_hunter_ignite": 50, "amb_gas_fire": 1}
    match = SoundMatcher(stock, everywhere).match("amb_gas_fire_large")
    assert match.target == "amb_gas_fire"


# ---------------------------------------------------------------------------
# collision
# ---------------------------------------------------------------------------

STOCK_CLIPS = {
    "collision_clip_32x32x32",
    "collision_clip_64x64x64",
    "collision_clip_128x128x128",
    "collision_clip_512x512x10",
    "collision_geo_32x32x32_standard",
    "collision_geo_64x64x64_standard",
    "collision_geo_128x128x10_standard",
    "collision_clip_ramp",          # not a box; must be ignored
    "collision_clip_sphere_64",     # not a box; must be ignored
}


def test_only_box_primitives_are_parsed():
    primitives = parse_primitives(STOCK_CLIPS)
    names = {p.name for p in primitives}
    assert "collision_clip_ramp" not in names
    assert "collision_clip_sphere_64" not in names
    assert "collision_clip_64x64x64" in names


def test_geo_primitives_are_marked_bullet_solid():
    primitives = {p.name: p for p in parse_primitives(STOCK_CLIPS)}
    assert primitives["collision_geo_64x64x64_standard"].solid_to_bullets
    assert not primitives["collision_clip_64x64x64"].solid_to_bullets


def test_primitive_choice_never_undercovers():
    """Too small leaves a gap you fall through; too big is just invisible."""
    primitives = parse_primitives(STOCK_CLIPS)
    chosen = choose_primitive((60.0, 60.0, 60.0), primitives, prefer_bullets=False)
    assert chosen is not None

    primitive, scale = chosen
    for want, actual in zip((60.0, 60.0, 60.0), primitive.size):
        assert actual * scale >= want - 1e-6


def test_primitive_choice_prefers_requested_solidity():
    primitives = parse_primitives(STOCK_CLIPS)
    chosen = choose_primitive((60.0, 60.0, 60.0), primitives, prefer_bullets=True)
    assert chosen is not None and chosen[0].solid_to_bullets


def _node(x: float, y: float, z: float) -> CodirEntity:
    return CodirEntity(
        classname="node_pathnode",
        role=EntityRole.PATH_NODE,
        transform=Transform(origin=Vec3(x, y, z)),
        keys={"classname": "node_pathnode"},
    )


def test_floors_are_reconstructed_from_path_nodes():
    """Path nodes sit on walkable ground, so they record where the floor was."""
    generator = CollisionGenerator(parse_primitives(STOCK_CLIPS))
    summary = CollisionSummary()

    nodes = [_node(x * 64.0, y * 64.0, 0.0) for x in range(4) for y in range(4)]
    generator.from_path_nodes(nodes, summary)

    assert summary.floor_plates > 0
    assert len(summary.storeys) == 1
    assert all(e.role is EntityRole.CLIP for e in summary.entities)


def test_separate_storeys_are_detected():
    generator = CollisionGenerator(parse_primitives(STOCK_CLIPS))
    summary = CollisionSummary()

    ground = [_node(x * 64.0, 0.0, 0.0) for x in range(10)]
    upper = [_node(x * 64.0, 0.0, 300.0) for x in range(10)]
    generator.from_path_nodes(ground + upper, summary)

    assert len(summary.storeys) == 2


def test_too_few_nodes_produces_no_floor():
    generator = CollisionGenerator(parse_primitives(STOCK_CLIPS))
    summary = CollisionSummary()
    generator.from_path_nodes([_node(0, 0, 0), _node(64, 0, 0)], summary)

    assert summary.floor_plates == 0
    assert summary.notes


def test_floor_plates_sit_below_the_nodes():
    """A plate centred on the nodes would stand proud of the floor."""
    generator = CollisionGenerator(parse_primitives(STOCK_CLIPS))
    summary = CollisionSummary()
    generator.from_path_nodes(
        [_node(x * 64.0, y * 64.0, 100.0) for x in range(4) for y in range(4)], summary
    )

    for entity in summary.entities:
        assert Vec3.parse(entity.keys["origin"]).z < 100.0


class _Package:
    def __init__(self, models):
        self.models = models


def test_props_get_a_collision_volume_at_their_centre():
    model = CodirModel(name="crate")
    model.bounds = Bounds(Vec3(-16, -16, 0), Vec3(16, 16, 32))

    entity = CodirEntity(
        classname="script_model",
        role=EntityRole.STATIC_MODEL,
        transform=Transform(origin=Vec3(100, 200, 300)),
        keys={"classname": "script_model", "model": "crate"},
    )

    generator = CollisionGenerator(parse_primitives(STOCK_CLIPS))
    summary = CollisionSummary()
    generator.from_props([entity], _Package({"crate": model}), summary)

    assert summary.prop_volumes == 1
    # Centred on the model's bounds, not its pivot: pivots are usually at the base.
    origin = Vec3.parse(summary.entities[0].keys["origin"])
    assert origin.z == pytest.approx(300 + 16)


def test_brush_models_are_skipped():
    """`"model" "*7"` is geometry inside the source BSP, not an xmodel."""
    entity = CodirEntity(
        classname="script_model",
        role=EntityRole.STATIC_MODEL,
        transform=Transform(origin=Vec3()),
        keys={"classname": "script_model", "model": "*7"},
    )
    generator = CollisionGenerator(parse_primitives(STOCK_CLIPS))
    summary = CollisionSummary()
    generator.from_props([entity], _Package({}), summary)

    assert summary.prop_volumes == 0
