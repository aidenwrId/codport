"""
Where a source game's scripts belong in Black Ops II's script tree.

Black Ops II keeps every map's scripts under `maps\\mp\\` and
`clientscripts\\mp\\`, zombies included. Unlinking `zm_nuked_patch.ff` shows
the whole set at those paths::

    maps/mp/zm_nuked.gsc                        clientscripts/mp/zm_nuked.csc
    maps/mp/zm_nuked_fx.gsc                     clientscripts/mp/zm_nuked_fx.csc
    maps/mp/createfx/zm_nuked_fx.gsc            clientscripts/mp/createfx/zm_nuked_fx.csc
    maps/mp/createart/zm_nuked_art.gsc
    maps/mp/animscripts/traverse/zm_jump_up_96.gsc

Black Ops keeps the zombie equivalents one directory higher -- `maps/<map>.gsc`,
`clientscripts/<map>.csc`, `animscripts/traverse/...` -- while its *multiplayer*
maps already use `maps\\mp\\`. So the move applies to some of a port's scripts
and not others, and copying the source layout verbatim puts a zombie map's
entry point at a path the engine never calls. The map still loads, with none of
the zombie framework running: no rounds, no spawners, and no
`maps/mp/_fxanim.gsc` on the server, which is what makes the client abort with
"Couldn't find animtree 'fxanim_props' on the server."

`aitype/`, `character/` and `xmodelalias/` do not move -- Black Ops II uses
those names unchanged, with the client half under `<dir>/clientscripts/` -- and
neither does `common_scripts/`.
"""

from __future__ import annotations

#: Black Ops / World at War -> Black Ops II.
#:
#: Longest matching prefix wins, and the two identity entries come first for
#: readability rather than precedence: they exist so that a path *already* in
#: Black Ops II's layout is recognised and left alone instead of being moved a
#: second time into `maps/mp/mp/`. A Black Ops multiplayer port relies on that
#: -- `maps/mp/mp_area51.gsc` is already correct.
TREYARCH_SCRIPT_PATH_RULES: tuple[tuple[str, str], ...] = (
    ("maps/mp/", "maps/mp/"),
    ("clientscripts/mp/", "clientscripts/mp/"),
    ("animscripts/", "maps/mp/animscripts/"),
    ("maps/", "maps/mp/"),
    ("clientscripts/", "clientscripts/mp/"),
)

PathRules = tuple[tuple[str, str], ...]


def remap_path(name: str, rules: PathRules) -> str:
    """
    Move one script path into the destination layout.

    Returns a forward-slash path. Anything no rule claims comes back unchanged,
    which is the right answer for `aitype/`, `character/` and `common_scripts/`.
    """
    path = name.replace("\\", "/").lstrip("/")
    if not rules:
        return path

    lowered = path.lower()
    matched = ""
    replacement = ""
    for prefix, target in rules:
        if len(prefix) > len(matched) and lowered.startswith(prefix):
            matched, replacement = prefix, target

    if not matched:
        return path
    return replacement + path[len(matched):]


def conventional_candidates(namespace: str) -> list[str]:
    """
    Where Black Ops II might keep the library this namespace names.

    Treyarch reorganised zombie mode twice on the way to Black Ops II: the
    libraries moved into `maps\\mp\\zombies\\` and `_zombiemode` in their names
    became `_zm`. Checked against the user's install, the convention holds
    exactly -- `maps/_zombiemode_spawner` is `maps/mp/zombies/_zm_spawner`,
    `maps/_zombiemode_magicbox` is `maps/mp/zombies/_zm_magicbox`, and
    `maps/_laststand` is `maps/mp/zombies/_zm_laststand`.

    It is a *guess generator*, not an answer. Several of these candidates are
    wrong -- `maps/_utility` matches both `maps/mp/_utility` (correct) and
    `maps/mp/zombies/_zm_utility` (a different library) -- so the caller must
    verify against the game and refuse when more than one survives. Returned
    forward-slashed and lowercase, best guess first.
    """
    path = namespace.replace("\\", "/").strip("/").lower()
    root, _, leaf = path.rpartition("/")
    if root == "maps":
        zombies, mp = "maps/mp/zombies", "maps/mp"
    elif root == "clientscripts":
        zombies, mp = "clientscripts/mp/zombies", "clientscripts/mp"
    else:
        return []

    out: list[str] = []
    if leaf.startswith("_zombiemode"):
        renamed = "_zm" + leaf[len("_zombiemode"):]
        out += [f"{zombies}/{renamed}", f"{mp}/{renamed}"]
    elif leaf.startswith("_"):
        out += [f"{zombies}/_zm{leaf}", f"{mp}/_zm{leaf}"]
    out += [f"{mp}/{leaf}", f"{zombies}/{leaf}"]

    seen: set[str] = set()
    return [c for c in out if not (c in seen or seen.add(c))]


def remap_namespace(namespace: str, rules: PathRules) -> str:
    """
    The same move for a `maps\\foo::bar` reference.

    GSC writes namespaces with backslashes, so the separator the source used is
    put back -- a rewritten path with forward slashes does not parse.
    """
    if not namespace:
        return namespace
    mapped = remap_path(namespace, rules)
    return mapped.replace("/", "\\") if "\\" in namespace else mapped
