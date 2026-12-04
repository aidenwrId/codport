"""The lobby's second globe (tools/lobby/custom_globe.*): its Lua in a mock lobby, and the table planning."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "lobby"))

import custom_globe  # noqa: E402

MOCK = r"""
events = {}
calls = { opened = 0, closed = 0, first = 0, images = {}, sounds = 0 }
Engine = {
  PlaySound = function() calls.sounds = calls.sounds + 1 end,
  PlayRumble = function() end,
  GameModeIsMode = function() return false end,
  SetDvar = function() end,
}
CoD = { GAMEMODE_PUBLIC_MATCH = 1 }
function RegisterMaterial(n) return n end
local globe = { handlers = {}, x = 0 }
function globe:getShaderVector2() return 0.52, 1.0, 0.41, 0 end
function globe:completeAnimation() end
function globe:beginAnimation(name, t) events[#events + 1] = name end
function globe:setLeftRight(a, b, l, r) self.x = (l + r) / 2 end
function globe:setTopBottom() end
function globe:setShaderVector() end
function globe:registerEventHandler(name, f) self.handlers[name] = f end
function globe:setImage(m) calls.images[#calls.images + 1] = m end
function globe:setAlpha(a) self.alpha = a end
LUI = { UIImage = { new = function()
  local e = {}
  function e:setLeftRight() end function e:setTopBottom() end function e:setImage() end
  function e:setRGB() end function e:setAlpha(a) self.alpha = a end function e:beginAnimation() end
  return e end } }
CoD.GameGlobeZombie = { gameGlobe = globe, CenterRadius = 240, PlaceYOffSet = -40, LowRumble = 0.4, HighRumble = 0.6 }
local allMaps = {
  { loadName = "zm_transit" }, { loadName = "zm_tomb" }, { loadName = "zombie_coast" }, { loadName = "zm_moon_solo" },
}
function newMenu()
  local m = { m_ownerController = 0, m_inputDisabled = false, currentMapIndex = 1 }
  m.maps = CoD.SelectMapZombie.GetMaps(m, 0)
  m.mapCount = #m.maps
  m.mapInfos = m.maps
  function m:openMenu(name) calls.opened = calls.opened + 1; local n = newMenu(); CoD.GameGlobeZombie.gameGlobe.currentMenu = n; return n end
  function m:close() calls.closed = calls.closed + 1 end
  function m:addElement(e) self.added = (self.added or 0) + 1 end
  return m
end
CoD.SelectMapZombie = {
  MapRotationInput = {},
  GetMaps = function() local out = {} for i, v in ipairs(allMaps) do out[i] = { loadName = v.loadName } end return out end,
  GetFirstMapIndex = function() return 2 end,
  GoToFirstMap = function(g, c) calls.first = calls.first + 1; calls.firstIndex = CoD.SelectMapZombie.GetFirstMapIndex(g.currentMenu, c) end,
  GamepadButton = function(m, ev) calls.stock = (calls.stock or 0) + 1 return "stock" end,
  BackButton = function() end,
  OpenMenu = function() end,
  HideMapInfo = function() end,
}
function finishAll()
  local n = 0
  while #events > 0 and n < 100 do
    table.remove(events, 1)
    globe.handlers["transition_complete_codport_globe_leg"](globe, {})
    n = n + 1
  end
  return n
end
"""


@pytest.fixture()
def lua():
    lupa = pytest.importorskip("lupa")
    L = lupa.LuaRuntime()
    L.execute(MOCK)
    L.execute(custom_globe.lua_block(["zombie_coast", "zm_moon"]))
    return L


def names(L, menu):
    return [menu.maps[i + 1].loadName for i in range(len(menu.maps))]


def test_each_globe_shows_its_own_maps(lua):
    stock = lua.eval("newMenu()")
    assert names(lua, stock) == ["zm_transit", "zm_tomb"]
    lua.execute('CoD.codport_globeMode = "custom"')
    custom = lua.eval("newMenu()")
    assert names(lua, custom) == ["zombie_coast", "zm_moon_solo"]  # matched without "_solo"; BO2 strips it later


def test_scrolling_past_the_edge_rolls_to_the_other_globe_and_back(lua):
    menu = lua.eval("newMenu()")
    lua.globals().m = menu
    # Not at the edge: Black Ops II's own handler.
    lua.execute('m.currentMapIndex = 2; r = CoD.SelectMapZombie.GamepadButton(m, {down = true, controller = 0, button = "right"})')
    assert lua.eval("r") == "stock"
    # At the edge: the stock globe rolls out, the custom globe rolls in with the custom maps.
    lua.execute('m.currentMapIndex = 1; r = CoD.SelectMapZombie.GamepadButton(m, {down = true, controller = 0, button = "right"})')
    assert lua.eval("r") is True
    legs = lua.eval("finishAll()")
    assert legs == 34  # 12 legs out, 18 in, 4 settling
    assert lua.eval("CoD.codport_globeMode") == "custom"
    assert lua.eval("calls.opened") == 1 and lua.eval("calls.closed") == 1
    assert list(lua.eval("calls.images").values()) == ["ui_globe_zm_codport"]
    assert lua.eval("calls.first") == 1 and lua.eval("calls.firstIndex") == 2  # arrived at its last map
    assert lua.eval("CoD.GameGlobeZombie.gameGlobe.x") == 0 and lua.eval("CoD.GameGlobeZombie.gameGlobe.alpha") == 1
    assert lua.eval("CoD.GameGlobeZombie.gameGlobe.currentMenu.codport_flash.alpha") == 0  # the flash cleared
    # And back: "left" past the custom globe's last map.
    lua.execute('c = CoD.GameGlobeZombie.gameGlobe.currentMenu; c.currentMapIndex = c.mapCount;'
                'r = CoD.SelectMapZombie.GamepadButton(c, {down = true, controller = 0, button = "left"})')
    assert lua.eval("r") is True
    lua.eval("finishAll()")
    assert lua.eval("CoD.codport_globeMode") == "stock"
    assert list(lua.eval("calls.images").values())[-1] == "ui_globe_zm"
    assert lua.eval("calls.firstIndex") == 1


def test_no_custom_maps_changes_nothing():
    lupa = pytest.importorskip("lupa")
    L = lupa.LuaRuntime()
    L.execute(MOCK)
    L.execute(custom_globe.lua_block([]))
    menu = L.eval("newMenu()")
    assert len(menu.maps) == 4
    L.globals().m = menu
    L.execute('m.currentMapIndex = 1; r = CoD.SelectMapZombie.GamepadButton(m, {down = true, controller = 0, button = "right"})')
    assert L.eval("r") == "stock"


def test_tables_get_rows_only_for_new_maps():
    rows = custom_globe.read_table(
        "a0,b1,c2,d3,e4,f5,g6,h7,i8,j9,k10,l11,m12,n13,o14,p15,q16,r17,s18,t19\nmaxnum_map,2,,,,,,,,,,,,,,,,,,\n"
        "zm_transit,cdc,cia,ZMUI_TRANSIT,menu_zm_map_signpost_transit,0,X,Y,SMALL,NO,YES,0,A,B,C,D,125,46,0,top\n"
        "zombie_coast,cdc,cia,ZMUI_ZOMBIE_COAST,mine,7,X,Y,SMALL,NO,YES,0,A,B,C,D,-150,62,0,top\n"
        "default,cdc,cia,,,,,,,,,,,,,,,,,\n")
    out, added = custom_globe.plan_rows(rows, ["zombie_coast", "zm_moon"])
    assert added == ["zm_moon"]
    coast = next(r for r in out if r[0] == "zombie_coast")
    assert coast[4] == "mine" and coast[16] == "-150"  # the user's own row untouched
    assert out[-1][0] == "default" and next(r for r in out if r[0] == "maxnum_map")[1] == "3"
    text, refs = custom_globe.plan_strings('VERSION "1"\n\nREFERENCE           ZMUI_ZOMBIE_COAST\nLANG_ENGLISH "x"\n\nENDMARKER', ["zombie_coast", "zm_moon"])
    assert "ZMUI_ZOMBIE_COAST" not in refs and "ZMUI_ZM_MOON" in refs
    assert text.rstrip().endswith("ENDMARKER") and '"Moon"' in text
