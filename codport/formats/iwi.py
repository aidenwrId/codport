"""
IWI reader.

IWI is Call of Duty's texture container. The header layout used by T6 was
verified against files produced by OpenAssetTools' ImageConverter rather than
taken from documentation:

    offset 0   char[3]  "IWi"
    offset 3   uint8    version   -- 27 for T6
    offset 4   uint8    format    -- see IWI_FORMATS
    offset 5   uint8    flags
    offset 6   uint16   width
    offset 8   uint16   height
    offset 10  uint16   depth
    offset 12  byte[20] unused
    offset 32  uint32[8] fileSizeForPicmip
    offset 64  pixel data, smallest mip first

Format codes were confirmed empirically by encoding known DDS inputs:
DXT1 -> 11, DXT5 -> 13, ATI2/DXN -> 14, uncompressed -> 2.

`fileSizeForPicmip[n]` is the file's size once the n highest-resolution mips are
dropped, which is why the pixel data runs smallest-first: applying picmip is a
truncation. Entry 0 is therefore the whole file, and a texture with no chain has
entry 0 set and the rest zero. The array only has room for 8 entries, so it
undercounts longer chains -- `mip_levels` measures the data instead.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

from codport.codir.image import PixelFormat, level_sizes

#: Version byte per engine. Only T6 is a write target; the others are read-only
#: and exist so a source texture's container can be identified.
IWI_VERSIONS: dict[int, str] = {
    5: "iw2",
    6: "iw3",
    8: "t4",       # World at War
    13: "t5",      # Black Ops
    27: "t6",      # Black Ops II
}

#: T6 format code -> CODIR pixel format.
IWI_FORMATS: dict[int, PixelFormat] = {
    1: PixelFormat.RGBA8,
    2: PixelFormat.RGBA8,
    3: PixelFormat.A8,
    4: PixelFormat.A8,
    11: PixelFormat.DXT1,
    12: PixelFormat.DXT3,
    13: PixelFormat.DXT5,
    14: PixelFormat.ATI2,
}

#: The inverse, for writing. ATI2 is the correct home for a normal map.
FORMAT_TO_IWI: dict[PixelFormat, int] = {
    PixelFormat.RGBA8: 2,
    PixelFormat.A8: 4,
    PixelFormat.DXT1: 11,
    PixelFormat.DXT3: 12,
    PixelFormat.DXT5: 13,
    PixelFormat.ATI2: 14,
    PixelFormat.BC5: 14,
}

T6_IWI_VERSION = 27

#: The longest image name Black Ops II can load: Image_LoadFromFile builds "images/<name>.iwi" with
#: Com_sprintf into 64 bytes and refuses the image ("filename too long") past that -- 7 + name + 4 + NUL.
#: The image never loads and whatever draws it comes out black or default (Oreo notes 9.9; zombie_coast
#: shipped 25 such images, *_bo1metal_* specular bakes and HUD icons, up to v135).
IMAGE_NAME_LIMIT = 52


def fit_image_name(name: str, limit: int = IMAGE_NAME_LIMIT) -> str:
    """`name`, or a stable shortened form (prefix + hash of the whole name) when it is too long to load."""
    if len(name) <= limit:
        return name
    import hashlib

    tag = hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
    return f"{name[:limit - len(tag) - 1]}_{tag}"

#: Bytes before the pixel data. The picmip table ends at 64 and the payload
#: starts there; verified against ImageConverter output.
IWI_HEADER_SIZE = 64

#: Offset and length of the `fileSizeForPicmip` array.
IWI_PICMIP_OFFSET = 32
IWI_PICMIP_COUNT = 8


@dataclass(slots=True)
class IwiInfo:
    path: str = ""
    version: int = 0
    engine: str = ""
    format_code: int = 0
    format: PixelFormat = PixelFormat.UNKNOWN
    flags: int = 0
    width: int = 0
    height: int = 0
    depth: int = 1
    picmip_sizes: tuple[int, ...] = ()
    byte_size: int = 0
    valid: bool = False
    error: str = ""

    @property
    def mip_levels(self) -> int:
        """
        How many mip levels the pixel data actually holds.

        The picmip table cannot answer this -- it holds at most 8 entries, so a
        512x512 texture's 10-level chain overflows it. Measuring the payload
        against a full chain's size is exact, and correctly reports 1 for a
        texture that shipped with only its top level.
        """
        if not self.valid:
            return 0
        payload = self.byte_size - IWI_HEADER_SIZE
        if payload <= 0:
            return 0
        # A texture holding N levels stores the N largest, so its payload is the
        # sum of the first N entries of a full chain. Match that sum exactly --
        # a merely-fits test would count a lone top level as a deep chain, since
        # every smaller level together weighs a third of it.
        total = 0
        fitted = 0
        for levels, size in enumerate(
            level_sizes(self.width, self.height, self.format), start=1
        ):
            total += size
            if total == payload:
                return levels
            if total > payload:
                break
            fitted = levels
        # No exact match: the file is padded or the format guess is off. Report
        # what definitely fits rather than claiming the chain is missing.
        return max(1, fitted)

    @property
    def is_t6(self) -> bool:
        return self.version == T6_IWI_VERSION

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "version": self.version,
            "engine": self.engine,
            "format": str(self.format),
            "format_code": self.format_code,
            "width": self.width,
            "height": self.height,
            "depth": self.depth,
            "mip_levels": self.mip_levels,
            "byte_size": self.byte_size,
            "valid": self.valid,
            "error": self.error,
        }


def read_iwi_header(path: str | Path) -> IwiInfo:
    """Read an IWI header. Never raises; failures come back in `.error`."""
    p = Path(path)
    info = IwiInfo(path=str(p))
    try:
        info.byte_size = p.stat().st_size
        with p.open("rb") as fh:
            head = fh.read(IWI_HEADER_SIZE)
    except OSError as exc:
        info.error = str(exc)
        return info

    if len(head) < 12 or head[:3] != b"IWi":
        info.error = "not an IWI file (bad magic)"
        return info

    info.version = head[3]
    info.engine = IWI_VERSIONS.get(info.version, f"unknown(v{info.version})")
    info.format_code = head[4]
    info.format = IWI_FORMATS.get(info.format_code, PixelFormat.UNKNOWN)
    info.flags = head[5]
    info.width, info.height, info.depth = struct.unpack_from("<HHH", head, 6)

    if len(head) >= IWI_PICMIP_OFFSET + IWI_PICMIP_COUNT * 4:
        info.picmip_sizes = struct.unpack_from(
            f"<{IWI_PICMIP_COUNT}I", head, IWI_PICMIP_OFFSET
        )

    info.valid = info.width > 0 and info.height > 0 and info.format is not PixelFormat.UNKNOWN
    if not info.valid and not info.error:
        info.error = f"unrecognised IWI format code {info.format_code}"
    return info


def is_bo2_ready(info: IwiInfo) -> tuple[bool, str]:
    """
    Can this IWI be shipped in a BO2 mod as-is?

    Returns (ok, reason). A source-game IWI carries that game's version byte;
    BO2 rejects it, so it has to be re-encoded rather than copied.
    """
    if not info.valid:
        return False, info.error or "invalid header"
    if not info.is_t6:
        return False, (
            f"IWI version {info.version} is {info.engine}; BO2 expects "
            f"version {T6_IWI_VERSION}. Re-encode via DDS."
        )
    if info.format is PixelFormat.UNKNOWN:
        return False, f"format code {info.format_code} is not usable by BO2"
    # A T6 IWI's first picmip size is the whole file. One cut short (a build stopped while it was being
    # written) passed as ready and was reused on every build after: zombie_coast v134's link failed on
    # two such images ("could not be loaded").
    expected = info.picmip_sizes[0] if info.picmip_sizes else 0
    if expected and info.byte_size and info.byte_size < expected:
        return False, f"truncated: {info.byte_size} of {expected} bytes"
    return True, ""
