"""
Export every image in a Black Ops II Xbox 360 build's IPAK packs as PNG, with thumbnails, an inventory
and a browsable gallery.

    python export.py <build folder> <output folder> [--gallery-html <Browse Images.html to reuse>]

The packs hold raw Xenos-tiled texture data; the format and size live in the fastfiles' image assets,
which this alpha build's fastfiles do not let us decrypt. They are recovered from the data instead
(guess.py): every format and size that fits the base level is decoded, and the one whose picture is
smoothest -- with no seams between the 128-pixel tiles a wrong width scrambles -- is kept. Images small
enough to sit in one tile with their mips packed beside them are exported as the whole tile and marked
`size_uncertain`.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from guess import guess  # noqa: E402
from ipak import Ipak  # noqa: E402

_SAFE = re.compile(r'[<>:"/\\|?*]')


def _clean(name: str) -> str:
    base = name.split("/")[-1]
    if base.lower().endswith(".iwi"):
        base = base[:-4]
    return _SAFE.sub("_", base)


_PAKS: dict[str, Ipak] = {}


def _job(pak_path: str, name: str, keys: list[int], out_root: str) -> dict:
    from PIL import Image

    pak = _PAKS.get(pak_path)
    if pak is None:
        pak = _PAKS[pak_path] = Ipak(Path(pak_path))
    by_key = {e.key: e for e in pak.entries}
    parts = sorted((by_key[k] for k in keys), key=lambda e: e.iwi_offset)
    base_entry = parts[0]
    try:
        base = pak.read(base_entry)
    except Exception as exc:  # noqa: BLE001
        return {"name": name, "error": f"read: {exc}", "source": Path(pak_path).name}
    whole = len(parts) == 1
    stem = _clean(name)
    found = guess(stem, base, whole=whole, top=1)
    if not found:
        return {"name": name, "error": f"no format fits {len(base)} bytes", "source": Path(pak_path).name}
    g = found[0]
    key = f"{base_entry.key >> 32:x}_{base_entry.key & 0xFFFFFFFF:x}"
    folder = Path(pak_path).stem
    rel = f"Images/{folder}/{stem}__{key}.png"
    path = Path(out_root) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.fromarray(g.image)
    if (g.image[..., 3] == 255).all():
        img = img.convert("RGB")
    img.save(path)
    thumb = img.copy()
    thumb.thumbnail((192, 192))
    tpath = Path(out_root) / "Thumbnails" / f"{key}.webp"
    tpath.parent.mkdir(parents=True, exist_ok=True)
    thumb.save(tpath, quality=80)
    return {
        "name": stem, "path": rel, "thumb": f"Thumbnails/{key}.webp", "width": g.width, "height": g.height,
        "source": Path(pak_path).name, "kind": g.fmt, "mip": 0, "key": key,
        "size_uncertain": whole, "score": round(g.score, 3), "chunks": len(parts),
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("build")
    ap.add_argument("out")
    ap.add_argument("--gallery-html")
    ap.add_argument("--workers", type=int, default=10)
    args = ap.parse_args(argv)
    build, out = Path(args.build), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    jobs = []
    for pak_path in sorted(build.glob("*.ipak")):
        pak = Ipak(pak_path)
        groups: dict[str, list[int]] = defaultdict(list)
        for e in pak.entries:
            groups[e.name or f"unnamed/{e.key:016x}.iwi"].append(e.key)
        for name, keys in groups.items():
            jobs.append((str(pak_path), name, keys, str(out)))
    print(f"{len(jobs)} images in {len(list(build.glob('*.ipak')))} packs", flush=True)

    rows, errors = [], []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(_job, *j) for j in jobs]
        for i, fut in enumerate(as_completed(futures), 1):
            try:
                r = fut.result()
            except Exception as exc:  # noqa: BLE001
                r = {"error": str(exc)}
            (errors if "error" in r else rows).append(r)
            if i % 250 == 0:
                print(f"{i}/{len(jobs)} done, {len(errors)} errors", flush=True)
                (out / "progress.json").write_text(json.dumps({"done": i, "total": len(jobs)}), encoding="utf-8")

    rows.sort(key=lambda r: (r["source"], r["name"]))
    (out / "catalog.js").write_text("window.images=" + json.dumps(rows) + ";\n", encoding="utf-8")
    with (out / "Image Inventory.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["name", "path", "width", "height", "source", "kind", "mip", "key", "size_uncertain", "chunks"])
        for r in rows:
            w.writerow([r["name"], r["path"], r["width"], r["height"], r["source"], r["kind"], r["mip"], r["key"],
                        r["size_uncertain"], r["chunks"]])
    (out / "errors.jsonl").write_text("".join(json.dumps(e) + "\n" for e in errors), encoding="utf-8")
    report = {
        "png_count": len(rows), "errors": len(errors), "size_uncertain": sum(r["size_uncertain"] for r in rows),
        "formats": {k: sum(1 for r in rows if r["kind"] == k) for k in sorted({r["kind"] for r in rows})},
        "method": "IPAK data only: formats and sizes recovered from the data (fastfiles not decryptable)",
    }
    (out / "export-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    if args.gallery_html and Path(args.gallery_html).is_file():
        shutil.copyfile(args.gallery_html, out / "Browse Images.html")
    print(json.dumps(report), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
