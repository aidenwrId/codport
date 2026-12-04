"""
The call that starts the destination game's framework.

A map script does almost nothing by itself. It sets level variables, loads its
effects, and then hands over to the game's loader, which is what actually
builds the level: flags, structs, exploders, traversals, audio, music, and the
animtrees. Every engine has one, and each calls it something different.

Black Ops multiplayer and Black Ops II multiplayer happen to agree on the name
-- `maps\\_load::main()` becomes `maps\\mp\\_load::main()` under the ordinary
path rules -- so a multiplayer port gets this for free and nobody notices the
mechanism exists.

Zombies does not agree. Black Ops boots zombie mode through
`maps\\_zombiemode::main()`; Black Ops II split the same job across
`maps\\mp\\zombies\\_load::main()` and `maps\\mp\\zombies\\_zm::init()`. With no
mapping for it, `maps\\_zombiemode::main()` resolved against nothing and was
removed as unavailable, and the port loaded a map where the framework had never
started. The visible symptom was a client-side abort --

    Couldn't find animtree 'fxanim_props' on the server.

-- because `maps\\mp\\zombies\\_load::main()` is the only thing in the game that
threads `maps\\mp\\_fxanim::init()`, and the client's own `_fxanim.csc` always
loads and always expects the server to have that tree.

The client has its own loader and Black Ops II renamed that too:
`clientscripts\\_zombiemode::main()` became
`clientscripts\\mp\\zombies\\_zm::init()`. Missing it is not survivable either.
Black Ops II checks, when a client joins, that client and server registered the
same client fields; the server's shared zombies scripts register about forty and
a client that never ran its loader registers none, so the join ends in

    Server Disconnected - EXE_CLIENT_FIELD_MISMATCH

with the engine printing both tables to the console first. Measured on
zombie_coast: every server set populated, every client set `COUNT : 0`.

Nothing here is emitted unverified: every step is checked against the index
built from the user's own Black Ops II install before it is written, and a step
the install does not confirm is reported rather than guessed at.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class BootstrapStep:
    """One call to put in the ported script."""

    namespace: str
    name: str
    args: tuple[str, ...] = ()
    threaded: bool = False
    at_end: bool = False
    """
    Append to the end of the enclosing function instead of replacing in place.

    No Treyarch bootstrap uses this any more, and the zombies one must not.
    `_zm::init()` used to be appended here on the reading that zm_nuked.gsc
    configures the map before starting zombie mode. Black Ops maps already do:
    every `level.zombiemode_*` setting comes before `_zombiemode::main()`, and
    what follows that call -- the zone manager above all -- assumes zombie mode
    is running. Appended, `_zm::init()` ran after `manage_zones()` had built
    `level.zones`, and its `_zm_zonemgr::init()` reset `level.zones = []`. The
    manager then looped over twenty zone names with nothing behind them and
    zombie_coast froze the moment the player spawned: `potential infinite loop
    in script`, "Connection Interrupted" (measured 2026-09-17). zm_nuked.gsc
    itself calls `_zm::init()` before `manage_zones()`.
    """
    why: str = ""


@dataclass(frozen=True)
class Bootstrap:
    """What the source engine's loader call becomes."""

    source: str
    """Source namespace and function, `namespace::name`, lowercase."""
    steps: tuple[BootstrapStep, ...] = ()
    note: str = ""

    @property
    def namespace(self) -> str:
        return self.source.rsplit("::", 1)[0].replace("\\", "/")

    @property
    def name(self) -> str:
        return self.source.rsplit("::", 1)[-1]


#: Black Ops -> Black Ops II. Keyed by the gamemode the port is being built for,
#: because the two modes have genuinely different loaders.
#:
#: Multiplayer is listed even though the path rules already handle it: stating
#: it makes the requirement explicit, and the verification step then confirms
#: it rather than leaving a working case to coincidence.
TREYARCH_BOOTSTRAPS: dict[str, tuple[Bootstrap, ...]] = {
    "zm": (
        Bootstrap(
            source="maps/_zombiemode::main",
            steps=(
                BootstrapStep(
                    namespace="maps/mp/zombies/_load",
                    name="main",
                    why="builds the level: flags, structs, exploders, traversals, "
                        "audio, and the animtrees the client expects the server "
                        "to have",
                ),
                BootstrapStep(
                    namespace="maps/mp/gametypes_zm/_spawning",
                    name="level_use_unified_spawning",
                    args=("1",),
                    why="Black Ops II's stock zombie maps all select unified "
                        "spawning before starting zombie mode",
                ),
                BootstrapStep(
                    namespace="maps/mp/zombies/_zm",
                    name="init",
                    why="starts zombie mode itself -- rounds, spawners, powerups "
                        "and the player loadout; it resets level.zones, so it "
                        "must run before the zone manager does",
                ),
            ),
            note=(
                "Black Ops booted zombie mode with one call; Black Ops II splits "
                "it in three, run together where the Black Ops call was."
            ),
        ),
        Bootstrap(
            source="clientscripts/_zombiemode::main",
            steps=(
                BootstrapStep(
                    namespace="clientscripts/mp/zombies/_zm",
                    name="init",
                    why="registers the client half of every client field the "
                        "server registers, without which the client joins with "
                        "none and the server drops it",
                ),
            ),
            note=(
                "Zombie mode boots on the client too, and Black Ops II renamed "
                "that call as well."
            ),
        ),
    ),
    "mp": (
        Bootstrap(
            source="maps/_load::main",
            steps=(
                BootstrapStep(
                    namespace="maps/mp/_load",
                    name="main",
                    why="the multiplayer loader, same job and nearly the same name",
                ),
            ),
        ),
    ),
}


#: World at War's zombies client has no `_zombiemode` loader: a map's client `main()` calls the plain
#: `clientscripts\_load::main()`. Unmapped, Black Ops II's client zombies loader never ran and every
#: join ended in EXE_CLIENT_FIELD_MISMATCH (Five Nights, 2026-10-04). Black Ops II's client `_zm::init()`
#: does the loading itself, which is all zombie_coast's client calls.
WAW_CLIENT_BOOTSTRAPS: dict[str, tuple[Bootstrap, ...]] = {
    "zm": (
        Bootstrap(
            source="clientscripts/_load::main",
            steps=(
                BootstrapStep(
                    namespace="clientscripts/mp/zombies/_zm",
                    name="init",
                    why="World at War's client loader: Black Ops II's zombies client loader registers "
                        "the client fields the server does",
                ),
            ),
            note="World at War's zombies client starts with _load; Black Ops II's with _zm::init.",
        ),
    ),
}


@dataclass
class BootstrapResult:
    """What was substituted, and what could not be."""

    applied: list[str] = field(default_factory=list)
    unverified: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    """Bootstraps whose source call the script never made."""

    def to_dict(self) -> dict:
        return {
            "applied": self.applied,
            "unverified": self.unverified,
            "missing": self.missing,
        }
