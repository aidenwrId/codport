"""The source game's own audio is decoded and rebuilt as Black Ops II banks."""

import csv
import io
import json
import math
import struct
import subprocess
import wave
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from codport.core.errors import FindingLog
from codport.core.toolchain import GameInstall, Toolchain
from codport.convert import source_audio
from codport.convert.source_audio import (
    adpcm_block_align,
    build_source_audio,
    clear_hash_columns,
    flac_name,
    read_streamed,
    row_problem,
    wav_data_bytes,
    xwma_wave,
)


def test_block_alignment_matches_black_ops_measurements():
    # 512 samples per block, 262 bytes per channel -- measured on Coast's files
    assert adpcm_block_align(102_400, 1, 52_400)[:2] == (0, 262)
    assert adpcm_block_align(245_760, 2, 251_520)[:2] == (0, 524)


def test_a_size_tie_goes_to_the_layout_whose_blocks_read():
    # 5,000 frames: ten 256-byte blocks or nine 262-byte blocks + a partial, both 2,560 bytes
    data = bytearray(2560)
    for start in range(0, 2560, 256):
        data[start + 1:start + 256] = b"\x7f" * 255  # only 256-byte block starts hold an index
    assert adpcm_block_align(5000, 1, 2560)[:2] == (0, 262)
    assert adpcm_block_align(5000, 1, 2560, bytes(data))[:2] == (0, 256)


def _streamed(frames=1000, rate=48000, channels=1, fmt=6, payload=b"\x01" * 100, header=2096):
    head = struct.pack("<8I", 1, frames, rate, channels, header, 0, 0, fmt)
    head += b"\0" * (0x30 - len(head)) + struct.pack("<I", len(payload))
    return head + b"\0" * (header - len(head)) + payload


def test_streamed_header_is_read_and_garbage_is_not():
    parsed = read_streamed(_streamed(frames=5, channels=2))
    assert (parsed.frame_count, parsed.channel_count, parsed.format, parsed.data_size) == (5, 2, 6, 100)
    assert parsed.frames(_streamed()) == b"\x01" * 100
    assert read_streamed(b"RIFF" + b"\0" * 60) is None
    assert read_streamed(_streamed()[:200]) is None  # payload truncated


def test_data_chunk_is_found_past_a_list_chunk():
    blob = b"RIFF\0\0\0\0WAVE" + b"LIST" + struct.pack("<I", 5) + b"abcde\0" + b"data" + struct.pack("<I", 42)
    assert wav_data_bytes(blob) == 42


def test_xwma_packets_follow_the_seek_table():
    blob = xwma_wave({"seekTableCount": 4, "channelCount": 1, "frameRate": 44100, "frameCount": 8}, b"\0" * 8920, 6000)
    fmt = blob.index(b"fmt ") + 8
    assert struct.unpack_from("<HHIIH", blob, fmt) == (0x161, 1, 44100, 6000, 2230)
    assert struct.unpack_from("<I", blob, blob.index(b"dpds") + 4)[0] == 16


def test_rows_the_loader_would_reject_are_named():
    assert row_problem({"Storage": "loaded", "Looping": "looping", "Pan": "front"}) is None
    assert row_problem({"Storage": "loaded", "Looping": "sometimes"}) == "Looping='sometimes'"
    assert row_problem({"DuckGroup": ""}) == "DuckGroup=''"


def test_hash_numbers_are_cleared_and_audio_goes_to_flac():
    row = clear_hash_columns({"Duck": "305419896", "ContextType": "1", "ContextValue": "2", "Name": "x"})
    assert row == {"Duck": "", "ContextType": "", "ContextValue": "", "Name": "x"}
    assert flac_name(r"sound\vox\line_00.wav") == "sound/vox/line_00.flac"


HEADERS = ["Name", "FileSource", "Secondary", "Storage", "Looping", "Duck", "ContextType", "ContextValue"]


def _context(tmp_path, ffmpeg=None, game_root=None):
    tc = Toolchain()
    tc.ffmpeg.path = ffmpeg
    if game_root:
        tc.games["t5"] = GameInstall("t5", "Black Ops", game_root, [game_root / "main"])
    zone_raw = tmp_path / "bo2" / "zone_raw" / "map"
    return SimpleNamespace(
        toolchain=tc,
        workspace=SimpleNamespace(zone_raw=zone_raw, path=lambda *p: tmp_path.joinpath(*p)),
        scratch={},
    )


class _Zone:
    def __init__(self):
        self.entries = []

    def add(self, kind, name, **_):
        self.entries.append((kind.value, name))


def _package(extraction, bank, engine="t5"):
    rows = []
    with (extraction / "soundbank" / f"{bank}.aliases.csv").open(newline="") as handle:
        for row in csv.DictReader(handle):
            rows.append(row)
    alias = SimpleNamespace(extras={"oat_rows": [{"root": str(extraction), "bank": bank, "row": r} for r in rows]})
    return SimpleNamespace(source=SimpleNamespace(engine=engine), sounds={"any": alias})


def _write_bank(extraction, bank, rows):
    (extraction / "soundbank").mkdir(parents=True, exist_ok=True)
    with (extraction / "soundbank" / f"{bank}.aliases.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=HEADERS)
        writer.writeheader()
        writer.writerows(rows)


def test_without_ffmpeg_nothing_is_built_and_the_user_is_told(tmp_path):
    extraction = tmp_path / "extracted"
    _write_bank(extraction, "b.all", [dict.fromkeys(HEADERS, "") | {"Name": "a", "Storage": "loaded", "Looping": "nonlooping"}])
    findings = FindingLog()
    built = build_source_audio(_package(extraction, "b.all"), _context(tmp_path), _Zone(), findings)
    assert built == set()
    assert [f.code for f in findings] == ["SND_SOURCE_AUDIO_NO_FFMPEG"]


def test_unverified_engines_are_left_to_substitution(tmp_path):
    extraction = tmp_path / "extracted"
    _write_bank(extraction, "b.all", [dict.fromkeys(HEADERS, "") | {"Name": "a"}])
    findings = FindingLog()
    built = build_source_audio(_package(extraction, "b.all", engine="iw4"), _context(tmp_path), _Zone(), findings)
    assert built == set()
    assert [f.code for f in findings] == ["SND_SOURCE_AUDIO_UNVERIFIED"]


def _ffmpeg():
    tc = Toolchain()
    return tc.ffmpeg.path if tc.find_ffmpeg() else None


def _adpcm_frames(ffmpeg, tmp_path, frames=4800, rate=48000):
    """Real MS-ADPCM frames and the frame count, encoded by ffmpeg from a sine."""
    pcm = tmp_path / "sine.wav"
    with wave.open(str(pcm), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 10))) for i in range(frames)))
    encoded = tmp_path / "sine.adpcm.wav"
    subprocess.run([str(ffmpeg), "-y", "-v", "error", "-i", str(pcm), "-c:a", "adpcm_ms",
                    "-block_size", "256", str(encoded)], check=True)
    blob = encoded.read_bytes()
    offset = 12
    while True:
        tag, size = struct.unpack_from("<4sI", blob, offset)
        if tag == b"data":
            return blob[offset + 8:offset + 8 + size]
        offset += 8 + size + (size & 1)


@pytest.mark.skipif(_ffmpeg() is None, reason="ffmpeg not installed")
def test_streamed_and_loaded_audio_become_a_linkable_bank(tmp_path):
    ffmpeg = _ffmpeg()
    frames = 5000  # whole 500-sample blocks: ffmpeg pads a partial last block, Black Ops does not
    data = _adpcm_frames(ffmpeg, tmp_path, frames)
    assert adpcm_block_align(frames, 1, len(data))[0] <= source_audio.ADPCM_SIZE_TOLERANCE

    game = tmp_path / "game"
    (game / "main").mkdir(parents=True)
    with zipfile.ZipFile(game / "main" / "iw_00.iwd", "w") as zf:
        zf.writestr("english/sound/vox/line_00.wav", _streamed(frames=frames, payload=data))

    extraction = tmp_path / "extracted"
    (extraction / "sound_raw" / "sound" / "fx").mkdir(parents=True)
    (extraction / "sound_raw" / "sound" / "fx" / "hit.wav.msadpcm").write_bytes(data)
    (extraction / "soundbank" ).mkdir(parents=True)
    codec = {"frameCount": frames, "frameRate": 48000, "channelCount": 1}
    (extraction / "soundbank" / "b.all.sndpkg.json").write_text(json.dumps(
        {"uncarried": [{"file": "sound/fx/hit.wav", "codec": codec}]}))
    (extraction / "soundbank" / "b.all.reverbs.csv").write_text("name\n")
    base = dict.fromkeys(HEADERS, "") | {"Storage": "loaded", "Looping": "nonlooping"}
    _write_bank(extraction, "b.all", [
        base | {"Name": "vox", "FileSource": "sound/vox/line_00.wav", "Storage": "streamed", "Duck": "123"},
        base | {"Name": "hit", "FileSource": "sound/fx/hit.wav"},
        base | {"Name": "gone", "FileSource": "sound/fx/missing.wav"},
        base | {"Name": "bad", "FileSource": "sound/fx/hit.wav", "Looping": "sometimes"},
    ])

    context = _context(tmp_path, ffmpeg, game)
    zone, findings = _Zone(), FindingLog()
    built = build_source_audio(_package(extraction, "b.all"), context, zone, findings)

    assert built == {"vox", "hit"}
    assert zone.entries == [("soundbank", "b.all")]
    raw = context.workspace.zone_raw
    rows = list(csv.DictReader(io.StringIO((raw / "soundbank" / "b.all.aliases.csv").read_text())))
    # Streamed audio is FLAC; loaded audio is 16-bit PCM WAV, as in every stock loaded bank (a
    # FLAC in a .sabl played as static: zombie_coast, 2026-09-24).
    assert [(r["Name"], r["FileSource"], r["Duck"]) for r in rows] == [
        ("vox", "sound/vox/line_00.flac", ""), ("hit", "sound/fx/hit.wav", "")]
    assert (raw / "soundbank" / "b.all.reverbs.csv").is_file()
    loaded = (raw / "sound/fx/hit.wav").read_bytes()
    # Exactly the 44-byte header the bank writer strips, then the samples.
    assert loaded[:4] == b"RIFF" and loaded[12:16] == b"fmt " and loaded[36:40] == b"data"
    assert int.from_bytes(loaded[40:44], "little") == len(loaded) - 44 == frames * 2
    for name in ("sound/vox/line_00.flac", "sound/fx/hit.wav"):
        decoded = tmp_path / "check.wav"
        subprocess.run([str(ffmpeg), "-y", "-v", "error", "-i", str(raw / name), str(decoded)], check=True)
        with wave.open(str(decoded)) as w:
            assert (w.getframerate(), w.getnchannels(), w.getnframes()) == (48000, 1, frames)
    codes = {f.code for f in findings}
    assert {"SND_SOURCE_AUDIO_BUILT", "SND_SOURCE_AUDIO_DROPPED"} <= codes
    assert context.scratch["source_audio"]["files_converted"] == 2
    # Streamed FLAC is encoded in the engine's fixed 1,024-sample blocks (ffmpeg's default of 4,608
    # played as static: zombie_coast v78), and its STREAMINFO carries the exact frame count.
    assert source_audio.flac_streaminfo((raw / "sound/vox/line_00.flac").read_bytes()[:64]) == (
        1024, 1024, 48000, 1, frames)


def test_pcm_is_trimmed_or_padded_to_the_frame_count():
    pcm = struct.pack("<5h", 1, 2, 3, 4, 5) + b"\x07"
    header = b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, 48000, 96000, 2, 16)
    blob = b"RIFF" + struct.pack("<I", 0) + b"WAVE" + header + b"data" + struct.pack("<I", len(pcm)) + pcm
    whole = source_audio.canonical_wav(blob)
    assert len(whole) == 44 + 10  # the odd trailing byte is not a frame
    assert source_audio.canonical_wav(blob, 3)[44:] == struct.pack("<3h", 1, 2, 3)
    assert source_audio.canonical_wav(blob, 7)[44:] == struct.pack("<7h", 1, 2, 3, 4, 5, 0, 0)
    assert int.from_bytes(source_audio.canonical_wav(blob, 7)[40:44], "little") == 14


def test_flac_in_the_default_block_size_is_not_reused(tmp_path):
    info = struct.pack(">HH", 4608, 4608) + bytes(6) + ((48000 << 44) | (0 << 41) | (15 << 36) | 100).to_bytes(8, "big")
    stale = tmp_path / "a.flac"
    stale.write_bytes(b"fLaC" + b"\x80\x00\x00\x22" + info + bytes(16))
    assert not source_audio.reusable_audio(stale)
    good = tmp_path / "b.flac"
    good.write_bytes(b"fLaC" + b"\x80\x00\x00\x22" + struct.pack(">HH", 1024, 1024) + info[4:] + bytes(16))
    assert source_audio.reusable_audio(good)


def test_a_duck_never_turns_down_the_sounds_that_apply_it():
    """zombie_coast's egg dialogue (Black Ops group 43, 1.0) averaged into snp_voice with player vox (group 28, 0.2): v129 went silent."""
    from codport.convert.source_audio import _weigh_duck

    raw = [1.0] * 64
    raw[28] = 0.2
    duck = {"t5": {"attenuation": raw}, "values": [{"duckGroup": "snp_voice", "attenuation": 0.2},
                                                    {"duckGroup": "snp_ambience", "attenuation": 0.2}]}
    raw[5] = 0.2
    members = {"snp_voice": {28: 1814, 43: 12}, "snp_ambience": {5: 10}}
    out = _weigh_duck(duck, members, {"snp_voice": {43}})
    values = {v["duckGroup"]: v["attenuation"] for v in out["values"]}
    assert values["snp_voice"] == 1.0
    assert values["snp_ambience"] == 0.2


def test_a_primed_alias_is_written_as_loaded_where_its_audio_goes():
    # v145: George's primed beam and water exits were looked up among the streamed entries and
    # stayed silent; their audio is in the loaded bank.
    assert source_audio.audio_name("sound/evt/a.wav", "primed").endswith(".wav")
    assert source_audio.bank_storage("primed") == "loaded"
    assert source_audio.bank_storage(" Primed ") == "loaded"
    assert source_audio.bank_storage("streamed") == "streamed"
    assert source_audio.bank_storage("loaded") == "loaded"
