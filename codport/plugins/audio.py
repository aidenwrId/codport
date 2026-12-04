"""Ingest recovered waveforms and losslessly retain native OAT alias rows."""
import csv
import wave
from pathlib import Path

from codport.codir.sound import CodirSoundAlias, CodirSoundFile
from codport.core.errors import Category, Severity


def audio_path(root: Path, name: str) -> Path:
    name = name.replace('\\', '/')
    for prefix in ('devraw/', 'raw/'):
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    if ':' in name or name.startswith('/') or '..' in name.split('/'):
        raise ValueError('unsafe audio asset path')
    result = (root/name).resolve()
    if not result.is_relative_to(root.resolve()):
        raise ValueError('audio path escapes dump')
    return result


#: WAVE format tags by name, for the ones a source game ships that Python's `wave` cannot read.
_WAVE_FORMATS = {1: 'pcm', 2: 'msadpcm', 3: 'ieee', 0x11: 'imaadpcm', 0x161: 'wma', 0xFFFE: 'extensible'}


def _riff_format(path: Path) -> tuple[str, int, int, int] | None:
    """(codec, channels, sample rate, bits) from a RIFF WAVE file's `fmt ` chunk, or None if it is not one."""
    import struct

    try:
        with open(path, 'rb') as f:
            head = f.read(4096)
    except OSError:
        return None
    if head[:4] != b'RIFF' or head[8:12] != b'WAVE':
        return None
    pos = 12
    while pos + 8 <= len(head):
        chunk, size = head[pos:pos + 4], struct.unpack_from('<I', head, pos + 4)[0]
        if chunk == b'fmt ' and pos + 24 <= len(head):
            tag, channels, rate = struct.unpack_from('<HHI', head, pos + 8)
            bits = struct.unpack_from('<H', head, pos + 22)[0]
            return _WAVE_FORMATS.get(tag, f'wave_{tag}'), channels, rate, bits
        pos += 8 + size + (size & 1)
    return None


def ingest_audio(root, package, findings):
    root = Path(root)
    # Loose audio remains recoverable even without aliases. Never invent names.
    for path in sorted(root.rglob('*')):
        if not path.is_file() or path.suffix.lower() not in ('.wav', '.flac', '.mp3', '.ogg'):
            continue
        name = path.relative_to(root).as_posix()
        sound = CodirSoundFile(name=name, source_path=str(path), source_game=package.source.engine,
                               file_path=str(path.resolve()), byte_size=path.stat().st_size,
                               codec=path.suffix[1:].lower(), extracted=True)
        if path.suffix.lower() == '.wav':
            try:
                with wave.open(str(path)) as f:
                    sound.channels = f.getnchannels()
                    sound.sample_rate = f.getframerate()
                    sound.bit_depth = f.getsampwidth()*8
                    sound.duration = f.getnframes()/f.getframerate()
            except (wave.Error, EOFError, ZeroDivisionError):
                # Python's wave reads PCM only. World at War's loose audio is MS-ADPCM WAVE (format 2), which
                # ffmpeg decodes (codport.convert.source_audio): its own `fmt ` chunk says what it is.
                header = _riff_format(path)
                if header is None:
                    sound.extracted = False
                    findings.emit('SND_INVALID_WAVE', Category.SOUND, Severity.WARNING,
                                  f'cannot validate WAV: {name}')
                else:
                    sound.codec = header[0]
                    sound.channels, sound.sample_rate, sound.bit_depth = header[1:]
        package.sound_files[name] = sound
    for path in sorted((root/'soundbank').glob('*.aliases.csv')):
        with path.open(encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f)
            headers = reader.fieldnames or []
            if 'Name' not in headers or 'FileSource' not in headers:
                findings.emit('SND_ALIAS_SCHEMA', Category.SOUND, Severity.WARNING,
                              f'unrecognized alias CSV schema: {path.name}')
                continue
            for row in reader:
                name = row.get('Name', '')
                if not name:
                    continue
                alias = package.sounds.setdefault(name, CodirSoundAlias(
                    name=name, source_game=package.source.engine, source_path=str(path)))
                try:
                    source = audio_path(root, row.get('FileSource', ''))
                    rel = source.relative_to(root.resolve()).as_posix()
                except ValueError:
                    findings.emit('SND_UNSAFE_PATH', Category.SOUND, Severity.WARNING,
                                  f'unsafe FileSource for {name}')
                    continue
                if rel not in alias.files:
                    alias.files.append(rel)
                alias.extras.setdefault('oat_rows', []).append(dict(
                    row=row, headers=headers, root=str(root.resolve()), bank=path.name.removesuffix('.aliases.csv')))
                alias.looping = row.get('Looping') == 'looping'
                # Raw values are retained in extras; OAT pitch is cents and
                # volume is dB, unlike CODIR's linear fields. Do not guess units.
    findings.emit('SND_INGESTED', Category.SOUND, Severity.INFO,
                  f'{len(package.sound_files)} recovered audio files; {len(package.sounds)} named aliases')
