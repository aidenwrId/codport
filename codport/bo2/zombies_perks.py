"""
Perk machines: which of a Black Ops map's machines Black Ops II can run, and with what.

Measured in Black Ops II's `_zm_perks.gsc` (patch_zm, decompiled):

* `init()` starts a machine's power-on thread only for perks whose
  `level.zombiemode_using_<perk>_perk` is set, and the trigger waits for that power-on.
  Black Ops ran Juggernog, Quick Revive, Speed Cola and Double Tap by default, so a Black
  Ops map sets flags only for its extra perks -- its four standard machines could never be
  bought (zombie_coast, 2026-09-18).
* The same flags decide which `toplayer` client fields `perks_register_clientfield()`
  registers, on the server *and* in `_zm_perks.csc` on the client. The two sides must set
  the same flags or the client is dropped with EXE_CLIENT_FIELD_MISMATCH.
* Every machine reads `level.machine_assets[key]` -- bottle weapon, off and on model --
  which `level.custom_vending_precaching` fills. A flag set without its assets is a script
  error the first time the machine is used, so a perk this port cannot equip is switched
  *off* on both sides rather than left half-working.

Black Ops II's own default precache already names Black Ops' machines for Juggernog, Quick
Revive, Speed Cola, Stamin-Up, Deadshot and Mule Kick; the port's precache uses the map's own
machine model as the off model and its `_on` twin where one ships, else the off model again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


@dataclass(frozen=True)
class PerkSpec:
    key: str
    """`level.machine_assets` key."""
    flag: str
    """`level.zombiemode_using_<flag>`."""
    bottle: str
    shader: str | None
    string: str
    fx_key: str | None
    fx: str | None


#: Black Ops vending trigger `script_noteworthy` -> Black Ops II perk, from stock
#: `default_vending_precaching()` and `perks_register_clientfield()`.
PERKS: dict[str, PerkSpec] = {
    "specialty_armorvest": PerkSpec(
        "juggernog", "juggernaut_perk", "zombie_perk_bottle_jugg", "specialty_juggernaut_zombies",
        "ZOMBIE_PERK_JUGGERNAUT", "jugger_light", "misc/fx_zombie_cola_jugg_on"),
    "specialty_quickrevive": PerkSpec(
        "revive", "revive_perk", "zombie_perk_bottle_revive", "specialty_quickrevive_zombies",
        "ZOMBIE_PERK_QUICKREVIVE", "revive_light", "misc/fx_zombie_cola_revive_on"),
    "specialty_fastreload": PerkSpec(
        "speedcola", "sleightofhand_perk", "zombie_perk_bottle_sleight", "specialty_fastreload_zombies",
        "ZOMBIE_PERK_FASTRELOAD", "sleight_light", "misc/fx_zombie_cola_on"),
    "specialty_rof": PerkSpec(
        "doubletap", "doubletap_perk", "zombie_perk_bottle_doubletap", "specialty_doubletap_zombies",
        "ZOMBIE_PERK_DOUBLETAP", "doubletap_light", "misc/fx_zombie_cola_dtap_on"),
    "specialty_longersprint": PerkSpec(
        "marathon", "marathon_perk", "zombie_perk_bottle_marathon", "specialty_marathon_zombies",
        "ZOMBIE_PERK_MARATHON", "marathon_light", "maps/zombie/fx_zmb_cola_staminup_on"),
    "specialty_deadshot": PerkSpec(
        "deadshot", "deadshot_perk", "zombie_perk_bottle_deadshot", "specialty_ads_zombies",
        "ZOMBIE_PERK_DEADSHOT", "deadshot_light", "misc/fx_zombie_cola_dtap_on"),
    "specialty_additionalprimaryweapon": PerkSpec(
        "additionalprimaryweapon", "additionalprimaryweapon_perk", "zombie_perk_bottle_additionalprimaryweapon",
        "specialty_additionalprimaryweapon_zombies", "ZOMBIE_PERK_ADDITIONALWEAPONPERK",
        "additionalprimaryweapon_light", "misc/fx_zombie_cola_arsenal_on"),
}

#: A light Black Ops II's zones may lack, and what stands in for it. Black Ops' own `_zombiemode_perks`
#: gives Stamin-Up its orange `fx_zmb_cola_staminup_on`; the port once took Speed Cola's green light
#: from Black Ops II's default precache (zombie_coast v129: "Stamin-Up light is green").
FX_FALLBACKS: dict[str, str] = {"maps/zombie/fx_zmb_cola_staminup_on": "misc/fx_zombie_cola_on"}
#: Quick Revive's solo flicker, Black Ops' own (`revive_light_flicker`).
REVIVE_FLICKER_FX = "maps/zombie/fx_zmb_cola_revive_flicker"

#: Every perk machine light (set after PACK_A_PUNCH below).
PERK_LIGHT_FX: frozenset[str] = frozenset()

PACK_A_PUNCH = PerkSpec(
    "packapunch", "pack_a_punch", "zombie_knuckle_crack", None,
    "ZOMBIE_PERK_PACKAPUNCH", "packapunch_fx", "maps/zombie/fx_zombie_packapunch")

PERK_LIGHT_FX = frozenset({s.fx for s in PERKS.values() if s.fx} | set(FX_FALLBACKS.values())
                          | {REVIVE_FLICKER_FX, PACK_A_PUNCH.fx or ""}) - {""}

@dataclass(frozen=True)
class CustomPerkSpec:
    """A perk Black Ops II runs only through a registered custom perk script (Origins')."""

    specialty: str
    flag: str
    bottle: str
    shader: str
    models: tuple[str, ...]
    """The machine models the script precaches by name; the map's own must match them."""
    scripts: tuple[str, ...]
    enable_server: str
    enable_client: str
    fx: tuple[str, ...] = ()
    rawfiles: tuple[str, ...] = ()


#: Black Ops perks Black Ops II's `_zm_perks` cannot run by flag alone. PhD Flopper is Origins'
#: `_zm_perk_divetonuke` (zm_tomb, decompiled 2026-09-24): it registers itself as a custom perk
#: from `enable_divetonuke_perk_for_level()`, called before `_zm::init()` on both sides as
#: zm_tomb does, and precaches Black Ops' own machine names -- `zombie_vending_nuke` and its
#: `_on` twin -- on a machine named `vending_divetonuke`, which is what a Black Ops map places.
PHD_FLOPPER = CustomPerkSpec(
    specialty="specialty_flakjacket",
    flag="divetonuke_perk",
    bottle="zombie_perk_bottle_nuke",
    shader="specialty_divetonuke_zombies",
    models=("zombie_vending_nuke", "zombie_vending_nuke_on"),
    scripts=("maps/mp/zombies/_zm_perk_divetonuke.gsc", "clientscripts/mp/zombies/_zm_perk_divetonuke.csc"),
    enable_server="maps\\mp\\zombies\\_zm_perk_divetonuke::enable_divetonuke_perk_for_level",
    enable_client="clientscripts\\mp\\zombies\\_zm_perk_divetonuke::enable_divetonuke_perk_for_level",
    fx=("maps/zombie/fx_zmb_phdflopper_exp", "misc/fx_zombie_cola_dtap_on"),
    rawfiles=("vision/zombie_cosmodrome_divetonuke.vision",),
)

CUSTOM_PERKS: dict[str, CustomPerkSpec] = {PHD_FLOPPER.specialty: PHD_FLOPPER}

#: The stock zone the perks zm_nuked lacks come from: Stamin-Up, Deadshot, Mule Kick and PhD
#: Flopper's bottles and icons, and PhD's perk script, are all in Origins.
PERK_DONOR_ZONE = "zm_tomb"


@dataclass
class MachinePlan:
    spec: PerkSpec
    off_model: str
    on_model: str
    shader: str | None
    fx: str | None
    triggers: int = 1
    flicker_fx: str | None = None


@dataclass
class PerkPlan:
    enabled: list[MachinePlan] = field(default_factory=list)
    custom: list[CustomPerkSpec] = field(default_factory=list)
    """Custom perk scripts to register before zombie mode starts."""
    disabled: dict[str, str] = field(default_factory=dict)
    """level flag -> why it is switched off."""
    assets: dict[str, set[str]] = field(default_factory=lambda: {
        "xmodel": set(), "material": set(), "fx": set(), "weapon": set(), "script": set(), "rawfile": set()})
    """Donor assets the zone must list for the enabled machines."""

    @property
    def flags_on(self) -> list[str]:
        return [m.spec.flag for m in self.enabled] + [c.flag for c in self.custom]


@dataclass
class DonorAssets:
    """What the zone can carry: its weapons, the map's own models and the donors' assets."""

    weapons: frozenset[str]
    map_models: frozenset[str] = frozenset()
    donor_models: frozenset[str] = frozenset()
    donor_materials: frozenset[str] = frozenset()
    donor_fx: frozenset[str] = frozenset()
    donor_weapons: frozenset[str] = frozenset()
    """Weapons a donor has that the zone does not list yet (perk bottles from a second donor)."""
    donor_roots: tuple[Path, ...] = ()

    @classmethod
    def from_donors(cls, weapons: Iterable[str], map_models: Iterable[str], donors: Iterable[Path]) -> "DonorAssets":
        models: set[str] = set()
        materials: set[str] = set()
        fx: set[str] = set()
        donor_weapons: set[str] = set()
        roots = tuple(Path(d) for d in donors)
        for donor in roots:
            models |= {p.stem for p in (donor / "xmodel").glob("*.json")}
            materials |= {p.stem for p in (donor / "materials").glob("*.json")}
            fx |= {p.name.replace("@", "/") for p in (donor / "fxpkg").iterdir()} if (donor / "fxpkg").is_dir() else set()
            if (donor / "weapons").is_dir():
                donor_weapons |= {p.name for p in (donor / "weapons").iterdir() if p.is_file()}
        return cls(frozenset(weapons), frozenset(map_models), frozenset(models), frozenset(materials),
                   frozenset(fx), frozenset(donor_weapons), roots)

    def has_model(self, name: str) -> bool:
        return name in self.map_models or name in self.donor_models

    def has_weapon(self, name: str) -> bool:
        return name in self.weapons or name in self.donor_weapons

    def has_file(self, rel: str) -> bool:
        return any((root / rel).is_file() for root in self.donor_roots)


def machines(entities: Iterable[Any]) -> list[tuple[str, str]]:
    """(specialty, machine model) for every vending trigger, in entity order."""
    by_name: dict[str, list[Any]] = {}
    ents = list(entities)
    for ent in ents:
        name = ent.keys.get("targetname", "")
        if name:
            by_name.setdefault(name, []).append(ent)
    out: list[tuple[str, str]] = []
    for ent in ents:
        tname = ent.keys.get("targetname", "")
        if tname not in ("zombie_vending", "zombie_vending_upgrade"):
            continue
        specialty = ent.keys.get("script_noteworthy", "")
        if tname == "zombie_vending_upgrade" or specialty == "specialty_weapupgrade":
            specialty = "specialty_weapupgrade"
        model = ""
        for target in by_name.get(ent.keys.get("target", ""), []):
            if target.keys.get("model", "") and not target.keys["model"].startswith("*"):
                model = target.keys["model"]
                break
        out.append((specialty, model))
    return out


def _custom_problem(spec: CustomPerkSpec, model: str, assets: DonorAssets) -> str:
    """Why a custom perk cannot be switched on, or "" when everything it needs ships."""
    if not assets.has_weapon(spec.bottle):
        return f"its bottle weapon {spec.bottle} is in no donor"
    if spec.shader not in assets.donor_materials:
        return f"its HUD icon {spec.shader} is in no donor"
    missing = [s for s in spec.scripts if not assets.has_file(s)]
    if missing:
        return f"its perk script {missing[0]} is in no donor"
    if model not in spec.models:
        return f"its machine is {model or '(none)'}, not the {spec.models[0]} its perk script precaches"
    absent = [m for m in spec.models if m not in assets.map_models]
    if absent:
        return f"its machine model {absent[0]} is not in this zone"
    return ""


def needs_perk_donor(entities: Iterable[Any], weapons: Iterable[str]) -> bool:
    """Whether the map has a machine whose bottle the first donor lacks, or a custom perk."""
    have = set(weapons)
    for specialty, _ in machines(entities):
        if specialty in CUSTOM_PERKS:
            return True
        spec = PERKS.get(specialty)
        if spec is not None and spec.bottle not in have:
            return True
    return False


def plan_perks(entities: Iterable[Any], assets: DonorAssets, map_flags: Iterable[str] = ()) -> PerkPlan:
    """
    Which perks to switch on, with which models, icons and lights.

    `map_flags` are the `zombiemode_using_*` flags the map's own script sets; one this plan
    cannot back with assets is switched off, with the reason.
    """
    plan = PerkPlan()
    seen: dict[str, MachinePlan] = {}
    for specialty, model in machines(entities):
        spec = PACK_A_PUNCH if specialty == "specialty_weapupgrade" else PERKS.get(specialty)
        if spec is None:
            custom = CUSTOM_PERKS.get(specialty)
            if custom is not None and custom not in plan.custom:
                why = _custom_problem(custom, model, assets)
                if why:
                    plan.disabled[custom.flag] = why
                else:
                    plan.custom.append(custom)
                    plan.disabled.pop(custom.flag, None)
                    if custom.bottle not in assets.weapons:
                        plan.assets["weapon"].add(custom.bottle)
                    plan.assets["material"].add(custom.shader)
                    plan.assets["fx"].update(f for f in custom.fx if f in assets.donor_fx)
                    plan.assets["script"].update(custom.scripts)
                    plan.assets["rawfile"].update(r for r in custom.rawfiles if assets.has_file(r))
            continue
        if spec.key in seen:
            seen[spec.key].triggers += 1
            continue
        if not assets.has_weapon(spec.bottle):
            plan.disabled[spec.flag] = f"its bottle weapon {spec.bottle} is not in this zone"
            continue
        if spec.bottle not in assets.weapons:
            plan.assets["weapon"].add(spec.bottle)
        if not model or not assets.has_model(model):
            plan.disabled[spec.flag] = f"its machine model {model or '(none)'} is not in this zone"
            continue
        on_model = f"{model}_on" if assets.has_model(f"{model}_on") else model
        shader = spec.shader if spec.shader and spec.shader in assets.donor_materials else None
        fx = next((f for f in (spec.fx, FX_FALLBACKS.get(spec.fx or "")) if f and f in assets.donor_fx), None)
        machine = MachinePlan(spec, model, on_model, shader, fx)
        seen[spec.key] = machine
        plan.enabled.append(machine)
        if on_model not in assets.map_models and on_model != model:
            plan.assets["xmodel"].add(on_model)
        if shader:
            plan.assets["material"].add(shader)
        if fx:
            plan.assets["fx"].add(fx)
        if spec.key == "revive" and REVIVE_FLICKER_FX in assets.donor_fx:
            plan.assets["fx"].add(REVIVE_FLICKER_FX)
            machine.flicker_fx = REVIVE_FLICKER_FX
    for flag in map_flags:
        name = flag.removeprefix("zombiemode_using_")
        if name not in plan.flags_on and name not in plan.disabled:
            plan.disabled[name] = "the map has no machine for it that this port can run"
    return plan
