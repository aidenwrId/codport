"""
A Borderlands-style cel shading mod for Black Ops II zombies, on any map: `mods/zm_celshade`.

Black Ops II's post-process filters (the client script API `map_material` / `set_filter_pass_material` /
`set_filter_pass_enabled` / `set_filter_pass_constant`, as `clientscripts/mp/_filter.csc` drives them) draw a
full-screen material over the finished frame, under the HUD. This mod ships one such material with its own
shader, reading the frame (code texture 10, the resolved scene) and the depth (code texture 18, float z:
zNear / depth), and a client script (`scripts/zm/*.csc`, which Plutonium runs on every zombies map) that
turns it on for each local player:

* ink: lines from the geometry itself, not from colour. The second difference of 1 / depth is zero across
  any flat surface however it is angled, so floors, walls and normal-mapped detail draw no lines; an
  object's silhouette (heavy, on the near object's side) and a crease between surfaces (thinner) do.
  Particles, glows, fire and water waves write no depth, so they make none. Lines thin with distance and
  fade out into the fog, internal creases first;
* light: the frame's brightness pulled toward bands (bright, medium, dark, very dark) with soft steps, the
  darkest regions made heavier, and fine texture detail emphasised as painted marks (darks more than lights);
* colour: separation (vibrance, strongest on dull colours) and a mild S-curve;
* anything near white (perk lights, fire, muzzle flashes, power-up glows) keeps its brightness and no ink.

Settings are dvars the script reads every half second: cel_enable (0/1), cel_outline, cel_toon, cel_color
(0 off, 1 default, 2 double) and cel_distance (how far lines reach, 1 default).
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

MOD_NAME = "zm_celshade"
MATERIAL = "codport_celshade"
TECHSET = "codport_celshade"
PIXEL_SHADER = "codport_shader_codport_celshade.hlsl"
SCRIPT = "scripts/zm/codport_celshade.csc"

#: The filter slot and material index the script uses: above the ones stock scripts take (filter 0, material
#: indices 0-4 and the ones `map_material_helper` hands out from 4 up, a few per map).
FILTER_ID = 3
MATERIAL_ID = 12

#: Code textures (Black Ops II's own ids): the resolved scene, as the frost and afterlife filters read it,
#: and float z. A technique reading float z says so in its flags or the engine never fills it.
CODE_SCENE = 10
CODE_FLOAT_Z = 18
TECHNIQUE_FLAGS = 0x2 | 0x40
#: scriptVector0 in PerObjectConsts: what `set_filter_pass_constant( filter, pass, 0..3, value )` sets.
SCRIPT_VECTOR0 = (1, 368, 16777385)

HLSL = """// codport: Borderlands-style cel shading as a Black Ops II post-process filter (codport/mods/celshade.py).

cbuffer CodportFrame : register(b0)
{
	float4 _codport_frame_pad[58];
	float4 zNear;
};

cbuffer CodportObject : register(b1)
{
	float4 _codport_object_pad[23];
	float4 scriptVector0;
};

Texture2D sceneTexture : register(t1);
SamplerState sceneSampler : register(s1);
Texture2D depthTexture : register(t2);
SamplerState depthSampler : register(s2);

struct PixelInput
{
	float4 color : TEXCOORD0;
	float2 uv : TEXCOORD1;
};

static const float3 LUMA = float3(0.299, 0.587, 0.114);

// 1 / depth, up to a constant: flat surfaces are linear in it across the screen.
float inverseDepth(float2 uv)
{
	return depthTexture.SampleLevel(depthSampler, uv, 0).x;
}

float3 scene(float2 uv)
{
	return sceneTexture.SampleLevel(sceneSampler, uv, 0).rgb;
}

float4 main( PixelInput IN ) : SV_Target
{
	float4 settings = scriptVector0;
	if (dot(abs(settings), float4(1, 1, 1, 1)) == 0.0)
		settings = float4(1, 1, 1, 1);
	float outlineAmount = settings.x;
	float toonAmount = settings.y;
	float colorAmount = settings.z;
	float reach = max(settings.w, 0.05);

	float nearPlane = (zNear.x > 0.01 && zNear.x < 64.0) ? zNear.x : 4.0;
	float width, height;
	sceneTexture.GetDimensions(width, height);
	float2 pixel = 1.0 / float2(width, height);
	float2 uv = IN.uv;

	float3 source = scene(uv);
	float3 c = source;
	float sourceLuma = dot(source, LUMA);

	// Painted detail: the frame against a small blur, darks weighted over lights.
	float3 blur = scene(uv + float2(pixel.x * 1.5, 0)) + scene(uv - float2(pixel.x * 1.5, 0))
	            + scene(uv + float2(0, pixel.y * 1.5)) + scene(uv - float2(0, pixel.y * 1.5));
	float3 detail = c - blur * 0.25;
	c = max(c + detail * (0.3 * colorAmount) + min(detail, 0.0) * (0.45 * colorAmount), 0.0);

	// Light in readable bands with soft steps; the darkest regions heavier.
	float luma = dot(c, LUMA);
	float steps = luma * 4.0;
	float banded = (floor(steps) + smoothstep(0.3, 0.7, frac(steps))) / 4.0;
	banded *= lerp(0.7, 1.0, smoothstep(0.04, 0.3, banded));
	float toned = lerp(luma, banded, saturate(0.55 * toonAmount));
	c *= toned / max(luma, 1.0e-4);

	// Colour separation: vibrance (dull colours most) and a mild S-curve below white.
	luma = dot(c, LUMA);
	float chroma = max(c.r, max(c.g, c.b)) - min(c.r, min(c.g, c.b));
	c = max(lerp(luma.xxx, c, 1.0 + 0.35 * colorAmount * (1.0 - saturate(chroma))), 0.0);
	float3 low = saturate(c);
	c = lerp(c, low * low * (3.0 - 2.0 * low) + (c - low), saturate(0.3 * colorAmount));

	// Ink from the geometry. Silhouettes: the second difference of 1 / depth (zero across any flat surface),
	// on the nearer side only. Creases: the bend between the surface either side, from positions rebuilt
	// out of the depth (the angle, so the same near and far), only where the depth runs on unbroken.
	float center = inverseDepth(uv);
	float ink = 0.0;
	if (center > 1.0e-7)
	{
		float depth = nearPlane / center;
		float heavy = 1.0 - smoothstep(150.0 * reach, 900.0 * reach, depth);
		// Lines keep their weight on screen at any resolution (1.5 to 3 pixels at 720p).
		float radius = lerp(1.5, 3.0, heavy) * max(height / 720.0, 1.0);
		float2 tanHalf = float2(0.62 * width / height, 0.62);
		float3 middle = float3((uv * 2.0 - 1.0) * tanHalf, 1.0) * depth;
		float silhouette = 0.0;
		float crease = 0.0;
		float2 directions[4] = { float2(1, 0), float2(0, 1), float2(0.7071, 0.7071), float2(0.7071, -0.7071) };
		[unroll]
		for (int i = 0; i < 4; i++)
		{
			float2 offset = directions[i] * pixel * radius;
			float a = inverseDepth(uv + offset);
			float b = inverseDepth(uv - offset);
			float curve = abs(a + b - 2.0 * center) / center;
			// Nearer than a neighbour: this pixel is the object's side of the edge.
			float nearer = saturate((center - min(a, b)) / center * 20.0);
			silhouette = max(silhouette, saturate(curve * 6.0 - 0.9) * nearer);
			float jump = max(abs(a - center), abs(b - center)) / center;
			if (a > 1.0e-7 && b > 1.0e-7)
			{
				float3 ahead = float3(((uv + offset) * 2.0 - 1.0) * tanHalf, 1.0) * (nearPlane / a);
				float3 behind = float3(((uv - offset) * 2.0 - 1.0) * tanHalf, 1.0) * (nearPlane / b);
				float bend = 1.0 - dot(normalize(ahead - middle), normalize(middle - behind));
				crease = max(crease, saturate((bend - 0.05) * 5.0) * (1.0 - smoothstep(0.06, 0.2, jump)));
			}
		}
		float fade = 1.0 - smoothstep(300.0 * reach, 2500.0 * reach, depth);
		float creaseFade = 1.0 - smoothstep(200.0 * reach, 1600.0 * reach, depth);
		ink = max(silhouette * fade, crease * 0.7 * creaseFade) * outlineAmount;
		// No line along the screen's own border, where the samples are clamped.
		float2 margin = pixel * (radius + 1.0);
		if (any(uv < margin) || any(uv > 1.0 - margin))
			ink = 0.0;
		// Lights, fire, glows and flashes stay bright.
		ink *= 1.0 - smoothstep(0.8, 1.3, sourceLuma);
	}
	c = lerp(c, c * 0.08, saturate(ink));
	return float4(c, 1.0);
}
"""

CSC = """// codport: Borderlands-style cel shading on any zombies map (codport/mods/celshade.py).
// Black Ops II's own post-process filters draw the shader over the frame, under the HUD.
// Settings (console): cel_enable 0/1, cel_outline, cel_toon, cel_color, cel_distance (1 = default).

main()
{
	// Made here with their defaults, so the console knows them (a dvar nothing has set does not exist).
	codport_celshade_register( "cel_enable", "1" );
	codport_celshade_register( "cel_outline", "1" );
	codport_celshade_register( "cel_toon", "1" );
	codport_celshade_register( "cel_color", "1" );
	codport_celshade_register( "cel_distance", "1" );
	codport_celshade_register( "cel_fog", "0" );
	level thread codport_celshade_watch();
}

init()
{
}

codport_celshade_wanted()
{
	if ( getdvar( "cel_enable" ) == "0" )
		return 0;
	return 1;
}
"""

#: The functions the mod and a ported map share.
CSC_COMMON = """
codport_celshade_register( name, value )
{
	if ( getdvar( name ) == "" )
		setdvar( name, value );
}

codport_celshade_setting( name, fallback )
{
	if ( getdvar( name ) == "" )
		return fallback;
	return getdvarfloat( name );
}

codport_celshade_watch()
{
	for ( ;; )
	{
		players = getlocalplayers();
		for ( i = 0; i < players.size; i++ )
		{
			if ( isdefined( players[i] ) )
				players[i] codport_celshade_apply();
		}
		wait 0.5;
	}
}

codport_celshade_apply()
{
	if ( !isdefined( self.codport_celshade ) )
	{
		self map_material( @MATERIAL_ID@, "@MATERIAL@" );
		self.codport_celshade = 1;
	}
	enabled = codport_celshade_wanted();
	self set_filter_pass_material( @FILTER_ID@, 0, @MATERIAL_ID@ );
	self set_filter_pass_constant( @FILTER_ID@, 0, 0, codport_celshade_setting( "cel_outline", 1 ) );
	self set_filter_pass_constant( @FILTER_ID@, 0, 1, codport_celshade_setting( "cel_toon", 1 ) );
	self set_filter_pass_constant( @FILTER_ID@, 0, 2, codport_celshade_setting( "cel_color", 1 ) );
	self set_filter_pass_constant( @FILTER_ID@, 0, 3, codport_celshade_setting( "cel_distance", 1 ) );
	self set_filter_pass_enabled( @FILTER_ID@, 0, enabled );
	codport_celshade_fog( enabled );
}

// Fog off while cel shading is on (asked for, 2026-09-30): r_fog ("Set to 0 to disable fog"), switched only
// when cel shading turns on or off so nothing else's fog is fought. cel_fog 1 keeps the fog.
codport_celshade_fog( enabled )
{
	keep = getdvar( "cel_fog" ) == "1";
	wanted = !enabled || keep;
	if ( isdefined( level.codport_celshade_fog ) && level.codport_celshade_fog == wanted )
		return;
	level.codport_celshade_fog = wanted;
	if ( wanted )
		setdvar( "r_fog", "1" );
	else
		setdvar( "r_fog", "0" );
}
"""


def client_script() -> str:
    return _fill(CSC + CSC_COMMON)


def bindings():
    from codport.shaders.translate import Binding

    buffer, offset, value = SCRIPT_VECTOR0
    return [
        Binding(4, 0, (1 << 8) | 1, 1, CODE_SCENE),
        Binding(4, 0, (2 << 8) | 2, 1, CODE_FLOAT_Z),
        Binding(5, buffer, offset, 16, value),
    ]


def material() -> dict:
    """Drawn opaque over the frame, as the ported frost filter is: the shader outputs the whole frame."""
    return {
        "$schema": "http://openassettools.dev/schema/material.v1.json",
        "_game": "t6", "_type": "material", "_version": 1,
        "cameraRegion": "none", "constants": [], "contents": 1, "gameFlags": [],
        "layeredSurfaceTypes": 536870912, "sortKey": 4, "stateFlags": 0, "surfaceFlags": 0,
        "surfaceTypeBits": 0, "textureAtlas": {"columns": 1, "rows": 1},
        "techniqueSet": TECHSET,
        "stateBits": [{
            "alphaTest": "disabled", "blendOpAlpha": "disabled", "blendOpRgb": "disabled",
            "colorWriteAlpha": True, "colorWriteRgb": True, "cullFace": "back", "depthTest": "disabled",
            "depthWrite": False, "dstBlendAlpha": "zero", "dstBlendRgb": "zero", "polygonOffset": "offset0",
            "polymodeLine": False, "srcBlendAlpha": "one", "srcBlendRgb": "one",
        }],
        "stateBitsEntry": [-1, -1, 0] + [-1] * 33,
        "textures": [],
    }


MOD_JSON = {
    "name": "Cel Shade (Borderlands style)",
    "author": "codport",
    "description": "Borderlands-style ink outlines, banded lighting and painted colour on every zombies map. "
                   "Console: cel_enable 0/1, cel_outline, cel_toon, cel_color, cel_distance. "
                   "Map porter project by aidenwrld",
    "version": "1.0",
}


@dataclass
class CelshadeBuild:
    ok: bool = False
    fastfile: Path | None = None
    output: Path | None = None
    messages: list[str] = field(default_factory=list)


def write_filter_assets(zone_raw: Path) -> None:
    """The filter's technique set, shaders and material into `zone_raw` (the mod's, or a ported map's)."""
    from codport.shaders import d3d
    from codport.shaders.techset import build_techset

    zone_raw = Path(zone_raw)
    compiled = d3d.compile_hlsl(HLSL, "main", "ps_4_0", name=f"{TECHSET}.hlsl")
    path = build_techset(TECHSET, PIXEL_SHADER, compiled, bindings(), zone_raw)
    techset = json.loads(path.read_text(encoding="utf-8"))
    for technique in techset["techniques"]:
        if technique:
            technique["flags"] = int(technique.get("flags") or 0) | TECHNIQUE_FLAGS
    path.write_text(json.dumps(techset, indent=2), encoding="utf-8")
    (zone_raw / "materials").mkdir(parents=True, exist_ok=True)
    (zone_raw / "materials" / f"{MATERIAL}.json").write_text(json.dumps(material(), indent=4), encoding="utf-8")


def write_sources(work_dir: Path) -> Path:
    """The mod's zone project: technique set, shaders, material and zone file. Returns zone_raw."""
    from codport.bo2.schema import AssetType
    from codport.bo2.zone_writer import ZoneFile

    work_dir = Path(work_dir)
    shutil.rmtree(work_dir, ignore_errors=True)
    zone_raw = work_dir / "zone_raw" / "mod"
    zone_source = work_dir / "zone_source"
    zone_source.mkdir(parents=True, exist_ok=True)
    write_filter_assets(zone_raw)

    zone = ZoneFile(zone_name="mod")
    zone.header_notes = ["Borderlands-style cel shading for Black Ops II zombies (codport/mods/celshade.py)."]
    zone.add(AssetType.TECHNIQUE_SET, TECHSET, comment="the cel shading filter's own technique set")
    zone.add(AssetType.MATERIAL, MATERIAL, comment="the cel shading filter, drawn by Black Ops II's filters")
    zone.write(zone_source)
    return zone_raw


#: A ported map's cel shading, turned on by the host's lobby setting (MAP SETTINGS -> CEL SHADING, the dvar
#: `LOBBY_DVAR`). The server reads the host's dvar and hands it to every player in the world field
#: `MAP_FIELD`; each client turns the filter on or off with it. The cel_* tuning dvars work as in the mod.
LOBBY_DVAR = "codport_celshade"
MAP_FIELD = "codport_celshade"

MAP_SERVER = """
// codport: cel shading from the host's lobby MAP SETTINGS (codport/mods/celshade.py).
codport_celshade_send()
{
	wait 0.05;
	enabled = 0;
	if ( getdvarint( "@LOBBY_DVAR@" ) == 1 )
		enabled = 1;
	level setclientfield( "@FIELD@", enabled );
}
"""

MAP_CLIENT = """
// codport: cel shading from the host's lobby MAP SETTINGS (codport/mods/celshade.py).
codport_celshade_field( localclientnum, oldval, newval, bnewent, binitialsnap, fieldname, bwastimejump )
{
	level.codport_celshade_on = newval;
	if ( isdefined( level.codport_celshade_started ) )
		return;
	level.codport_celshade_started = 1;
	codport_celshade_register( "cel_enable", "1" );
	codport_celshade_register( "cel_outline", "1" );
	codport_celshade_register( "cel_toon", "1" );
	codport_celshade_register( "cel_color", "1" );
	codport_celshade_register( "cel_distance", "1" );
	codport_celshade_register( "cel_fog", "0" );
	level thread codport_celshade_watch();
}

codport_celshade_wanted()
{
	if ( !isdefined( level.codport_celshade_on ) || !level.codport_celshade_on )
		return 0;
	if ( getdvar( "cel_enable" ) == "0" )
		return 0;
	return 1;
}
""" + CSC_COMMON


def _fill(text: str) -> str:
    return (text.replace("@MATERIAL_ID@", str(MATERIAL_ID)).replace("@FILTER_ID@", str(FILTER_ID))
            .replace("@MATERIAL@", MATERIAL).replace("@LOBBY_DVAR@", LOBBY_DVAR).replace("@FIELD@", MAP_FIELD))


def map_server_script() -> str:
    return _fill(MAP_SERVER)


def map_client_script() -> str:
    """The client half for a ported map: on only while the world field says so."""
    return _fill(MAP_CLIENT)


def build(toolchain, work_dir: Path, output: Path) -> CelshadeBuild:
    """Build the mod into `output` (a mods/<name> folder layout): mod.ff, the client script and mod.json."""
    from codport.bo2.linker import Bo2Linker

    result = CelshadeBuild()
    write_sources(work_dir)
    # codport's Linker fork: the stock release does not read a JSON technique set.
    link = Bo2Linker(toolchain, native_world=True).link(Path(work_dir), "mod",
                                                          load_zones=toolchain.bo2_load_zones("zm"))
    if not (link.ok and link.fastfile):
        result.messages.append("the mod's fastfile could not be linked")
        result.messages += [str(f) for f in link.findings][:20]
        return result
    output = Path(output)
    (output / "scripts" / "zm").mkdir(parents=True, exist_ok=True)
    shutil.copy2(link.fastfile, output / "mod.ff")
    (output / SCRIPT).write_text(client_script(), encoding="utf-8", newline="\n")
    (output / "mod.json").write_text(json.dumps(MOD_JSON, indent=4), encoding="utf-8")
    result.ok, result.fastfile, result.output = True, output / "mod.ff", output
    return result


def install(output: Path, mods_root: Path | None = None) -> tuple[bool, str]:
    """
    Copy a built mod folder into Plutonium's mods folder, file by file and in place: the running game holds the
    folder's log open, and moving the folder aside failed halfway and left the mod without its script.
    """
    import os
    import time

    root = mods_root or Path(os.environ.get("LOCALAPPDATA", "")) / "Plutonium" / "storage" / "t6" / "mods"
    target = Path(root) / MOD_NAME
    stamp = time.strftime("%Y%m%d-%H%M%S")
    output = Path(output)
    for source in sorted(p for p in output.rglob("*") if p.is_file()):
        dest = target / source.relative_to(output)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_file() and dest.read_bytes() == source.read_bytes():
            continue
        if dest.is_file():
            shutil.copy2(dest, dest.with_name(f"{dest.name}.bak-{stamp}"))
        try:
            shutil.copy2(source, dest)
        except PermissionError:
            return False, f"in use, close the game and install again: {dest}"
    return True, f"installed {target}"


def build_and_install(toolchain) -> str:
    """Build the mod in codport's cache and install it; what happened, as text."""
    from codport.bo2.db import default_cache_path

    work = default_cache_path().parent / "mods" / MOD_NAME
    out = work.parent / f"{MOD_NAME}_out"
    shutil.rmtree(out, ignore_errors=True)
    result = build(toolchain, work / "project", out)
    if not result.ok:
        return "\n".join(["build failed"] + result.messages)
    return install(out)[1]
