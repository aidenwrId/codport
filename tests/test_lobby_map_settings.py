"""The lobby's MAP SETTINGS popup (codport/bo2/lobby_options.py) and the maps' cel shading field."""

from __future__ import annotations

import pytest

from codport.bo2 import lobby_options as lo

LOBBY = """CoD = {PrivateGameLobby = {}}
CoD.PrivateGameLobby.DvarDefaults = {}
CoD.PrivateGameLobby.ButtonPrompt_TeamPrev = function () end
CoD.PrivateGameLobby.PopulateButtons_Project_Zombie = function (Pane, IsHost) Pane.stock = true end
CoD.PrivateGameLobby.RegisterEventHandler_Project = function (Widget) Widget.stock = true end
"""


def _apply(tmp_path, text=LOBBY):
    path = tmp_path / lo.LOBBY_FILE
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    first = lo.apply_lobby_options(tmp_path)
    second = lo.apply_lobby_options(tmp_path)
    return path.read_text(encoding="utf-8"), first, second


def test_map_settings_holds_weapons_double_tap_and_cel_shading(tmp_path):
    text, first, second = _apply(tmp_path)
    assert first.startswith("applied") and second == "already applied"
    assert [o[0] for o in lo.OPTIONS] == ["codport_weapons", "codport_doubletap", "codport_celshade"]
    assert "CoD.PrivateGameLobby.Dvars[" not in lo.BLOCK        # no longer rows of their own
    # The hooks come after the functions they wrap.
    assert text.index("PopulateButtons_Project_Zombie = function (Pane, IsHost) Pane.stock") < text.index(lo.HOOK_MARKER)


def test_the_button_is_added_for_the_host_and_opens_the_popup(tmp_path):
    lupa = pytest.importorskip("lupa")
    text, _, _ = _apply(tmp_path)
    lua = lupa.LuaRuntime()
    lua.execute("LUI = {createMenu = {}}")
    lua.execute(text)
    lua.execute("""
        added = {}
        pane = {body = {buttonList = {addButton = function (self, name)
            local b = {name = name, registerEventHandler = function () end}
            b.setActionEventName = function (self, e) b.event = e end
            table.insert(added, b)
            return b
        end}}}
        CoD.PrivateGameLobby.PopulateButtons_Project_Zombie(pane, true)
        widget = {handlers = {}, registerEventHandler = function (self, n, f) self.handlers[n] = f end}
        CoD.PrivateGameLobby.RegisterEventHandler_Project(widget)
    """)
    g = lua.globals()
    assert g.pane.stock and g.widget.stock
    assert g.added[1].name == "MAP SETTINGS" and g.added[1].event == "codport_open_map_settings"
    assert g.widget.handlers["codport_open_map_settings"] is not None
    assert g.LUI.createMenu.CodportMapSettings is not None


def test_an_older_block_is_replaced(tmp_path):
    old = LOBBY.replace("CoD.PrivateGameLobby.ButtonPrompt_TeamPrev",
                        f"{lo.MARKER} old\nCoD.PrivateGameLobby.Dvars = {{}}\n{lo.MARKER} end\n"
                        "CoD.PrivateGameLobby.ButtonPrompt_TeamPrev")
    text, first, _ = _apply(tmp_path, old)
    assert first.startswith("updated") and text.count(lo.MARKER + " end") == 1


def test_both_sides_register_the_cel_shading_field():
    from codport.gsc.zombies_adapter import _celshade_lines
    from codport.mods import celshade

    server = " ".join(_celshade_lines(client=False))
    client = " ".join(_celshade_lines(client=True))
    for side in (server, client):
        assert f'registerclientfield( "world", "{celshade.MAP_FIELD}", 1, 1, "int"' in side
    assert "codport_celshade_send();" in server and "::codport_celshade_field" in client
    assert f'getdvarint( "{celshade.LOBBY_DVAR}" )' in celshade.map_server_script()
    client_script = celshade.map_client_script()
    assert "codport_celshade_field(" in client_script and "\ninit()" not in client_script
