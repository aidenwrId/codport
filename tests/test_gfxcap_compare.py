"""The frame comparer's reading of what a ported shader was fed (tools/diagnostics/gfxcap_compare.py)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

_spec = importlib.util.spec_from_file_location(
    "gfxcap_compare", Path(__file__).resolve().parents[1] / "tools" / "diagnostics" / "gfxcap_compare.py")
gc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gc)


def test_expressions_the_port_generates_evaluate_against_captured_buffers():
    buffers = {0: np.array([[1, 2, 3, 4], [5, 6, 7, 8]], np.float32), 2: np.array([[0.5, 0.25, 2, 4]], np.float32)}
    assert gc.evaluate("_cb0[1]", buffers) == pytest.approx([5, 6, 7, 8])
    assert gc.evaluate("_cb0[0].zzzz", buffers) == pytest.approx([3, 3, 3, 3])
    assert gc.evaluate("float4(_cb0[0].zw, _cb2[0].zw)", buffers) == pytest.approx([3, 4, 2, 4])
    assert gc.evaluate("(-(_cb2[0] * _cb2[0]) * 1.5)", buffers) == pytest.approx([-0.375, -0.09375, -6, -24])
    assert gc.evaluate("float4(1.0, 0.0, 0.0, 0.0)", buffers) == pytest.approx([1, 0, 0, 0])
    assert gc.evaluate("_cb5[0]", buffers) is None            # a buffer the draw did not bind


def test_relative_error_is_scaled_by_the_larger_value():
    assert gc.rel_error(np.array([1.0, 0, 0, 0]), np.array([1.0, 0, 0, 0])) == 0
    assert gc.rel_error(np.array([2.0, 0, 0, 0]), np.array([1.0, 0, 0, 0])) == pytest.approx(0.5)


def test_dds_passes_decode(tmp_path):
    import struct

    header = bytearray(148)
    header[:4] = b"DDS "
    struct.pack_into("<II", header, 12, 2, 2)              # height, width
    struct.pack_into("<II", header, 80, 0x4, 0x30315844)    # fourcc DX10
    header[84:88] = b"DX10"
    struct.pack_into("<I", header, 128, 10)                 # R16G16B16A16_FLOAT
    pixels = np.array([[1.0, 0.5, 0.25, 1.0]] * 4, np.float16).tobytes()
    (tmp_path / "p.dds").write_bytes(bytes(header) + pixels)
    rgb, label = gc.read_dds(tmp_path / "p.dds")
    assert label == "dxgi10" and rgb.shape == (2, 2, 3) and rgb[0, 0] == pytest.approx([1.0, 0.5, 0.25])
