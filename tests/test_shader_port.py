"""Black Ops 3D shaders carried to Black Ops II (codport.shaders.lit, hlsl3d, emulate)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

from codport.shaders import d3d
from codport.shaders.lit import T6_TECHNIQUES, port_pass, t5_candidates, t5_techniques
from codport.shaders.sm3 import ctab_defaults, parse_sm3, read_sm3
from codport.shaders.translate import r_hash

ROOT = Path(__file__).resolve().parents[1]
needs_compiler = pytest.mark.skipif(not d3d.available(), reason="no d3dcompiler")


def _harness():
    from codport.shaders import harness

    return harness


def test_technique_tables():
    names = t5_techniques()
    assert len(names) == 130 and names[0] == "depth prepass" and names[12] == "lit sun shadow"
    assert names[73] == "lit instanced" and names[129] == "impact mask"
    assert len(T6_TECHNIQUES) == 36
    assert t5_candidates(6) == [12]                        # lit sun shadow
    assert t5_candidates(9) == [13]                        # lit spot square -> lit spot
    assert t5_candidates(16)[:2] == [32, 11]               # lit sun dlight glight, else lit sun
    assert t5_candidates(22) == [34, 13]                   # lit spot round dlight glight -> lit spot dlight glight


def test_sm3_parse_outputs_and_branches():
    text = """
    vs_3_0
    dcl_position v0
    dcl_texcoord1_centroid v1
    dcl_position o0
    dcl_texcoord3 o1.xy
    if_ge v0.x, v1.y
      mov o1.xy, v1
    else
      mov o1.xy, -v1
    endif
    mov o0, v0
    """
    s = parse_sm3(text)
    assert s.outputs == {"o0": "position", "o1": "texcoord3"}
    assert s.inputs == {"v0": "position", "v1": "texcoord1"} and s.centroid == {"v1"}
    assert [i.op for i in s.instructions] == ["if_ge", "mov", "else", "mov", "endif", "mov"]
    assert s.instructions[0].sources == ["v0.x", "v1.y"]


VS = """
float4x4 viewProjectionMatrix : register(c0);
float4x4 worldMatrix : register(c4);
float4 baseLightingCoords : register(c8);
struct VIn { float4 pos : POSITION; float4 color : COLOR; float4 uv : TEXCOORD0; float4 n : NORMAL; float4 t : TEXCOORD2; };
struct VOut { float4 pos : POSITION; float4 color : COLOR; float4 uv : TEXCOORD0; float4 n : TEXCOORD1; float4 grid : TEXCOORD6; };
VOut main(VIn i)
{
    VOut o;
    float4 r0 = i.uv.zxzx * float4(1.0 / 1024, 1.0 / 1024, 1.0 / 32768, 1.0 / 32768) + i.uv.wywy * float4(0.25, 0.25, 1.0 / 128, 1.0 / 128);
    float4 r1 = frac(r0);
    r0.zw -= r1.zw;
    r0.xy = r1.zw - r1.xy / 32;
    r0 = r0 * float4(32, 32, -2, -2) + float4(-15, -15, 1, 1);
    o.uv = float4((r0.zw * r1.xy + r0.zw) * exp2(r0.xy), i.uv.zw);
    float3 n = (i.n.xyz * 0.00787401572 - 1) * (i.n.w * 0.00392156886 + 0.752941191);
    o.n = float4(mul(n, (float3x3)worldMatrix), sign(i.pos.w));
    float4 w = mul(float4(i.pos.xyz, 1), worldMatrix);
    o.pos = mul(w, viewProjectionMatrix);
    o.color = i.color;
    o.grid = baseLightingCoords;
    return o;
}
"""

PS = """
sampler2D colorMapSampler : register(s0);
sampler3D modelLightingSampler : register(s11);
samplerCUBE reflectionProbeSampler : register(s15);
float4 envMapParms;
float4 sunDiffuse;
float4 hdrControl0;
float4 materialTint = float4(0.25, 0.5, 0.75, 1);
struct PIn { float4 color : COLOR; float4 uv : TEXCOORD0; float4 n : TEXCOORD1; float4 grid : TEXCOORD6; };
float4 main(PIn i) : COLOR
{
    float4 c = tex2D(colorMapSampler, i.uv.xy) * i.color;
    float3 l = tex3D(modelLightingSampler, i.grid.xyz + i.n.xyz * 0.1).rgb;
    float3 r = texCUBE(reflectionProbeSampler, i.n.xyz).rgb;
    float3 lit = c.rgb * c.rgb * l * l * 32 * envMapParms.y + r * r * 8 * envMapParms.x + sunDiffuse.rgb * materialTint.rgb;
    if (i.n.w > 0)
        lit *= 0.5;
    return float4(sqrt(saturate(lit * hdrControl0.x)), 1);
}
"""

TEMPLATE_PASS = {
    "customSamplerFlags": 0, "materialType": 2, "precompiledIndex": 1,
    "vertexDecl": {"hasOptionalSource": False, "isLoaded": False, "streamCount": 5,
                   "routing": [{"dest": 0, "source": 0}, {"dest": 2, "source": 1}, {"dest": 5, "source": 2},
                               {"dest": 1, "source": 3}, {"dest": 7, "source": 4}] + [{"dest": 0, "source": 0}] * 11},
}


@needs_compiler
def test_ctab_defaults_read_from_bytecode():
    code = d3d.compile_hlsl(PS, "main", "ps_3_0", name="t.hlsl")
    defaults = ctab_defaults(code)
    assert defaults["materialTint"][:3] == pytest.approx((0.25, 0.5, 0.75))
    assert "envMapParms" not in defaults


@needs_compiler
def test_model_pass_ports_and_agrees_with_black_ops(tmp_path):
    (tmp_path / "shader_bin").mkdir()
    (tmp_path / "shader_bin" / "vs_test_vs.cso").write_bytes(d3d.compile_hlsl(VS, "main", "vs_3_0", name="v.hlsl"))
    (tmp_path / "shader_bin" / "ps_test_ps.cso").write_bytes(d3d.compile_hlsl(PS, "main", "ps_3_0", name="p.hlsl"))
    material = {"textures": [{"name": "colorMap", "image": "img_c", "semantic": "colorMap"}],
                "constants": [{"name": "envMapParms", "literal": [0.5, 1.0, 0.0, 0.0]}]}
    source_pass = {"vertexShader": "test_vs", "pixelShader": "test_ps"}
    ported = port_pass(tmp_path, source_pass, TEMPLATE_PASS, _harness().MaterialInputs(material))
    args = {(a["type"], a["buffer"], a["location"]): a["u"]["value"] for a in ported.json["args"]}
    assert args[(2, 0, 0)] == r_hash("colorMap")                 # colorMapSampler binds the material's colorMap
    assert args[(4, 0, (13 << 8) | 13)] == 3                      # the light grid, code texture 3 at t13
    assert args[(3, 3, 64)] == 16777285                           # baseLightingCoords = gridLightingCoordsAndVis
    assert ported.json["customSamplerFlags"] & 1                  # the probe is bound
    assert "materialTint" in ported.material_constants           # a constant only the shader defaults
    assert ported.json["perPrimArgCount"] >= 2 and ported.json["perObjArgCount"] == 1
    assert [a["type"] for a in ported.json["args"][:ported.json["perPrimArgCount"]]] == [3] * ported.json["perPrimArgCount"]
    # The capture comparer's key: each compiled shader -> the Black Ops shader and what its constants read.
    from codport.shaders.lit import gfxcap_hash

    pixel = ported.manifest[gfxcap_hash(ported.shaders[f"ps_{ported.json['pixelShader']['name']}.cso"])]
    assert pixel["stage"] == "ps" and pixel["source_name"] == "test_ps"
    assert pixel["source"] == gfxcap_hash((tmp_path / "shader_bin" / "ps_test_ps.cso").read_bytes())
    assert any(name == "envMapParms" for name, _ in pixel["constants"].values())

    result = _harness().check_pass(tmp_path, source_pass, TEMPLATE_PASS, material, n=128)
    assert result["ok"], result
    assert result["finite"] == 1.0


@needs_compiler
def test_half_uv_adapter_round_trips_black_ops_decode(tmp_path):
    """The vertex adapter re-encodes the texture coordinate exactly as Black Ops' decode reads it."""
    (tmp_path / "shader_bin").mkdir()
    (tmp_path / "shader_bin" / "vs_test_vs.cso").write_bytes(d3d.compile_hlsl(VS, "main", "vs_3_0", name="v.hlsl"))
    (tmp_path / "shader_bin" / "ps_test_ps.cso").write_bytes(d3d.compile_hlsl(PS, "main", "ps_3_0", name="p.hlsl"))
    h = _harness()
    material = {"textures": [{"name": "colorMap", "image": "i"}], "constants": [{"name": "envMapParms", "literal": [1, 1, 0, 0]}]}
    r = h.check_pass(tmp_path, {"vertexShader": "test_vs", "pixelShader": "test_ps"}, TEMPLATE_PASS, material, n=512)
    assert r["vs"]["texcoord"] == (0.0, pytest.approx(0.0, abs=1e-6))


def test_emulators_agree_on_a_branch():
    from codport.shaders.emulate import run_sm3, run_sm4

    sm3 = parse_sm3("""
    ps_3_0
    dcl_texcoord v0
    if_lt v0.x, v0.y
      mul r0, v0, v0
    else
      add r0, v0, v0
    endif
    mov oC0, r0
    """)
    x = np.random.default_rng(0).uniform(-1, 1, (32, 4)).astype(np.float32)
    a = run_sm3(sm3, 32, {}, {"v0": x}, lambda *args: None)["oC0"]
    sm4 = """
    ps_4_0
    lt r0.x, v0.x, v0.y
    if_nz r0.x
      mul r1.xyzw, v0.xyzw, v0.xyzw
    else
      add r1.xyzw, v0.xyzw, v0.xyzw
    endif
    mov o0.xyzw, r1.xyzw
    ret
    """
    b = run_sm4(sm4, 32, {}, {0: x}, lambda *args: None)[0]
    assert np.allclose(a, b)
    assert np.allclose(a, np.where((x[:, 0] < x[:, 1])[:, None], x * x, x + x))


@needs_compiler
def test_ported_techniques_carry_their_pass_count(tmp_path):
    """The linker sizes a technique's passes from passCount; without it, it overruns (v120 crashed 0xC0000409)."""
    from codport.shaders.lit import port_techset

    (tmp_path / "shader_bin").mkdir()
    (tmp_path / "techniquesets").mkdir()
    (tmp_path / "shader_bin" / "vs_test_vs.cso").write_bytes(d3d.compile_hlsl(VS, "main", "vs_3_0", name="v.hlsl"))
    (tmp_path / "shader_bin" / "ps_test_ps.cso").write_bytes(d3d.compile_hlsl(PS, "main", "ps_3_0", name="p.hlsl"))
    source = {"techniques": [None] * 130}
    source["techniques"][11] = {"name": "lit_sun", "flags": 128,
                                "passArray": [{"vertexShader": "test_vs", "pixelShader": "test_ps"}]}
    (tmp_path / "techniquesets" / "src.json").write_text(json.dumps(source))
    template = {"name": "stock", "techniques": [{} for _ in range(36)]}
    template["techniques"][5] = {"flags": 128, "name": "stock_lit_sun", "passArray": [dict(TEMPLATE_PASS)], "passCount": 1}
    material = {"textures": [{"name": "colorMap", "image": "i"}], "constants": [{"name": "envMapParms", "literal": [1, 1, 0, 0]}]}
    ported = port_techset(tmp_path, "src", template, material)
    assert ported.state_map == {5: 11}
    tech = ported.json["techniques"][5]
    assert tech["passCount"] == len(tech["passArray"]) == 1


UNLIT_VS = """
float4x4 viewProjectionMatrix : register(c0);
float4x4 worldMatrix : register(c4);
struct VIn { float4 pos : POSITION; float4 color : COLOR; float4 uv : TEXCOORD0; };
struct VOut { float4 pos : POSITION; float4 color : COLOR; float4 uv : TEXCOORD0; };
VOut main(VIn i) { VOut o; o.pos = mul(mul(float4(i.pos.xyz, 1), worldMatrix), viewProjectionMatrix); o.color = i.color; o.uv = i.uv; return o; }
"""
UNLIT_PS = """
sampler2D colorMapSampler : register(s0);
struct PIn { float4 color : COLOR; float4 uv : TEXCOORD0; };
float4 main(PIn i) : COLOR { return tex2D(colorMapSampler, i.uv.xy) * i.color; }
"""
UNLIT_TEMPLATE = {"customSamplerFlags": 0, "materialType": 2, "precompiledIndex": 3,
                  "vertexDecl": {"streamCount": 3, "routing": [{"dest": 0, "source": 0}, {"dest": 2, "source": 1},
                                                               {"dest": 5, "source": 2}] + [{"dest": 0, "source": 0}] * 13}}


@needs_compiler
def test_vertex_signature_holds_only_what_the_declaration_carries(tmp_path):
    """An unlit model's declaration has no normal or tangent: a signature naming them fails the input layout."""
    from codport.shaders.translate import TranslateError

    (tmp_path / "shader_bin").mkdir()
    (tmp_path / "shader_bin" / "vs_u.cso").write_bytes(d3d.compile_hlsl(UNLIT_VS, "main", "vs_3_0", name="u.hlsl"))
    (tmp_path / "shader_bin" / "ps_u.cso").write_bytes(d3d.compile_hlsl(UNLIT_PS, "main", "ps_3_0", name="u.hlsl"))
    (tmp_path / "shader_bin" / "vs_lit.cso").write_bytes(d3d.compile_hlsl(VS, "main", "vs_3_0", name="v.hlsl"))
    (tmp_path / "shader_bin" / "ps_lit.cso").write_bytes(d3d.compile_hlsl(PS, "main", "ps_3_0", name="p.hlsl"))
    material = _harness().MaterialInputs({"textures": [{"name": "colorMap", "image": "i"}],
                                          "constants": [{"name": "envMapParms", "literal": [1, 1, 0, 0]}]})
    ported = port_pass(tmp_path, {"vertexShader": "u", "pixelShader": "u"}, UNLIT_TEMPLATE, material)
    sig = d3d.disassemble(ported.shaders[f"vs_{ported.json['vertexShader']['name']}.cso"])
    sig = sig[sig.find("// Input signature"):sig.find("// Output signature")]
    assert "NORMAL" not in sig and "TEXCOORD                 2" not in sig
    assert ported.json["vertexDecl"]["streamCount"] == 3
    # A shader reading the normal over a set that routes none gets its own declaration with the normal:
    # model geometry carries it.
    lit = port_pass(tmp_path, {"vertexShader": "lit", "pixelShader": "lit"}, UNLIT_TEMPLATE, material)
    routed = {r["source"] for r in lit.json["vertexDecl"]["routing"][:lit.json["vertexDecl"]["streamCount"]]}
    assert routed == {0, 1, 2, 3}
    # ... but never a stream the geometry lacks (a lightmap coordinate on a model).
    from codport.shaders.lit import pass_declaration

    with pytest.raises(TranslateError):
        pass_declaration(UNLIT_TEMPLATE, ["position", "lmap"], frozenset({0, 1, 2, 3, 4}))


def test_kept_stock_techniques_get_their_table_entries():
    """A kept stock technique binding normalMap on a material without one gets the engine's identity map."""
    from codport.convert.shader_port import ShaderPorter, _entry_hash

    techset = {"techniques": [{"passArray": [{"args": [
        {"type": 2, "buffer": 0, "location": 0, "size": 1, "u": {"value": r_hash("normalMap")}},
        {"type": 2, "buffer": 0, "location": 257, "size": 1, "u": {"value": r_hash("colorMap")}},
        {"type": 6, "buffer": 1, "location": 672, "size": 12, "u": {"value": r_hash("occlusionAmount")}}]}]}]}
    payload = {"textures": [{"name": "colorMap", "image": "stock_c"}],
               "constants": [{"name": "occlusionAmount", "literal": [1, 1, 1, 0]}]}
    textures = [{"name": "colorMap", "image": "bo1_c"}]
    constants: list = []
    ShaderPorter._fill_kept_tables(techset, payload, textures, constants)
    by_hash = {_entry_hash(t): t for t in textures}
    assert by_hash[r_hash("colorMap")]["image"] == "bo1_c"          # the port's own entry is kept
    assert by_hash[r_hash("normalMap")]["image"] == "$identitynormalmap"
    assert constants == [{"name": "occlusionAmount", "literal": [1, 1, 1, 0]}]


@needs_compiler
def test_alpha_test_is_compiled_into_the_pixel_shader(tmp_path):
    """Black Ops II alpha-tests in its shaders (discard when alpha < 128/255); a port does the material's own."""
    (tmp_path / "shader_bin").mkdir()
    (tmp_path / "shader_bin" / "vs_u.cso").write_bytes(d3d.compile_hlsl(UNLIT_VS, "main", "vs_3_0", name="u.hlsl"))
    (tmp_path / "shader_bin" / "ps_u.cso").write_bytes(d3d.compile_hlsl(UNLIT_PS, "main", "ps_3_0", name="u.hlsl"))
    material = _harness().MaterialInputs({"textures": [{"name": "colorMap", "image": "i"}]})
    for mode, threshold in (("ge128", "0x3f008081"), ("gt0", None), ("ge255", "0x3f800000")):
        ported = port_pass(tmp_path, {"vertexShader": "u", "pixelShader": "u"}, UNLIT_TEMPLATE, material, mode)
        text = d3d.disassemble(ported.shaders[f"ps_{ported.json['pixelShader']['name']}.cso"], d3d.HEX_LITERALS)
        assert "discard" in text, mode
        if threshold:
            assert threshold in text, (mode, text)
    plain = port_pass(tmp_path, {"vertexShader": "u", "pixelShader": "u"}, UNLIT_TEMPLATE, material, "disabled")
    assert "discard" not in d3d.disassemble(plain.shaders[f"ps_{plain.json['pixelShader']['name']}.cso"])


def test_packed_lightmap_keeps_black_ops_bytes_and_fits_the_image_buffer():
    from codport.convert.lightmap_t5 import pack_bo1_lightmaps, rgba8_iwi

    page = 4
    rng = np.random.default_rng(3)
    sec = rng.integers(0, 65536, (2 * page, page)).astype(np.uint16)
    secb = rng.integers(0, 2 ** 32, (page, page), dtype=np.uint64).astype(np.uint32)
    prim = rng.integers(0, 256, (2 * page, 2 * page)).astype(np.uint8)
    a = pack_bo1_lightmaps(sec, secb, prim)
    assert a.shape == (3 * page, page, 4)
    assert int(a[1, 2, 0]) | int(a[1, 2, 1]) << 8 == sec[1, 2]                   # page 0: secondary page 0
    assert int(a[1, 2, 2]) | int(a[1, 2, 3]) << 8 == sec[page + 1, 2]            # ... and page 1
    assert int(a[page + 3, 1, 2]) | int(a[page + 3, 1, 3]) << 8 == secb[3, 1] >> 16
    assert a[2 * page + 1, 2, 3] == prim[3, 5]                                   # primary (2x+1, 2y+1)
    # zombie_coast's 1024 page: 12 MB, under Black Ops II's 16 MB image load buffer.
    assert 3 * 1024 * 1024 * 4 + 64 < 16 * 2 ** 20
    assert len(rgba8_iwi(a)) == 64 + a.size


def test_water_waves_come_from_the_maps_own_dvars(tmp_path):
    """Black Ops' water reads its Gerstner waves as postFxControl0-6 (from r_waterWave*), not post effects."""
    import math

    from codport.convert.shader_port import read_water_waves
    from codport.shaders.lit import PassBinder

    (tmp_path / "maps").mkdir()
    (tmp_path / "maps" / "m.gsc").write_text('SetDvar( "r_waterWaveAngle", "0 45 90 180" );\n'
                                             'SetDvar( "r_waterWaveWavelength", "350 150 450 650" );\n'
                                             'SetDvar( "r_waterWaveAmplitude", "6 4 8 2" );\n')
    waves = read_water_waves(tmp_path)
    assert waves["r_waterWaveAmplitude"] == (6.0, 4.0, 8.0, 2.0)
    binder = PassBinder(_harness().MaterialInputs({}), water_waves=waves)
    v = binder.water_values(2.0)
    k = 2 * math.pi / 350.0
    assert v["postFxControl0"] == pytest.approx([k, 0.0, 1.0, 0.0])
    assert v["postFxControl4"][0] == pytest.approx(math.sqrt(386.22 * k) * 2.0)
    assert v["postFxControl5"] == [6.0, 4.0, 8.0, 2.0]
    c = binder.constant("postFxControl4", 1)
    assert c.buffer is None and "wwww" in c.expr                               # runs with gameTime


def test_a_set_black_ops_draws_no_prepass_for_gets_none(tmp_path):
    """Black Ops II's stock prepass lays a moving surface's bind pose down first: the tarps' black frozen copies (v129)."""
    from codport.shaders.lit import port_techset

    (tmp_path / "shader_bin").mkdir()
    (tmp_path / "techniquesets").mkdir()
    (tmp_path / "shader_bin" / "vs_test_vs.cso").write_bytes(d3d.compile_hlsl(VS, "main", "vs_3_0", name="v.hlsl"))
    (tmp_path / "shader_bin" / "ps_test_ps.cso").write_bytes(d3d.compile_hlsl(PS, "main", "ps_3_0", name="p.hlsl"))
    source = {"techniques": [None] * 130}
    source["techniques"][11] = {"name": "lit_sun", "flags": 128,
                                "passArray": [{"vertexShader": "test_vs", "pixelShader": "test_ps"}]}
    (tmp_path / "techniquesets" / "src.json").write_text(json.dumps(source))
    template = {"name": "stock", "techniques": [{} for _ in range(36)]}
    template["techniques"][0] = {"flags": 128, "name": "stock_prepass", "passArray": [dict(TEMPLATE_PASS)], "passCount": 1}
    template["techniques"][5] = {"flags": 128, "name": "stock_lit_sun", "passArray": [dict(TEMPLATE_PASS)], "passCount": 1}
    material = {"textures": [{"name": "colorMap", "image": "i"}], "constants": [{"name": "envMapParms", "literal": [1, 1, 0, 0]}]}
    ported = port_techset(tmp_path, "src", template, material)
    assert ported.json["techniques"][0] == {}
    assert "left out" in ported.kept[0]


def test_ported_materials_read_black_ops_own_packed_specular(tmp_path):
    """The converter greys packed specular maps for Black Ops II's shaders; a port reads the source (v129's black gold)."""
    from codport.convert.shader_port import BO1_SOURCE_SUFFIX, ShaderPorter

    workspace = tmp_path / "ws"
    extracted = workspace / "extracted"
    (extracted / "images").mkdir(parents=True)
    (workspace / "converted" / "textures").mkdir(parents=True)
    zone_raw = tmp_path / "zone"
    (zone_raw / "images").mkdir(parents=True)
    name = "~x_s-r&$white-r&$black-~1"
    (workspace / "converted" / "textures" / f"{name}.neutral.dds").write_bytes(b"x")
    from PIL import Image

    Image.new("RGBA", (8, 8), (30, 255, 0, 160)).save(extracted / "images" / f"{name}.dds", format="DDS")
    porter = ShaderPorter(extracted, zone_raw, [], check=False)
    assert porter._source_bytes(name) == name + BO1_SOURCE_SUFFIX
    assert (zone_raw / "images" / f"{name}{BO1_SOURCE_SUFFIX}.iwi").read_bytes()[:3] == b"IWi"
    assert porter._source_bytes("plain_c") == "plain_c"


def test_last_lod_reaches_black_ops_distance_at_a_wide_view(tmp_path):
    """Black Ops II culls at distance * 2.1186 * tanHalfFovY: at 120 degrees props vanished early (v129)."""
    from codport.bo2.native_world import FOV_LOD_COMPENSATION, extend_model_draw_distance

    (tmp_path / "zone" / "xmodel").mkdir(parents=True)
    (tmp_path / "src" / "xmodel").mkdir(parents=True)
    lods = {"lods": [{"distance": 300.0}, {"distance": 2000.0}]}
    (tmp_path / "zone" / "xmodel" / "lever.json").write_text(json.dumps(lods))
    (tmp_path / "src" / "xmodel" / "lever.json").write_text(json.dumps(lods))
    assert extend_model_draw_distance(tmp_path / "zone", {}, tmp_path / "src") == 1
    far = json.loads((tmp_path / "zone" / "xmodel" / "lever.json").read_text())["lods"][-1]["distance"]
    assert far == pytest.approx(2000.0 * FOV_LOD_COMPENSATION, abs=0.1)
    assert FOV_LOD_COMPENSATION > 2.7
    # A rerun does not stretch it again.
    assert extend_model_draw_distance(tmp_path / "zone", {}, tmp_path / "src") == 0


def test_audit_blocks_ported_materials_that_draw_black(tmp_path):
    from codport.validate.output_audit import check_ported_materials

    zone_raw = tmp_path / "ws" / "bo2" / "zone_raw" / "map"
    (zone_raw / "materials" / "mc").mkdir(parents=True)
    (zone_raw / "techniquesets").mkdir()
    (tmp_path / "ws" / "converted" / "textures").mkdir(parents=True)
    (tmp_path / "ws" / "converted" / "textures" / "~pack.neutral.dds").write_bytes(b"x")
    ported = {"name": "codport_technique_4_lit"}
    (zone_raw / "techniquesets" / "codport_a.json").write_text(json.dumps({"techniques": [{"name": "stock_prepass"}, {}, {}, {}, ported]}))
    (zone_raw / "techniquesets" / "codport_b.json").write_text(json.dumps({"techniques": [{}, {}, {}, {}, ported]}))
    (zone_raw / "materials" / "mc" / "tarp.json").write_text(json.dumps({"techniqueSet": "codport_a", "textures": []}))
    (zone_raw / "materials" / "mc" / "gold.json").write_text(json.dumps({"techniqueSet": "codport_b", "textures": [{"image": "~pack"}]}))
    (zone_raw / "materials" / "mc" / "fine.json").write_text(json.dumps({"techniqueSet": "codport_b", "textures": [{"image": "~pack_bo1src"}]}))
    r = check_ported_materials(zone_raw)
    assert r["stock_prepass"] == ["mc/tarp"]
    assert r["rewritten_images"] == ["mc/gold: ~pack"]
    assert not r["ok"]


def test_a_frame_reader_asks_black_ops_ii_to_copy_the_frame():
    """R_SetupNeedResolve copies the frame only for gameFlags 0x400/0x800; v129's sea read a stale copy."""
    from codport.convert.shader_port import with_resolve_flag

    assert with_resolve_flag(["2", "4", "10", "200"], "litTrans") == ["2", "4", "10", "200", "400"]
    assert with_resolve_flag(["100"], "emissiveTrans") == ["100", "800"]
    assert with_resolve_flag(["2", "400"], "litTrans") == ["2", "400"]


def test_channels_a_shader_reads_from_a_texture():
    """v131: a pack read by channel keeps Black Ops' bytes; one read as an rgb colour reflected pure green."""
    from codport.convert.shader_port import components_read

    as_colour = """ps_4_0
dcl_temps 9
sample r7.xyzw, v2.xyxx, t2.xyzw, s2
mul r3.w, r7.w, l(0.797885)
mul r8.xzw, r7.xxyz, r7.xxyz
ret"""
    by_channel = """ps_4_0
sample r3.xyzw, v2.xyxx, t2.xyzw, s2
mul r0.x, r0.x, r3.y
mul r1.w, r3.w, l(8.000000)
mov r3.xyz, l(0,0,0,0)
add r4.xyz, r3.xyzx, r3.xyzx
ret"""
    assert components_read(as_colour, 2) == {"x", "y", "z", "w"}
    assert components_read(by_channel, 2) == {"y", "w"}
    assert components_read(by_channel, 3) == set()


def test_fx_light_falloff_is_converted_to_black_ops_own():
    """Black Ops fades a glight by d^2 * (-1/r^2); Black Ops II hands -1/r (v131: Stamin-Up lit nothing)."""
    import numpy as np

    from codport.shaders.lit import CONSTANT_TRANSFORMS

    t = CONSTANT_TRANSFORMS["glightFallOffs"]
    from codport.shaders.lit import GLIGHT_REACH

    assert t.hlsl.format(glightFallOffs="_cb0[63]").startswith("-(_cb0[63] * _cb0[63])")
    # Black Ops' fade over GLIGHT_REACH of Black Ops II's radius (toned by the user's eye, v132).
    radius = 200.0
    f = 1.0 / radius
    assert np.isclose(-(f * f) * GLIGHT_REACH ** -2, -1.0 / (radius * GLIGHT_REACH) ** 2)
    back = t.inverse(np.array([-1.0 / (radius * GLIGHT_REACH) ** 2]))["glightFallOffs"]
    assert np.allclose(back, [f])
    # Primary lights (captured, zombie_coast): Black Ops fed omni shaders (1, -1/r, 0, 1); Black Ops II holds
    # (-k, -k, 4096, -1/r) and (k, k, 0, 1).
    from codport.shaders.lit import constant_transform

    def run(name, spot, a, b, c1=(2.0, -0.5, 1.0, 1.0), ck=(0.0, 0.5, 0.5, 0.0)):
        regs = {"lightFallOffA": np.array(a), "lightFallOffB": np.array(b), "lightConeControl1": np.array(c1),
                "lightSpotCookieSlideControl": np.array(ck)}
        expr = constant_transform(name, spot).hlsl
        for k, v in regs.items():
            expr = expr.replace("{" + k + "}", f"np.array({list(v)})")
        expr = expr.replace(".zw", "[2:4]")
        return expr

    p = constant_transform("lightFallOffA", False)
    assert p.hlsl.format(lightFallOffA="_cb0[82]", lightFallOffB="_cb0[83]") == "float4(1.0, _cb0[82].w, _cb0[83].zw)"
    # Spot shaders: every Black Ops constant rebuilt from Black Ops II's (k = 4, radius 300).
    spot = {n: constant_transform(n, True).hlsl.format(lightFallOffA="A", lightFallOffB="B", lightConeControl1="C",
                                                        lightSpotCookieSlideControl="K")
            for n in ("lightFallOffA", "lightFallOffB", "lightConeControl2", "lightConeControl1",
                      "lightSpotCookieSlideControl")}
    assert spot["lightFallOffA"] == "float4(1.0, A.x, A.y, A.w)"
    assert spot["lightFallOffB"] == "float4(B.z, B.x, B.y, B.w)"
    assert spot["lightSpotCookieSlideControl"] == "K.yxwz"
    k = 4.0
    assert np.isclose(((k - 1) / k) ** 2, 0.5625)  # Black Ops' captured cone control 2 for k = 4
    assert "B.x > 0.0 ? ((B.x - 1.0) / B.x) * ((B.x - 1.0) / B.x) : 0.0" in spot["lightConeControl2"]
    assert constant_transform("lightConeControl2", False) is None


@needs_compiler
def test_a_world_decal_reads_float_texture_coordinates(tmp_path):
    # zombie_coast v146: a world decal's declaration carries no lightmap coordinate, so the port took the
    # wall-buy chalk for a model and unpacked its float coordinates as packed halves -- byte values in
    # the hundreds, the 1x1 mip, the chalk drawn as its own dark average. A wc/ material's vertices are
    # world vertices whatever its declaration reads.
    (tmp_path / "shader_bin").mkdir()
    (tmp_path / "shader_bin" / "vs_u.cso").write_bytes(d3d.compile_hlsl(UNLIT_VS, "main", "vs_3_0", name="u.hlsl"))
    (tmp_path / "shader_bin" / "ps_u.cso").write_bytes(d3d.compile_hlsl(UNLIT_PS, "main", "ps_3_0", name="u.hlsl"))
    material = _harness().MaterialInputs({"textures": [{"name": "colorMap", "image": "i"}]})
    seen = []
    real = d3d.compile_hlsl

    def spy(src, *args, **kwargs):
        seen.append(src)
        return real(src, *args, **kwargs)

    d3d.compile_hlsl = spy
    try:
        port_pass(tmp_path, {"vertexShader": "u", "pixelShader": "u"}, UNLIT_TEMPLATE, material, world_geometry=True)
        world_vs = seen[0]
        seen.clear()
        port_pass(tmp_path, {"vertexShader": "u", "pixelShader": "u"}, UNLIT_TEMPLATE, material)
        model_vs = seen[0]
    finally:
        d3d.compile_hlsl = real
    assert "float4(IN.uv, IN.lmap)" in world_vs and "codport_bo1_uv(IN.uv)" not in world_vs.split("main")[-1]
    assert "codport_bo1_uv(IN.uv)" in model_vs


def test_wall_chalk_stands_off_its_wall():
    # zombie_coast v146: on the wall's plane the chalk brush model z-fought it in stripes.
    from codport.bo2.native_world import DECAL_LIFT, _lift_decal
    from codport.convert.world_geometry import SurfaceGroup

    group = SurfaceGroup(material="wc/chalk_weapon_m14", positions=[(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)],
                         normals=[(0.0, 0.0, 2.0), (0.0, 0.0, 1.0)])
    lifted = _lift_decal(group)
    assert lifted.positions == [(0.0, 0.0, DECAL_LIFT), (1.0, 0.0, DECAL_LIFT)]


def test_a_premultiplied_source_keeps_its_blend_over_the_sets_straight_one():
    # zombie_coast v146: the upgraded Scavenger's IR lens is premultiplied in Black Ops (one,
    # invsrcalpha); Black Ops II's trivial set blends srcalpha and the scope lost its blue.
    from codport.codir.material import BlendMode, RenderState
    from codport.convert.materials import source_blend

    stock = [{"srcBlendRgb": "srcalpha", "dstBlendRgb": "invsrcalpha", "blendOpRgb": "add",
              "alphaTest": "gt0", "colorWriteRgb": True}]
    lens = RenderState(blend=BlendMode.BLEND, alpha_test="disabled",
                       blend_src="one", blend_dst="invsrcalpha", blend_op="add")
    out = source_blend(stock, lens)
    assert out[0]["srcBlendRgb"] == "one" and out[0]["dstBlendRgb"] == "invsrcalpha"
    assert out[0]["alphaTest"] == "disabled" and stock[0]["srcBlendRgb"] == "srcalpha"
    # A different intent is never forced onto the set's state.
    glow = RenderState(blend=BlendMode.ADD, blend_src="one", blend_dst="one", blend_op="add")
    assert source_blend(stock, glow) == stock
    # A source with no recorded factors (an older cache) changes nothing.
    assert source_blend(stock, RenderState(blend=BlendMode.BLEND)) == stock


@needs_compiler
def test_an_effect_pass_reads_black_ops_full_vertex_colour(tmp_path):
    """
    Black Ops II halves a particle's colour as it builds the quad (FX_ApplyLightingFrac); Black Ops' effect
    shaders were made for the whole colour, and every ported effect drew at half brightness (2026-10-06 vertex
    captures: the lighthouse's beam (255,235,215) in Black Ops, (127,107,87) in the port).
    """
    (tmp_path / "shader_bin").mkdir()
    (tmp_path / "shader_bin" / "vs_u.cso").write_bytes(d3d.compile_hlsl(UNLIT_VS, "main", "vs_3_0", name="u.hlsl"))
    (tmp_path / "shader_bin" / "ps_u.cso").write_bytes(d3d.compile_hlsl(UNLIT_PS, "main", "ps_3_0", name="u.hlsl"))
    material = _harness().MaterialInputs({"textures": [{"name": "colorMap", "image": "i"}]})
    effect = port_pass(tmp_path, {"vertexShader": "u", "pixelShader": "u"}, UNLIT_TEMPLATE, material,
                       effect_geometry=True)
    model = port_pass(tmp_path, {"vertexShader": "u", "pixelShader": "u"}, UNLIT_TEMPLATE, material)
    assert "saturate(IN.color.rgb * 2.0)" in effect.hlsl[0]
    assert "IN.color.rgb * 2.0" not in model.hlsl[0]
