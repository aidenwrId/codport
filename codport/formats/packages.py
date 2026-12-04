"""Package discovery and bounded IPAK index inspection; no guessed decoding."""
import struct
from pathlib import Path

KINDS = {'.ff': 'fastfile', '.ipak': 't6_image_package', '.iwd': 'zip_asset_archive',
         '.sabs': 'streamed_soundbank', '.sabl': 'loaded_soundbank', '.sab': 'soundbank_unknown_version',
         '.pak': 'package_unknown_version', '.bsp': 'world_bsp', '.d3dbsp': 'world_bsp',
         '.stabs': 'unknown_format', '.xpak': 'image_package_unknown_version'}


def inspect_ipak(path: Path) -> dict:
    size = path.stat().st_size
    with path.open('rb') as f:
        data = f.read(16)
        if len(data) != 16:
            raise ValueError('truncated IPAK header')
        magic, version, declared, count = struct.unpack('<4s3I', data)
        if magic != b'KAPI' or version != 0x50000:
            raise ValueError('unsupported IPAK magic/version')
        if count > 64 or 16 + count*16 > size:
            raise ValueError('invalid IPAK section count')
        sections = []
        for _ in range(count):
            kind, offset, length, items = struct.unpack('<4I', f.read(16))
            if offset < 16 + count*16 or offset + length > size:
                raise ValueError('IPAK section outside file')
            if kind == 1 and items*16 > length:
                raise ValueError('IPAK index count exceeds section')
            sections.append(dict(type=kind, offset=offset, size=length, items=items))
        indices = [s for s in sections if s['type'] == 1]
        payloads = [s for s in sections if s['type'] == 2]
        if len(indices) != 1 or len(payloads) != 1:
            raise ValueError('IPAK needs one index and one data section')
        index = indices[0]
        f.seek(index['offset'])
        for _ in range(index['items']):
            _, _, offset, length = struct.unpack('<4I', f.read(16))
            if offset + length > payloads[0]['size']:
                raise ValueError('IPAK image entry outside data section')
    return dict(version=version, declared_bytes=declared, bytes=size, sections=sections,
                image_entries=index['items'], image_names_resolved=False,
                extraction='Use OAT with the owning fastfile and this folder in search paths')


def scan_packages(root: Path) -> dict:
    root = Path(root)
    files = [root] if root.is_file() else sorted(root.rglob('*'))
    rows = []
    for p in files:
        if not p.is_file() or p.suffix.lower() not in KINDS:
            continue
        row = dict(path=str(p.resolve()), kind=KINDS[p.suffix.lower()], bytes=p.stat().st_size)
        with p.open('rb') as f:
            row['magic_hex'] = f.read(16).hex()
        try:
            if p.suffix.lower() == '.ipak':
                row['details'] = inspect_ipak(p)
            elif p.suffix.lower() in ('.sabs', '.sabl'):
                from codport.formats.soundbank import read_bank
                bank = read_bank(p)
                row['details'] = {k: v for k, v in bank.items() if k != 'entries'}
                row['details']['entries'] = len(bank['entries'])
            row['status'] = 'inspected' if 'details' in row else 'discovered_only'
        except (ValueError, OSError, struct.error) as exc:
            row.update(status='unsupported_or_invalid', error=str(exc))
        rows.append(row)
    return dict(root=str(root.resolve()), packages=rows,
                search_paths=sorted({str(Path(r['path']).parent) for r in rows}))
