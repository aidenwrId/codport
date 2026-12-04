"""
The weapon donor's sound aliases, merged into the port's own banks.

A zombies port borrows its weapons, their animations and Black Ops II's zombies scripts from a stock
zone (`zombies_weapons.DONOR_ZONE`, zm_nuked). Every one of them plays sound by alias name -- a
weapon's fire and reload sounds, a viewmodel animation's notetracks, `_zm_audio`'s zombie vocals --
and those aliases live in the donor map's own bank (`zmb_nuked_real`), which a usermap never loads.
zombie_coast v50 shipped 229 of its weapons' 239 aliases and all 12 zombie vocal aliases undefined:
"guns have no sounds, zombies have no sounds".

The donor zone is dumped once with the game's `sound` folder on the search path, which gives its
alias tables with the audio of its own banks beside them. Every alias the port's bank does not
already define is appended; the port's own (the source map's) always wins a name. Its audio is
copied into the zone, including where the donor itself does not hold it: 1,237 of zm_nuked's
aliases play audio from `cmn_root` and `zmb_common`, the banks every zombies map loads. Those rows
used to keep the stock asset name (`raw\\sound\\...pc.snd`) with no data written (the Linker fork's
`IsExternalSoundAsset`), but the engine copies every loaded asset a bank's aliases name into that
bank's own buffer, and the Linker had not sized it for them -- zombie_coast v71 lost 2,504 sounds.
Loaded stock audio is now written into the port's bank (`stock_loaded_audio`, `stock_wav`); only
streamed rows still name the stock asset. An alias whose audio is in neither place is left out.
"""

from __future__ import annotations

import csv
import io
import json
import shutil
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from codport.convert.source_audio import canonical_wav, row_problem
from codport.formats.soundbank import read_bank

DONOR_SOUND_VERSION = 1
MARKER = "codport_donor_sound.json"

#: Banks every Black Ops II zombies map has loaded, whatever the map (common_zm and the code zones).
ALWAYS_LOADED_BANKS: tuple[str, ...] = ("cmn_root", "zmb_common")

#: What `IsExternalSoundAsset` in the Linker fork treats as another bank's audio.
EXTERNAL_SUFFIX = ".snd"
LOADABLE_SUFFIXES = (".wav", ".flac")


def snd_hash(name: str) -> int:
    """Black Ops II's sound asset id of a file name (OpenAssetTools `Common::SND_HashName`)."""
    result = 0x1505
    for ch in name:
        result = (ord(ch.lower()) + 0x1003F * result) & 0xFFFFFFFF
    return result or 1


@dataclass
class DonorSound:
    path: Path | None = None
    reason: str = ""
    built: bool = False


@dataclass
class MergeReport:
    added: int = 0
    audio_copied: int = 0
    external: int = 0
    stock_copied: int = 0
    """Stock loaded assets written into the port's bank as WAVE (see `merge_donor_aliases`)."""
    stock_rows: int = 0
    left_out: int = 0
    """Donor rows `keep` refused (a gun the port does not ship, another map's own sounds)."""
    kept_port: int = 0
    no_audio: list[str] = field(default_factory=list)
    by_bank: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"added": self.added, "audio_copied": self.audio_copied, "external": self.external,
                "stock_copied": self.stock_copied, "stock_rows": self.stock_rows, "left_out": self.left_out,
                "kept_port": self.kept_port, "no_audio_count": len(self.no_audio),
                "no_audio": self.no_audio[:20], "by_bank": self.by_bank}


def donor_sound_folder(cache_root: Path, zone: str) -> Path:
    return Path(cache_root) / "donors" / f"{zone}.sound"


def donor_sound_ready(folder: Path) -> bool:
    try:
        recorded = json.loads((Path(folder) / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return recorded.get("version") == DONOR_SOUND_VERSION and any((Path(folder) / "soundbank").glob("*.aliases.csv"))


def ensure_donor_sound(unlinker: Path | None, runner: Any, game_root: Path | None, cache_root: Path,
                       zone: str, language: str = "english") -> DonorSound:
    """The donor zone's banks dumped with their audio, built once into the cache and reused."""
    folder = donor_sound_folder(cache_root, zone)
    if donor_sound_ready(folder):
        return DonorSound(path=folder)
    if unlinker is None or not Path(unlinker).is_file():
        return DonorSound(reason="no Unlinker is available to dump the donor zone's sound banks")
    if game_root is None:
        return DonorSound(reason="no Black Ops II install is configured")
    sound_dir = Path(game_root) / "sound"
    zones = [Path(game_root) / "zone" / "all" / f"{zone}.ff",
             Path(game_root) / "zone" / language / f"{language[:2]}_{zone}.ff"]
    if not zones[0].is_file() or not sound_dir.is_dir():
        return DonorSound(reason=f"{zone}.ff or the game's sound folder was not found")

    staging = folder.with_name(f"{folder.name}.partial")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    for source in zones:
        if source.is_file():
            runner.run([unlinker, "--search-path", sound_dir, "--include-assets", "soundbank", "-o", staging, source],
                       timeout=3600, label=f"donor_sound_{source.stem}")
    if not any((staging / "soundbank").glob("*.aliases.csv")):
        return DonorSound(reason=f"dumping {zone}'s sound banks produced no alias tables")
    (staging / MARKER).write_text(json.dumps({"version": DONOR_SOUND_VERSION, "zone": zone,
                                              "zones": [z.name for z in zones if z.is_file()]}, indent=2),
                                  encoding="utf-8")
    if folder.exists():
        shutil.rmtree(folder)
    staging.rename(folder)
    return DonorSound(path=folder, built=True)


def loaded_bank_ids(sound_dir: Path, banks: Iterable[str] = ALWAYS_LOADED_BANKS) -> set[int]:
    """Every asset id the always-loaded stock banks hold, across their languages and both halves."""
    ids: set[int] = set()
    for bank in banks:
        for path in Path(sound_dir).glob(f"{bank}.*.sab[ls]"):
            try:
                ids.update(int(e["id"], 16) for e in read_bank(path)["entries"])
            except (OSError, ValueError):
                continue
    return ids


@dataclass(frozen=True)
class StockAudio:
    """One entry of a stock loaded bank: where its payload is and how to wrap it as a WAVE."""

    path: Path
    offset: int
    size: int
    sample_rate: int | None
    channels: int
    format: int


def stock_loaded_audio(sound_dir: Path, banks: Iterable[str] = ALWAYS_LOADED_BANKS) -> dict[int, StockAudio]:
    """The always-loaded stock banks' loaded (`.sabl`) entries by asset id, first bank wins."""
    found: dict[int, StockAudio] = {}
    for bank in banks:
        for path in sorted(Path(sound_dir).glob(f"{bank}.*.sabl")):
            try:
                entries = read_bank(path)["entries"]
            except (OSError, ValueError):
                continue
            for e in entries:
                found.setdefault(int(e["id"], 16), StockAudio(path, e["offset"], e["size"], e["sample_rate"],
                                                              e["channels"], e["format"]))
    return found


def stock_wav(audio: StockAudio) -> bytes | None:
    """A stock loaded entry as the canonical 44-byte-header WAVE the Linker's bank writer takes."""
    if audio.format != 0 or not audio.sample_rate or audio.channels not in (1, 2):
        return None  # loaded audio is 16-bit PCM in every stock bank; anything else is not wrapped
    with open(audio.path, "rb") as stream:
        stream.seek(audio.offset)
        data = stream.read(audio.size)
    if len(data) != audio.size or len(data) % (2 * audio.channels):
        return None
    block = 2 * audio.channels
    fmt = struct.pack("<HHIIHH", 1, audio.channels, audio.sample_rate, audio.sample_rate * block, block, 16)
    return (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt
            + b"data" + struct.pack("<I", len(data)) + data)


def _read_rows(path: Path) -> tuple[list[str], list[list[str]]]:
    rows = list(csv.reader(io.StringIO(Path(path).read_text(encoding="utf-8", errors="replace"))))
    return (rows[0], rows[1:]) if rows else ([], [])


def _zone_relative(file_source: str) -> str:
    """`raw\\sound\\a\\b.wav` as the Linker resolves it inside the zone: `sound/a/b.wav`."""
    path = file_source.replace("\\", "/")
    for prefix in ("raw/", "devraw/"):
        if path.lower().startswith(prefix):
            return path[len(prefix):]
    return path


def merge_donor_aliases(donor: Path, zone_raw: Path, bank: str, external_ids: set[int] | dict[int, StockAudio],
                        keep: Any = None) -> MergeReport:
    """
    Append the donor's aliases the port's `bank` lacks to its tables, bringing their audio.

    `bank` is the port's bank name (`zmb_coast`); the donor's `<x>.all` rows join
    `<bank>.all.aliases.csv` and its `<x>.<language>` rows the same language's table.

    `external_ids` given as a map of the stock loaded entries (`stock_loaded_audio`) copies each
    loaded alias's stock audio into the port's own bank. Black Ops II does not play a loaded alias
    from the stock bank that holds it: loading a bank copies every loaded asset its aliases name into
    that bank's own buffer, sized by the `loadedAssets.dataSize` the fastfile declares (t6zm.exe
    0x4c3a38), and the Linker declares only the audio it writes. zombie_coast v71's 1,124 stock
    assets (120 MB) went uncounted; everything past the declared 150 MB -- most of the map's sounds
    and every gun -- was refused ("Too many sound entries, reduce them!" x 2,504). Copied, the
    audio is written and counted. `keep(name)` leaves an alias out when it returns False.
    """
    stock = external_ids if isinstance(external_ids, dict) else None
    external_ids = set(external_ids)
    report = MergeReport()
    soundbank = Path(zone_raw) / "soundbank"
    port_tables = sorted(soundbank.glob(f"{bank}.*.aliases.csv"))
    if not port_tables:
        return report
    defined: set[str] = set()
    for table in port_tables:
        _, rows = _read_rows(table)
        defined.update(row[0].lower() for row in rows if row and row[0])
    report.kept_port = len(defined)

    for donor_table in sorted((Path(donor) / "soundbank").glob("*.aliases.csv")):
        suffix = donor_table.name.split(".", 1)[1]           # "all.aliases.csv", "english.aliases.csv"
        target = soundbank / f"{bank}.{suffix}"
        header, rows = _read_rows(donor_table)
        if not header or "FileSource" not in header or not target.is_file():
            # Only a table the port's zone already lists: a new one would never be linked.
            continue
        if _read_rows(target)[0] != header:
            continue
        source_column = header.index("FileSource")
        duck_column = header.index("Duck") if "Duck" in header else -1
        storage_column = header.index("Storage") if "Storage" in header else -1
        wanted = []
        for row in rows:
            if not row or not row[0] or row[0].lower() in defined or len(row) != len(header):
                continue
            if keep is not None and not keep(row[0].lower()):
                report.left_out += 1
                continue
            if row_problem(dict(zip(header, row))):
                continue
            if duck_column >= 0:
                # The port's bank carries no duck list, and the loader fails a bank over a duck
                # it cannot find (source_audio._write_banks).
                row = row[:duck_column] + [""] + row[duck_column + 1:]
            wanted.append(row)
        # Only whole aliases join: one variant without audio drops the name, so no alias plays a
        # silent variant at random.
        by_name: dict[str, list[list[str]]] = {}
        for row in wanted:
            by_name.setdefault(row[0].lower(), []).append(row)
        added_rows: list[list[str]] = []
        for name, variants in by_name.items():
            ready: list[list[str]] = []
            for row in variants:
                file_source = row[source_column]
                lowered = file_source.lower()
                if not file_source:
                    ready.append(row)
                elif lowered.endswith(EXTERNAL_SUFFIX):
                    asset = snd_hash(file_source)
                    if asset not in external_ids:
                        break
                    loaded = storage_column < 0 or row[storage_column].lower() != "streamed"
                    if stock is not None and loaded:
                        relative = f"sound/codport_stock/{asset:08x}.wav"
                        destination = Path(zone_raw) / relative
                        if not destination.is_file():
                            audio = stock.get(asset)
                            wav = stock_wav(audio) if audio is not None else None
                            if wav is None:
                                break
                            destination.parent.mkdir(parents=True, exist_ok=True)
                            destination.write_bytes(wav)
                            report.stock_copied += 1
                        report.stock_rows += 1
                        ready.append(row[:source_column] + [relative] + row[source_column + 1:])
                        continue
                    report.external += 1
                    ready.append(row)
                elif lowered.endswith(LOADABLE_SUFFIXES):
                    relative = _zone_relative(file_source)
                    audio = Path(donor) / relative
                    if not audio.is_file():
                        break
                    destination = Path(zone_raw) / relative
                    if not destination.is_file():
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        if lowered.endswith(".wav"):
                            # OpenAssetTools' bank writer strips a fixed 44-byte header.
                            destination.write_bytes(canonical_wav(audio.read_bytes()))
                        else:
                            shutil.copyfile(audio, destination)
                        report.audio_copied += 1
                    ready.append(row[:source_column] + [relative] + row[source_column + 1:])
                else:
                    break
            else:
                added_rows.extend(ready)
                defined.add(name)
                report.added += 1
                report.by_bank[suffix.split(".", 1)[0]] = report.by_bank.get(suffix.split(".", 1)[0], 0) + 1
                continue
            report.no_audio.append(name)
        if not added_rows:
            continue
        existing = target.read_text(encoding="utf-8", errors="replace")
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerows(added_rows)
        if existing and not existing.endswith("\n"):
            existing += "\n"
        target.write_text(existing + out.getvalue(), encoding="utf-8")
    return report
