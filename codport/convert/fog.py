"""
Black Ops' volumetric fog, carried into the fog Black Ops II bakes into its world.

Black Ops sets a map's fog from the map's createart script, not from worldspawn::

    setVolFog(start_dist, half_dist, half_height, base_height, fog_r, fog_g, fog_b, fog_scale,
              sun_col_r, sun_col_g, sun_col_b, sun_dir_x, sun_dir_y, sun_dir_z,
              sun_start_ang, sun_stop_ang, time, max_fog_opacity);

Black Ops II keeps that eighteen-argument call and also bakes an initial fog into GfxWorld
(`sunParse.fog`). Every stock Black Ops II map surveyed (nuketown_2020, raid, hijacked,
dockside) ships it switched on, with HDR colours (1.3-11.9) and a sun-facing lobe whose opacity
equals the fog's own. The port shipped it off, because worldspawn -- the only thing the world
compiler read -- carries no fog for a Black Ops map.

The arguments map onto GfxWorldFog by name: baseDist = start_dist, halfDist, halfHeight,
baseHeight, fogColor = rgb * fog_scale, fogOpacity = max_fog_opacity, sunFogColor = sun rgb *
fog_scale, sunFogInner/Outer = the start/stop angles, sunFogPitch/Yaw = sun_dir as angles (stock
mp_nuketown_2020's lobe sits at pitch -37, yaw 221 -- its sun's own angles).
"""

from __future__ import annotations

import math
import re
from typing import Any, Mapping

VOLFOG_ARGUMENTS: tuple[str, ...] = (
    "start_dist", "half_dist", "half_height", "base_height",
    "fog_r", "fog_g", "fog_b", "fog_scale",
    "sun_col_r", "sun_col_g", "sun_col_b",
    "sun_dir_x", "sun_dir_y", "sun_dir_z",
    "sun_start_ang", "sun_stop_ang", "time", "max_fog_opacity",
)

_CALL = re.compile(r"\bsetvolfog\s*\(([^;]*)\)\s*;", re.IGNORECASE)
_NUMBER = r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_ASSIGN = re.compile(r"\b([A-Za-z_]\w*)\s*=\s*(" + _NUMBER + r")\s*;")
_LITERAL = re.compile(r"^" + _NUMBER + r"$")


def parse_volfog(source: str) -> dict[str, float] | None:
    """
    The arguments of the first `setVolFog` call, or None when there is none to read.

    Black Ops' art scripts assign each argument to a local first and pass the locals; a
    literal argument is accepted too. An argument that is neither -- a computed value -- makes
    the call unreadable, and nothing is guessed in its place.
    """
    match = _CALL.search(source)
    if match is None:
        return None
    assigned = {name: float(value) for name, value in _ASSIGN.findall(source[: match.start()])}
    arguments = [part.strip() for part in match.group(1).split(",")]
    if len(arguments) != len(VOLFOG_ARGUMENTS):
        return None
    values: dict[str, float] = {}
    for name, argument in zip(VOLFOG_ARGUMENTS, arguments):
        if _LITERAL.match(argument):
            values[name] = float(argument)
        elif argument in assigned:
            values[name] = assigned[argument]
        else:
            return None
    return values


def volfog_keys(fog: Mapping[str, float]) -> dict[str, str]:
    """The worldspawn keys GfxWorldLinker::loadSunData reads into the baked fog."""
    scale = fog["fog_scale"]

    def colour(r: float, g: float, b: float) -> str:
        return f"{r * scale:g} {g * scale:g} {b * scale:g}"

    x, y, z = fog["sun_dir_x"], fog["sun_dir_y"], fog["sun_dir_z"]
    length = math.sqrt(x * x + y * y + z * z) or 1.0
    pitch = -math.degrees(math.asin(max(-1.0, min(1.0, z / length))))
    yaw = math.degrees(math.atan2(y, x)) % 360.0
    opacity = fog["max_fog_opacity"]
    sun = (fog["sun_col_r"], fog["sun_col_g"], fog["sun_col_b"])
    if fog["sun_start_ang"] == fog["sun_stop_ang"]:
        # Black Ops draws no sun lobe when the angles meet (its slope saturates to 0 away from the
        # exact sun direction); the fog's own colour there makes any lobe Black Ops II draws vanish.
        sun = (fog["fog_r"], fog["fog_g"], fog["fog_b"])
    return {
        "fogcolor": colour(fog["fog_r"], fog["fog_g"], fog["fog_b"]),
        "fogopacity": f"{opacity:g}",
        "fognear": f"{fog['start_dist']:g}",
        "foghalfdist": f"{fog['half_dist']:g}",
        "foghalfheight": f"{fog['half_height']:g}",
        "fogbaseheight": f"{fog['base_height']:g}",
        "sunfogcolor": colour(*sun),
        "sunfogopacity": f"{opacity:g}",
        "sunfoginner": f"{fog['sun_start_ang']:g}",
        "sunfogouter": f"{fog['sun_stop_ang']:g}",
        "sunfogpitch": f"{pitch:g}",
        "sunfogyaw": f"{yaw:g}",
    }


def volfog_worldspawn_keys(scripts: Mapping[str, Any], map_name: str = "") -> dict[str, str]:
    """
    Fog keys from the map's own art script, or {} when it sets no readable fog.

    The map's `<map>_art` script is preferred, then any createart script, then any other script
    that calls `setVolFog`.
    """
    candidates: list[tuple[int, int, str, str]] = []
    for name, script in scripts.items():
        source = str(getattr(script, "source", "") or "")
        if "setvolfog" not in source.lower():
            continue
        path = str(name).replace(chr(92), "/").lower()
        stem = path.rsplit("/", 1)[-1]
        own = 0 if map_name and stem.startswith(f"{map_name.lower()}_art") else 1
        art = 0 if "createart" in path or stem.endswith("_art") or stem.endswith("_art.gsc") else 1
        candidates.append((own, art, path, source))
    for _own, _art, _path, source in sorted(candidates):
        fog = parse_volfog(source)
        if fog is not None:
            return volfog_keys(fog)
    return {}


# ---- Black Ops' fog as the game actually applies it --------------------------------------------

_CLIENT_CALL = re.compile(r"\bsetvolfogforclient\s*\(([^;]*)\)\s*;", re.IGNORECASE)
_FUNCTION = re.compile(r"^([A-Za-z_]\w*)\s*\(([^)]*)\)\s*$", re.MULTILINE)


def _strip_comments(source: str) -> str:
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    return re.sub(r"//[^\n]*", "", source)


def _functions(source: str) -> dict[str, str]:
    """Top-level function bodies by name (brace matched)."""
    out: dict[str, str] = {}
    for match in _FUNCTION.finditer(source):
        start = source.find("{", match.end())
        if start < 0 or source[match.end():start].strip():
            continue
        depth, i = 0, start
        while i < len(source):
            if source[i] == "{":
                depth += 1
            elif source[i] == "}":
                depth -= 1
                if depth == 0:
                    out.setdefault(match.group(1), source[start + 1:i])
                    break
            i += 1
    return out


def _is_called(source: str, name: str) -> bool:
    """Whether `name` is invoked anywhere outside its own definition (comments ignored)."""
    body = _strip_comments(source)
    calls = re.findall(r"(?<![\w\\])" + re.escape(name) + r"\s*\(", body)
    definitions = re.findall(r"^" + re.escape(name) + r"\s*\(", body, flags=re.M)
    return len(calls) > len(definitions)


def _parse_call(arguments: str, body_before: str) -> dict[str, float] | None:
    assigned = {name: float(value) for name, value in _ASSIGN.findall(body_before)}
    parts = [p.strip() for p in arguments.split(",")]
    if len(parts) != len(VOLFOG_ARGUMENTS):
        return None
    values: dict[str, float] = {}
    for name, argument in zip(VOLFOG_ARGUMENTS, parts):
        if _LITERAL.match(argument):
            values[name] = float(argument)
        elif argument in assigned:
            values[name] = assigned[argument]
        else:
            return None
    return values


def applied_fog(art_source: str, client_sources: Mapping[str, str]) -> tuple[dict[str, float] | None, str]:
    """
    The fog Black Ops actually shows outdoors, and where it came from.

    A createart `setVolFog` counts only when the function holding it runs: zombie_coast's
    `fog_settings()` is never called (its thread is commented out) and the map is fogged by its
    client scripts instead, whose trigger volumes call `setVolFogForClient` -- the exterior one
    for everywhere outside. Black Ops II has no `setVolFogForClient`, so the port had no fog.
    """
    art = _strip_comments(art_source)
    for name, body in _functions(art).items():
        match = _CALL.search(body)
        if match and _is_called(art_source, name):
            fog = _parse_call(match.group(1), body[:match.start()])
            if fog is not None:
                return fog, f"createart {name}()"

    found: list[tuple[int, str, dict[str, float]]] = []
    for path, source in client_sources.items():
        clean = _strip_comments(source)
        for name, body in _functions(clean).items():
            match = _CLIENT_CALL.search(body)
            if not match:
                continue
            # Drop the local client number.
            arguments = match.group(1).split(",", 1)[1] if "," in match.group(1) else ""
            fog = _parse_call(arguments, body[:match.start()])
            if fog is None:
                continue
            rank = 0 if "exterior" in name.lower() or "outside" in name.lower() else 1
            found.append((rank, f"{path} {name}()", fog))
    if found:
        rank, where, fog = sorted(found, key=lambda f: f[0])[0]
        return fog, where
    return None, ""
