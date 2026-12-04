"""
Short Black Ops WMA clips decode (codport/convert/source_audio.py SourceAudioBuilder._decode_wma).

zombie_coast v77: 78 clips of one or two packets -- the Wunder Waffe's, the Scavenger's reload, the Ray
Gun's raise, the sticky grenade's -- came back one sub-frame (512 samples) short at every bit rate that
read them cleanly, so none matched the stored frame count and their aliases were left out.
"""

from __future__ import annotations

import struct
from pathlib import Path

from codport.convert.source_audio import AudioSource, SourceAudioBuilder, pad_wave, wav_data_bytes


def _wave(frames: int, channels: int = 1) -> bytes:
    data = bytes(frames * 2 * channels)
    fmt = struct.pack("<HHIIHH", 1, channels, 44100, 44100 * 2 * channels, 2 * channels, 16)
    body = b"WAVE" + struct.pack("<4sI", b"fmt ", len(fmt)) + fmt + struct.pack("<4sI", b"data", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


def test_pad_wave_extends_the_data_chunk_and_the_riff_size():
    blob = pad_wave(_wave(4096), 512 * 2)
    assert wav_data_bytes(blob) == 4608 * 2
    assert struct.unpack_from("<I", blob, 4)[0] == len(blob) - 8


def _builder(tmp_path, decodes):
    """A builder whose ffmpeg returns, per bit rate tried in order, a frame count or an error."""
    builder = SourceAudioBuilder(Path("ffmpeg.exe"), tmp_path, tmp_path / "zr", scratch=tmp_path)
    calls = iter(decodes)

    def fake(source, target, args):
        result = next(calls)
        if isinstance(result, str):
            return result
        target.write_bytes(_wave(result))
        return None

    builder._ffmpeg = fake
    raw = tmp_path / "clip.wma"
    raw.write_bytes(b"\0" * 2230)
    return builder, AudioSource(kind="wma", path=raw, codec={"frameCount": 4608, "channelCount": 1,
                                                             "frameRate": 44100, "seekTableCount": 1})


def test_a_clip_one_subframe_short_is_padded_from_the_first_clean_rate(tmp_path):
    builder, source = _builder(tmp_path, [4096, "error", 4096, "error", "error", 4096, "error", "error"])
    blob, error = builder._decode_wma(source, tmp_path / "t.wav")
    assert wav_data_bytes(blob) == 4608 * 2 and error == 0


def test_an_exact_decode_still_wins_over_a_short_one(tmp_path):
    builder, source = _builder(tmp_path, [4096, 4608, "error", "error", "error", "error", "error", "error"])
    blob, _ = builder._decode_wma(source, tmp_path / "t.wav")
    assert wav_data_bytes(blob) == 4608 * 2


def test_far_too_short_is_still_a_failure(tmp_path):
    builder, source = _builder(tmp_path, [1000] * 8)
    assert builder._decode_wma(source, tmp_path / "t.wav") == "no WMA bit rate decodes cleanly"
