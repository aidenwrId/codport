"""
Effect stand-ins are re-matched against what really loads with the map.

Regression for zombie_coast v27: it referenced `misc/fx_equip_light_green`, `misc/fx_equip_light_red`
and a multiplayer muzzle flash. Stand-ins are chosen from every stock effect, and a zombies map
loads no multiplayer zone, so all three resolved nowhere at runtime.
"""

from __future__ import annotations

from codport.convert.fx import FxConversionSummary, FxSubstitution, refit_substitutions


def _summary(pairs: dict[str, str]) -> FxConversionSummary:
    summary = FxConversionSummary()
    for source, target in pairs.items():
        summary.substitutions[source] = FxSubstitution(source=source, target=target, score=0.9)
        summary.rewrites[source] = target
        summary.referenced.append(target)
    return summary


def test_a_reachable_stand_in_is_kept():
    summary = _summary({"env/light/fx_zombie_light": "maps/zombie/fx_zombie_light"})

    assert refit_substitutions(summary, {"maps/zombie/fx_zombie_light"}) == []
    assert summary.referenced == ["maps/zombie/fx_zombie_light"]


def test_an_unreachable_stand_in_moves_to_a_reachable_effect_of_the_same_name():
    source = "env/light/fx_equip_light_green"
    summary = _summary({source: "misc/fx_equip_light_green"})

    changes = refit_substitutions(summary, {"maps/zombie/fx_equip_light_green", "water/fx_water_splash"})

    assert changes == [f"{source}: misc/fx_equip_light_green -> maps/zombie/fx_equip_light_green"]
    assert summary.rewrites[source] == "maps/zombie/fx_equip_light_green"
    assert summary.referenced == ["maps/zombie/fx_equip_light_green"]


def test_an_unreachable_stand_in_with_nothing_close_is_left_unresolved():
    source = "env/light/fx_equip_light_red"
    summary = _summary({source: "misc/fx_equip_light_red"})

    changes = refit_substitutions(summary, {"water/fx_water_splash_detail"})

    assert changes == [f"{source}: misc/fx_equip_light_red -> none"]
    assert not summary.substitutions[source].resolved
    assert source not in summary.rewrites, "loadfx must keep the source path, not name an unloaded effect"
    assert summary.referenced == []


def test_nothing_changes_when_nothing_is_known_to_load():
    summary = _summary({"env/light/fx_equip_light_red": "misc/fx_equip_light_red"})

    assert refit_substitutions(summary, set()) == []
    assert summary.referenced == ["misc/fx_equip_light_red"]


def test_a_behavioural_match_is_not_accepted_as_a_stand_in():
    # zombie_coast v28 re-matched Call of the Dead's zapper light to a nuke lightning effect.
    source = "misc/fx_zombie_zapper_light_green"
    summary = _summary({source: "misc/fx_equip_light_green"})

    refit_substitutions(summary, {"maps/zombie/fx_zmb_nuke_nuclear_lightning_os", "maps/zombie/fx_zombie_light_green_glow"})

    assert not summary.substitutions[source].resolved
    assert source not in summary.rewrites
