"""
codport's MAP SETTINGS button in Plutonium's zombies lobby, beside Starting Round and Magic.

Plutonium draws the private zombies lobby from its own Lua,
`storage/t6/raw/ui_mp/t6/menus/privategamelobby_project.lua`: `CoD.PrivateGameLobby.GameTypeSettings`
(difficulty, starting round, ...) and `CoD.PrivateGameLobby.Dvars` (aim assist, cheats) become rows of
left/right selectors, with starting values from `CoD.PrivateGameLobby.DvarDefaults`. codport's options sit
behind one button instead, MAP SETTINGS, which opens a popup of the same dvar selectors (built like
Plutonium's own PartyPrivacy popup):

    WEAPONS       Black Ops 1 / Black Ops 2        codport_weapons   (codport.gsc.arsenal_choice)
    DOUBLE TAP    1.0 / 2.0                         codport_doubletap (codport.gsc.arsenal_choice)
    CEL SHADING   off / on                          codport_celshade  (codport.mods.celshade)

The map's scripts read the host's dvars when the game starts: the host's dvars are the server's.

The edit is two marked blocks: the popup before the file's first function, and at the end (after the
functions it wraps are defined) the button and the event that opens the popup. The original is backed up
beside it. Plutonium may restore its own copy on an update, so the installer re-applies it.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

MARKER = "-- codport lobby options"
HOOK_MARKER = "-- codport lobby hooks"

LOBBY_FILE = Path("raw") / "ui_mp" / "t6" / "menus" / "privategamelobby_project.lua"

ANCHOR = "CoD.PrivateGameLobby.ButtonPrompt_TeamPrev = function"

#: The popup's rows: dvar, label, hint, (choice label, value)...
OPTIONS = (
    ("codport_weapons", "WEAPONS",
     "The box, walls and starting pistol use Black Ops 1 or Black Ops 2 guns (Black Ops 2 adds the Ray Gun Mark II).",
     (("BLACK OPS 1", 1), ("BLACK OPS 2", 2))),
    ("codport_doubletap", "DOUBLE TAP",
     "Double Tap 1.0 (faster fire, Black Ops 1) or 2.0 (faster fire and double bullets, Black Ops 2).",
     (("1.0", 1), ("2.0", 2))),
    ("codport_celshade", "CEL SHADING",
     "Borderlands-style ink outlines, banded lighting and painted colour.",
     (("MENU_DISABLED_CAPS", 0), ("MENU_ENABLED_CAPS", 1))),
)
DEFAULTS = {"codport_weapons": 1, "codport_doubletap": 1, "codport_celshade": 0}


def _lua_string(text: str) -> str:
    return '"' + text.replace('"', "'") + '"'


def _options_lua() -> str:
    lines = ["CoD.CodportMapSettings.Options = {}"]
    for i, (dvar, label, hint, choices) in enumerate(OPTIONS, start=1):
        lines.append(f"CoD.CodportMapSettings.Options[{i}] = {{id = {_lua_string(dvar)}, name = {_lua_string(label)}, "
                     f"hintText = {_lua_string(hint)}, labels = {{"
                     + ", ".join(_lua_string(c) for c, _ in choices) + "}, values = {"
                     + ", ".join(str(v) for _, v in choices) + "}}")
    return "\n".join(lines)


BLOCK_TEMPLATE = """@MARKER@ (Map porter project by aidenwrld): ported maps only; other maps ignore them.
@DEFAULTS@
CoD.CodportMapSettings = {}
@OPTIONS@

LUI.createMenu.CodportMapSettings = function (LocalClientIndex)
	local Popup = CoD.Menu.NewSmallPopup("CodportMapSettings")
	Popup.m_ownerController = LocalClientIndex
	Popup:addTitle("MAP SETTINGS")
	Popup:addBackButton()
	local List = CoD.ButtonList.new({
		leftAnchor = true,
		rightAnchor = true,
		left = 0,
		right = 0,
		topAnchor = true,
		bottomAnchor = true,
		top = CoD.textSize.Big + 20,
		bottom = 0
	})
	Popup:addElement(List)
	local First = nil
	for Index = 1, #CoD.CodportMapSettings.Options, 1 do
		local Option = CoD.CodportMapSettings.Options[Index]
		local Selector = List:addDvarLeftRightSelector(LocalClientIndex, Engine.Localize(Option.name), Option.id, Option.hintText, 260)
		for Choice = 1, #Option.labels, 1 do
			Selector:addChoice(LocalClientIndex, Engine.Localize(Option.labels[Choice]), Option.values[Choice])
		end
		if First == nil then
			First = Selector
		end
	end
	Popup:registerEventHandler("button_prompt_back", CoD.CodportMapSettings.Back)
	if CoD.useController and First ~= nil and not Popup:restoreState() then
		First:processEvent({
			name = "gain_focus"
		})
	end
	Engine.PlaySound("cac_loadout_edit_sel")
	return Popup
end

CoD.CodportMapSettings.Back = function (Popup, ClientInstance)
	Engine.SystemNeedsUpdate(nil, "game_options")
	Popup:saveState()
	Popup:goBack(ClientInstance.controller)
end

CoD.CodportMapSettings.Open = function (Widget, ClientInstance)
	Engine.PartyHostSetUIState(CoD.PARTYHOST_STATE_EDITING_GAME_OPTIONS)
	Widget:openPopup("CodportMapSettings", ClientInstance.controller)
	Engine.PlaySound("cac_screen_fade")
end
@MARKER@ end
"""

HOOKS_TEMPLATE = """@HOOK_MARKER@ (Map porter project by aidenwrld): the MAP SETTINGS button, after the functions it wraps.
do
	local PopulateZombie = CoD.PrivateGameLobby.PopulateButtons_Project_Zombie
	CoD.PrivateGameLobby.PopulateButtons_Project_Zombie = function (Pane, IsHost)
		PopulateZombie(Pane, IsHost)
		if IsHost == true then
			local Button = Pane.body.buttonList:addButton("MAP SETTINGS")
			Button.hintText = "Ported maps: weapons, Double Tap and cel shading."
			Button:setActionEventName("codport_open_map_settings")
			Button:registerEventHandler("button_update", CoD.PrivateGameLobby.Button_UpdateHostButton)
		end
	end
	local RegisterEvents = CoD.PrivateGameLobby.RegisterEventHandler_Project
	CoD.PrivateGameLobby.RegisterEventHandler_Project = function (Widget)
		RegisterEvents(Widget)
		Widget:registerEventHandler("codport_open_map_settings", CoD.CodportMapSettings.Open)
	end
end
@HOOK_MARKER@ end
"""


def _fill(template: str) -> str:
    defaults = "\n".join(f'CoD.PrivateGameLobby.DvarDefaults["{k}"] = {v}' for k, v in DEFAULTS.items())
    return (template.replace("@MARKER@", MARKER).replace("@HOOK_MARKER@", HOOK_MARKER)
            .replace("@DEFAULTS@", defaults).replace("@OPTIONS@", _options_lua()))


BLOCK = _fill(BLOCK_TEMPLATE)
HOOKS = _fill(HOOKS_TEMPLATE)


def _replace_block(text: str, marker: str, block: str) -> str | None:
    """`text` with the marked block swapped for `block`, or None when it has none."""
    if marker not in text:
        return None
    start = text.index(marker)
    end_marker = f"{marker} end\n"
    end = text.index(end_marker, start) + len(end_marker)
    return text[:start] + block + text[end:]


def apply_lobby_options(storage_t6: Path) -> str:
    """Put codport's MAP SETTINGS into Plutonium's lobby Lua; returns what was done."""
    path = Path(storage_t6) / LOBBY_FILE
    if not path.is_file():
        return f"not found: {path}"
    text = path.read_text(encoding="utf-8")
    if BLOCK in text and HOOKS in text:
        return "already applied"
    original = text
    replaced = _replace_block(text, MARKER, BLOCK)
    if replaced is not None:
        text = replaced
    else:
        if ANCHOR not in text:
            return "anchor not found; Plutonium's lobby file has changed"
        at = text.index(ANCHOR)
        text = text[:at] + BLOCK + text[at:]
    replaced = _replace_block(text, HOOK_MARKER, HOOKS)
    text = replaced if replaced is not None else text.rstrip("\n") + "\n\n" + HOOKS
    backup = path.with_name(path.name + f".bak-pre-codport-{time.strftime('%Y%m%d-%H%M%S')}")
    shutil.copy2(path, backup)
    path.write_text(text, encoding="utf-8")
    return f"applied (backup {backup.name})" if MARKER not in original else f"updated (backup {backup.name})"
