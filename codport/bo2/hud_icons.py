"""
A project's own perk and power-up icons, picked in game by the start-of-game choice.

Black Ops II's HUD draws each perk in its row (`ui_mp/t6/zombie/hudperkszombie.lua`) and each active power-up
(`hudpowerupszombie.lua`) from one fixed 2D material per client field (`perk_juggernaut` ->
`specialty_juggernaut_zombies`). A port that overwrote those materials fixed one look for every game: v133
drew Black Ops' icons whichever weapons and Double Tap were picked. Here each icon set is its own materials
(`codport_<set>_<stock material>`), both HUD scripts are replaced by copies that look the material up by
set, and the server tells each player's HUD which set through the client field `ICON_SET_FIELD`
(codport.gsc.arsenal_choice), the same way the perk fields reach the HUD:

    Black Ops II guns, Double Tap 2.0 -> 1 "bo2"      Black Ops II's own icons (the project's HD copies)
    Black Ops II guns, Double Tap 1.0 -> 2 "mixed"    the classic pack's "bo2inbo1style" art, else classic
    Black Ops guns,    Double Tap 2.0 -> 2 "mixed"
    Black Ops guns,    Double Tap 1.0 -> 3 "classic"  the classic pack

An icon a set has no art for keeps the stock material; the field at 0 (before the choice) is stock throughout.
Double Tap 1.0 is drawn in the Tombstone slot (codport.bo2.alt_arsenal.DOUBLETAP1_SLOT_FIELD), so the slot's
icon is 1.0's art and Double Tap's own is 2.0's.

Project layout, `<project>/overrides/hud_icons/`: the classic pack's PNGs (`classic_clean_juggernog.png`,
`classic_clean_juggernog_bo2inbo1style.png`, ...) and `bo2/<stock material>.iwi` (or .png) for Black Ops
II's own. The scripts ship twice with the same text: as rawfiles in the map's fastfile and loose beside it
(`usermaps/<map>/ui_mp/...`), the way Plutonium mods ship HUD Lua; neither touches another map.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

#: Where a project keeps its icons, and Black Ops II's own inside it.
ICON_FOLDER = ("overrides", "hud_icons")
BO2_FOLDER = "bo2"

#: The per-player client field carrying the icon set (0 stock, 1.. SETS), registered on both sides.
ICON_SET_FIELD = "codport_hud_icons"
SETS = ("bo2", "mixed", "classic")

#: The HUD scripts replaced, by their rawfile names.
PERKS_SCRIPT = "ui_mp/t6/zombie/hudperkszombie.lua"
POWERUPS_SCRIPT = "ui_mp/t6/zombie/hudpowerupszombie.lua"

#: The classic pack's suffix for Black Ops II's design drawn in Black Ops' style.
MIXED_SUFFIX = "_bo2inbo1style"


@dataclass(frozen=True)
class Slot:
    field: str          # the HUD's client field
    material: str       # its stock material
    classic: str        # the classic pack's name for it (classic_clean_<classic>.png), "" for none


PERK_SLOTS: tuple[Slot, ...] = (
    Slot("perk_additional_primary_weapon", "specialty_additionalprimaryweapon_zombies", "mulekick"),
    Slot("perk_dead_shot", "specialty_ads_zombies", "deadshot"),
    Slot("perk_dive_to_nuke", "specialty_divetonuke_zombies", "flopper"),
    Slot("perk_double_tap", "specialty_doubletap_zombies", "doubletap_2.0"),
    Slot("perk_juggernaut", "specialty_juggernaut_zombies", "juggernog"),
    Slot("perk_marathon", "specialty_marathon_zombies", "staminup"),
    Slot("perk_quick_revive", "specialty_quickrevive_zombies", "revive"),
    Slot("perk_sleight_of_hand", "specialty_fastreload_zombies", "speed"),
    Slot("perk_tombstone", "specialty_tombstone_zombies", ""),
    Slot("perk_chugabud", "specialty_chugabud_zombies", ""),
    Slot("perk_electric_cherry", "specialty_electric_cherry_zombie", ""),
    Slot("perk_vulture", "specialty_vulture_zombies", "vulture"),
)
POWERUP_SLOTS: tuple[Slot, ...] = (
    Slot("powerup_instant_kill", "specialty_instakill_zombies", "powerup_instakill"),
    Slot("powerup_double_points", "specialty_doublepoints_zombies", "powerup_double"),
    Slot("powerup_fire_sale", "specialty_firesale_zombies", "powerup_sale"),
    Slot("powerup_bon_fire", "zom_icon_bonfire", ""),
    Slot("powerup_mini_gun", "zom_icon_minigun", "powerup_deathmachine"),
    Slot("powerup_zombie_blood", "specialty_zomblood_zombies", ""),
)
#: Double Tap 1.0 in the Tombstone slot: the classic pack's 1.0 art.
DOUBLETAP1_CLASSIC = "doubletap1.0"


def icon_material(set_name: str, stock: str) -> str:
    return f"codport_{set_name}_{stock}"


@dataclass
class IconPlan:
    """Per set, client field -> (material shipped, its source art)."""
    sets: dict[str, dict[str, tuple[str, Path]]] = field(default_factory=dict)

    def materials(self, set_name: str) -> dict[str, str]:
        return {f: m for f, (m, _) in self.sets.get(set_name, {}).items()}

    def __bool__(self) -> bool:
        return any(self.sets.values())


#: Black Ops II's own image for a stock icon material whose name differs from it, where a donor dump may hold
#: it. A port ships Black Ops' material under the stock name (specialty_doublepoints_zombies drawing
#: specialty_2x_zombies_bo1), so the "bo2" set falling back to the stock material drew Black Ops' icon (v160).
BO2_STOCK_IMAGES = {
    "specialty_doublepoints_zombies": "specialty_2x_zombies",
    "zom_icon_minigun": "zom_icon_bullets",
    "zom_icon_bonfire": "zom_icon_bonfire",
}


def plan_icons(project: Path, doubletap1_slot: bool, donor_images: list[Path] | tuple[Path, ...] = ()) -> IconPlan:
    """
    What each set draws, from the project's icon folder. `doubletap1_slot`: the Tombstone slot shows 1.0.
    `donor_images`: folders of Black Ops II images, for a "bo2" icon the project has no art for.
    """
    folder = Path(project).joinpath(*ICON_FOLDER)
    plan = IconPlan()
    if not folder.is_dir():
        return plan
    bo2 = folder / BO2_FOLDER

    def stock_art(material: str) -> Path | None:
        names = [material, BO2_STOCK_IMAGES.get(material, material)]
        return next((Path(d) / f"{n}.iwi" for n in names for d in donor_images if (Path(d) / f"{n}.iwi").is_file()),
                    None)

    def classic_art(name: str, mixed: bool) -> Path | None:
        if not name:
            return None
        if mixed and (folder / f"classic_clean_{name}{MIXED_SUFFIX}.png").is_file():
            return folder / f"classic_clean_{name}{MIXED_SUFFIX}.png"
        return folder / f"classic_clean_{name}.png" if (folder / f"classic_clean_{name}.png").is_file() else None

    for set_name in SETS:
        chosen: dict[str, tuple[str, Path]] = {}
        for slot in PERK_SLOTS + POWERUP_SLOTS:
            if set_name == "bo2":
                # Electric Cherry's stock material lacks the "s" its image and the icon packs carry.
                names = (slot.material, slot.material + "s") if not slot.material.endswith("s") else (slot.material,)
                art = next((bo2 / f"{n}{ext}" for n in names for ext in (".iwi", ".png") if (bo2 / f"{n}{ext}").is_file()),
                           None)
                if art is None:
                    art = stock_art(slot.material)
                if slot.field == "perk_tombstone" and doubletap1_slot:
                    art = None      # Double Tap 1.0 is never drawn with Black Ops II's guns and 2.0
            else:
                name = slot.classic
                if slot.field == "perk_tombstone" and doubletap1_slot:
                    name = DOUBLETAP1_CLASSIC
                art = classic_art(name, mixed=set_name == "mixed")
            if art is not None:
                chosen[slot.field] = (icon_material(set_name, slot.material), art)
        plan.sets[set_name] = chosen
    return plan


def _iwi_from_png(png: Path, staging: Path) -> bytes | None:
    """
    Uncompressed RGBA with its mip chain. Block compression blurred the low-contrast Stamin-Up art into visible
    blocks (mean error 4.6 against Juggernog's 0.6, v135); an icon is 128 x 128, so exact costs nothing.
    """
    from PIL import Image

    from codport.formats.iwi_image import write_iwi_image

    staging.mkdir(parents=True, exist_ok=True)
    target = staging / f"{png.stem}.iwi"
    try:
        write_iwi_image(Image.open(png), target)
        return target.read_bytes()
    except OSError:
        return None


def _iwi_bytes(art: Path, staging: Path) -> bytes | None:
    if art.suffix.lower() == ".iwi":
        from codport.formats.iwi import is_bo2_ready, read_iwi_header

        ok, _ = is_bo2_ready(read_iwi_header(art))
        return art.read_bytes() if ok else None
    return _iwi_from_png(art, staging)


#: The image prefix v133's build-time icons wrote into the stock materials.
OLD_IMAGE_PREFIX = "codport_hud_"


def restore_stock_materials(zone_raw: Path, templates: list[Path]) -> list[str]:
    """
    Put back the stock icon materials an earlier build overwrote with a project image (`codport_hud_*`),
    from the donors' copies, and drop those images: v133 drew Black Ops' icons whatever was picked.
    Returns the materials restored.
    """
    restored = []
    folder = Path(zone_raw) / "materials"
    for slot in PERK_SLOTS + POWERUP_SLOTS:
        path = folder / f"{slot.material}.json"
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if f'"{OLD_IMAGE_PREFIX}' not in text:
            continue
        template = next((Path(t) / path.name for t in templates if (Path(t) / path.name).is_file()), None)
        if template is None:
            continue
        shutil.copyfile(template, path)
        restored.append(slot.material)
    for image in (Path(zone_raw) / "images").glob(f"{OLD_IMAGE_PREFIX}*.iwi"):
        image.unlink()
    return restored


def write_icons(plan: IconPlan, zone_raw: Path, templates: list[Path]) -> dict[str, str]:
    """
    Write every set's images and materials into `zone_raw`. `templates` are folders of stock materials to
    copy each icon's form from (the donors'). Returns material -> image for every icon written; an icon
    with no template or unreadable art is dropped from `plan`.
    """
    zone_raw = Path(zone_raw)
    written: dict[str, str] = {}
    staging = zone_raw.parent / ".hud_icons"
    for set_name, chosen in plan.sets.items():
        for field_name, (material, art) in list(chosen.items()):
            stock = next(s.material for s in PERK_SLOTS + POWERUP_SLOTS if s.field == field_name)
            template = next((Path(t) / f"{stock}.json" for t in templates if (Path(t) / f"{stock}.json").is_file()),
                            None)
            data = _iwi_bytes(art, staging) if template is not None else None
            if not data:
                del chosen[field_name]
                continue
            # The image under a name short enough to load (codport_classic_specialty_additionalprimaryweapon_
            # zombies is 57 characters, past the 52 the game can open); the material keeps the long name.
            from codport.formats.iwi import fit_image_name

            image = fit_image_name(material)
            (zone_raw / "images").mkdir(parents=True, exist_ok=True)
            (zone_raw / "images" / f"{image}.iwi").write_bytes(data)
            spec = json.loads(template.read_text(encoding="utf-8"))
            for texture in spec.get("textures") or []:
                texture["image"] = image
            (zone_raw / "materials").mkdir(parents=True, exist_ok=True)
            (zone_raw / "materials" / f"{material}.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")
            written[material] = image
    shutil.rmtree(staging, ignore_errors=True)
    return written


def _lua_sets(table: str, plan: IconPlan, slots: tuple[Slot, ...]) -> str:
    fields = {s.field for s in slots}
    lines = [f"{table} = {{}}"]
    for index, set_name in enumerate(SETS, start=1):
        lines.append(f"{table}[{index}] = {{}}")
        for field_name, material in sorted(plan.materials(set_name).items()):
            if field_name in fields:
                lines.append(f'{table}[{index}].{field_name} = RegisterMaterial("{material}")')
    return "\n".join(lines)


def perks_lua(plan: IconPlan) -> str:
    return PERKS_LUA.replace("@SETS@", _lua_sets("CoD.Perks.IconSets", plan, PERK_SLOTS)).replace(
        "@FIELD@", ICON_SET_FIELD)


def powerups_lua(plan: IconPlan) -> str:
    return POWERUPS_LUA.replace("@SETS@", _lua_sets("CoD.PowerUps.IconSets", plan, POWERUP_SLOTS)).replace(
        "@FIELD@", ICON_SET_FIELD)


def write_scripts(plan: IconPlan, zone_raw: Path) -> list[str]:
    """Write both HUD scripts under `zone_raw`; returns their rawfile names."""
    out = []
    for name, text in ((PERKS_SCRIPT, perks_lua(plan)), (POWERUPS_SCRIPT, powerups_lua(plan))):
        path = Path(zone_raw) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        out.append(name)
    return out


# Black Ops II's hudperkszombie.lua (patch_zm), rebuilt from its bytecode's names and flow, with the
# material looked up by the player's icon set. Lua 5.1 only: the game's HavokScript is 5.1.
PERKS_LUA = """-- codport: Black Ops II's perk row with per-game icon sets (codport/bo2/hud_icons.py).
CoD.Perks = {}
CoD.Perks.TopStart = -140
CoD.Perks.IconSize = 36
CoD.Perks.Spacing = 8
CoD.Perks.STATE_NOTOWNED = 0
CoD.Perks.STATE_OWNED = 1
CoD.Perks.STATE_PAUSED = 2
CoD.Perks.STATE_TBD = 3
CoD.Perks.ClientFieldNames = {}
CoD.Perks.ClientFieldNames[1] = {clientFieldName = "perk_additional_primary_weapon", material = RegisterMaterial("specialty_additionalprimaryweapon_zombies")}
CoD.Perks.ClientFieldNames[2] = {clientFieldName = "perk_dead_shot", material = RegisterMaterial("specialty_ads_zombies")}
CoD.Perks.ClientFieldNames[3] = {clientFieldName = "perk_dive_to_nuke", material = RegisterMaterial("specialty_divetonuke_zombies")}
CoD.Perks.ClientFieldNames[4] = {clientFieldName = "perk_double_tap", material = RegisterMaterial("specialty_doubletap_zombies")}
CoD.Perks.ClientFieldNames[5] = {clientFieldName = "perk_juggernaut", material = RegisterMaterial("specialty_juggernaut_zombies")}
CoD.Perks.ClientFieldNames[6] = {clientFieldName = "perk_marathon", material = RegisterMaterial("specialty_marathon_zombies")}
CoD.Perks.ClientFieldNames[7] = {clientFieldName = "perk_quick_revive", material = RegisterMaterial("specialty_quickrevive_zombies")}
CoD.Perks.ClientFieldNames[8] = {clientFieldName = "perk_sleight_of_hand", material = RegisterMaterial("specialty_fastreload_zombies")}
CoD.Perks.ClientFieldNames[9] = {clientFieldName = "perk_tombstone", material = RegisterMaterial("specialty_tombstone_zombies")}
CoD.Perks.ClientFieldNames[10] = {clientFieldName = "perk_chugabud", material = RegisterMaterial("specialty_chugabud_zombies")}
CoD.Perks.ClientFieldNames[11] = {clientFieldName = "perk_electric_cherry", material = RegisterMaterial("specialty_electric_cherry_zombie")}
CoD.Perks.ClientFieldNames[12] = {clientFieldName = "perk_vulture", material = RegisterMaterial("specialty_vulture_zombies"), glowMaterial = RegisterMaterial("zm_hud_stink_perk_glow")}
@SETS@
CoD.Perks.PulseDuration = 200
CoD.Perks.PulseScale = 1.3
CoD.Perks.PausedAlpha = 0.3

LUI.createMenu.PerksArea = function(LocalClientIndex)
	local Area = CoD.Menu.NewSafeAreaFromState("PerksArea", LocalClientIndex)
	Area:setOwner(LocalClientIndex)
	Area.scaleContainer = CoD.SplitscreenScaler.new(nil, CoD.Zombie.SplitscreenMultiplier)
	Area.scaleContainer:setLeftRight(true, false, 10, 0)
	Area.scaleContainer:setTopBottom(false, true, 0, 0)
	Area:addElement(Area.scaleContainer)
	CoD.Perks.MeterBlackMaterial = RegisterMaterial("zm_hud_stink_ani_black")
	CoD.Perks.MeterGreenMaterial = RegisterMaterial("zm_hud_stink_ani_green")
	Area.perks = {}
	Area.iconSet = 0
	for Index = 1, #CoD.Perks.ClientFieldNames, 1 do
		local Left = (CoD.Perks.IconSize + CoD.Perks.Spacing) * (Index - 1)
		local Widget = LUI.UIElement.new()
		Widget:setLeftRight(true, false, Left, Left + CoD.Perks.IconSize)
		Widget:setTopBottom(false, true, CoD.Perks.TopStart, CoD.Perks.TopStart + CoD.Perks.IconSize)
		Widget:setScale(1)
		Widget.perkId = nil
		local Icon = LUI.UIImage.new()
		Icon:setLeftRight(true, true, 0, 0)
		Icon:setTopBottom(true, true, 0, 0)
		Icon:setAlpha(0)
		Widget:addElement(Icon)
		Widget.perkIcon = Icon
		Widget:registerEventHandler("transition_complete_pulse", CoD.Perks.IconPulseFinish)
		Area.scaleContainer:addElement(Widget)
		Area.perks[Index] = Widget
		Area:registerEventHandler(CoD.Perks.ClientFieldNames[Index].clientFieldName, CoD.Perks.Update)
	end
	Area:registerEventHandler("@FIELD@", CoD.Perks.UpdateIconSet)
	Area:registerEventHandler("hud_update_refresh", CoD.Perks.UpdateVisibility)
	local Bits = {CoD.BIT_HUD_VISIBLE, CoD.BIT_IS_PLAYER_IN_AFTERLIFE, CoD.BIT_EMP_ACTIVE, CoD.BIT_DEMO_CAMERA_MODE_MOVIECAM, CoD.BIT_DEMO_ALL_GAME_HUD_HIDDEN, CoD.BIT_IN_VEHICLE, CoD.BIT_IN_GUIDED_MISSILE, CoD.BIT_IN_REMOTE_KILLSTREAK_STATIC, CoD.BIT_AMMO_COUNTER_HIDE, CoD.BIT_IS_FLASH_BANGED, CoD.BIT_UI_ACTIVE, CoD.BIT_SPECTATING_CLIENT, CoD.BIT_SCOREBOARD_OPEN, CoD.BIT_PLAYER_DEAD, CoD.BIT_IS_SCOPED}
	for BitIndex = 1, #Bits, 1 do
		Area:registerEventHandler("hud_update_bit_" .. Bits[BitIndex], CoD.Perks.UpdateVisibility)
	end
	Area.visible = true
	return Area
end

CoD.Perks.UpdateVisibility = function(Menu, ClientInstance)
	local Controller = ClientInstance.controller
	if UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_HUD_VISIBLE) == 1 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_IS_PLAYER_IN_AFTERLIFE) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_EMP_ACTIVE) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_DEMO_CAMERA_MODE_MOVIECAM) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_DEMO_ALL_GAME_HUD_HIDDEN) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_IN_VEHICLE) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_IN_GUIDED_MISSILE) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_IN_REMOTE_KILLSTREAK_STATIC) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_AMMO_COUNTER_HIDE) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_IS_FLASH_BANGED) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_UI_ACTIVE) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_SCOREBOARD_OPEN) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_IS_SCOPED) == 0 and (not CoD.IsShoutcaster(Controller) or CoD.ExeProfileVarBool(Controller, "shoutcaster_scorestreaks") and Engine.IsSpectatingActiveClient(Controller)) and CoD.FSM_VISIBILITY(Controller) == 0 then
		if Menu.visible ~= true then
			Menu:setAlpha(1)
			Menu.m_inputDisabled = nil
			Menu.visible = true
		end
	elseif Menu.visible == true then
		Menu:setAlpha(0)
		Menu.m_inputDisabled = true
		Menu.visible = nil
	end
	Menu:dispatchEventToChildren(ClientInstance)
end

CoD.Perks.GetMaterial = function(Menu, ClientFieldName)
	local Set = CoD.Perks.IconSets[Menu.iconSet or 0]
	if Set and Set[ClientFieldName] then
		return Set[ClientFieldName]
	end
	for Index = 1, #CoD.Perks.ClientFieldNames, 1 do
		if CoD.Perks.ClientFieldNames[Index].clientFieldName == ClientFieldName then
			return CoD.Perks.ClientFieldNames[Index].material
		end
	end
	return nil
end

CoD.Perks.GetGlowMaterial = function(Menu, ClientFieldName)
	for Index = 1, #CoD.Perks.ClientFieldNames, 1 do
		if CoD.Perks.ClientFieldNames[Index].clientFieldName == ClientFieldName then
			return CoD.Perks.ClientFieldNames[Index].glowMaterial
		end
	end
	return nil
end

-- codport: the set arrives once the host has picked; icons already in the row are redrawn with it.
CoD.Perks.UpdateIconSet = function(Menu, ClientInstance)
	Menu.iconSet = ClientInstance.newValue
	for Index = 1, #CoD.Perks.ClientFieldNames, 1 do
		local Widget = Menu.perks[Index]
		if Widget.perkId then
			Widget.perkIcon:setImage(CoD.Perks.GetMaterial(Menu, Widget.perkId))
		end
	end
end

CoD.Perks.RemovePerkIcon = function(Menu, OwnedPerkIndex)
	local Widget, NextWidget = nil, nil
	for Index = OwnedPerkIndex, #CoD.Perks.ClientFieldNames, 1 do
		Widget = Menu.perks[Index]
		NextWidget = nil
		if not Widget.perkId then
			break
		elseif Index ~= #CoD.Perks.ClientFieldNames then
			NextWidget = Menu.perks[Index + 1]
		end
		if not NextWidget or not NextWidget.perkId then
			Widget.perkIcon:setAlpha(0)
			if Widget.perkGlowIcon then
				Widget.perkGlowIcon:close()
				Widget.perkGlowIcon = nil
			end
			if Widget.meterContainer then
				Widget.meterContainer:close()
				Widget.meterContainer = nil
			end
			Widget.perkId = nil
			break
		end
		Widget.perkIcon:setImage(CoD.Perks.GetMaterial(Menu, NextWidget.perkId))
		Widget.perkIcon:setAlpha(NextWidget.perkIcon.codportAlpha or 1)
		Widget.perkIcon.codportAlpha = NextWidget.perkIcon.codportAlpha
		Widget.perkId = NextWidget.perkId
		if Widget.perkId == "perk_vulture" then
			CoD.Perks.AddVultureMeter(Menu, Widget)
			CoD.Perks.AddGlowIcon(Menu, Widget)
			local Glow = CoD.Perks.GetGlowMaterial(Menu, Widget.perkId)
			if Glow and Widget.perkGlowIcon then
				Widget.perkGlowIcon:setImage(Glow)
			end
		else
			if Widget.perkGlowIcon then
				Widget.perkGlowIcon:close()
				Widget.perkGlowIcon = nil
			end
			if Widget.meterContainer then
				Widget.meterContainer:close()
				Widget.meterContainer = nil
			end
		end
	end
end

CoD.Perks.SetIconAlpha = function(Widget, Alpha)
	Widget.perkIcon.codportAlpha = Alpha
	Widget.perkIcon:setAlpha(Alpha)
end

CoD.Perks.Update = function(Menu, ClientInstance)
	local Value = ClientInstance.newValue
	for Index = 1, #CoD.Perks.ClientFieldNames, 1 do
		local Widget = Menu.perks[Index]
		if Value == CoD.Perks.STATE_NOTOWNED then
			if Widget.perkId == ClientInstance.name then
				CoD.Perks.RemovePerkIcon(Menu, Index)
				break
			end
		elseif not Widget.perkId then
			Widget.perkId = ClientInstance.name
			Widget.perkIcon:setImage(CoD.Perks.GetMaterial(Menu, ClientInstance.name))
			if Value == CoD.Perks.STATE_OWNED then
				CoD.Perks.SetIconAlpha(Widget, 1)
			else
				CoD.Perks.SetIconAlpha(Widget, CoD.Perks.PausedAlpha)
			end
			if Widget.perkId == "perk_vulture" then
				CoD.Perks.AddVultureMeter(Menu, Widget)
				CoD.Perks.AddGlowIcon(Menu, Widget)
				local Glow = CoD.Perks.GetGlowMaterial(Menu, ClientInstance.name)
				if Glow and Widget.perkGlowIcon then
					Widget.perkGlowIcon:setImage(Glow)
				end
			end
			break
		elseif Widget.perkId == ClientInstance.name then
			if Value == CoD.Perks.STATE_OWNED then
				Widget:beginAnimation("pulse", CoD.Perks.PulseDuration)
				Widget:setScale(CoD.Perks.PulseScale)
				CoD.Perks.SetIconAlpha(Widget, 1)
			else
				CoD.Perks.SetIconAlpha(Widget, CoD.Perks.PausedAlpha)
			end
			break
		end
	end
end

CoD.Perks.IconPulseFinish = function(Menu, ClientInstance)
	if ClientInstance.interrupted ~= true then
		Menu:beginAnimation("pulse_done", CoD.Perks.PulseDuration)
		Menu:setScale(1)
	end
end

CoD.Perks.AddGlowIcon = function(Menu, Widget)
	if not Widget.perkGlowIcon then
		local Glow = LUI.UIImage.new()
		Glow:setLeftRight(true, true, -CoD.Perks.IconSize / 2, CoD.Perks.IconSize / 2)
		Glow:setTopBottom(true, true, -CoD.Perks.IconSize / 2, CoD.Perks.IconSize / 2)
		Glow:setAlpha(0)
		Widget:addElement(Glow)
		Widget.perkGlowIcon = Glow
	end
end

CoD.Perks.AddVultureMeter = function(Menu, Widget)
	if not Widget.meterContainer then
		local Top = CoD.Perks.TopStart + CoD.Perks.IconSize * 2
		local Bottom = -CoD.Perks.IconSize
		local Meter = LUI.UIElement.new()
		Meter:setLeftRight(true, false, 0, CoD.Perks.IconSize)
		Meter:setTopBottom(false, true, Top + 5, Bottom + 5)
		Meter:setAlpha(0)
		Meter:setPriority(-10)
		Widget:addElement(Meter)
		Widget.meterContainer = Meter
		local Black = LUI.UIImage.new()
		Black:setLeftRight(true, true, -CoD.Perks.IconSize / 2, CoD.Perks.IconSize / 2)
		Black:setTopBottom(true, true, 0, 0)
		Black:setImage(CoD.Perks.MeterBlackMaterial)
		Meter:addElement(Black)
		local Green = LUI.UIImage.new()
		Green:setLeftRight(true, true, -CoD.Perks.IconSize / 2, CoD.Perks.IconSize / 2)
		Green:setTopBottom(true, true, 0, 0)
		Green:setImage(CoD.Perks.MeterGreenMaterial)
		Meter:addElement(Green)
		Widget:registerEventHandler("vulture_perk_disease_meter", CoD.Perks.UpdateVultureDiseaseMeter)
	end
end

CoD.Perks.UpdateVultureDiseaseMeter = function(Menu, ClientInstance)
	if Menu.meterContainer then
		Menu.meterContainer:setAlpha(ClientInstance.newValue)
	end
	if Menu.perkGlowIcon then
		Menu.perkGlowIcon:setAlpha(ClientInstance.newValue)
	end
end
"""

# Black Ops II's hudpowerupszombie.lua (patch_zm), rebuilt the same way.
POWERUPS_LUA = """-- codport: Black Ops II's power-up icons with per-game icon sets (codport/bo2/hud_icons.py).
CoD.PowerUps = {}
CoD.PowerUps.IconSize = 48
CoD.PowerUps.UpgradeIconSize = 36
CoD.PowerUps.Spacing = 8
CoD.PowerUps.STATE_OFF = 0
CoD.PowerUps.STATE_ON = 1
CoD.PowerUps.STATE_FLASHING_OFF = 2
CoD.PowerUps.STATE_FLASHING_ON = 3
CoD.PowerUps.FLASHING_STAGE_DURATION = 500
CoD.PowerUps.MOVING_DURATION = 500
CoD.PowerUps.UpGradeIconColorRed = {r = 1, g = 0, b = 0}
CoD.PowerUps.ClientFieldNames = {}
CoD.PowerUps.ClientFieldNames[1] = {clientFieldName = "powerup_instant_kill", material = RegisterMaterial("specialty_instakill_zombies")}
CoD.PowerUps.ClientFieldNames[2] = {clientFieldName = "powerup_double_points", material = RegisterMaterial("specialty_doublepoints_zombies"), z_material = RegisterMaterial("specialty_doublepoints_zombies_blue")}
CoD.PowerUps.ClientFieldNames[3] = {clientFieldName = "powerup_fire_sale", material = RegisterMaterial("specialty_firesale_zombies")}
CoD.PowerUps.ClientFieldNames[4] = {clientFieldName = "powerup_bon_fire", material = RegisterMaterial("zom_icon_bonfire")}
CoD.PowerUps.ClientFieldNames[5] = {clientFieldName = "powerup_mini_gun", material = RegisterMaterial("zom_icon_minigun")}
CoD.PowerUps.ClientFieldNames[6] = {clientFieldName = "powerup_zombie_blood", material = RegisterMaterial("specialty_zomblood_zombies")}
CoD.PowerUps.UpgradeClientFieldNames = {}
CoD.PowerUps.UpgradeClientFieldNames[1] = {clientFieldName = "powerup_instant_kill_ug", material = RegisterMaterial("specialty_instakill_zombies"), color = CoD.PowerUps.UpGradeIconColorRed}
@SETS@

LUI.createMenu.PowerUpsArea = function(LocalClientIndex)
	local Area = CoD.Menu.NewSafeAreaFromState("PowerUpsArea", LocalClientIndex)
	Area:setOwner(LocalClientIndex)
	Area.scaleContainer = CoD.SplitscreenScaler.new(nil, CoD.Zombie.SplitscreenMultiplier)
	Area.scaleContainer:setLeftRight(false, false, 0, 0)
	Area.scaleContainer:setTopBottom(false, true, -CoD.PowerUps.Spacing / 2, -CoD.PowerUps.Spacing / 2)
	Area:addElement(Area.scaleContainer)
	local HalfWidth = CoD.PowerUps.IconSize * 0.5
	local Height = CoD.PowerUps.IconSize + CoD.PowerUps.UpgradeIconSize + 10
	Area.powerUps = {}
	Area.iconSet = 0
	for Index = 1, #CoD.PowerUps.ClientFieldNames, 1 do
		local Widget = LUI.UIElement.new()
		Widget:setLeftRight(false, false, -HalfWidth, HalfWidth)
		Widget:setTopBottom(false, true, -Height, 0)
		Widget:registerEventHandler("transition_complete_off_fade_out", CoD.PowerUps.PowerUpIcon_UpdatePosition)
		local Icon = LUI.UIImage.new()
		Icon:setLeftRight(true, true, 0, 0)
		Icon:setTopBottom(false, true, -CoD.PowerUps.IconSize, 0)
		Icon:setAlpha(0)
		Widget:addElement(Icon)
		Widget.powerUpIcon = Icon
		local Upgrade = LUI.UIImage.new()
		Upgrade:setLeftRight(false, false, -CoD.PowerUps.UpgradeIconSize / 2, CoD.PowerUps.UpgradeIconSize / 2)
		Upgrade:setTopBottom(true, false, 0, CoD.PowerUps.UpgradeIconSize)
		Upgrade:setAlpha(0)
		Widget:addElement(Upgrade)
		Widget.upgradePowerUpIcon = Upgrade
		Widget.powerUpId = nil
		Area.scaleContainer:addElement(Widget)
		Area.powerUps[Index] = Widget
		Area:registerEventHandler(CoD.PowerUps.ClientFieldNames[Index].clientFieldName, CoD.PowerUps.Update)
		Area:registerEventHandler(CoD.PowerUps.ClientFieldNames[Index].clientFieldName .. "_ug", CoD.PowerUps.UpgradeUpdate)
	end
	Area.activePowerUpCount = 0
	Area:registerEventHandler("@FIELD@", CoD.PowerUps.UpdateIconSet)
	Area:registerEventHandler("hud_update_refresh", CoD.PowerUps.UpdateVisibility)
	local Bits = {CoD.BIT_HUD_VISIBLE, CoD.BIT_IS_PLAYER_IN_AFTERLIFE, CoD.BIT_EMP_ACTIVE, CoD.BIT_UI_ACTIVE, CoD.BIT_SPECTATING_CLIENT, CoD.BIT_SCOREBOARD_OPEN, CoD.BIT_IN_VEHICLE, CoD.BIT_IN_GUIDED_MISSILE, CoD.BIT_IN_REMOTE_KILLSTREAK_STATIC, CoD.BIT_IS_SCOPED, CoD.BIT_IS_FLASH_BANGED, CoD.BIT_DEMO_CAMERA_MODE_MOVIECAM, CoD.BIT_DEMO_ALL_GAME_HUD_HIDDEN}
	for BitIndex = 1, #Bits, 1 do
		Area:registerEventHandler("hud_update_bit_" .. Bits[BitIndex], CoD.PowerUps.UpdateVisibility)
	end
	Area:registerEventHandler("powerups_update_position", CoD.PowerUps.UpdatePosition)
	Area.visible = true
	return Area
end

CoD.PowerUps.UpdateVisibility = function(Menu, ClientInstance)
	local Controller = ClientInstance.controller
	if UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_HUD_VISIBLE) == 1 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_IS_PLAYER_IN_AFTERLIFE) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_EMP_ACTIVE) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_DEMO_CAMERA_MODE_MOVIECAM) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_DEMO_ALL_GAME_HUD_HIDDEN) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_UI_ACTIVE) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_IN_KILLCAM) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_SCOREBOARD_OPEN) == 0 and (not CoD.IsShoutcaster(Controller) or CoD.ExeProfileVarBool(Controller, "shoutcaster_teamscore")) and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_IN_GUIDED_MISSILE) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_IN_REMOTE_KILLSTREAK_STATIC) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_IS_SCOPED) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_IN_VEHICLE) == 0 and UIExpression.IsVisibilityBitSet(Controller, CoD.BIT_IS_FLASH_BANGED) == 0 then
		if not Menu.visible then
			Menu:setAlpha(1)
			Menu.visible = true
		end
	elseif Menu.visible then
		Menu:setAlpha(0)
		Menu.visible = nil
	end
end

CoD.PowerUps.Update = function(Menu, ClientInstance)
	CoD.PowerUps.UpdateState(Menu, ClientInstance)
	CoD.PowerUps.UpdatePosition(Menu, ClientInstance)
end

CoD.PowerUps.UpdateState = function(Menu, ClientInstance)
	local Existing = CoD.PowerUps.GetExistingPowerUpIndex(Menu, ClientInstance.name)
	local Value = ClientInstance.newValue
	if Existing ~= nil then
		local Widget = Menu.powerUps[Existing]
		if Value == CoD.PowerUps.STATE_ON then
			Widget.powerUpId = ClientInstance.name
			Widget.powerUpIcon:setImage(CoD.PowerUps.GetMaterial(Menu, ClientInstance.controller, ClientInstance.name))
			Widget.powerUpIcon:setAlpha(1)
		elseif Value == CoD.PowerUps.STATE_OFF then
			Widget.powerUpIcon:beginAnimation("off_fade_out", CoD.PowerUps.FLASHING_STAGE_DURATION)
			Widget.powerUpIcon:setAlpha(0)
			Widget.upgradePowerUpIcon:beginAnimation("off_fade_out", CoD.PowerUps.FLASHING_STAGE_DURATION)
			Widget.upgradePowerUpIcon:setAlpha(0)
			Widget.powerUpId = nil
			Menu.activePowerUpCount = Menu.activePowerUpCount - 1
		elseif Value == CoD.PowerUps.STATE_FLASHING_OFF then
			Widget.powerUpIcon:beginAnimation("fade_out", CoD.PowerUps.FLASHING_STAGE_DURATION)
			Widget.powerUpIcon:setAlpha(0)
		elseif Value == CoD.PowerUps.STATE_FLASHING_ON then
			Widget.powerUpIcon:beginAnimation("fade_in", CoD.PowerUps.FLASHING_STAGE_DURATION)
			Widget.powerUpIcon:setAlpha(1)
		end
	elseif Value == CoD.PowerUps.STATE_ON or Value == CoD.PowerUps.STATE_FLASHING_ON then
		local Free = CoD.PowerUps.GetFirstAvailablePowerUpIndex(Menu)
		if Free ~= nil then
			local Widget = Menu.powerUps[Free]
			Widget.powerUpId = ClientInstance.name
			Widget.powerUpIcon:setImage(CoD.PowerUps.GetMaterial(Menu, ClientInstance.controller, ClientInstance.name))
			Widget.powerUpIcon:setAlpha(1)
			Widget.controller = ClientInstance.controller
			Menu.activePowerUpCount = Menu.activePowerUpCount + 1
		end
	end
end

CoD.PowerUps.UpgradeUpdate = function(Menu, ClientInstance)
	local Existing = CoD.PowerUps.GetExistingPowerUpIndex(Menu, string.sub(ClientInstance.name, 0, -4))
	if Existing == nil then
		return
	end
	local Icon = Menu.powerUps[Existing].upgradePowerUpIcon
	local Value = ClientInstance.newValue
	if Value == CoD.PowerUps.STATE_ON then
		Icon:setImage(CoD.PowerUps.GetUpgradeMaterial(Menu, ClientInstance.name))
		Icon:setAlpha(1)
		CoD.PowerUps.SetUpgradeColor(Icon, ClientInstance.name)
	elseif Value == CoD.PowerUps.STATE_OFF then
		Icon:beginAnimation("off_fade_out", CoD.PowerUps.FLASHING_STAGE_DURATION)
		Icon:setAlpha(0)
	elseif Value == CoD.PowerUps.STATE_FLASHING_OFF then
		Icon:beginAnimation("fade_out", CoD.PowerUps.FLASHING_STAGE_DURATION)
		Icon:setAlpha(0)
	elseif Value == CoD.PowerUps.STATE_FLASHING_ON then
		Icon:beginAnimation("fade_in", CoD.PowerUps.FLASHING_STAGE_DURATION)
		Icon:setAlpha(1)
	end
end

CoD.PowerUps.SetMaterial = function(Menu, ClientFieldName)
	local Set = CoD.PowerUps.IconSets[Menu.iconSet or 0]
	if Set and Set[ClientFieldName] then
		return Set[ClientFieldName]
	end
	return nil
end

CoD.PowerUps.GetMaterial = function(Menu, LocalClientIndex, ClientFieldName)
	for Index = 1, #CoD.PowerUps.ClientFieldNames, 1 do
		local Entry = CoD.PowerUps.ClientFieldNames[Index]
		if Entry.clientFieldName == ClientFieldName then
			if Entry.z_material and UIExpression.IsVisibilityBitSet(LocalClientIndex, CoD.BIT_IS_PLAYER_ZOMBIE) == 1 then
				return Entry.z_material
			end
			return CoD.PowerUps.SetMaterial(Menu, ClientFieldName) or Entry.material
		end
	end
	return nil
end

CoD.PowerUps.GetUpgradeMaterial = function(Menu, ClientFieldName)
	for Index = 1, #CoD.PowerUps.UpgradeClientFieldNames, 1 do
		local Entry = CoD.PowerUps.UpgradeClientFieldNames[Index]
		if Entry.clientFieldName == ClientFieldName then
			return CoD.PowerUps.SetMaterial(Menu, string.sub(ClientFieldName, 0, -4)) or Entry.material
		end
	end
	return nil
end

CoD.PowerUps.SetUpgradeColor = function(Icon, ClientFieldName)
	for Index = 1, #CoD.PowerUps.UpgradeClientFieldNames, 1 do
		local Entry = CoD.PowerUps.UpgradeClientFieldNames[Index]
		if Entry.clientFieldName == ClientFieldName and Entry.color then
			Icon:setRGB(Entry.color.r, Entry.color.g, Entry.color.b)
			break
		end
	end
end

-- codport: the set arrives once the host has picked; icons already up are redrawn with it.
CoD.PowerUps.UpdateIconSet = function(Menu, ClientInstance)
	Menu.iconSet = ClientInstance.newValue
	for Index = 1, #CoD.PowerUps.ClientFieldNames, 1 do
		local Widget = Menu.powerUps[Index]
		if Widget.powerUpId then
			Widget.powerUpIcon:setImage(CoD.PowerUps.GetMaterial(Menu, Widget.controller or ClientInstance.controller, Widget.powerUpId))
		end
	end
end

CoD.PowerUps.GetExistingPowerUpIndex = function(Menu, PowerUpId)
	for Index = 1, #CoD.PowerUps.ClientFieldNames, 1 do
		if Menu.powerUps[Index].powerUpId == PowerUpId then
			return Index
		end
	end
	return nil
end

CoD.PowerUps.GetFirstAvailablePowerUpIndex = function(Menu)
	for Index = 1, #CoD.PowerUps.ClientFieldNames, 1 do
		if not Menu.powerUps[Index].powerUpId then
			return Index
		end
	end
	return nil
end

CoD.PowerUps.PowerUpIcon_UpdatePosition = function(Menu, ClientInstance)
	if ClientInstance.interrupted ~= true then
		Menu:dispatchEventToParent({name = "powerups_update_position"})
	end
end

CoD.PowerUps.UpdatePosition = function(Menu, ClientInstance)
	local Previous = nil
	for Index = 1, #CoD.PowerUps.ClientFieldNames, 1 do
		local Widget = Menu.powerUps[Index]
		if Widget.powerUpId ~= nil then
			local Left = nil
			if not Previous then
				Left = -(CoD.PowerUps.IconSize * 0.5 * Menu.activePowerUpCount + CoD.PowerUps.Spacing * 0.5 * (Menu.activePowerUpCount - 1))
			else
				Left = Previous + CoD.PowerUps.IconSize + CoD.PowerUps.Spacing
			end
			Widget:beginAnimation("move", CoD.PowerUps.MOVING_DURATION)
			Widget:setLeftRight(false, false, Left, Left + CoD.PowerUps.IconSize)
			Previous = Left
		else
			Widget:setLeftRight(false, false, -(CoD.PowerUps.IconSize * 0.5), CoD.PowerUps.IconSize * 0.5)
		end
	end
end
"""
