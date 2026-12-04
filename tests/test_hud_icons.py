"""Perk and power-up icon sets picked in game by the weapons and Double Tap choice (codport.bo2.hud_icons)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from codport.bo2 import hud_icons

CLASSIC = ("mulekick", "deadshot", "flopper", "doubletap_2.0", "doubletap1.0", "juggernog", "staminup", "revive",
           "speed", "vulture", "powerup_instakill", "powerup_double", "powerup_sale", "powerup_deathmachine")
MIXED = ("juggernog", "powerup_instakill", "powerup_sale")


def _project(tmp_path: Path) -> Path:
    folder = tmp_path.joinpath(*hud_icons.ICON_FOLDER)
    (folder / hud_icons.BO2_FOLDER).mkdir(parents=True)
    for name in CLASSIC:
        (folder / f"classic_clean_{name}.png").write_bytes(b"png")
    for name in MIXED:
        (folder / f"classic_clean_{name}{hud_icons.MIXED_SUFFIX}.png").write_bytes(b"png")
    for material in ("specialty_juggernaut_zombies", "specialty_marathon_zombies", "specialty_doubletap_zombies",
                     "specialty_instakill_zombies", "specialty_electric_cherry_zombies"):
        (folder / hud_icons.BO2_FOLDER / f"{material}.iwi").write_bytes(b"iwi")
    return tmp_path


def _art(plan, set_name, field):
    entry = plan.sets[set_name].get(field)
    return entry[1].name if entry else None


def test_each_choice_draws_the_set_the_user_asked_for(tmp_path):
    """v133 fixed Black Ops' icons for every game; the four choices each have their own (user, v133)."""
    plan = hud_icons.plan_icons(_project(tmp_path), doubletap1_slot=True)
    # Black Ops II guns + Double Tap 2.0: Black Ops II's own HD icons, stock where there is no HD copy.
    assert _art(plan, "bo2", "perk_marathon") == "specialty_marathon_zombies.iwi"
    assert _art(plan, "bo2", "perk_double_tap") == "specialty_doubletap_zombies.iwi"
    assert _art(plan, "bo2", "perk_electric_cherry") == "specialty_electric_cherry_zombies.iwi"
    assert _art(plan, "bo2", "perk_quick_revive") is None and _art(plan, "bo2", "perk_tombstone") is None
    # Mixed (either one of the two is Black Ops II's): bo2inbo1style where it exists, else the classic art.
    assert _art(plan, "mixed", "perk_juggernaut") == "classic_clean_juggernog_bo2inbo1style.png"
    assert _art(plan, "mixed", "powerup_fire_sale") == "classic_clean_powerup_sale_bo2inbo1style.png"
    assert _art(plan, "mixed", "perk_marathon") == "classic_clean_staminup.png"
    # Black Ops guns + Double Tap 1.0: the classic pack throughout.
    assert _art(plan, "classic", "perk_juggernaut") == "classic_clean_juggernog.png"
    assert _art(plan, "classic", "powerup_mini_gun") == "classic_clean_powerup_deathmachine.png"
    # Double Tap 1.0 in the Tombstone slot, 2.0 in its own.
    for set_name in ("mixed", "classic"):
        assert _art(plan, set_name, "perk_tombstone") == "classic_clean_doubletap1.0.png"
        assert _art(plan, set_name, "perk_double_tap") == "classic_clean_doubletap_2.0.png"


def test_a_bo2_icon_without_project_art_is_black_ops_iis_own_from_a_donor(tmp_path):
    # A port ships Black Ops' material under the stock name: the bo2 set fell back to it and drew Black
    # Ops' Double Points (v160). Black Ops II's own image is in the donors under its own name.
    project = _project(tmp_path / "project")
    donor = tmp_path / "donor" / "images"
    donor.mkdir(parents=True)
    (donor / "specialty_2x_zombies.iwi").write_bytes(b"iwi")
    (donor / "specialty_instakill_zombies.iwi").write_bytes(b"donor")
    plan = hud_icons.plan_icons(project, doubletap1_slot=True, donor_images=[donor])
    assert plan.sets["bo2"]["powerup_double_points"][1] == donor / "specialty_2x_zombies.iwi"
    # The project's own art still wins.
    assert plan.sets["bo2"]["powerup_instant_kill"][1].parent.name == hud_icons.BO2_FOLDER
    assert "powerup_double_points" not in hud_icons.plan_icons(project, doubletap1_slot=True).sets["bo2"]


def test_stock_materials_overwritten_by_v133_come_back(tmp_path):
    zone_raw, donor = tmp_path / "zone_raw", tmp_path / "donor"
    (zone_raw / "materials").mkdir(parents=True)
    (zone_raw / "images").mkdir()
    donor.mkdir()
    stock = {"name": "specialty_juggernaut_zombies", "textures": [{"image": "specialty_juggernaut_zombies"}]}
    (donor / "specialty_juggernaut_zombies.json").write_text(json.dumps(stock))
    stale = {"textures": [{"image": "codport_hud_specialty_juggernaut_zombies"}]}
    (zone_raw / "materials" / "specialty_juggernaut_zombies.json").write_text(json.dumps(stale))
    slot = {"textures": [{"image": "codport_doubletap1_zombies"}]}
    (zone_raw / "materials" / "specialty_tombstone_zombies.json").write_text(json.dumps(slot))
    (zone_raw / "images" / "codport_hud_specialty_juggernaut_zombies.iwi").write_bytes(b"x")
    assert hud_icons.restore_stock_materials(zone_raw, [donor]) == ["specialty_juggernaut_zombies"]
    assert json.loads((zone_raw / "materials" / "specialty_juggernaut_zombies.json").read_text()) == stock
    assert json.loads((zone_raw / "materials" / "specialty_tombstone_zombies.json").read_text()) == slot
    assert not list((zone_raw / "images").glob("codport_hud_*"))


def test_both_sides_register_the_icon_set_field():
    """Client fields are sorted and hashed on both sides; a mismatch refuses the join."""
    from types import SimpleNamespace
    from codport.gsc.zombies_adapter import _hud_icon_field_lines

    facts = SimpleNamespace(alt_arsenal=SimpleNamespace(enabled=True))
    server = " ".join(_hud_icon_field_lines(facts, client=False))
    client = " ".join(_hud_icon_field_lines(facts, client=True))
    for side in (server, client):
        assert f'registerclientfield( "toplayer", "{hud_icons.ICON_SET_FIELD}", 1, 2, "int"' in side
    assert _hud_icon_field_lines(SimpleNamespace(alt_arsenal=None), client=True) == []


def test_the_server_sends_the_set_for_the_choice():
    from codport.gsc.arsenal_choice import choice_script

    text = choice_script(["m14_zm"], ["ak74u_zm"], {}, None, None)
    body = text[text.index("codport_hud_icon_sets()\n{"):]
    body = body[:body.index("\n}\n")]
    assert "level.codport_weapons_choice == 2 && !level.codport_doubletap_classic" in body and "set = 1;" in body
    assert "level.codport_weapons_choice == 1 && level.codport_doubletap_classic" in body and "set = 3;" in body
    assert f'setclientfieldtoplayer( "{hud_icons.ICON_SET_FIELD}", set );' in body
    assert "level thread codport_hud_icon_sets();" in text


# The HUD scripts, run in a real Lua against a stand-in for the game's LUI.
LUI_STUB = """
local function element()
	local e = {handlers = {}, children = {}}
	local noop = function() end
	local methods = {"setOwner", "setLeftRight", "setTopBottom", "setScale", "setPriority", "setRGB", "close",
		"beginAnimation", "dispatchEventToChildren", "dispatchEventToParent"}
	for i = 1, #methods do e[methods[i]] = noop end
	e.registerEventHandler = function(self, name, fn) self.handlers[name] = fn end
	e.setImage = function(self, image) self.image = image end
	e.setAlpha = function(self, alpha) self.alpha = alpha end
	e.addElement = function(self, child) table.insert(self.children, child) end
	return e
end
RegisterMaterial = function(name) return "mat:" .. name end
CoD = {BIT_HUD_VISIBLE = 1, BIT_IS_PLAYER_ZOMBIE = 2}
CoD.Menu = {NewSafeAreaFromState = function() return element() end}
CoD.SplitscreenScaler = {new = function() return element() end}
CoD.Zombie = {SplitscreenMultiplier = 1}
UIExpression = {IsVisibilityBitSet = function() return 0 end}
LUI = {createMenu = {}, UIElement = {new = element}, UIImage = {new = element}}
function fire(area, name, value)
	area.handlers[name](area, {name = name, newValue = value, controller = 0})
end
"""


def _lua():
    lupa = pytest.importorskip("lupa")
    return lupa.LuaRuntime(unpack_returned_tuples=True)


def test_the_perk_row_redraws_with_the_chosen_set(tmp_path):
    lua = _lua()
    plan = hud_icons.plan_icons(_project(tmp_path), doubletap1_slot=True)
    lua.execute(LUI_STUB)
    lua.execute(hud_icons.perks_lua(plan))
    area = lua.eval("LUI.createMenu.PerksArea(0)")
    lua.globals().area = area
    lua.execute('fire(area, "perk_juggernaut", 1)')
    assert area.perks[1].perkIcon.image == "mat:specialty_juggernaut_zombies"          # before the choice: stock
    lua.execute(f'fire(area, "{hud_icons.ICON_SET_FIELD}", 3)')
    assert area.perks[1].perkIcon.image == "mat:codport_classic_specialty_juggernaut_zombies"
    lua.execute('fire(area, "perk_tombstone", 1)')                                        # Double Tap 1.0
    assert area.perks[2].perkIcon.image == "mat:codport_classic_specialty_tombstone_zombies"
    lua.execute('fire(area, "perk_quick_revive", 1)')
    lua.execute(f'fire(area, "{hud_icons.ICON_SET_FIELD}", 1)')                           # Black Ops II's own
    assert area.perks[1].perkIcon.image == "mat:codport_bo2_specialty_juggernaut_zombies"
    assert area.perks[3].perkIcon.image == "mat:specialty_quickrevive_zombies"          # no HD copy: stock
    lua.execute('fire(area, "perk_juggernaut", 0)')                                       # the row closes up
    assert area.perks[1].perkIcon.image == "mat:specialty_tombstone_zombies"
    assert area.perks[2].perkIcon.image == "mat:specialty_quickrevive_zombies"
    assert area.perks[3].perkId is None and area.perks[3].perkIcon.alpha == 0


def test_power_ups_redraw_with_the_chosen_set(tmp_path):
    lua = _lua()
    plan = hud_icons.plan_icons(_project(tmp_path), doubletap1_slot=True)
    lua.execute(LUI_STUB)
    lua.execute(hud_icons.powerups_lua(plan))
    area = lua.eval("LUI.createMenu.PowerUpsArea(0)")
    lua.globals().area = area
    lua.execute(f'fire(area, "{hud_icons.ICON_SET_FIELD}", 2)')
    lua.execute('fire(area, "powerup_instant_kill", 1)')
    assert area.powerUps[1].powerUpIcon.image == "mat:codport_mixed_specialty_instakill_zombies"
    lua.execute('fire(area, "powerup_instant_kill_ug", 1)')
    assert area.powerUps[1].upgradePowerUpIcon.image == "mat:codport_mixed_specialty_instakill_zombies"
    lua.execute('fire(area, "powerup_mini_gun", 1)')
    lua.execute(f'fire(area, "{hud_icons.ICON_SET_FIELD}", 1)')
    assert area.powerUps[1].powerUpIcon.image == "mat:codport_bo2_specialty_instakill_zombies"
    assert area.powerUps[2].powerUpIcon.image == "mat:zom_icon_minigun"
    lua.execute('fire(area, "powerup_instant_kill", 0)')
    assert area.powerUps[1].powerUpId is None and area.activePowerUpCount == 1


def test_the_hud_scripts_stay_lua_5_1():
    """The game's HavokScript is Lua 5.1: no goto, integer division, bit operators or labels."""
    import re

    plan = hud_icons.IconPlan()
    for text in (hud_icons.perks_lua(plan), hud_icons.powerups_lua(plan)):
        assert "@" not in text
        assert not re.search(r"\bgoto\b|//|::\w+::|[^~<>=]~[^=]|<<|>>", text)


def test_the_hud_hears_the_icon_set_only_after_every_field_is_registered():
    """v134: set up at registration, the HUD never heard the set and drew Black Ops II's icons in every mode."""
    from types import SimpleNamespace
    from codport.gsc.arsenal_choice import choice_script, client_choice_script
    from codport.gsc.zombies_adapter import _hud_icon_field_lines

    client = _hud_icon_field_lines(SimpleNamespace(alt_arsenal=SimpleNamespace(enabled=True)), client=True)
    assert not any("setupclientfieldcodecallbacks" in line for line in client)
    assert "level thread codport_hud_icon_callbacks();" in client
    script = client_choice_script(["m14_zm"], ["ray_gun_zm"])
    body = script[script.index("codport_hud_icon_callbacks()"):]
    assert body.index("wait 0.1;") < body.index(f'setupclientfieldcodecallbacks( "toplayer", 1, "{hud_icons.ICON_SET_FIELD}" );')
    # Resent through 0 early on, for a HUD made after the first send.
    assert "codport_hud_icon_resend( set )" in choice_script(["m14_zm"], ["ak74u_zm"], {}, None, None)
