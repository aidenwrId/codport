"""
World at War textures: its IWIs are CoD4's version 6, which OAT's ImageConverter reads as `--iw3` (it has
no `--t4`), and its character shaders' charred-cloth samplers have engine defaults.
"""

from __future__ import annotations

from types import SimpleNamespace

from codport.convert.map_shell import iwi_converter_game, iwi_to_dds
from codport.shaders.lit import DEFAULT_TEXTURES


def _iwi(tmp_path, version: int):
    path = tmp_path / f"v{version}.iwi"
    path.write_bytes(b"IWi" + bytes([version]) + b"\x0d\x00" + b"\x00" * 26)
    return path


def test_the_converter_game_follows_the_files_own_version(tmp_path):
    assert iwi_converter_game(_iwi(tmp_path, 6), "t4") == "iw3"
    assert iwi_converter_game(_iwi(tmp_path, 13), "t5") == "t5"
    assert iwi_converter_game(_iwi(tmp_path, 27), "t6") == "t6"
    bogus = tmp_path / "x.iwi"
    bogus.write_bytes(b"nope")
    assert iwi_converter_game(bogus, "t5") == "t5"


def test_a_world_at_war_iwi_is_converted_with_iw3(tmp_path):
    calls = []
    iwi = _iwi(tmp_path, 6)

    def run(argv, **kw):
        calls.append(argv)
        iwi.with_suffix(".dds").write_bytes(b"DDS ")

    toolchain = SimpleNamespace(image_converter=SimpleNamespace(available=True, require=lambda: "ImageConverter.exe"),
                                runner=SimpleNamespace(run=run))
    assert iwi_to_dds(toolchain, iwi, "t4") == iwi.with_suffix(".dds")
    assert calls[0][1] == "--iw3"


def test_black_ops_iwis_keep_their_flag(tmp_path):
    calls = []
    iwi = _iwi(tmp_path, 13)
    toolchain = SimpleNamespace(image_converter=SimpleNamespace(available=True, require=lambda: "ImageConverter.exe"),
                                runner=SimpleNamespace(run=lambda argv, **kw: calls.append(argv)))
    iwi_to_dds(toolchain, iwi, "t5")
    assert calls[0][1] == "--t5"


def test_charred_cloth_samplers_have_engine_defaults():
    # Only drawn where the char mask (black) marks a burn.
    assert DEFAULT_TEXTURES["clothcharrMaskMap_"] == "$black"
    assert DEFAULT_TEXTURES["clothcharrColorMap_"] == "$black"
    assert DEFAULT_TEXTURES["clothcharrNormalMap_"] == "$identitynormalmap"
