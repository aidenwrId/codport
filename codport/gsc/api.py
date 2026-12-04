"""
Script API compatibility layer.

    Source API  ->  normalised operation  ->  BO2 implementation

Going through a normalised operation rather than mapping name-to-name is what
lets a new source game reuse all of this: a plugin declares which of its
builtins perform which operation, and the BO2 side already knows how to express
every operation it supports.

Three categories matter, and they are kept strictly apart:

    SHARED      the same builtin exists and behaves the same in BO2. Most of
                the Treyarch API is in here, which is why a Black Ops port is
                so much more tractable than a cross-family one.

    RENAMED     a known, checkable rename.

    ABSENT      no BO2 equivalent. These are FLAGGED, never guessed at. A
                translator that invents a plausible-looking replacement
                produces a script that compiles and then fails in-game, which
                is the worst possible outcome.

The ABSENT list below is deliberately conservative and every entry carries the
evidence for it. Several were established by testing in Black Ops II on
Plutonium rather than by reading documentation, and those are marked, because
"the function exists in Treyarch's shipped scripts" is NOT proof that it works
in a retail build -- code inside `/# ... #/` developer blocks never runs there.

Anything not listed is checked at translation time against the functions the
user's own Black Ops II install actually ships (see `Bo2Database`), which is a
far better authority than any table written in advance.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass


class Operation(enum.StrEnum):
    """What a builtin does, independent of what it is called."""

    ENTITY_QUERY = "entity_query"
    ENTITY_SPAWN = "entity_spawn"
    ENTITY_DELETE = "entity_delete"
    ENTITY_TRANSFORM = "entity_transform"
    ENTITY_MODEL = "entity_model"
    ENTITY_VISIBILITY = "entity_visibility"
    ENTITY_COLLISION = "entity_collision"

    PRECACHE = "precache"
    FX_PLAY = "fx_play"
    SOUND_PLAY = "sound_play"
    ANIM_PLAY = "anim_play"

    PLAYER_QUERY = "player_query"
    PLAYER_STATE = "player_state"
    PLAYER_INPUT = "player_input"
    PLAYER_WEAPON = "player_weapon"

    AI_SPAWN = "ai_spawn"
    AI_CONTROL = "ai_control"

    HUD_CREATE = "hud_create"
    HUD_MODIFY = "hud_modify"

    FLOW_THREAD = "flow_thread"
    FLOW_WAIT = "flow_wait"
    FLOW_NOTIFY = "flow_notify"

    MATH = "math"
    STRING = "string"
    ARRAY = "array"
    DEBUG = "debug"
    FILE_IO = "file_io"
    LEVEL_STATE = "level_state"
    UNKNOWN = "unknown"


class Availability(enum.StrEnum):
    SHARED = "shared"
    RENAMED = "renamed"
    ABSENT = "absent"
    DEVELOPER_ONLY = "developer_only"
    """Exists, but only inside `/# ... #/`. Unusable in a retail build."""
    UNVERIFIED = "unverified"
    """Not in any table; checked against the user's BO2 install instead."""


@dataclass(frozen=True, slots=True)
class ApiEntry:
    name: str
    operation: Operation
    availability: Availability
    bo2_name: str = ""
    note: str = ""
    evidence: str = ""
    """Where the claim comes from. Empty means "general Treyarch API knowledge"."""

    @property
    def usable(self) -> bool:
        return self.availability in (Availability.SHARED, Availability.RENAMED)

    @property
    def target(self) -> str:
        return self.bo2_name or self.name


def _entry(
    name: str,
    operation: Operation,
    availability: Availability = Availability.SHARED,
    bo2_name: str = "",
    note: str = "",
    evidence: str = "",
) -> tuple[str, ApiEntry]:
    return name.lower(), ApiEntry(name, operation, availability, bo2_name, note, evidence)


#: The core Treyarch/IW script API. Everything here is shared with Black Ops II
#: unless marked otherwise.
API: dict[str, ApiEntry] = dict(
    [
        # -- entities ---------------------------------------------------
        _entry("getent", Operation.ENTITY_QUERY),
        _entry("getentarray", Operation.ENTITY_QUERY),
        _entry("getentbynum", Operation.ENTITY_QUERY),
        _entry("spawn", Operation.ENTITY_SPAWN),
        _entry("spawnstruct", Operation.ENTITY_SPAWN),
        _entry("delete", Operation.ENTITY_DELETE),
        _entry("setorigin", Operation.ENTITY_TRANSFORM),
        _entry("getorigin", Operation.ENTITY_TRANSFORM),
        _entry("setangles", Operation.ENTITY_TRANSFORM),
        _entry("getangles", Operation.ENTITY_TRANSFORM),
        _entry("gettagorigin", Operation.ENTITY_TRANSFORM),
        _entry("linkto", Operation.ENTITY_TRANSFORM),
        _entry("unlink", Operation.ENTITY_TRANSFORM),
        _entry("setmodel", Operation.ENTITY_MODEL),
        _entry("hide", Operation.ENTITY_VISIBILITY),
        _entry("show", Operation.ENTITY_VISIBILITY),
        _entry("showtoplayer", Operation.ENTITY_VISIBILITY),
        _entry(
            "setcontents", Operation.ENTITY_COLLISION,
            note=(
                "Every use in shipped Black Ops II script turns solidity OFF. "
                "The value that turns it on for a spawned script_model is "
                "unproven, so a port that relies on making models solid should "
                "place invisible clip geometry instead."
            ),
        ),
        _entry("clonebrushmodeltoscriptmodel", Operation.ENTITY_SPAWN),
        # -- precache ---------------------------------------------------
        _entry("precachemodel", Operation.PRECACHE),
        _entry("precacheshader", Operation.PRECACHE),
        _entry("precachestring", Operation.PRECACHE),
        _entry("precacheitem", Operation.PRECACHE),
        _entry("precachevehicle", Operation.PRECACHE),
        _entry("precacherumble", Operation.PRECACHE),
        _entry("loadfx", Operation.PRECACHE),
        # -- fx / sound / anim ------------------------------------------
        _entry("playfx", Operation.FX_PLAY),
        _entry("playfxontag", Operation.FX_PLAY),
        _entry("playloopedfx", Operation.FX_PLAY),
        _entry("stopfx", Operation.FX_PLAY),
        _entry("stopfxontag", Operation.FX_PLAY),
        _entry("playsound", Operation.SOUND_PLAY),
        _entry("playloopsound", Operation.SOUND_PLAY),
        _entry("stoploopsound", Operation.SOUND_PLAY),
        _entry("playsoundatposition", Operation.SOUND_PLAY),
        _entry("playsoundtoplayer", Operation.SOUND_PLAY),
        _entry("setanim", Operation.ANIM_PLAY),
        _entry("animscripted", Operation.ANIM_PLAY),
        _entry("useanimtree", Operation.ANIM_PLAY),
        _entry("scriptmodelplayanim", Operation.ANIM_PLAY),
        # -- player -----------------------------------------------------
        _entry("getplayers", Operation.PLAYER_QUERY),
        _entry("isplayer", Operation.PLAYER_QUERY),
        _entry("isalive", Operation.PLAYER_QUERY),
        _entry("geteye", Operation.PLAYER_QUERY),
        _entry("getnormalizedmovement", Operation.PLAYER_INPUT),
        _entry("enableinvulnerability", Operation.PLAYER_STATE),
        _entry("disableinvulnerability", Operation.PLAYER_STATE),
        _entry("giveweapon", Operation.PLAYER_WEAPON),
        _entry("takeweapon", Operation.PLAYER_WEAPON),
        _entry("switchtoweapon", Operation.PLAYER_WEAPON),
        _entry("getcurrentweapon", Operation.PLAYER_WEAPON),
        _entry("attackbuttonpressed", Operation.PLAYER_INPUT),
        _entry("adsbuttonpressed", Operation.PLAYER_INPUT),
        _entry("meleebuttonpressed", Operation.PLAYER_INPUT),
        _entry("usebuttonpressed", Operation.PLAYER_INPUT),
        _entry("jumpbuttonpressed", Operation.PLAYER_INPUT),
        _entry("sprintbuttonpressed", Operation.PLAYER_INPUT),
        _entry("actionslotonebuttonpressed", Operation.PLAYER_INPUT),
        _entry(
            "buttonpressed", Operation.PLAYER_INPUT, Availability.ABSENT,
            note=(
                "Present in shipped Treyarch script but does NOT work on Black "
                "Ops II under Plutonium: named keys including F1, F2, the arrow "
                "keys and MOUSE1 all read as never pressed. Use the weapon-button "
                "methods (attackButtonPressed, adsButtonPressed, meleeButtonPressed, "
                "useButtonPressed, jumpButtonPressed, sprintButtonPressed) instead."
            ),
            evidence="tested in Black Ops II on Plutonium",
        ),
        # -- ai ---------------------------------------------------------
        _entry("spawnactor", Operation.AI_SPAWN),
        _entry("dropaitoground", Operation.AI_CONTROL),
        _entry("bullettrace", Operation.AI_CONTROL),
        _entry("bullettracepassed", Operation.AI_CONTROL),
        # -- hud --------------------------------------------------------
        _entry("newhudelem", Operation.HUD_CREATE),
        _entry("newclienthudelem", Operation.HUD_CREATE),
        _entry("newteamhudelem", Operation.HUD_CREATE),
        _entry("setshader", Operation.HUD_MODIFY),
        _entry("settext", Operation.HUD_MODIFY),
        _entry("setvalue", Operation.HUD_MODIFY),
        _entry("moveovertime", Operation.HUD_MODIFY),
        _entry("fadeovertime", Operation.HUD_MODIFY),
        _entry(
            "setoutline", Operation.HUD_MODIFY, Availability.ABSENT,
            note="No entity-outline API exists in Black Ops II script.",
            evidence="tested in Black Ops II on Plutonium",
        ),
        _entry(
            "hudoutlineenable", Operation.HUD_MODIFY, Availability.ABSENT,
            note="No entity-outline API exists in Black Ops II script.",
            evidence="tested in Black Ops II on Plutonium",
        ),
        _entry(
            "thermaldrawenable", Operation.HUD_MODIFY, Availability.ABSENT,
            note="Not present in Black Ops II script.",
            evidence="tested in Black Ops II on Plutonium",
        ),
        _entry(
            "worldpointtoscreenpoint", Operation.MATH, Availability.ABSENT,
            note=(
                "Absent in Black Ops II. It can be reimplemented in script from "
                "getEye(), anglesToForward/Right/Up and vectorDot."
            ),
            evidence="tested in Black Ops II on Plutonium",
        ),
        # -- flow -------------------------------------------------------
        _entry("waittill", Operation.FLOW_WAIT),
        _entry("waittillmatch", Operation.FLOW_WAIT),
        _entry("waittillframeend", Operation.FLOW_WAIT),
        _entry("notify", Operation.FLOW_NOTIFY),
        _entry("endon", Operation.FLOW_NOTIFY),
        # -- math / util ------------------------------------------------
        _entry("vectornormalize", Operation.MATH),
        _entry("vectordot", Operation.MATH),
        _entry("distance", Operation.MATH),
        _entry("distancesquared", Operation.MATH),
        _entry("anglestoforward", Operation.MATH),
        _entry("anglestoright", Operation.MATH),
        _entry("anglestoup", Operation.MATH),
        _entry("randomint", Operation.MATH),
        _entry("randomfloat", Operation.MATH),
        _entry("sin", Operation.MATH),
        _entry("cos", Operation.MATH),
        _entry(
            "tan", Operation.MATH, Availability.ABSENT,
            note="Black Ops II script has sin and cos but no tan; derive it.",
            evidence="tested in Black Ops II on Plutonium",
        ),
        _entry("isdefined", Operation.LEVEL_STATE),
        _entry("getdvar", Operation.LEVEL_STATE),
        _entry("setdvar", Operation.LEVEL_STATE),
        _entry(
            "setsaveddvar", Operation.LEVEL_STATE, Availability.RENAMED, bo2_name="setdvar",
            note=(
                "Black Ops' SetSavedDvar. Black Ops II's multiplayer and zombies script VM has no such "
                "builtin: no script in common_mp, patch_mp, common_zm, patch_zm or a stock zombies map "
                "calls it, and zombie_coast would stop at load on it."
            ),
            evidence="link check of every script zombie_coast loads, 2026-09-15",
        ),
        _entry(
            "check_point_in_active_zone", Operation.LEVEL_STATE, Availability.RENAMED,
            bo2_name="check_point_in_enabled_zone",
            note=(
                "Black Ops' zone manager test. Black Ops II names it check_point_in_enabled_zone, in "
                "maps/mp/zombies/_zm_utility (7 parameters; a call passing fewer is valid). zombie_coast "
                "v31 stopped at load on the old name in zombie_coast_ai_director."
            ),
            evidence="zombie_coast v31 in game, 2026-09-15; patch_zm _zm_utility exports",
        ),
        _entry(
            "realwait", Operation.FLOW_WAIT, Availability.RENAMED, bo2_name="waitrealtime",
            note=(
                "Black Ops' real-time wait. Black Ops II's is waitrealtime, which gsc-tool's T6 "
                "compiler turns into OP_RealWait; realwait compiles to a call nothing provides. "
                "Removing it instead cost zombie_coast's rain loop its only yield and froze the map."
            ),
            evidence="gsc-tool T6 compile and disassembly, 2026-09-17",
        ),
        _entry(
            "vector_scale", Operation.MATH, Availability.RENAMED, bo2_name="vectorscale",
            note=(
                "Black Ops' maps\\_utility::vector_scale( vec, scale ), each component times "
                "scale. Black Ops II provides the same operation as the builtin "
                "vectorscale( vec, scale ) (OP_VectorScale); vector_scale is not provided."
            ),
            evidence="gsc-tool T6 compile and disassembly, 2026-09-17",
        ),
        _entry("getdvarint", Operation.LEVEL_STATE),
        _entry("getdvarfloat", Operation.LEVEL_STATE),
        _entry("getarraykeys", Operation.ARRAY),
        _entry("getnextarraykey", Operation.ARRAY),
        _entry("tolower", Operation.STRING),
        _entry("strtok", Operation.STRING),
        # -- file io ----------------------------------------------------
        _entry(
            "openfile", Operation.FILE_IO, Availability.DEVELOPER_ONLY,
            note=(
                "Only usable inside a developer block, so reading files from "
                "disk is not reliable in a retail Black Ops II build."
            ),
            evidence="shipped Treyarch script uses it only inside /# ... #/",
        ),
        _entry(
            "freadln", Operation.FILE_IO, Availability.DEVELOPER_ONLY,
            evidence="shipped Treyarch script uses it only inside /# ... #/",
        ),
        _entry(
            "fgetarg", Operation.FILE_IO, Availability.DEVELOPER_ONLY,
            evidence="shipped Treyarch script uses it only inside /# ... #/",
        ),
        _entry(
            "closefile", Operation.FILE_IO, Availability.DEVELOPER_ONLY,
            evidence="shipped Treyarch script uses it only inside /# ... #/",
        ),
        # -- debug ------------------------------------------------------
        _entry("println", Operation.DEBUG),
        _entry("print", Operation.DEBUG),
        _entry("iprintln", Operation.DEBUG),
        _entry("iprintlnbold", Operation.DEBUG),
        _entry("assert", Operation.DEBUG),
        _entry("line", Operation.DEBUG, Availability.DEVELOPER_ONLY,
               note="Debug line drawing is developer-only."),
        _entry("print3d", Operation.DEBUG, Availability.DEVELOPER_ONLY,
               note="Debug 3D text is developer-only."),
    ]
)


def lookup(name: str) -> ApiEntry | None:
    return API.get(name.lower())


def classify(name: str) -> Operation:
    entry = lookup(name)
    return entry.operation if entry else Operation.UNKNOWN


def is_problematic(name: str) -> ApiEntry | None:
    """Return the entry only if calling this in BO2 is a known problem."""
    entry = lookup(name)
    if entry and entry.availability in (Availability.ABSENT, Availability.DEVELOPER_ONLY):
        return entry
    return None


def absent_builtins() -> list[ApiEntry]:
    return [e for e in API.values() if e.availability is Availability.ABSENT]


def developer_only_builtins() -> list[ApiEntry]:
    return [e for e in API.values() if e.availability is Availability.DEVELOPER_ONLY]


def operation_counts() -> dict[str, int]:
    out: dict[str, int] = {}
    for e in API.values():
        out[str(e.operation)] = out.get(str(e.operation), 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))
