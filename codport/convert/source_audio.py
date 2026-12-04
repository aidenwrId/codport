"""
The source game's own audio, rebuilt as Black Ops II sound banks.

Black Ops II reads a sound bank from an alias CSV plus one canonical WAV or FLAC
per row, and OpenAssetTools writes the `.sabl`/`.sabs` pair next to the fastfile.
The source game's audio is not canonical WAV, so it has to be decoded first, and
where it lives depends on how the alias loads it:

* **streamed and primed** aliases (music, announcers, every voice line) are never
  in the fastfile -- only their names are. The audio is a file inside the game's
  loose `main/*.iwd` archives: a `snd_asset` header (version, frame count, frame
  rate, channel count, header size, block size, buffer size, format, ..., data
  size at 0x30) followed by raw codec frames;
* **loaded** aliases carry their frames in the fastfile, and codport's Unlinker
  fork writes those to `sound_raw/<file>.msadpcm` or `.wma` with the codec header
  recorded in `soundbank/<bank>.sndpkg.json`.

Both codecs are turned into something ffmpeg can read without re-encoding the
payload:

* MS-ADPCM frames are wrapped in a standard WAVE (format 2, the seven standard
  coefficient pairs). Block alignment is not stored, so it is recovered by
  finding the layout whose size matches the frame count -- Black Ops writes 512
  samples per block, 262 bytes per channel;
* WMA v2 frames are wrapped as xWMA, packet size = data size / seek-table count.
  The bit rate is not stored either; WMA v2's decoder parameters depend on it
  only through thresholds, and every rate that decodes to the exact frame count
  without error gives bit-identical PCM, so the first such rate is used.

Everything is then transcoded at 48 kHz: streamed and primed audio to FLAC, loaded audio to
16-bit PCM WAV. Every stock loaded bank (`.sabl`: cmn_root 1,862 entries, zmb_common 352,
zmb_tomb 533, mpl_common 133, ...) stores format 0, raw 16-bit PCM, and only the streamed `.sabs`
banks hold FLAC (format 8). OpenAssetTools writes whatever it is given -- `.flac` as format 8,
`.wav` as format 0 with its 44-byte header stripped -- and zombie_coast's 468 loaded sounds went in
as FLAC: in game they played as static (2026-09-24). The WAV is rebuilt with exactly the canonical
44-byte header, since the writer strips that many bytes and any LIST chunk would play as a click.
Source rates sit within ~100 Hz of 48 kHz, so resampling is inaudible.

The bank entry records the rate as an index (8k, 12k, 16k, 24k, 32k, 44.1k, 48k, 96k, 192k), and the
engine takes each entry at its word: a `.sabl` entry is raw 16-bit signed little-endian PCM of exactly
frames x channels x 2 bytes, so the resampled PCM is trimmed or padded to the source's frame count at
48 kHz; a `.sabs` entry is FLAC decoded in fixed 1,024-sample blocks, so it is encoded with that block
size (ffmpeg's default at 48 kHz is 4,608: zombie_coast v78's streamed sounds, the music Easter egg
among them, played as static).

Alias rows are carried over unchanged except for `Duck`, `ContextType` and
`ContextValue`: the source holds those as hash numbers, and Black Ops II's
loader only reads a raw hash written as `@hex` -- a decimal number would be
re-hashed as if it were a name. Rows whose enum columns hold a value Black Ops
II does not define are dropped rather than failing the whole bank, and an alias
whose audio cannot be decoded is dropped with its rows instead of being linked
silent.

Verified on Black Ops' `zmb_coast.all` and `zmb_coast.english` banks: of 2,456
files, 2,424 decode to their exact frame counts (byte-identical to the banks
installed for zombie_coast on 2026-09-19); 32 WMA files decode at no bit rate
and their aliases are left out. Whether the engine loads a usermap's banks from
the installed `sound/` folder is a runtime question this does not answer.
"""

from __future__ import annotations

import csv
import io
import json
import os
import shutil
import struct
import subprocess
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from codport.bo2.sound_curves import apply_t5_curves
from codport.bo2.sound_levels import apply_t5_level
from codport.bo2.schema import AssetType
from codport.core.errors import Category, Severity

#: Engines whose audio layout this has actually been read and decoded.
#: t4: World at War, whose aliases codport.convert.t4_sound writes in the same table (2026-10-05).
VERIFIED_ENGINES: frozenset[str] = frozenset({"t5", "t4"})

#: `snd_asset` format ids. Only MS-ADPCM appears in the streamed archives.
FORMAT_MSADPCM = 6

#: The seven MS-ADPCM coefficient pairs every encoder uses.
ADPCM_COEFFICIENTS: tuple[tuple[int, int], ...] = (
    (256, 0), (512, -256), (0, 0), (192, 64), (240, 0), (460, -208), (392, -232),
)

#: Bytes per channel per block to try, most likely first. Black Ops uses 262
#: (512 samples): measured 200 x 262 = 52,400 bytes for a 102,400-frame mono
#: file and 480 x 524 = 251,520 for a 245,760-frame stereo one.
ADPCM_BLOCK_SIZES: tuple[int, ...] = (262, 256, 512, 1024, 2048)

#: A recovered layout is accepted when it lands this close to the stored size.
ADPCM_SIZE_TOLERANCE = 16

#: Every bank entry is written at this rate: it has an index in the entry's rate table (8k, 12k,
#: 16k, 24k, 32k, 44.1k, 48k, 96k, 192k) and it is the only rate stock loaded banks use.
OUTPUT_RATE = 48000

#: Bit rates to try when decoding WMA v2 frames, commonest first.
WMA_BITRATES: tuple[int, ...] = (6000, 8000, 12000, 16000, 20000, 24000, 4000, 2500)

#: Columns holding a hash the target loader would re-hash as a name.
HASH_COLUMNS: tuple[str, ...] = ("Duck", "ContextType", "ContextValue")

#: The enum columns Black Ops II's loader rejects a row over, and the values it
#: accepts (ObjCommon/Game/T6/SoundConstantsT6.h). A value outside these lists
#: aborts the whole bank, so such a row is dropped instead.
ENUM_COLUMNS: dict[str, frozenset[str]] = {
    "Storage": frozenset({"unknown", "loaded", "streamed", "primed"}),
    "Bus": frozenset({
        "bus_reverb", "bus_fx", "bus_voice", "bus_pfutz", "bus_hdrfx", "bus_ui",
        "bus_music", "bus_movie", "bus_reference",
    }),
    "VolumeGroup": frozenset({
        "grp_reference", "grp_master", "grp_wpn_lfe", "grp_lfe", "grp_hdrfx",
        "grp_music", "grp_voice", "grp_set_piece", "grp_igc", "grp_mp_game",
        "grp_explosion", "grp_player_impacts", "grp_scripted_moment", "grp_menu",
        "grp_whizby", "grp_weapon", "grp_vehicle", "grp_impacts", "grp_foley",
        "grp_destructible", "grp_physics", "grp_ambience", "grp_alerts",
        "grp_air", "grp_bink", "grp_announcer",
    }),
    "DuckGroup": frozenset({
        "snp_alerts_gameplay", "snp_ambience", "snp_claw", "snp_destructible",
        "snp_dying", "snp_dying_ice", "snp_evt_2d", "snp_explosion", "snp_foley",
        "snp_grenade", "snp_hdrfx", "snp_igc", "snp_impacts", "snp_menu",
        "snp_movie", "snp_music", "snp_never_duck", "snp_player_dead",
        "snp_player_impacts", "snp_scripted_moment", "snp_set_piece",
        "snp_special", "snp_vehicle", "snp_vehicle_interior", "snp_voice",
        "snp_weapon_decay_1p", "snp_whizby", "snp_wpn_1p", "snp_wpn_3p",
        "snp_wpn_turret", "snp_x2", "snp_x3",
    }),
    "LimitType": frozenset({"none", "oldest", "reject", "priority"}),
    "EntityLimitType": frozenset({"none", "oldest", "reject", "priority"}),
    "PanType": frozenset({"2d", "3d"}),
    "Looping": frozenset({"nonlooping", "looping"}),
    "FluxType": frozenset({
        "none", "left_player", "center_player", "right_player", "random",
        "left_shot", "center_shot", "right_shot",
    }),
}

_CURVES = frozenset({
    "default", "defaultmin", "allon", "alloff", "rcurve0", "rcurve1", "rcurve2",
    "rcurve3", "rcurve4", "rcurve5", "steep", "sindelay", "cosdelay", "sin",
    "cos", "rev60", "rev65",
})
for _column in ("DryMinCurve", "DryMaxCurve", "WetMinCurve", "WetMaxCurve"):
    ENUM_COLUMNS[_column] = _CURVES

_NO_YES = frozenset({"no", "yes"})
for _column in ("IsBig", "DistanceLpf", "Doppler", "Timescale", "IsMusic",
                "IsCinematic", "Pauseable", "StopOnEntDeath", "VoiceLimit",
                "IgnoreMaxDist", "NeverPlayTwice"):
    ENUM_COLUMNS[_column] = _NO_YES

#: `Pan` values (SOUND_PANS).
ENUM_COLUMNS["Pan"] = frozenset({
    "default", "music", "wpn_all", "wpn_fnt", "wpn_rear", "wpn_left",
    "wpn_right", "music_all", "fly_foot_all", "front", "back", "front_mostly",
    "back_mostly", "all", "center", "front_and_center", "lfe", "quad",
    "front_mostly_some_center", "front_halfback", "halffront_back", "test",
    "brass_right", "brass_left", "veh_back", "tst_left", "tst_center",
    "tst_right", "tst_surround_left", "tst_surround_right", "tst_lfe", "pip",
    "movie_vo",
})


# ---------------------------------------------------------------------------
# container surgery
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class StreamedSound:
    """The `snd_asset` header of a streamed sound, and where its frames start."""

    frame_count: int
    frame_rate: int
    channel_count: int
    header_size: int
    format: int
    data_size: int

    def frames(self, blob: bytes) -> bytes:
        return blob[self.header_size:self.header_size + self.data_size]


def read_streamed(blob: bytes) -> StreamedSound | None:
    """Parse a streamed sound's header, or None when it is not one."""
    if len(blob) < 0x34:
        return None
    version, frame_count, frame_rate, channel_count, header_size, _block, _buffer, fmt = (
        struct.unpack_from("<8I", blob, 0)
    )
    data_size = struct.unpack_from("<I", blob, 0x30)[0]
    if version != 1 or not 0x34 <= header_size <= len(blob):
        return None
    if not 1 <= channel_count <= 2 or not 8000 <= frame_rate <= 192000:
        return None
    if not frame_count or header_size + data_size > len(blob):
        return None
    return StreamedSound(frame_count, frame_rate, channel_count, header_size, fmt, data_size)


def _block_headers_valid(data: bytes, align: int, channels: int) -> bool:
    """Whether every block starts with a coefficient index (0-6) per channel."""
    limit = len(ADPCM_COEFFICIENTS)
    for start in range(0, len(data), align):
        if any(b >= limit for b in data[start:start + channels]):
            return False
    return True


def adpcm_block_align(
    frames: int, channels: int, data_size: int, data: bytes | None = None
) -> tuple[int, int, int]:
    """
    (size error, block alignment, samples per block) for this payload.

    MS-ADPCM packs a 7-byte preamble per channel per block and then one nibble
    per sample, so a block's sample count follows from its size. The encoder's
    choice is not stored, so the layout whose total size comes closest to the
    stored one is the layout that was used.

    Sizes alone can tie -- 5,000 frames come to 2,560 bytes both as ten
    256-byte blocks and as nine 262-byte blocks plus a partial one -- so when
    the frames are given, a layout whose blocks do not all open with a valid
    coefficient index loses to one whose blocks do.
    """
    ranked: list[tuple[int, int, int, int]] = []
    for order, per_channel in enumerate(ADPCM_BLOCK_SIZES):
        align = per_channel * channels
        samples = (per_channel - 7) * 2 + 2
        full, remainder = divmod(frames, samples)
        size = full * align
        if remainder:
            size += ((remainder - 2 + 1) // 2 + 7) * channels
        error = abs(size - data_size)
        invalid = 0 if data is None or _block_headers_valid(data, align, channels) else 1
        ranked.append((invalid, error, order, align))
    best = min(ranked)
    if best[0]:
        # No layout reads cleanly: keep the closest size and let the decode report it.
        best = min(ranked, key=lambda r: (r[1], r[2]))
    _, error, order, align = best
    per_channel = ADPCM_BLOCK_SIZES[order]
    return error, align, (per_channel - 7) * 2 + 2


def adpcm_wave(frames: int, rate: int, channels: int, data: bytes) -> tuple[bytes, int]:
    """MS-ADPCM frames as a standard WAVE, and how far the layout was off."""
    error, align, samples = adpcm_block_align(frames, channels, len(data), data)
    extra = struct.pack("<HH", samples, len(ADPCM_COEFFICIENTS)) + b"".join(
        struct.pack("<hh", a, b) for a, b in ADPCM_COEFFICIENTS
    )
    fmt = struct.pack(
        "<HHIIHHH", 2, channels, rate, rate * align // samples, align, 4, len(extra)
    ) + extra
    fact = struct.pack("<4sII", b"fact", 4, frames)
    body = (
        b"WAVE"
        + struct.pack("<4sI", b"fmt ", len(fmt)) + fmt
        + fact
        + struct.pack("<4sI", b"data", len(data)) + data
    )
    return b"RIFF" + struct.pack("<I", len(body)) + body, error


def xwma_wave(codec: dict[str, Any], data: bytes, bitrate: int) -> bytes:
    """
    WMA v2 frames as an xWMA RIFF.

    The seek table's entry count is the packet count, so packet size follows
    from the payload size. `dpds` is cumulative decoded bytes per packet, which
    the decoder only uses to seek, so spreading it evenly is enough.
    """
    packets = max(1, int(codec.get("seekTableCount") or 1))
    align = max(1, len(data) // packets)
    channels = int(codec.get("channelCount") or 1)
    fmt = struct.pack(
        "<HHIIHHH", 0x161, channels, int(codec.get("frameRate") or 48000), bitrate, align, 16, 0
    )
    per_packet = int(codec.get("frameCount") or 0) * 2 * channels / packets
    dpds = b"".join(struct.pack("<I", int(per_packet * (i + 1))) for i in range(packets))
    body = (
        b"XWMA"
        + struct.pack("<4sI", b"fmt ", len(fmt)) + fmt
        + struct.pack("<4sI", b"dpds", len(dpds)) + dpds
        + struct.pack("<4sI", b"data", len(data)) + data
    )
    return b"RIFF" + struct.pack("<I", len(body)) + body


#: How far short of the stored frame count a clean WMA decode may come back (one WMA frame).
WMA_SHORT_FRAMES = 2048


def pad_wave(blob: bytes, extra: int) -> bytes:
    """A RIFF WAVE with `extra` bytes of silence appended to its data chunk (sizes rewritten)."""
    offset = 12
    while offset + 8 <= len(blob):
        tag, size = struct.unpack_from("<4sI", blob, offset)
        if tag == b"data":
            end = offset + 8 + size
            out = bytearray(blob[:end]) + bytes(extra) + blob[end:]
            struct.pack_into("<I", out, offset + 4, size + extra)
            struct.pack_into("<I", out, 4, len(out) - 8)
            return bytes(out)
        offset += 8 + size + (size & 1)
    return blob


def wav_data_bytes(blob: bytes) -> int:
    """
    The size of a RIFF WAVE's data chunk.

    Not a fixed offset: ffmpeg writes a LIST chunk before the data, so assuming
    a 44-byte header reads the wrong number and rejects every good decode.
    """
    offset = 12
    while offset + 8 <= len(blob):
        tag, size = struct.unpack_from("<4sI", blob, offset)
        if tag == b"data":
            return size
        offset += 8 + size + (size & 1)
    return 0


def wave_length(blob: bytes) -> tuple[int, int] | None:
    """
    (frames, rate) of a RIFF WAVE: the `fact` count for a compressed one (MS-ADPCM), else the data
    size over the block alignment. None if either chunk is missing.
    """
    fmt = fact = data = None
    offset = 12
    while offset + 8 <= len(blob):
        tag, size = struct.unpack_from("<4sI", blob, offset)
        if tag == b"fmt " and fmt is None:
            fmt = blob[offset + 8:offset + 8 + 16]
        elif tag == b"fact" and fact is None and size >= 4:
            fact = struct.unpack_from("<I", blob, offset + 8)[0]
        elif tag == b"data" and data is None:
            data = size
        offset += 8 + size + (size & 1)
    if fmt is None or len(fmt) < 16 or data is None:
        return None
    _tag, _channels, rate, _bps, align, _bits = struct.unpack("<HHIIHH", fmt)
    if fact is not None:
        return fact, rate
    return (data // align if align else 0), rate


#: Samples per FLAC frame the engine decodes. Black Ops II's streamed bank reader works in fixed
#: 1,024-sample blocks; ffmpeg's default at 48 kHz is 4,608, and those played as static (zombie_coast
#: v78: 1,957 of 2,105 `.sabs` entries, the music Easter egg among them).
FLAC_BLOCK_SIZE = 1024


def flac_streaminfo(blob: bytes) -> tuple[int, int, int, int, int] | None:
    """(min block, max block, rate, channels, total samples) from a FLAC's STREAMINFO, or None."""
    if len(blob) < 42 or blob[:4] != b"fLaC" or blob[4] & 0x7F != 0:
        return None
    min_block, max_block = struct.unpack_from(">HH", blob, 8)
    packed = int.from_bytes(blob[18:26], "big")
    return (min_block, max_block, packed >> 44, ((packed >> 41) & 7) + 1, packed & ((1 << 36) - 1))


# ---------------------------------------------------------------------------
# alias rows
# ---------------------------------------------------------------------------


def row_problem(row: dict[str, str]) -> str | None:
    """Why Black Ops II's loader would reject this alias row, or None."""
    for column, allowed in ENUM_COLUMNS.items():
        if column not in row:
            continue
        value = (row.get(column) or "").strip()
        if value not in allowed:
            return f"{column}={value!r}"
    return None


def clear_hash_columns(row: dict[str, str]) -> dict[str, str]:
    """
    A copy of `row` with the source's raw hash numbers removed. A `Duck` the dumper wrote as a
    snapshot's name or `@id` stays: `carry_ducks` resolves it against the ducks the banks ship.
    """
    out = dict(row)
    for column in HASH_COLUMNS:
        if column not in out:
            continue
        value = (out[column] or "").strip()
        if column == "Duck" and value and not value.isdigit():
            continue
        out[column] = ""
    return out


def _duck_sources(roots: Iterable[Path]) -> dict[int, Path]:
    """Every `.duk` the dumps carry, by the id Black Ops II looks a duck up by (its name's hash)."""
    from codport.bo2.donor_sounds import snd_hash

    found: dict[int, Path] = {}
    for root in roots:
        for path in sorted((Path(root) / "soundbank" / "ducks").glob("*.duk")):
            found.setdefault(snd_hash(path.stem), path)
    return found


def alias_t5_records(path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """(alias name, file) and (alias name, "") -> the dumper's Black Ops record of that alias (its `t5` block)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for alias in data.get("aliases") or []:
        t5 = alias.get("t5")
        name = str(alias.get("name") or "").strip().lower()
        if not t5 or not name:
            continue
        out.setdefault((name, str(alias.get("file") or "").replace("\\", "/").strip().lower()), t5)
        out.setdefault((name, ""), t5)
    return out


def t5_record(records: dict[tuple[str, str], dict[str, Any]], row: dict[str, str]) -> dict[str, Any] | None:
    name = (row.get("Name") or "").strip().lower()
    source = (row.get("FileSource") or "").replace("\\", "/").strip().lower()
    return records.get((name, source)) or records.get((name, ""))


def _alias_snapshot_groups(roots: Iterable[Path]) -> dict[str, int]:
    """Alias name -> the Black Ops snapshot group it sat in (the dumper's `<bank>.sndpkg.json`)."""
    out: dict[str, int] = {}
    for root in roots:
        for path in sorted((Path(root) / "soundbank").glob("*.sndpkg.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for alias in data.get("aliases") or []:
                group = (alias.get("t5") or {}).get("snapshotGroup")
                if alias.get("name") and group is not None:
                    out.setdefault(str(alias["name"]).lower(), int(group))
    return out


#: Ducks the port keeps lighter than Black Ops' data, by the user's ear against the original: zombie_coast's
#: egg dialogue takes everything else to 0.2 within 1000 units in the data, where the user hears Black Ops
#: keep the zombies, guns and weather audible ("keep it but make it much lighter", 2026-09-29).
DUCK_FLOORS: dict[str, float] = {"zmb_coast_egg": 0.7}


def _floor_duck(duck: dict[str, Any], name: str) -> dict[str, Any]:
    floor = DUCK_FLOORS.get(name)
    if floor is not None:
        for value in duck.get("values") or []:
            value["attenuation"] = max(float(value.get("attenuation", 1.0)), floor)
    return duck


def _weigh_duck(duck: dict[str, Any], members: dict[str, dict[int, int]],
                own: dict[str, set[int]] | None = None) -> dict[str, Any]:
    """
    A duck's per-group attenuation, from what the Black Ops snapshot did to the aliases the port ships.

    The dumper weighs a snapshot by the bank that defines it; code_post_gfx's global ones (plot_dialog
    under story dialogue, whizby_duck) sit in the UI bank, so ambience came out untouched there where
    Black Ops took it to 0.85. A duck group none of the shipped aliases fall in keeps the dumper's value.
    """
    raw = (duck.get("t5") or {}).get("attenuation")
    if not raw:
        return duck
    for value in duck.get("values") or []:
        groups = members.get(str(value.get("duckGroup")))
        if not groups:
            continue
        total = sum(n for g, n in groups.items() if 0 <= g < len(raw))
        if total:
            value["attenuation"] = sum(float(raw[g]) * n for g, n in groups.items() if 0 <= g < len(raw)) / total
        # The sounds that apply this duck are never turned down by it further than Black Ops turned
        # their own snapshot group. Averaged in with the rest of snp_voice, zombie_coast's egg dialogue
        # (Black Ops group 18, left at 1.0 by zmb_coast_egg) ducked itself with everything else to 0.2
        # and nothing could be heard until it ended (v129).
        mine = [float(raw[g]) for g in (own or {}).get(str(value.get("duckGroup")), set()) if 0 <= g < len(raw)]
        if mine:
            value["attenuation"] = max(float(value.get("attenuation", 1.0)), max(mine))
    return duck


def carry_ducks(banks: dict[str, list[dict[str, str]]], roots: Iterable[Path], own_roots: Iterable[Path],
                target_dir: Path) -> dict[str, Any]:
    """
    Ship the ducks the rows name, and the map's own snapshots, as Black Ops II ducks.

    Black Ops ducked through snapshots: an alias's `duck` applies one while it plays (story dialogue
    applies `plot_dialog`, the egg song `zmb_coast_egg`, the Scavenger's blast `zmb_ubersniper_explo`).
    The fork's dumper writes them as `.duk` files and the cell as the snapshot's name, or its `@id`
    when another bank defines it (code_post_gfx's global ones) -- Black Ops' id is Black Ops II's
    hash of the name. Black Ops II finds a duck by id among all loaded banks, so every duck goes in
    the `.all` bank's list. A cell no shipped duck answers is cleared. zombie_coast v74 shipped none.
    """
    from codport.bo2.donor_sounds import snd_hash

    roots = list(roots)
    sources = _duck_sources(roots)
    own = set(_duck_sources(own_roots))
    snapshot_groups = _alias_snapshot_groups(roots)
    members: dict[str, dict[int, int]] = {}
    for rows in banks.values():
        for row in rows:
            group = snapshot_groups.get((row.get("Name") or "").strip().lower())
            duck_group = (row.get("DuckGroup") or "").strip()
            if group is not None and duck_group:
                counts = members.setdefault(duck_group, {})
                counts[group] = counts.get(group, 0) + 1
    used: set[int] = set()
    triggers: dict[int, dict[str, set[int]]] = {}   # duck -> Black Ops II group -> its sounds' Black Ops groups
    cleared = 0
    for rows in banks.values():
        for row in rows:
            value = (row.get("Duck") or "").strip()
            if not value:
                continue
            duck_id = int(value[1:], 16) if value.startswith("@") else snd_hash(value)
            if duck_id in sources:
                row["Duck"] = sources[duck_id].stem
                used.add(duck_id)
                group = snapshot_groups.get((row.get("Name") or "").strip().lower())
                duck_group = (row.get("DuckGroup") or "").strip()
                if group is not None and duck_group:
                    triggers.setdefault(duck_id, {}).setdefault(duck_group, set()).add(group)
            else:
                row["Duck"] = ""
                cleared += 1
    shipped = sorted(used | (own & set(sources)), key=lambda i: sources[i].stem)
    if not shipped:
        return {"ducks": [], "cleared": cleared}
    all_bank = next((b for b in sorted(banks) if b.endswith(".all")), None) or sorted(banks)[0]
    (target_dir / "ducks").mkdir(parents=True, exist_ok=True)
    for duck_id in shipped:
        try:
            duck = json.loads(sources[duck_id].read_text(encoding="utf-8"))
        except (OSError, ValueError):
            shutil.copy2(sources[duck_id], target_dir / "ducks" / sources[duck_id].name)
            continue
        (target_dir / "ducks" / sources[duck_id].name).write_text(
            json.dumps(_floor_duck(_weigh_duck(duck, members, triggers.get(duck_id)), sources[duck_id].stem), indent=4), encoding="utf-8")
    (target_dir / f"{all_bank}.ducklist.csv").write_text(
        "name\n" + "".join(f"{sources[i].stem}\n" for i in shipped), encoding="utf-8")
    return {"ducks": [sources[i].stem for i in shipped], "cleared": cleared, "bank": all_bank}


#: Black Ops' alias reverb sends, onto Black Ops II's. Measured 2026-09-26: zombie_coast's 3,272 Black
#: Ops rows have a median send of 94 (quartiles 90 / 94 / 97, nearly everything near full), stock
#: zm_nuked's 10,550 a median of 40 (30 / 40 / 60). Carried unchanged, the map played almost dry-less
#: ("like really reverbed", zombie_coast v71). The scale puts Black Ops' median on Black Ops II's; it
#: is a mapping of two distributions, not a decoded formula, and wants checking by ear.
REVERB_SEND_SCALE = 40.0 / 94.0


def scale_reverb_send(row: dict[str, str]) -> dict[str, str]:
    """`row` with its `ReverbSend` on Black Ops II's scale (REVERB_SEND_SCALE)."""
    value = (row.get("ReverbSend") or "").strip()
    try:
        send = float(value)
    except ValueError:
        return row
    out = dict(row)
    out["ReverbSend"] = f"{send * REVERB_SEND_SCALE:.4f}"
    return out


def flac_name(file_source: str) -> str:
    """Where this alias's audio is written inside zone_raw."""
    return os.path.splitext(file_source.replace("\\", "/"))[0] + ".flac"


def audio_name(file_source: str, storage: str) -> str:
    """
    The file a row's audio is written to: 16-bit PCM WAV for a loaded or primed alias, FLAC for a
    streamed one.

    Black Ops II's loaded banks hold only raw PCM (format 0); FLAC there plays as static. Primed
    aliases go into the loaded bank too (zombie_coast v48: George's three primed sounds were the
    only FLAC left in `zmb_coast.all.sabl`).
    """
    stem = os.path.splitext(file_source.replace("\\", "/"))[0]
    return stem + (".wav" if (storage or "").strip().lower() in ("loaded", "primed") else ".flac")


def reusable_audio(target: Path) -> bool:
    """
    Whether a file written by an earlier conversion can stand: non-empty, and for FLAC encoded in
    FLAC_BLOCK_SIZE blocks at OUTPUT_RATE (builds before v79 wrote ffmpeg's default 4,608).
    """
    try:
        if not target.is_file() or not target.stat().st_size:
            return False
        if target.suffix.lower() != ".flac":
            return True
        with target.open("rb") as handle:
            info = flac_streaminfo(handle.read(64))
    except OSError:
        return False
    return info is not None and info[:3] == (FLAC_BLOCK_SIZE, FLAC_BLOCK_SIZE, OUTPUT_RATE)


def canonical_wav(blob: bytes, frames: int | None = None) -> bytes:
    """
    The same PCM with exactly the 44-byte RIFF/fmt/data header OpenAssetTools' bank writer
    assumes (it strips sizeof(WavHeader) = 44 bytes and takes the rest as samples).

    The data is trimmed or padded with silence to `frames` whole frames (the source's frame count
    at the output rate), or to whole frames if not given: a bank entry's frame count and its byte
    size must agree, and a resampler can come back a sample long or short.
    """
    fmt = data = None
    at = 12
    while at + 8 <= len(blob):
        tag, size = struct.unpack_from("<4sI", blob, at)
        body = blob[at + 8:at + 8 + size]
        if tag == b"fmt " and fmt is None:
            fmt = body[:16]
        elif tag == b"data" and data is None:
            data = body
        at += 8 + size + (size & 1)
    if fmt is None or data is None:
        raise ValueError("not a PCM WAVE")
    align = struct.unpack_from("<H", fmt, 12)[0] if len(fmt) >= 14 else 0
    if align:
        data = data[:len(data) // align * align]
        want = len(data) if frames is None else frames * align
        data = data[:want] + bytes(max(0, want - len(data)))
    return (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt
            + b"data" + struct.pack("<I", len(data)) + data)


# ---------------------------------------------------------------------------
# sources
# ---------------------------------------------------------------------------


def index_archives(archives: Iterable[Path]) -> dict[str, tuple[Path, str]]:
    """Every `.wav` in the game's loose archives, by lowercase path."""
    index: dict[str, tuple[Path, str]] = {}
    for archive in archives:
        try:
            with zipfile.ZipFile(archive) as zf:
                entries = zf.namelist()
        except (zipfile.BadZipFile, OSError):
            continue
        for entry in entries:
            if entry.lower().endswith(".wav"):
                index[entry.replace("\\", "/").lower()] = (archive, entry)
    return index


def loaded_codecs(manifest: Path) -> dict[str, dict[str, Any]]:
    """The codec header of each sound the dumper could not write as WAV."""
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for entry in data.get("uncarried", []):
        codec = entry.get("codec")
        name = entry.get("file")
        if codec and name:
            out[name.replace("\\", "/").lower()] = codec
    return out


@dataclass(slots=True)
class AudioSource:
    """Where one alias's audio comes from and how to read it."""

    kind: str  # "archive" | "adpcm" | "wma" | "wave"
    path: Path
    entry: str = ""
    codec: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# the build
# ---------------------------------------------------------------------------


@dataclass
class SourceAudioResult:
    banks: dict[str, dict[str, int]] = field(default_factory=dict)
    aliases: set[str] = field(default_factory=set)
    files_converted: int = 0
    files_reused: int = 0
    dropped: dict[str, int] = field(default_factory=dict)
    problems: list[tuple[str, str]] = field(default_factory=list)
    defined: set[str] = field(default_factory=set)
    """Every alias name the source defines in a bank read here (lower case): what the source could play."""
    common: dict[str, list[str]] = field(default_factory=dict)
    ducks: dict[str, Any] = field(default_factory=dict)
    #: Rows moved to Black Ops' group level (codport.bo2.sound_levels), and those the 100 dBSPL ceiling cut short.
    levelled: int = 0
    level_clipped: int = 0
    #: Rows whose Black Ops record carries no curves: dumped by an Unlinker older than the curve records.
    uncurved: int = 0
    """What carry_ducks shipped: the ducks, the bank listing them, the cells no duck answered."""
    """Shared source bank -> the aliases carried from it into the map's banks."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "banks": self.banks,
            "common": self.common,
            "alias_count": len(self.aliases),
            "files_converted": self.files_converted,
            "files_reused": self.files_reused,
            "dropped": self.dropped,
            "problems": self.problems[:40],
            "problem_count": len(self.problems),
            "ducks": self.ducks,
            "runtime_verified": False,
        }


class SourceAudioBuilder:
    """Decodes the source game's audio into a zone_raw folder."""

    def __init__(
        self,
        ffmpeg: Path,
        extraction: Path,
        zone_raw: Path,
        archives: Iterable[Path] = (),
        scratch: Path | None = None,
        archive_index: dict[str, tuple[Path, str]] | None = None,
    ) -> None:
        self.ffmpeg = Path(ffmpeg)
        self.extraction = Path(extraction)
        self.zone_raw = Path(zone_raw)
        self.archive_index = archive_index if archive_index is not None else index_archives(archives)
        self.scratch = Path(scratch or (self.zone_raw.parent / ".source_audio_tmp"))
        self._codecs: dict[str, dict[str, Any]] = {}
        #: Further folders holding the source game's loose audio by its own path (World at War's mod
        #: tools `raw`, codport.convert.t4_sound). Empty for Black Ops.
        self.extra_roots: list[Path] = []
        #: World at War: a plain T4 dump writes loaded audio without the `sound/` folder its aliases name
        #: (`<root>/sfx/...`), and its `.xwma` files under the alias's `.wav` name. Off for Black Ops.
        self.t4_layout = False

    def load_manifest(self, bank: str) -> None:
        self._codecs.update(loaded_codecs(self.extraction / "soundbank" / f"{bank}.sndpkg.json"))

    def locate(self, file_source: str) -> AudioSource | None:
        """The audio behind one `FileSource`, wherever the source game keeps it."""
        key = file_source.replace("\\", "/").lower()
        # Streamed sounds are only in the archives, and a localized bank's rows
        # name them without their language folder.
        for candidate in (key, "english/" + key):
            found = self.archive_index.get(candidate)
            if found:
                return AudioSource("archive", found[0], found[1])
        codec = self._codecs.get(key)
        if codec:
            for suffix, kind in ((".msadpcm", "adpcm"), (".wma", "wma")):
                raw = self.extraction / "sound_raw" / (file_source + suffix)
                if raw.is_file():
                    return AudioSource(kind, raw, codec=codec)
        loose = self.extraction / file_source
        if loose.is_file():
            return AudioSource("wave", loose)
        if not self.t4_layout:
            return None
        # World at War's loaded WMA audio is dumped as `<name>.xwma` (B2W) under the alias's `.wav` name;
        # ffmpeg reads the container by its contents.
        relative = file_source.replace("\\", "/")
        bare = relative[len("sound/"):] if relative.lower().startswith("sound/") else relative
        for root, path in ((self.extraction, relative), (self.extraction, bare),
                           *((Path(r), relative) for r in self.extra_roots)):
            candidate = Path(root) / path
            for found in (candidate, candidate.with_suffix(".xwma")):
                if found.is_file():
                    return AudioSource("wave", found)
        return None

    def _wave_for(self, source: AudioSource, temp: Path) -> tuple[bytes, int] | str:
        """A container ffmpeg can read, or why the audio cannot be decoded."""
        if source.kind == "archive":
            with zipfile.ZipFile(source.path) as zf:
                blob = zf.read(source.entry)
            if blob[:4] == b"RIFF":
                # World at War keeps its streamed audio in the archives as complete WAVE files (MS-ADPCM
                # or PCM), which ffmpeg reads as they are. Black Ops' entries carry a snd_asset header.
                return blob, 0
            header = read_streamed(blob)
            if header is None:
                return "unreadable streamed header"
            if header.format != FORMAT_MSADPCM:
                return f"streamed format {header.format} not decoded"
            return adpcm_wave(
                header.frame_count, header.frame_rate, header.channel_count, header.frames(blob)
            )
        if source.kind == "adpcm":
            codec = source.codec
            return adpcm_wave(
                int(codec.get("frameCount") or 0),
                int(codec.get("frameRate") or 48000),
                int(codec.get("channelCount") or 1),
                source.path.read_bytes(),
            )
        if source.kind == "wma":
            return self._decode_wma(source, temp)
        return source.path.read_bytes(), 0

    def _decode_wma(self, source: AudioSource, temp: Path) -> tuple[bytes, int] | str:
        """
        Decode WMA v2 frames by finding a bit rate that reads them cleanly.

        A clip of one or two packets comes back one sub-frame (512 samples) short at every rate that
        reads it without an error -- the decoder holds its last sub-frame back -- so no rate matched
        the stored frame count and the clip was left out (zombie_coast v77: 78 of them, among them
        the Wunder Waffe's, the Scavenger's reload, the Ray Gun's raise, the sticky grenade's). An
        exact decode still wins; failing one, the first clean decode no more than WMA_SHORT_FRAMES
        short is taken and padded with silence -- the same first rate an exact decode takes for
        clips of that rate and channel count (6000 mono at 44.1 kHz, 12000 stereo at 48 kHz).
        """
        data = source.path.read_bytes()
        channels = max(1, int(source.codec.get("channelCount") or 1))
        wanted = int(source.codec.get("frameCount") or 0)
        pcm = temp.with_suffix(".pcm.wav")
        short: bytes | None = None
        try:
            for bitrate in WMA_BITRATES:
                temp.write_bytes(xwma_wave(source.codec, data, bitrate))
                result = self._ffmpeg(temp, pcm, ["-c:a", "pcm_s16le"])
                if result is not None or not pcm.is_file():
                    continue
                # A wrong rate can still "succeed" while truncating the stream,
                # so the decode only counts when every frame came back.
                blob = pcm.read_bytes()
                frames = wav_data_bytes(blob) // (2 * channels)
                if abs(frames - wanted) <= 1:
                    return blob, 0
                if short is None and 0 < wanted - frames <= WMA_SHORT_FRAMES:
                    short = pad_wave(blob, (wanted - frames) * 2 * channels)
        finally:
            pcm.unlink(missing_ok=True)
        if short is not None:
            return short, 0
        return "no WMA bit rate decodes cleanly"

    def _ffmpeg(self, source: Path, target: Path, args: list[str]) -> str | None:
        """Run ffmpeg; None on success, else the message. stderr means failure."""
        argv = [str(self.ffmpeg), "-y", "-v", "error", "-i", str(source), *args, str(target)]
        # Called once per audio file -- thousands of times for a map with voice
        # lines -- so this deliberately bypasses the logging ProcessRunner.
        try:
            done = subprocess.run(argv, capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.SubprocessError) as exc:
            return f"ffmpeg: {exc}"
        if done.returncode != 0 or done.stderr.strip():
            return "ffmpeg: " + (done.stderr.strip()[:200] or f"exit {done.returncode}")
        return None

    def convert(self, source: AudioSource, target: Path) -> str | None:
        """Write `target` at 48 kHz: FLAC, or 16-bit PCM WAV for a `.wav` target. None on success."""
        target.parent.mkdir(parents=True, exist_ok=True)
        self.scratch.mkdir(parents=True, exist_ok=True)
        temp = self.scratch / (f"{abs(hash(str(target))):016x}.wav")
        try:
            wave = self._wave_for(source, temp)
            if isinstance(wave, str):
                return wave
            blob, error = wave
            temp.write_bytes(blob)
            # Resample to 16-bit PCM at 48 kHz first, holding the length to the source's frame count
            # at that rate; the FLAC, if any, is encoded from this exact PCM.
            length = wave_length(blob)
            frames = round(length[0] * OUTPUT_RATE / length[1]) if length and length[1] else None
            pcm = temp.with_suffix(".48k.wav")
            problem = self._ffmpeg(temp, pcm, ["-ar", str(OUTPUT_RATE), "-sample_fmt", "s16", "-c:a", "pcm_s16le",
                                               "-map_metadata", "-1", "-fflags", "+bitexact"])
            if problem:
                target.unlink(missing_ok=True)
                return problem
            try:
                pcm.write_bytes(canonical_wav(pcm.read_bytes(), frames))
            except (OSError, ValueError, struct.error) as exc:
                target.unlink(missing_ok=True)
                return f"wav: {exc}"
            if target.suffix.lower() == ".wav":
                shutil.move(str(pcm), str(target))
            else:
                problem = self._ffmpeg(pcm, target, ["-c:a", "flac", "-frame_size", str(FLAC_BLOCK_SIZE),
                                                     "-map_metadata", "-1", "-fflags", "+bitexact"])
                if problem:
                    target.unlink(missing_ok=True)
                    return problem
                info = flac_streaminfo(target.read_bytes()[:64]) if target.is_file() else None
                if info is None or info[:3] != (FLAC_BLOCK_SIZE, FLAC_BLOCK_SIZE, OUTPUT_RATE) or (
                        frames is not None and info[4] != frames):
                    target.unlink(missing_ok=True)
                    return f"flac: unexpected STREAMINFO {info}"
            if not target.is_file() or not target.stat().st_size:
                return "ffmpeg wrote nothing"
            if error > ADPCM_SIZE_TOLERANCE:
                return f"block layout off by {error} bytes"
            return None
        finally:
            temp.unlink(missing_ok=True)
            temp.with_suffix(".48k.wav").unlink(missing_ok=True)


#: The source game's shared zones, by game mode, whose sound banks every map of that mode plays
#: from (`zone/<folder>/<zone>.ff`).
COMMON_SOUND_ZONES: dict[str, dict[str, tuple[str, ...]]] = {
    # code_post_gfx: Black Ops' global ducks live in its spl_ui bank (221 snapshots: plot_dialog under
    # story dialogue, projectile_close, whizby_duck, duck_music_3d, the guns' 3p ducks).
    "t5": {"zm": ("common/common_zombie", "english/en_common_zombie", "common/code_post_gfx")},
}
#: 2: the Black Ops dumper decodes the alias flag word (codport-oat-fork 20260926d): 2d/3d, volume
#: group, bus, limit and randomize types. Version 1 dumps wrote every alias 3d on grp_ambience, and
#: Black Ops' 2d sounds -- the player's own shots and reloads, UI, music -- played at a range of 0.
#: 3: the dumper writes each bank's snapshots as Black Ops II ducks (`<bank>.ducklist.csv`,
#: `ducks/<name>.duk`) and an alias's `Duck` as the snapshot's name or `@id`.
#: 4: each alias's own Black Ops falloff curves in its `t5` record (codport.bo2.sound_curves).
#: 5: the same, re-dumped: 4 was cached by a toolchain still pinned to the previous Unlinker.
COMMON_SOUND_VERSION = 5
_COMMON_MARKER = ".codport_sound.json"


def ensure_common_sound(unlinker: Path | None, runner: Any, game_root: Path | None, cache_root: Path,
                        game: str, mode: str) -> list[Path]:
    """
    The source game's shared sound banks for `mode`, dumped once into the cache (`--include-assets
    soundbank`: the alias tables, the codec manifest, the loaded audio frames).

    The cache sits under the user's local app data rather than a project: a dump at a deep path loses
    files to Windows' 260-character limit (`sound_raw/sound/wpn/energy/thundergun/...`).
    """
    roots: list[Path] = []
    for zone in COMMON_SOUND_ZONES.get(game, {}).get(mode, ()):
        folder = Path(cache_root) / "source_sound" / game / zone.rsplit("/", 1)[-1]
        try:
            ready = json.loads((folder / _COMMON_MARKER).read_text(encoding="utf-8")).get("version") == COMMON_SOUND_VERSION
        except (OSError, ValueError):
            ready = False
        if not ready:
            source = Path(game_root) / "zone" / f"{zone}.ff" if game_root else None
            if unlinker is None or not Path(unlinker).is_file() or source is None or not source.is_file():
                continue
            staging = folder.with_name(f"{folder.name}.partial")
            if staging.exists():
                shutil.rmtree(staging)
            staging.mkdir(parents=True)
            runner.run([unlinker, "--include-assets", "soundbank", "-o", staging, source],
                       timeout=1800, label=f"common_sound_{folder.name}")
            if not any((staging / "soundbank").glob("*.aliases.csv")):
                shutil.rmtree(staging, ignore_errors=True)
                continue
            (staging / _COMMON_MARKER).write_text(json.dumps({"version": COMMON_SOUND_VERSION, "zone": zone}),
                                                 encoding="utf-8")
            if folder.exists():
                shutil.rmtree(folder)
            staging.rename(folder)
        roots.append(folder)
    return roots


def _common_roots(context: Any, engine: str) -> list[Path]:
    """The shared banks' dumps for this map's game and mode; empty when they cannot be had."""
    toolchain = getattr(context, "toolchain", None)
    if toolchain is None or not hasattr(toolchain, "source_unlinker"):
        return []
    try:
        mode = context.config.gamemode()
    except AttributeError:
        return []
    install = getattr(toolchain, "games", {}).get(engine)
    from codport.bo2.db import default_cache_path

    if engine == "t4":
        # World at War's shared zones need the T4 Unlinker and its own alias tables (codport.convert.t4_sound).
        from codport.convert.t4_sound import ensure_t4_common_sound

        t4 = getattr(toolchain, "t4_unlinker", None)
        try:
            return ensure_t4_common_sound(t4.path if t4 is not None and t4.available else None, toolchain.runner,
                                          install.root if install else None, default_cache_path().parent, mode)
        except OSError:
            return []
    tool = toolchain.source_unlinker()

    try:
        return ensure_common_sound(tool.path if tool.available else None, toolchain.runner,
                                   install.root if install else None, default_cache_path().parent, engine, mode)
    except OSError:
        return []


def source_banks(package: Any) -> dict[tuple[str, str], None]:
    """The (extraction root, bank name) pairs the source map's aliases came from."""
    banks: dict[tuple[str, str], None] = {}
    for alias in getattr(package, "sounds", {}).values():
        for record in alias.extras.get("oat_rows", []):
            root, bank = record.get("root"), record.get("bank")
            if root and bank:
                banks[(root, bank)] = None
    return banks


def build_source_audio(package: Any, context: Any, zone: Any, findings: Any,
                       progress: Any = None) -> set[str]:
    """
    Rebuild the source map's own sound banks, and list them in the zone.

    Returns the alias names that were built, so the alias-substitution pass
    leaves them alone. An empty set means the map's audio still has to be
    substituted -- the caller is unchanged either way.
    """
    engine = getattr(getattr(package, "source", None), "engine", "")
    banks = source_banks(package)
    if not banks:
        return set()
    if engine not in VERIFIED_ENGINES:
        findings.emit(
            "SND_SOURCE_AUDIO_UNVERIFIED", Category.SOUND, Severity.INFO,
            f"{engine or 'unknown'} audio containers are not decoded here; "
            "aliases will be substituted instead",
        )
        return set()

    ffmpeg = getattr(context.toolchain, "ffmpeg", None)
    if ffmpeg is None or not ffmpeg.available:
        findings.emit(
            "SND_SOURCE_AUDIO_NO_FFMPEG", Category.SOUND, Severity.WARNING,
            "ffmpeg was not found, so the source game's own audio cannot be decoded; "
            "its aliases are substituted with Black Ops II audio instead",
        )
        return set()

    from codport.convert.map_shell import all_iwd_archives

    install = getattr(context.toolchain, "games", {}).get(engine)
    # A custom map's own IWDs (its sounds) come after the install's, as the game mounts them.
    archives = all_iwd_archives(install.root if install else None,
                                getattr(getattr(context.workspace, "config", None), "source_path", ""))
    if not archives:
        findings.emit(
            "SND_SOURCE_AUDIO_NO_ARCHIVES", Category.SOUND, Severity.WARNING,
            f"the {engine} install was not found, so streamed audio (music, "
            "announcers, voice lines) cannot be read; only audio carried in the "
            "fastfile is rebuilt",
        )

    result = SourceAudioResult()
    zone_raw = context.workspace.zone_raw
    builders: dict[str, SourceAudioBuilder] = {}
    # World at War: a custom map's own aliases often name the stock audio its shared zones carry, so the
    # map's builder looks there too (and in the mod tools' raw audio). Black Ops' banks carry their own.
    t4_roots: list[Path] = []
    if engine == "t4":
        from codport.convert.t4_sound import mod_tools_raw_roots

        t4_roots = [*_common_roots(context, engine), *mod_tools_raw_roots()]
    plan: dict[str, tuple[SourceAudioBuilder, AudioSource, Path]] = {}
    written: dict[str, tuple[SourceAudioBuilder, list[str], list[dict[str, str]]]] = {}

    for root, bank in banks:
        builder = builders.get(root)
        if builder is None:
            builder = builders[root] = SourceAudioBuilder(
                ffmpeg.require(), Path(root), zone_raw, archives,
                scratch=context.workspace.path("scratch", "source_audio"),
            )
            if engine == "t4":
                builder.extra_roots = list(t4_roots)
                builder.t4_layout = True
        builder.load_manifest(bank)
        planned = _plan_bank(builder, Path(root), bank, zone_raw, plan, result)
        if planned is not None:
            written[bank] = (builder, *planned)

    common_roots: list[Path] = []
    if written:
        from codport.convert.sound import script_strings

        index = next(iter(builders.values())).archive_index
        # The carried Black Ops weapons' sounds (their fields and their animations' notetracks,
        # codport.convert.t5_weapons) are wanted as much as the scripts' own.
        wanted = script_strings(package) | set(context.scratch.get("t5_weapon_sounds") or ())
        # Every animation's sound notetracks, not only the weapons': George's steps (`fly_step_engineer` on his
        # run cycles) and his swings were in Black Ops' common bank and never carried (v175: "George has no
        # footsteps sounds").
        from codport.convert.t5_weapons import sound_notetracks

        extracted = getattr(getattr(context, "workspace", None), "extracted", None)
        xanim_dir = Path(extracted) / "xanim" if extracted else None
        for anim in sorted(xanim_dir.glob("*.cpxa")) if xanim_dir is not None and xanim_dir.is_dir() else []:
            try:
                wanted |= sound_notetracks(anim.read_bytes())
            except OSError:
                continue
        common_roots = _common_roots(context, engine)
        def common_builder(root: Path) -> SourceAudioBuilder:
            built = SourceAudioBuilder(ffmpeg.require(), root, zone_raw, archive_index=index,
                                       scratch=context.workspace.path("scratch", "source_audio"))
            if engine == "t4":
                from codport.convert.t4_sound import mod_tools_raw_roots

                built.extra_roots = mod_tools_raw_roots()
                built.t4_layout = True
            return built

        _plan_common(common_roots, wanted, written, plan, result, common_builder, zone_raw)
    context.scratch["source_alias_universe"] = set(result.defined)

    if not plan and not any(rows for _, _, rows in written.values()):
        return set()

    if progress is not None:
        progress.stage("Convert", f"decoding {len(plan)} source audio files")

    todo = [(name, builder, src, target) for name, (builder, src, target) in plan.items()
            if not reusable_audio(target)]
    result.files_reused = len(plan) - len(todo)
    failed: set[str] = set()

    def run(job: tuple[str, SourceAudioBuilder, AudioSource, Path]) -> tuple[str, str | None]:
        name, builder, src, target = job
        return name, builder.convert(src, target)

    if todo:
        workers = max(1, os.cpu_count() or 4)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for name, problem in pool.map(run, todo):
                if problem is None:
                    result.files_converted += 1
                    continue
                result.problems.append((name, problem))
                failed.add(name)

    own_roots = [Path(root) for root in builders]
    result.ducks = carry_ducks({bank: rows for bank, (_, _, rows) in written.items()},
                               [*own_roots, *common_roots], own_roots, zone_raw / "soundbank")
    linked = _write_banks(written, failed, zone_raw, zone, result)
    result.aliases = linked
    context.scratch["source_audio"] = result.to_dict()

    if result.problems:
        findings.emit(
            "SND_SOURCE_AUDIO_UNDECODED", Category.SOUND, Severity.WARNING,
            f"{len(result.problems)} source audio files could not be decoded and "
            "their aliases were left out of the bank",
        )
    if result.dropped:
        findings.emit(
            "SND_SOURCE_AUDIO_DROPPED", Category.SOUND, Severity.WARNING,
            "rows dropped from the source banks: "
            + ", ".join(f"{reason} x{count}" for reason, count in sorted(result.dropped.items())),
        )
    common = {bank: [a for a in names if a.lower() in {l.lower() for l in linked}]
              for bank, names in result.common.items()}
    if any(common.values()):
        findings.emit(
            "SND_COMMON_ALIASES_CARRIED", Category.SOUND, Severity.INFO,
            f"{sum(len(v) for v in common.values())} aliases the map's scripts play from the source "
            f"game's shared banks ({', '.join(sorted(common))}) carried into its own",
            detail={"aliases": {k: v[:60] for k, v in common.items()}},
        )
    if linked:
        findings.emit(
            "SND_SOURCE_AUDIO_BUILT", Category.SOUND, Severity.INFO,
            f"{len(linked)} of the source map's own aliases rebuilt as "
            f"{len(result.banks)} Black Ops II sound banks "
            f"({result.files_converted} files decoded, {result.files_reused} reused); "
            f"{result.levelled} rows moved to Black Ops' group levels"
            + (f" ({result.level_clipped} held at the 100 dBSPL ceiling)" if result.level_clipped else "")
            + "; runtime unverified",
        )
    if result.uncurved:
        findings.emit(
            "SND_T5_CURVES_MISSING", Category.SOUND, Severity.WARNING,
            f"{result.uncurved} Black Ops alias rows carry no falloff curves of their own, so they keep the "
            "dump's same-named Black Ops II curves (Black Ops' default fades far later than Black Ops II's)",
            likely_cause="the bank was dumped by an Unlinker older than the curve records -- check the "
                         "toolchain's world_unlinker path (toolchain.json) and the shared sound cache version",
        )
    return linked


def _plan_bank(
    builder: SourceAudioBuilder,
    root: Path,
    bank: str,
    zone_raw: Path,
    plan: dict[str, tuple[SourceAudioBuilder, AudioSource, Path]],
    result: SourceAudioResult,
) -> tuple[list[str], list[dict[str, str]]] | None:
    """Read one bank's alias CSV and decide what to convert and what to keep."""
    path = root / "soundbank" / f"{bank}.aliases.csv"
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            headers = list(reader.fieldnames or [])
            rows = list(reader)
    except OSError:
        return None
    if "Name" not in headers or "FileSource" not in headers:
        return None

    keep: list[dict[str, str]] = []
    curves = alias_t5_records(root / "soundbank" / f"{bank}.sndpkg.json")
    for row in rows:
        result.defined.add((row.get("Name") or "").strip().lower())
        row = _black_ops_mix(row, curves, result)
        planned = _plan_row(builder, bank, row, zone_raw, plan, result)
        if planned is not None:
            keep.append(planned)
    result.banks[bank] = {"rows_in": len(rows), "rows_kept": len(keep)}
    return headers, keep


def _black_ops_mix(row: dict[str, str], records: dict[tuple[str, str], dict[str, Any]],
                   result: SourceAudioResult) -> dict[str, str]:
    """
    `row` with its own Black Ops falloff curves (codport.bo2.sound_curves) and group level
    (codport.bo2.sound_levels): for the map's banks and the shared aliases carried into them alike (v150
    left the 4,361 carried shared rows on the dump's same-named curves).
    """
    t5 = t5_record(records, row)
    if t5 is not None and "dryCurve" not in t5:
        result.uncurved += 1
    row = apply_t5_curves(row, t5)
    levelled, clipped = apply_t5_level(row, t5)
    if levelled is not row:
        result.levelled += 1
        result.level_clipped += int(clipped)
    return levelled


def _plan_row(
    builder: SourceAudioBuilder,
    bank: str,
    row: dict[str, str],
    zone_raw: Path,
    plan: dict[str, tuple[SourceAudioBuilder, AudioSource, Path]],
    result: SourceAudioResult,
) -> dict[str, str] | None:
    """One alias row as it goes into the bank, its audio planned; None if it has to be dropped."""
    problem = row_problem(row)
    if problem:
        result.dropped[f"{bank}: unsupported {problem}"] = (
            result.dropped.get(f"{bank}: unsupported {problem}", 0) + 1
        )
        return None
    row = flat_alias_reach(footsteps_front(announcer_unlimited(scale_reverb_send(clear_hash_columns(row)))))
    file_source = (row.get("FileSource") or "").strip()
    if not file_source:
        return row
    source = builder.locate(file_source)
    if source is None:
        key = f"{bank}: audio not found"
        result.dropped[key] = result.dropped.get(key, 0) + 1
        return None
    name = audio_name(file_source, row.get("Storage", ""))
    plan.setdefault(name, (builder, source, zone_raw / name))
    row["FileSource"] = name
    row["Storage"] = bank_storage(row.get("Storage", ""))
    return row


#: Black Ops' zombies announcer, which the port plays through Black Ops II's leaderdialog (zombies_adapter).
ANNOUNCER_PREFIX = "zmb_vox_ann_"


def announcer_unlimited(row: dict[str, str]) -> dict[str, str]:
    """
    Black Ops' announcer lines outside the voice limit, as Black Ops II's own announcer (vox_zmba_*) is.

    Black Ops II starts the player's own reply ("Max Ammo!") as the announcer speaks; with VoiceLimit on, the
    voice limit stole the announcer's line and it cut off early (zombie_coast v164).
    """
    if (row.get("Name") or "").lower().startswith(ANNOUNCER_PREFIX) and "VoiceLimit" in row:
        row = dict(row, VoiceLimit="no")
    return row


#: The falloff distance Black Ops II's own 2D aliases carry (its fly_step_*: DistMaxDry/Wet 5000).
FLAT_DISTANCE = "5000"


def flat_alias_reach(row: dict[str, str]) -> dict[str, str]:
    """
    A 2D Black Ops alias with no falloff distance given one, as Black Ops II's own 2D aliases have.

    Black Ops left DistMaxDry/Wet 0 on unspatialised aliases (no falloff at all). Black Ops II still measures
    a 2D sound's distance when it is played at a point -- the engine plays a player's footstep at his feet,
    the listener is at his eye -- and 0 left every walking step silent (zombie_coast v164 to v166: only the
    script-played jump and landing sounds were heard).
    """
    if (row.get("PanType") or "").lower() != "2d":
        return row
    changed = dict(row)
    for key in ("DistMaxDry", "DistMaxWet"):
        try:
            if key in changed and float(changed[key] or 0) <= 0:
                changed[key] = FLAT_DISTANCE
        except ValueError:
            continue
    return changed


def footsteps_front(row: dict[str, str]) -> dict[str, str]:
    """
    A Black Ops footstep alias on the speakers Black Ops II plays its own footsteps on.

    Black Ops pans footsteps `fly_foot_all`; Black Ops II pans every one of its `fly_step_*` aliases `front`
    and keeps `fly_foot_all` for incidental foley. Played through the footstep tables, Black Ops' steps were
    "barely heard" (zombie_coast v165).
    """
    if (row.get("Name") or "").lower().startswith("fly_step_") and row.get("Pan") == "fly_foot_all":
        row = dict(row, Pan="front")
    return row


def bank_storage(storage: str) -> str:
    """
    The Storage a row is written with. A primed alias's audio goes into the loaded bank
    (audio_name), but Black Ops II looks a primed alias up among the streamed entries: "Unable to
    find sound bank entry for streamed sound" and silence (zombie_coast v145: George's beam and
    water exits). It is written as loaded, where its audio is.
    """
    return "loaded" if (storage or "").strip().lower() == "primed" else storage


def _read_bank(path: Path) -> tuple[list[str], list[dict[str, str]]] | None:
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            return list(reader.fieldnames or []), list(reader)
    except OSError:
        return None


def pick_common_aliases(rows: Iterable[dict[str, str]], wanted: Iterable[str], defined: Iterable[str]) -> list[str]:
    """
    The aliases of a shared bank to carry: every one the map's scripts name that its own banks do
    not define, with the aliases those name as their `Secondary` (lower case, sorted).
    """
    by_name: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        by_name.setdefault((row.get("Name") or "").strip().lower(), []).append(row)
    have = {d.lower() for d in defined}
    todo = [w.lower() for w in wanted if w.lower() in by_name and w.lower() not in have]
    picked: set[str] = set()
    while todo:
        name = todo.pop()
        if name in picked:
            continue
        picked.add(name)
        for row in by_name[name]:
            secondary = (row.get("Secondary") or "").strip().lower()
            if secondary and secondary in by_name and secondary not in have and secondary not in picked:
                todo.append(secondary)
    return sorted(picked)


def _plan_common(
    common_roots: Iterable[Path],
    wanted: set[str],
    written: dict[str, tuple[SourceAudioBuilder, list[str], list[dict[str, str]]]],
    plan: dict[str, tuple[SourceAudioBuilder, AudioSource, Path]],
    result: SourceAudioResult,
    make_builder: Any,
    zone_raw: Path,
) -> None:
    """
    Aliases the map's scripts play from the source game's shared banks, added to the map's own.

    A Black Ops zombies map plays its box, power switch and spawn sounds from `zmb_common` in
    common_zombie.ff; its own bank does not carry them (zombie_coast v52: zmb_box_move,
    zmb_switch_flip, zmb_turn_on, zmb_zombie_spawn were silent). A shared `.all` bank's rows join the
    map's `.all` bank, a localized one's the map's bank of the same language.
    """
    carried = set(result.defined)  # the map's own names, then each shared alias as it is added
    for root in common_roots:
        builder = None
        for path in sorted((Path(root) / "soundbank").glob("*.aliases.csv")):
            bank = path.name[: -len(".aliases.csv")]
            suffix = bank.split(".", 1)[1] if "." in bank else ""
            target = next((b for b in written if b.split(".", 1)[-1] == suffix), None)
            read = _read_bank(path)
            if read is None:
                continue
            _, rows = read
            result.defined.update((r.get("Name") or "").strip().lower() for r in rows)
            if target is None:
                continue
            picked = set(pick_common_aliases(rows, wanted, carried))
            carried |= picked
            if not picked:
                continue
            if builder is None:
                builder = make_builder(Path(root))
            builder.load_manifest(bank)
            records = alias_t5_records(Path(root) / "soundbank" / f"{bank}.sndpkg.json")
            added: list[str] = []
            for row in rows:
                name = (row.get("Name") or "").strip().lower()
                if name not in picked:
                    continue
                row = _black_ops_mix(row, records, result)
                planned = _plan_row(builder, bank, row, zone_raw, plan, result)
                if planned is not None:
                    written[target][2].append(planned)
                    added.append(planned.get("Name") or name)
            result.common[bank] = sorted(set(added))


def _write_banks(
    written: dict[str, tuple[SourceAudioBuilder, list[str], list[dict[str, str]]]],
    failed: set[str],
    zone_raw: Path,
    zone: Any,
    result: SourceAudioResult,
) -> set[str]:
    """
    Write the alias CSVs, copy the reverb tables, and list the banks.

    The ducks were shipped just before (carry_ducks): the loader fails a bank over any duck list
    entry whose `.duk` is absent, so the list names only files it wrote.
    """
    linked: set[str] = set()
    target_dir = zone_raw / "soundbank"
    target_dir.mkdir(parents=True, exist_ok=True)
    for bank, (builder, headers, rows) in written.items():
        rows = [r for r in rows if not r.get("FileSource") or r["FileSource"] not in failed]
        if not rows:
            result.banks.setdefault(bank, {})["rows_linked"] = 0
            continue
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=headers, lineterminator="\n", restval="", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        (target_dir / f"{bank}.aliases.csv").write_text(buffer.getvalue(), encoding="utf-8")
        result.banks.setdefault(bank, {})["rows_linked"] = len(rows)
        linked.update(r["Name"] for r in rows if r.get("Name"))
        reverbs = builder.extraction / "soundbank" / f"{bank}.reverbs.csv"
        if reverbs.is_file():
            shutil.copy2(reverbs, target_dir / reverbs.name)
        zone.add(AssetType.SOUND_BANK, bank)
    return linked
