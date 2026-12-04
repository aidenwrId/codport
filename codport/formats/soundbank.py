"""Bounded reader/extractor for PC T6 version-14 SABS/SABL containers.

Layout reference: OpenAssetTools SoundBankTypes.h. Hash IDs are not alias names.
Unsupported codecs are retained as .bin; no decoding or playback is claimed.
"""
from __future__ import annotations

import hashlib
import json
import struct
import wave
from pathlib import Path

RATES = (8000, 12000, 16000, 24000, 32000, 44100, 48000, 96000, 192000)
CODECS = {0: 'pcm16', 1: 'pcm24', 2: 'pcm32', 3: 'float32', 4: 'xma4',
          5: 'mp3', 6: 'msadpcm', 7: 'wma', 8: 'flac', 9: 'wiiuadpcm', 10: 'mpc'}


def read_bank(path: Path) -> dict:
    path = Path(path)
    size = path.stat().st_size
    with path.open('rb') as stream:
        header = stream.read(584)
        if len(header) != 584 or header[:4] != b'2UX#':
            raise ValueError('not a PC T6 sound bank header')
        version, entry_size, check_size, dep_size, count, deps = struct.unpack_from('<6I', header, 4)
        declared, table, checksums = struct.unpack_from('<3q', header, 32)
        if version != 14 or entry_size != 20 or check_size != 16:
            raise ValueError('unsupported sound bank version or record sizes')
        if declared != size or count > 1_000_000:
            raise ValueError('invalid sound bank size or entry count')
        if deps and (not dep_size or deps * dep_size > 512):
            raise ValueError('invalid dependency table')
        for offset, length in ((table, count * 20), (checksums, count * 16)):
            if offset < 584 or offset + length > size:
                raise ValueError('sound bank table outside file')
        dependencies = [header[72+i*dep_size:72+(i+1)*dep_size].split(b'\0', 1)[0].decode('utf-8', 'replace')
                        for i in range(deps)]
        stream.seek(table)
        entries = []
        for i in range(count):
            ident, length, offset, frames, rate, channels, loop, fmt = struct.unpack('<4I4B', stream.read(20))
            if offset < 584 or offset + length > size:
                raise ValueError(f'entry {i} payload outside file')
            if any(offset < end and offset + length > start for start, end in
                   ((table, table+count*20), (checksums, checksums+count*16))):
                raise ValueError(f'entry {i} overlaps metadata')
            entries.append(dict(index=i, id=f'{ident:08x}', offset=offset, size=length,
                                frames=frames, sample_rate=RATES[rate] if rate < len(RATES) else None,
                                channels=channels, looping=bool(loop), format=fmt,
                                codec=CODECS.get(fmt, 'unknown')))
    return dict(source=str(path.resolve()), version=version, bytes=size,
                dependencies=dependencies, entries=entries, checksums_verified=False)


def extract_bank(path: Path, destination: Path, limit: int | None = None) -> dict:
    report = read_bank(path)  # validate the entire table before creating outputs
    destination = Path(destination)
    if limit is not None and limit < 1:
        raise ValueError('limit must be positive')
    if destination.exists() and any(destination.iterdir()):
        raise ValueError('sound extraction destination must be empty')
    destination.mkdir(parents=True, exist_ok=True)
    selected = report['entries'][:limit]
    with Path(path).open('rb') as stream:
        for row in selected:
            stream.seek(row['offset'])
            # Stream each payload: bank entries can be hundreds of megabytes.
            pcm = row['format'] in (0, 1, 2) and row['sample_rate'] and row['channels'] in (1, 2)
            width = row['format'] + 2
            if pcm and row['size'] % (width * row['channels']):
                pcm = False
            ext = '.wav' if pcm else {5: '.mp3', 8: '.flac'}.get(row['format'], '.bin')
            name = f"{row['index']:06d}_{row['id']}{ext}"
            target = destination / name
            digest = hashlib.sha256()
            writer = wave.open(str(target), 'wb') if pcm else target.open('wb')
            try:
                if pcm:
                    writer.setnchannels(row['channels'])
                    writer.setsampwidth(width)
                    writer.setframerate(row['sample_rate'])
                remaining = row['size']
                while remaining:
                    data = stream.read(min(1024*1024, remaining))
                    if not data:
                        raise ValueError('sound payload truncated during extraction')
                    digest.update(data)
                    (writer.writeframesraw if pcm else writer.write)(data)
                    remaining -= len(data)
            finally:
                writer.close()
            row.update(output=name, payload_sha256=digest.hexdigest(),
                       status='extracted' if ext != '.bin' else 'opaque_payload')
    report['extracted_count'] = len(selected)
    report['alias_names_resolved'] = False
    (destination/'soundbank-manifest.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return report
