-- codport lobby options (Map porter project by aidenwrld): ported maps only; other maps ignore them.
CoD.PrivateGameLobby.DvarDefaults["codport_weapons"] = 1
CoD.PrivateGameLobby.DvarDefaults["codport_doubletap"] = 1
CoD.PrivateGameLobby.DvarDefaults["codport_celshade"] = 0
CoD.CodportMapSettings = {}
CoD.CodportMapSettings.Options = {}
CoD.CodportMapSettings.Options[1] = {id = "codport_weapons", name = "WEAPONS", hintText = "The box, walls and starting pistol use Black Ops 1 or Black Ops 2 guns (Black Ops 2 adds the Ray Gun Mark II).", labels = {"BLACK OPS 1", "BLACK OPS 2"}, values = {1, 2}}
CoD.CodportMapSettings.Options[2] = {id = "codport_doubletap", name = "DOUBLE TAP", hintText = "Double Tap 1.0 (faster fire, Black Ops 1) or 2.0 (faster fire and double bullets, Black Ops 2).", labels = {"1.0", "2.0"}, values = {1, 2}}
CoD.CodportMapSettings.Options[3] = {id = "codport_celshade", name = "CEL SHADING", hintText = "Borderlands-style ink outlines, banded lighting and painted colour.", labels = {"MENU_DISABLED_CAPS", "MENU_ENABLED_CAPS"}, values = {0, 1}}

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
-- codport lobby options end

-- codport lobby hooks (Map porter project by aidenwrld): the MAP SETTINGS button, after the functions it wraps.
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
-- codport lobby hooks end
