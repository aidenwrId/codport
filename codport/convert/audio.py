"""Build original audio using lossless native T6 alias rows.

Foreign-engine aliases need explicit semantic translation; raw waveform
recovery alone must not cause a source alias to be treated as target-compatible.
"""
import csv
import re
import shutil
from pathlib import Path

from codport.bo2.schema import AssetType
from codport.plugins.audio import audio_path
from codport.core.errors import Category, Severity


def build_original_audio(package, context, zone, findings) -> set[str]:
    ready = {}
    for name, alias in package.sounds.items():
        records = alias.extras.get('oat_rows', [])
        if alias.source_game != 't6' or not records:
            continue
        usable = True
        for record in records:
            row = record['row']
            source = audio_path(Path(record['root']), row.get('FileSource', ''))
            if not source.is_file() or source.suffix.lower() not in ('.wav', '.flac'):
                usable = False
            # These dependencies need explicit bank/target residency checks.
            if row.get('Duck') or row.get('StopOnPlay'):
                usable = False
        if usable:
            ready[name] = records
    # Retain Secondary chains only when the entire chain is built here.
    while True:
        missing = [name for name, records in ready.items()
                   if any(r['row'].get('Secondary') and r['row']['Secondary'] not in ready for r in records)]
        if not missing:
            break
        for name in missing:
            del ready[name]
    groups = {}
    raw = context.workspace.zone_raw
    for name, records in ready.items():
        for record in records:
            row = dict(record['row'])
            source = audio_path(Path(record['root']), row['FileSource'])
            # Include bank identity: avoid collisions between same-path payloads.
            bank_key = re.sub(r'[^a-zA-Z0-9_]', '_', record['bank'])
            rel = f'sound/codport/{bank_key}/{source.relative_to(Path(record["root"]).resolve()).as_posix()}'
            target = audio_path(raw, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            row['FileSource'] = rel
            groups.setdefault(tuple(record['headers']), []).append(row)
    for index, (headers, rows) in enumerate(groups.items()):
        map_name = re.sub(r'[^a-zA-Z0-9_]', '_', context.config.source_map or 'map')
        bank = f'codport_{map_name}_{index}.all'
        target = raw/'soundbank'/f'{bank}.aliases.csv'
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('w', encoding='utf-8', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=headers)
            writer.writeheader()
            writer.writerows(rows)
        zone.add(AssetType.SOUND_BANK, bank)
    context.scratch['original_audio'] = dict(aliases=sorted(ready), banks=len(groups),
                                           status='prepared_for_link', runtime_verified=False)
    if ready:
        findings.emit('SND_ORIGINAL_PREPARED', Category.SOUND, Severity.INFO,
                      f'{len(ready)} original audio aliases prepared in {len(groups)} T6 banks; runtime unverified')
    return set(ready)
