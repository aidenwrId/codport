"""
Put a full-colour picture behind your Black Ops II emblem, as a Plutonium mod.

An emblem is 32 layers of stock shapes, so a photo cannot travel with it. A background can be shown
instead: every emblem background is a stock material (`emblem_bg_default`, ...) drawing one 4:1 image.
This builds a mod whose fastfile carries that material again, drawing your picture (as a new image,
`codport_emblem_bg`), so wherever the game shows that background it shows the picture.

Only players running the mod see it (everyone else sees the stock background), and Plutonium runs one
mod at a time. The mod is its own folder (default `mods/codport_emblem`); it never touches other mods.

    python tools/emblem/make_bg_mod.py picture.png                 # build and install
    python tools/emblem/make_bg_mod.py picture.png --no-install    # build only, print where the .ff is
    python tools/emblem/make_bg_mod.py picture.png --background emblem_bg_default --mod codport_emblem

Then in game: Mods -> the mod, and pick that background in the emblem editor's backgrounds.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

IMAGE_NAME = "codport_emblem_bg"
#: Stock backgrounds are 256 x 64; twice that keeps a photo legible on the large emblem card.
SIZE = (512, 128)
DEFAULT_ZONE = "code_post_gfx_mp"
LINK_ZONES = ("code_post_gfx_mp", "patch_mp")


def oat_tool(name: str) -> Path:
    for folder in (ROOT / "dist" / "codport" / "_internal" / "tools" / "oat-world", ROOT / "tools" / "oat-world",
                   ROOT / "vendor" / "oat-src" / "build" / "bin" / "Release_x86"):
        if (folder / f"{name}.exe").is_file():
            return folder / f"{name}.exe"
    raise SystemExit(f"no OpenAssetTools {name}.exe found")


def game_zone_dir() -> Path:
    from codport.core.toolchain import Toolchain, settings_path

    t6 = Toolchain.load(settings_path()).games.get("t6")
    if t6 is None:
        raise SystemExit("Black Ops II's install is not set in the codport toolchain")
    return Path(t6.root) / "zone" / "all"


def stock_material(background: str, zone_dir: Path, cache: Path) -> dict:
    """The stock background material, dumped once from the game's own zone."""
    path = cache / "materials" / f"{background}.json"
    if not path.is_file():
        zone = zone_dir / f"{DEFAULT_ZONE}.ff"
        subprocess.run([str(oat_tool("Unlinker")), "--include-assets", "material", "-o", str(cache), str(zone)],
                       capture_output=True, check=False)
    if not path.is_file():
        raise SystemExit(f"{background} is not a material in {DEFAULT_ZONE}.ff -- is it a background's name "
                         "(emblemsorbackings.csv, the 'background' rows)?")
    return json.loads(path.read_text(encoding="utf-8"))


def fit_picture(source: Path):
    """The picture cropped to the background's 4:1 from its centre and scaled to SIZE, opaque."""
    from PIL import Image

    image = Image.open(source).convert("RGBA")
    aspect = SIZE[0] / SIZE[1]
    w, h = image.size
    if w / h > aspect:
        nw = round(h * aspect)
        image = image.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    else:
        nh = round(w / aspect)
        image = image.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
    image = image.resize(SIZE, Image.LANCZOS)
    # The material alpha-tests (> 0) and blends by alpha: a transparent pixel would show the card behind.
    opaque = Image.new("RGBA", SIZE, (0, 0, 0, 255))
    opaque.alpha_composite(image)
    return opaque


def build(picture: Path, background: str, out_dir: Path) -> Path:
    from codport.formats.iwi_image import write_iwi_image

    zone_dir = game_zone_dir()
    cache = Path(os.environ.get("LOCALAPPDATA", ".")) / "codport" / "emblem_bg"
    material = stock_material(background, zone_dir, cache)
    for texture in material.get("textures") or []:
        if texture.get("name") == "colorMap":
            texture["image"] = IMAGE_NAME
    with tempfile.TemporaryDirectory(prefix="codport_emblem_") as tmp:
        base = Path(tmp)
        raw = base / "zone_raw" / "mod"
        (raw / "materials").mkdir(parents=True)
        (raw / "materials" / f"{background}.json").write_text(json.dumps(material, indent=4), encoding="utf-8")
        write_iwi_image(fit_picture(picture), raw / "images" / f"{IMAGE_NAME}.iwi")
        (base / "zone_source").mkdir()
        (base / "zone_source" / "mod.zone").write_text(
            f">game,T6\n\nmaterial,{background}\nimage,{IMAGE_NAME}\n", encoding="utf-8")
        # The stock material's technique set lives in patch_mp (trivial_*), its image in code_post_gfx_mp.
        loads = []
        for zone in LINK_ZONES:
            loads += ["-l", str(zone_dir / f"{zone}.ff")]
        proc = subprocess.run([str(oat_tool("Linker")), *loads, "--base-folder", str(base), "mod"],
                              capture_output=True, text=True)
        built = base / "zone_out" / "mod" / "mod.ff"
        if not built.is_file():
            raise SystemExit("the linker made no mod.ff:\n" + (proc.stdout + proc.stderr)[-2000:])
        out_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(built, out_dir / "mod.ff")
        # The fastfile only names the image: Black Ops II reads an image's pixels from a loose IWI beside it
        # (the mod's images folder), so the picture ships as a file of its own.
        (out_dir / "images").mkdir(exist_ok=True)
        shutil.copyfile(raw / "images" / f"{IMAGE_NAME}.iwi", out_dir / "images" / f"{IMAGE_NAME}.iwi")
    return out_dir / "mod.ff"


def game_running() -> bool:
    out = subprocess.run(["tasklist"], capture_output=True, text=True).stdout.lower()
    return "plutonium-bootstrapper" in out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("picture", type=Path)
    parser.add_argument("--background", default="emblem_bg_default",
                        help="the stock background material to show the picture in place of")
    parser.add_argument("--mod", default="codport_emblem", help="the mod folder under storage/t6/mods")
    parser.add_argument("--no-install", action="store_true")
    args = parser.parse_args()
    if args.mod.lower() == "codport_maps":
        raise SystemExit("codport_maps is the hand-made lobby mod; give the emblem its own mod folder")

    staging = ROOT / "build" / "emblem_mod" / args.mod
    ff = build(args.picture, args.background, staging)
    (staging / "mod.json").write_text(json.dumps({
        "name": "Emblem background",
        "author": "codport",
        "description": f"Your picture as the {args.background} emblem background (seen by players with this mod). "
                       "Map porter project by aidenwrld",
        "version": "1.0",
    }, indent=4), encoding="utf-8")
    print(f"built {ff}")
    if args.no_install:
        return 0
    if game_running():
        print("Black Ops II is running: close it, then run this again (or copy the folder yourself):", staging)
        return 1
    target = Path(os.environ["LOCALAPPDATA"]) / "Plutonium" / "storage" / "t6" / "mods" / args.mod
    target.mkdir(parents=True, exist_ok=True)
    (target / "images").mkdir(exist_ok=True)
    for name in ("mod.ff", "mod.json", f"images/{IMAGE_NAME}.iwi"):
        shutil.copyfile(staging / name, target / name)
    print(f"installed {target}  -- in game: Mods -> 'Emblem background'")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
