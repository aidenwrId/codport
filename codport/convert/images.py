"""
Texture conversion.

    source image -> DDS (block compressed) -> ImageConverter --t6 -> IWI

Two things decide whether this produces a correct texture rather than merely a
loadable one:

**Colour space follows the semantic, not the file.** A normal map pushed
through an sRGB path comes back subtly wrong on every surface that uses it, and
because nothing errors, the result is a port that "looks a bit off" with no
obvious cause. CODIR records the semantic at ingestion precisely so this step
can get it right.

**The DDS must be block compressed.** Pillow's default DDS output is
uncompressed ARGB with no FourCC, and ImageConverter rejects it with
"Unknown IWI format: 0". Everything goes through `ensure_block_compressed`.

A source IWI that is already in BO2's container version is copied rather than
re-encoded; re-encoding is lossy and pointless when the bytes already fit.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codport.codir.image import CodirImage, ColorSpace, PixelFormat
from codport.codir.material import Semantic
from codport.core.errors import Category, FindingLog, Severity
from codport.core.interfaces import ConversionContext, IImageConverter, Result
from codport.formats.dds import (
    add_mip_chain,
    ensure_block_compressed,
    ensure_uncompressed,
    read_dds_header,
)
from codport.formats.iwi import T6_IWI_VERSION, is_bo2_ready, read_iwi_header

# Black Ops' channel-packed specular maps (see ImageConverter._neutral_packed_specular).
PACKED_SPECULAR_PREFIX = "~$black-r&"
DIELECTRIC_SPECULAR = 56  # of 255: about 0.04 linear reflectance


@dataclass
class ConvertedImage:
    name: str
    iwi_path: Path | None = None
    width: int = 0
    height: int = 0
    format: PixelFormat = PixelFormat.UNKNOWN
    semantic: Semantic = Semantic.UNKNOWN
    reencoded: bool = False
    #: Levels in the shipped IWI, which is not always what the source had --
    #: conversion builds a chain for textures that arrived without one.
    mip_levels: int = 0
    confidence: float = 0.0
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "iwi_path": str(self.iwi_path) if self.iwi_path else None,
            "width": self.width,
            "height": self.height,
            "format": str(self.format),
            "semantic": str(self.semantic),
            "reencoded": self.reencoded,
            "confidence": round(self.confidence, 4),
            "notes": self.notes,
        }


class ImageConverter(IImageConverter):
    """Converts CODIR images into BO2 IWI textures."""

    def __init__(self) -> None:
        self.converted: dict[str, ConvertedImage] = {}

    def convert(self, asset: CodirImage, context: ConversionContext) -> Result[ConvertedImage]:
        findings = FindingLog()
        image = asset
        workspace = context.workspace

        out_dir = workspace.zone_raw / "images"
        out_dir.mkdir(parents=True, exist_ok=True)
        destination = out_dir / f"{image.name}.iwi"

        result = ConvertedImage(
            name=image.name,
            width=image.width,
            height=image.height,
            semantic=image.semantic,
        )

        source = Path(image.file_path) if image.file_path else None
        if source is None or not source.is_file():
            findings.emit(
                "IMG_SOURCE_MISSING",
                Category.IMAGE,
                Severity.ERROR,
                f"{image.name}: no pixel data was extracted",
                source_asset=image.name,
                likely_cause="The source fastfile carried an image header only; the "
                             "pixel data lives in the game's IWD or IPAK archives.",
                suggested_fix="Set the source game's install path in Settings so the "
                              "extractor can search its archives, then re-extract.",
                auto_repairable=False,
            )
            return Result(value=None, findings=findings, confidence=0.0)

        self._warn_colour_space(image, findings)
        if source.suffix.lower() == ".dds":
            source = self._neutral_packed_specular(image, source, context, findings) or source

        if destination.is_file() and destination.stat().st_size > 0:
            if destination.stat().st_mtime >= source.stat().st_mtime:
                try:
                    final = read_iwi_header(destination)
                    ready, _ = is_bo2_ready(final)
                    if ready:
                        result.iwi_path = destination
                        result.format = final.format
                        result.width, result.height = final.width, final.height
                        result.mip_levels = final.mip_levels
                        result.confidence = 1.0

                        self.converted[image.name] = result
                        return Result(value=result, findings=findings, confidence=1.0)
                except Exception:
                    pass

        suffix = source.suffix.lower()
        if suffix == ".iwi":
            return self._passthrough_or_reencode(
                image, source, destination, result, findings, context
            )
        return self._encode(image, source, destination, result, findings, context)

    # ---- Black Ops packed specular maps -------------------------------------

    def _neutral_packed_specular(
        self,
        image: CodirImage,
        source: Path,
        context: ConversionContext,
        findings: FindingLog,
    ) -> Path | None:
        """
        A Black Ops channel-packed specular map, rewritten as a neutral specular colour.

        Black Ops binds images named `~$black-r&$white-r&$black-r&...` (and `~$black-r&<image>...`)
        in the specularMap slot of its `...s0x0` techniques: red and blue black, green white or a
        mask, alpha the gloss -- a map those techniques read by channel. Black Ops II reads
        specularMap RGB as the specular colour, so every such surface reflected pure green
        (zombie_coast, 2026-09-19: the neon-green cliffs, ice and floors). RGB becomes grey at a
        dielectric reflectance scaled by the green channel; alpha (gloss) is kept.
        """
        # `~$black-r&<mask>...` (terrain, ice) and `~<image>_sc-r&$white-...` (weapons: red the
        # specular, green constant white) are both channel packs with blue black.
        if not (image.name.startswith(PACKED_SPECULAR_PREFIX)
                or (image.name.startswith("~") and "-r&" in image.name)):
            return None
        try:
            import numpy as np
            from PIL import Image

            pixels = np.array(Image.open(source).convert("RGBA"))
        except Exception as exc:  # an unreadable source is reported by the normal encode path
            findings.emit(
                "IMG_PACKED_SPECULAR_UNREAD", Category.IMAGE, Severity.NOTE,
                f"{image.name}: packed specular map could not be decoded ({exc}); converted as is",
                source_asset=image.name,
            )
            return None
        if pixels[..., 2].mean() >= 8:
            return None
        red, green = pixels[..., 0].astype(np.float32), pixels[..., 1].astype(np.float32)
        if red.mean() < 8:
            mask = green
        elif green.std() < 4 and green.mean() > 200:
            mask = red  # green is the constant $white of a weapon pack; red is the specular
        else:
            return None  # a real colour, or a pack this rule does not recognise
        grey = (mask * DIELECTRIC_SPECULAR / 255.0).round().astype(np.uint8)
        staging = context.workspace.converted / "textures"
        staging.mkdir(parents=True, exist_ok=True)
        neutral = staging / f"{image.name}.neutral.dds"
        Image.fromarray(np.dstack([grey, grey, grey, pixels[..., 3]]), "RGBA").save(neutral, format="DDS")
        findings.emit(
            "IMG_PACKED_SPECULAR_NEUTRALISED", Category.IMAGE, Severity.NOTE,
            f"{image.name}: Black Ops packed specular map (R, B black) rewritten as a neutral "
            "specular colour; gloss kept",
            source_asset=image.name,
            likely_cause="Black Ops II reads specular RGB as a colour; the packed green channel "
                         "would reflect pure green.",
        )
        return neutral

    # ---- paths -----------------------------------------------------------

    def _passthrough_or_reencode(
        self,
        image: CodirImage,
        source: Path,
        destination: Path,
        result: ConvertedImage,
        findings: FindingLog,
        context: ConversionContext,
    ) -> Result[ConvertedImage]:
        """A source IWI is reusable only if it is already BO2's container version."""
        info = read_iwi_header(source)
        ready, reason = is_bo2_ready(info)

        if ready:
            shutil.copy2(source, destination)
            result.iwi_path = destination
            result.format = info.format
            result.width, result.height = info.width, info.height
            result.confidence = 1.0
            result.notes.append("already a Black Ops II IWI; copied unchanged")
            self.converted[image.name] = result
            return Result(value=result, findings=findings, confidence=1.0)

        findings.emit(
            "IMG_WRONG_IWI_VERSION",
            Category.IMAGE,
            Severity.NOTE,
            f"{image.name}: {reason}",
            source_asset=image.name,
            likely_cause=f"Source container is version {info.version}; BO2 expects "
                         f"{T6_IWI_VERSION}.",
            suggested_fix="Re-encoded automatically via DDS.",
            auto_repairable=True,
        )
        # World at War's IWIs (CoD4's version 6) are read by OAT's ImageConverter (codport.convert.map_shell
        # iwi_to_dds) into a DDS the normal encoder takes. Black Ops keeps its behaviour unchanged.
        toolchain = getattr(context, "toolchain", None)
        if (str(getattr(context.workspace.config, "source_game", "")).lower() == "t4" and toolchain is not None
                and toolchain.image_converter.available):
            import tempfile

            from codport.convert.map_shell import iwi_to_dds

            staging = Path(tempfile.mkdtemp(prefix="codport_iwi_"))
            try:
                staged = staging / source.name
                shutil.copy2(source, staged)
                dds = iwi_to_dds(toolchain, staged, "t4")
                if dds is not None:
                    return self._encode(image, dds, destination, result, findings, context)
            finally:
                shutil.rmtree(staging, ignore_errors=True)
        # Without a decoder for the source container we cannot re-encode it.
        findings.emit(
            "IMG_CANNOT_REENCODE_IWI",
            Category.IMAGE,
            Severity.ERROR,
            f"{image.name}: cannot re-encode a version {info.version} IWI",
            source_asset=image.name,
            likely_cause="codport reads IWI headers but does not decode IWI pixel "
                         "data, so a foreign-version IWI cannot be converted.",
            suggested_fix="Re-extract the source with DDS output (--image-format DDS), "
                          "which is what codport's own extractor requests.",
            auto_repairable=False,
        )
        return Result(value=None, findings=findings, confidence=0.0)

    def _encode(
        self,
        image: CodirImage,
        source: Path,
        destination: Path,
        result: ConvertedImage,
        findings: FindingLog,
        context: ConversionContext,
    ) -> Result[ConvertedImage]:
        tc = context.toolchain
        if not tc.image_converter.available:
            findings.emit(
                "IMG_NO_CONVERTER",
                Category.TOOLCHAIN,
                Severity.ERROR,
                "OpenAssetTools ImageConverter is required to produce BO2 textures",
                source_asset=image.name,
                suggested_fix="Set its path in Settings.",
                auto_repairable=False,
            )
            return Result(value=None, findings=findings, confidence=0.0)

        target = image.target_format()
        staging = context.workspace.converted / "textures"
        staging.mkdir(parents=True, exist_ok=True)
        dds_path = staging / f"{image.name}.dds"

        # A target that is not block compressed has to be written as such --
        # `ensure_block_compressed` would compress it by definition, and for a
        # lightmap that reintroduces the banding the uncompressed target exists
        # to avoid.
        if not target.block_compressed:
            ok, message = ensure_uncompressed(source, dds_path, target)
            if not ok:
                return self._encode_failed(image, message, findings)
            result.reencoded = read_dds_header(source).format is not target
        elif source.suffix.lower() == ".dds":
            info = read_dds_header(source)
            if info.block_compressed:
                # Already in a format ImageConverter takes, but a texture dumped
                # from a fastfile may carry only its top level -- and a missing
                # chain shows in game as untextured geometry at distance.
                ok, message = add_mip_chain(source, dds_path)
                if not ok:
                    result.notes.append(message)
            else:
                ok, message = ensure_block_compressed(source, dds_path, target)
                if not ok:
                    return self._encode_failed(image, message, findings)
                result.reencoded = True
        else:
            ok, message = ensure_block_compressed(source, dds_path, target)
            if not ok:
                return self._encode_failed(image, message, findings)
            result.reencoded = True

        proc = tc.runner.run(
            [tc.image_converter.require(), "--t6", dds_path],
            cwd=staging,
            timeout=300,
            label=f"iwi_{image.name}",
        )

        produced = dds_path.with_suffix(".iwi")
        if not produced.is_file():
            findings.emit(
                "IMG_CONVERSION_FAILED",
                Category.IMAGE,
                Severity.ERROR,
                f"{image.name}: ImageConverter produced no IWI",
                source_asset=image.name,
                likely_cause="The DDS was not in a format ImageConverter accepts.",
                suggested_fix="Check that the DDS is block compressed (DXT1/DXT3/DXT5).",
                auto_repairable=True,
                detail={"output": proc.tail(6)},
            )
            return Result(value=None, findings=findings, confidence=0.0)

        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(produced), destination)

        final = read_iwi_header(destination)
        result.iwi_path = destination
        result.format = final.format
        result.width, result.height = final.width, final.height
        result.mip_levels = final.mip_levels
        # Re-encoding a block-compressed source through another block format
        # loses a little; a straight encode from lossless pixels does not.
        result.confidence = 0.9 if result.reencoded else 0.97

        if final.mip_levels <= 1 and max(final.width, final.height) > 64:
            result.notes.append("no mip chain; this texture will alias at distance")
            findings.emit(
                "IMG_NO_MIPMAPS",
                Category.IMAGE,
                Severity.NOTE,
                f"{image.name}: converted without a mip chain",
                source_asset=image.name,
                likely_cause="The encoder used cannot write mipmaps.",
                suggested_fix="Install Microsoft's texconv for mip generation.",
                confidence=0.8,
            )

        self.converted[image.name] = result
        return Result(value=result, findings=findings, confidence=result.confidence)

    def _encode_failed(
        self, image: CodirImage, message: str, findings: FindingLog
    ) -> Result[ConvertedImage]:
        findings.emit(
            "IMG_ENCODE_FAILED",
            Category.IMAGE,
            Severity.ERROR,
            f"{image.name}: could not produce a block-compressed DDS",
            source_asset=image.name,
            likely_cause=message,
            suggested_fix="Convert the texture to PNG and retry, or supply a "
                          "pre-made DXT5 DDS.",
            auto_repairable=False,
        )
        return Result(value=None, findings=findings, confidence=0.0)

    # ---- checks ----------------------------------------------------------

    def _warn_colour_space(self, image: CodirImage, findings: FindingLog) -> None:
        """
        Catch linear data flagged as sRGB before it is baked in.

        This is the highest-value check in the texture pipeline: it never
        errors at runtime, and the symptom is "the whole map looks slightly
        wrong" with no obvious cause.
        """
        if image.semantic.is_linear and image.color_space is ColorSpace.SRGB:
            findings.emit(
                "IMG_COLORSPACE_MISMATCH",
                Category.IMAGE,
                Severity.WARNING,
                f"{image.name}: {image.semantic} data is flagged sRGB but holds "
                "linear values",
                source_asset=image.name,
                likely_cause="The texture's role was inferred rather than read from a "
                             "material binding.",
                suggested_fix="Treated as linear for conversion. Verify the texture is "
                              "bound to the slot you expect.",
                auto_repairable=True,
                confidence=0.7,
            )

        if image.semantic is Semantic.NORMAL and image.format is PixelFormat.DXT1:
            findings.emit(
                "IMG_NORMAL_AS_DXT1",
                Category.IMAGE,
                Severity.WARNING,
                f"{image.name}: normal map stored as DXT1",
                source_asset=image.name,
                likely_cause="DXT1's 5:6:5 colour endpoints cannot represent normals "
                             "without visible banding.",
                suggested_fix="Re-encoded as DXT5, which preserves far more of the "
                              "normal's precision.",
                auto_repairable=True,
            )
