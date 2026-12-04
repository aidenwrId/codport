"""
The source world's outdoor map, which decides where outdoor-only effects draw.

Black Ops and Black Ops II mark what is outdoors the same way: a 2D top-down map of the height of
the highest cover over each point, and a matrix taking world space into it (x, y into the image, z
into the same 0-1 height). An outdoor-only shader samples it where it draws and hides itself below
that height -- Black Ops II's particle-cloud shader (particlecloud_j32z635q):

    hidden = pointHeight < outdoorMap(point.xy).a

The OAT world linker bound `$black` there, whose alpha is 1: everything counted as under cover, and
every outdoor effect -- zombie_coast's falling snow and blizzard, all cloud particles on the outdoor
technique -- never drew (v1-v104). The source's own map (`$outdoor`, 8-bit luminance = height) and
matrix (the world dump's lighting.outdoorLookupMatrix) are carried, the height in alpha.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

OUTDOOR_IMAGE = "codport_outdoor"


def write_outdoor(gfx: dict[str, Any] | None, extracted_images: Path, zone_raw: Path) -> str | None:
    """Write the outdoor image and `BSP/map_outdoor.json`; the image name, or None (linker default)."""
    from PIL import Image

    from codport.formats.iwi_image import write_iwi_image

    lighting = (gfx or {}).get("lighting") or {}
    matrix = lighting.get("outdoorLookupMatrix")
    name = str(lighting.get("outdoorImage") or "").lstrip(",")
    if not matrix or len(matrix) != 4 or not name:
        return None
    source = next((p for p in Path(extracted_images).glob(f"{name}.*") if p.suffix.lower() in (".dds", ".png")), None)
    if source is None:
        return None
    with Image.open(source) as img:
        height = img.convert("L")
    rgba = Image.merge("RGBA", (height, height, height, height))
    write_iwi_image(rgba, Path(zone_raw) / "images" / f"{OUTDOOR_IMAGE}.iwi")
    out = Path(zone_raw) / "BSP" / "map_outdoor.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"image": OUTDOOR_IMAGE, "matrix": matrix}, indent=2), encoding="utf-8")
    return OUTDOOR_IMAGE
