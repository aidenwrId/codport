-- codport_custom_globe: a second globe for the custom (usermaps) zombies maps.
-- Scroll right past the last map on Black Ops II's globe and it flies off in a flash while the custom globe flies
-- in, carrying only the custom maps; scroll left past its last map to roll back. The list below is written by
-- tools/lobby/custom_globe.py from the usermaps folder (rescanned after every map install). pcall-guarded:
-- a failure leaves the stock globe exactly as it was.
pcall( function()
	if CoD == nil then
		return
	end
	CoD.codport_globeMode = CoD.codport_globeMode or "stock"
	CoD.codport_globeMaterials = { stock = "ui_globe_zm", custom = "ui_globe_zm_codport" }
	local function codport_isCustom( codport_name )
		if CoD.codport_customMaps == nil or codport_name == nil then
			return false
		end
		local codport_base = string.gsub( codport_name, "_solo", "", 1 )
		return CoD.codport_customMaps[codport_base] == true
	end

	local function codport_hasCustom()
		return CoD.codport_customMaps ~= nil and next( CoD.codport_customMaps ) ~= nil
	end

	local function codport_setGlobeImage( codport_mode )
		pcall( function()
			CoD.GameGlobeZombie.gameGlobe:setImage( RegisterMaterial( CoD.codport_globeMaterials[codport_mode] ) )
		end )
	end

	-- The transition, as short linear legs along eased curves (Black Ops II's globe moves the same way):
	--   out: the globe accelerates away, spinning ever faster, tilting and shrinking into the dark while a cold
	--        blue-white flash builds over the screen;
	--   in : under the flash the other globe is already flying in from the far side, large and spinning hard; it
	--        decelerates, overshoots a touch and settles with a small shake and rumble, then turns to its map.
	CoD.codport_globeOutLegs = 12
	CoD.codport_globeInLegs = 18
	CoD.codport_globeShakeLegs = 4
	CoD.codport_globeLegTime = 38
	CoD.codport_globeTravelX = 1050
	-- The flash covers only the menu's safe frame, not the screen: a pale box in game (v1), so it is off.
	CoD.codport_globeFlash = 0

	local function codport_easeInCubic( codport_t )
		return codport_t * codport_t * codport_t
	end

	local function codport_easeOutCubic( codport_t )
		local codport_u = 1 - codport_t
		return 1 - codport_u * codport_u * codport_u
	end

	-- Ease-out with a slight overshoot past the target before settling (easeOutBack).
	local function codport_easeOutBack( codport_t )
		local codport_c1 = 1.4
		local codport_c3 = codport_c1 + 1
		local codport_u = codport_t - 1
		return 1 + codport_c3 * codport_u * codport_u * codport_u + codport_c1 * codport_u * codport_u
	end

	local function codport_flash( codport_menu, codport_alpha, codport_time )
		pcall( function()
			if codport_menu.codport_flash == nil then
				local codport_f = LUI.UIImage.new()
				codport_f:setLeftRight( true, true, 0, 0 )
				codport_f:setTopBottom( true, true, 0, 0 )
				codport_f:setImage( RegisterMaterial( "white" ) )
				codport_f:setRGB( 0.62, 0.8, 1 )
				codport_f:setAlpha( 0 )
				codport_menu:addElement( codport_f )
				codport_menu.codport_flash = codport_f
			end
			codport_menu.codport_flash:beginAnimation( "codport_flash", codport_time )
			codport_menu.codport_flash:setAlpha( codport_alpha )
		end )
	end

	local function codport_place( codport_g, codport_x, codport_y, codport_scale, codport_alpha, codport_tilt, codport_spin )
		local codport_r = CoD.GameGlobeZombie.CenterRadius * codport_scale
		local codport_cy = CoD.GameGlobeZombie.PlaceYOffSet + codport_y
		codport_g:setLeftRight( false, false, codport_x - codport_r, codport_x + codport_r )
		codport_g:setTopBottom( false, false, codport_cy - codport_r, codport_cy + codport_r )
		codport_g:setAlpha( codport_alpha )
		local codport_s = CoD.codport_globeSwitch
		codport_g:setShaderVector( 2, codport_tilt, codport_spin, codport_s.sz, 0 )
	end

	-- One leg: where the globe is at the end of leg `step` of the current phase.
	local function codport_runLeg()
		local codport_s = CoD.codport_globeSwitch
		local codport_g = CoD.GameGlobeZombie.gameGlobe
		codport_s.step = codport_s.step + 1
		local codport_x, codport_y, codport_scale, codport_alpha, codport_tilt, codport_spin = 0, 0, 1, 1, codport_s.sx, codport_s.sy
		if codport_s.phase == "out" then
			local codport_t = codport_s.step / CoD.codport_globeOutLegs
			local codport_e = codport_easeInCubic( codport_t )
			codport_x = codport_s.dir * CoD.codport_globeTravelX * codport_e
			codport_y = -40 * codport_e
			codport_scale = 1 - 0.45 * codport_e
			codport_alpha = 1 - 0.75 * codport_e
			codport_tilt = codport_s.sx + 0.35 * codport_e
			codport_spin = codport_s.sy - codport_s.dir * 2.5 * math.pi * codport_e
			-- The flash builds over the last third of the exit.
			if codport_s.step == math.floor( CoD.codport_globeOutLegs * 2 / 3 ) then
				codport_flash( codport_s.menu, CoD.codport_globeFlash, CoD.codport_globeLegTime * (CoD.codport_globeOutLegs / 3) )
			end
		elseif codport_s.phase == "in" then
			local codport_t = codport_s.step / CoD.codport_globeInLegs
			local codport_e = codport_easeOutBack( codport_t )
			local codport_d = codport_easeOutCubic( codport_t )
			codport_x = -codport_s.dir * CoD.codport_globeTravelX * (1 - codport_e)
			codport_y = 30 * (1 - codport_d)
			codport_scale = 1 + 0.6 * (1 - codport_d)
			codport_alpha = math.min( 1, 0.35 + 1.3 * codport_t )
			codport_tilt = codport_s.sx - 0.3 * (1 - codport_d)
			codport_spin = codport_s.sy + codport_s.dir * 3 * math.pi * (1 - codport_d)
		else
			-- Settling: a few frames of shrinking shake.
			local codport_k = (CoD.codport_globeShakeLegs - codport_s.step) / CoD.codport_globeShakeLegs
			local codport_sign = (codport_s.step % 2 == 0) and 1 or -1
			codport_x = codport_sign * 7 * codport_k
			codport_y = -codport_sign * 4 * codport_k
		end
		codport_g:beginAnimation( "codport_globe_leg", CoD.codport_globeLegTime )
		codport_place( codport_g, codport_x, codport_y, codport_scale, codport_alpha, codport_tilt, codport_spin )
	end

	-- Out finished: under the flash, swap the globes, rebuild the map list for the other one and fly it in.
	local function codport_swap()
		local codport_s = CoD.codport_globeSwitch
		local codport_g = CoD.GameGlobeZombie.gameGlobe
		CoD.codport_globeMode = codport_s.mode
		codport_setGlobeImage( codport_s.mode )
		CoD.codport_globeStartAt = codport_s.mode == "custom" and "last" or "first"
		local codport_old = codport_s.menu
		local codport_new = codport_old:openMenu( "SelectMapZM", codport_s.controller )
		codport_old:close()
		codport_s.menu = codport_new
		codport_s.phase = "in"
		codport_s.step = 0
		-- The new menu's flash starts where the old one ended and clears as the globe arrives.
		codport_flash( codport_new, CoD.codport_globeFlash, 1 )
		codport_flash( codport_new, 0, CoD.codport_globeLegTime * CoD.codport_globeInLegs * 0.6 )
		codport_g:completeAnimation()
		codport_place( codport_g, -codport_s.dir * CoD.codport_globeTravelX, 30, 1.6, 0.35, codport_s.sx - 0.3,
			codport_s.sy + codport_s.dir * 3 * math.pi )
		Engine.PlaySound( "zmb_ui_globe_in_short_2" )
		codport_runLeg()
	end

	CoD.codport_GlobeLegFinish = function( codport_g, codport_ev )
		local codport_s = CoD.codport_globeSwitch
		if codport_s == nil or codport_ev.interrupted ~= nil then
			return
		end
		if codport_s.phase == "out" then
			if codport_s.step < CoD.codport_globeOutLegs then
				codport_runLeg()
			else
				codport_swap()
			end
		elseif codport_s.phase == "in" then
			if codport_s.step < CoD.codport_globeInLegs then
				codport_runLeg()
			else
				codport_s.phase = "settle"
				codport_s.step = 0
				Engine.PlayRumble( codport_s.controller, CoD.GameGlobeZombie.LowRumble, CoD.GameGlobeZombie.HighRumble )
				codport_runLeg()
			end
		elseif codport_s.step < CoD.codport_globeShakeLegs then
			codport_runLeg()
		else
			CoD.codport_globeSwitch = nil
			pcall( function()
				Engine.PlayRumble( codport_s.controller, 0, 0 )
			end )
			CoD.SelectMapZombie.GoToFirstMap( codport_g, codport_s.controller, false )
		end
	end

	CoD.codport_GlobeSwitch = function( codport_menu, codport_controller, codport_mode )
		local codport_g = CoD.GameGlobeZombie.gameGlobe
		if codport_g == nil then
			return false
		end
		if codport_g.codport_legHandler ~= true then
			codport_g:registerEventHandler( "transition_complete_codport_globe_leg", CoD.codport_GlobeLegFinish )
			codport_g.codport_legHandler = true
		end
		codport_menu.m_inputDisabled = true
		CoD.SelectMapZombie.HideMapInfo( codport_menu )
		local codport_sx, codport_sy, codport_sz = codport_g:getShaderVector2()
		codport_g:completeAnimation()
		-- To the custom globe the view travels right, so the stock globe leaves to the left; back, the reverse.
		local codport_dir = codport_mode == "custom" and -1 or 1
		CoD.codport_globeSwitch = {
			menu = codport_menu, controller = codport_controller, mode = codport_mode, dir = codport_dir,
			sx = codport_sx, sy = codport_sy, sz = codport_sz, phase = "out", step = 0
		}
		Engine.PlaySound( "zmb_ui_globe_out_short_1" )
		Engine.PlayRumble( codport_controller, CoD.GameGlobeZombie.LowRumble, CoD.GameGlobeZombie.HighRumble )
		codport_runLeg()
		return true
	end

	CoD.codport_HookCustomGlobe = function()
		local codport_smz = CoD.SelectMapZombie
		if codport_smz == nil or codport_smz.codport_globeHooked == true or codport_smz.GetMaps == nil then
			return
		end
		codport_smz.codport_globeHooked = true

		-- Each globe shows its own maps: the custom ones on the custom globe, the rest on Black Ops II's.
		local codport_origGetMaps = codport_smz.GetMaps
		codport_smz.GetMaps = function( codport_menu, codport_controller )
			local codport_maps = codport_origGetMaps( codport_menu, codport_controller )
			if not codport_hasCustom() or Engine.GameModeIsMode( CoD.GAMEMODE_PUBLIC_MATCH ) == true then
				return codport_maps
			end
			local codport_want = CoD.codport_globeMode == "custom"
			local codport_out = {}
			for codport_i = 1, #codport_maps do
				if codport_isCustom( codport_maps[codport_i].loadName ) == codport_want then
					table.insert( codport_out, codport_maps[codport_i] )
				end
			end
			if #codport_out == 0 then
				return codport_maps
			end
			return codport_out
		end

		-- Arriving on a globe: the map nearest the side it rolled in from.
		local codport_origFirst = codport_smz.GetFirstMapIndex
		codport_smz.GetFirstMapIndex = function( codport_menu, ... )
			local codport_at = CoD.codport_globeStartAt
			CoD.codport_globeStartAt = nil
			if codport_at == "last" and codport_menu ~= nil and type( codport_menu.mapCount ) == "number" then
				return codport_menu.mapCount
			elseif codport_at == "first" then
				return 1
			end
			return codport_origFirst( codport_menu, ... )
		end

		-- "right" past the first map of Black Ops II's globe -> the custom globe; "left" past the custom globe's
		-- last map -> back (Black Ops II's own right/left step the index down/up).
		local codport_origPad = codport_smz.GamepadButton
		codport_smz.GamepadButton = function( codport_menu, codport_ev )
			local codport_handled = false
			pcall( function()
				if codport_ev.down ~= true or codport_menu.m_inputDisabled or not codport_hasCustom() then
					return
				end
				if codport_menu.m_ownerController ~= codport_ev.controller or #codport_smz.MapRotationInput > 0 then
					return
				end
				if CoD.GameGlobeZombie.gameGlobe.isGoToFirstMap == true or CoD.codport_globeSwitch ~= nil then
					return
				end
				if Engine.GameModeIsMode( CoD.GAMEMODE_PUBLIC_MATCH ) == true then
					return
				end
				if CoD.codport_globeMode ~= "custom" and codport_ev.button == "right" and codport_menu.currentMapIndex == 1 then
					codport_handled = CoD.codport_GlobeSwitch( codport_menu, codport_ev.controller, "custom" )
				elseif CoD.codport_globeMode == "custom" and codport_ev.button == "left"
					and codport_menu.currentMapIndex == codport_menu.mapCount then
					codport_handled = CoD.codport_GlobeSwitch( codport_menu, codport_ev.controller, "stock" )
				end
			end )
			if codport_handled then
				return true
			end
			return codport_origPad( codport_menu, codport_ev )
		end

		-- Leaving map select puts Black Ops II's globe back (the globe heads for its corner: isAnimating).
		local codport_origBack = codport_smz.BackButton
		codport_smz.BackButton = function( codport_menu, codport_ev )
			if CoD.codport_globeSwitch ~= nil then
				return true
			end
			local codport_ret = codport_origBack( codport_menu, codport_ev )
			pcall( function()
				if CoD.codport_globeMode == "custom" and CoD.GameGlobeZombie.gameGlobe.isAnimating then
					CoD.codport_globeMode = "stock"
					codport_setGlobeImage( "stock" )
				end
			end )
			return codport_ret
		end
		local codport_origOpen = codport_smz.OpenMenu
		codport_smz.OpenMenu = function( codport_menu, codport_ev )
			pcall( function()
				if codport_ev.menuName == "MainLobby" and CoD.codport_globeMode == "custom" then
					CoD.codport_globeMode = "stock"
					codport_setGlobeImage( "stock" )
				end
			end )
			return codport_origOpen( codport_menu, codport_ev )
		end
		Engine.SetDvar( "codport_luaglobe", "hooked" )
	end
	-- Installed when the lobby's other map-select hooks are (codport_HookSelectMap, on each LUI.createMenu entry).
	local codport_prevHook = CoD.codport_HookSelectMap
	CoD.codport_HookSelectMap = function()
		if codport_prevHook ~= nil then
			pcall( codport_prevHook )
		end
		pcall( CoD.codport_HookCustomGlobe )
	end
	CoD.codport_HookCustomGlobe()
end )
