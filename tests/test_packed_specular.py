"""Black Ops packed specular maps become a neutral specular colour instead of pure green."""

from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image

from codport.codir.image import CodirImage
from codport.convert.images import DIELECTRIC_SPECULAR, ImageConverter
from codport.core.errors import FindingLog


def _dds(path: Path, rgba: tuple[int, int, int, int]) -> Path:
    Image.fromarray(np.full((8, 8, 4), rgba, np.uint8), "RGBA").save(path, format="DDS")
    return path


def _context(tmp_path: Path):
    return SimpleNamespace(workspace=SimpleNamespace(converted=tmp_path / "converted"))


def test_packed_specular_is_neutral_grey_with_gloss_kept(tmp_path: Path):
    source = _dds(tmp_path / "packed.dds", (0, 255, 0, 140))
    image = CodirImage(name="~$black-r&$white-r&$black-r&~~466d274d", source_game="t5", file_path=str(source))
    findings = FindingLog()

    neutral = ImageConverter()._neutral_packed_specular(image, source, _context(tmp_path), findings)

    pixels = np.array(Image.open(neutral).convert("RGBA"))
    assert (pixels[..., 0] == DIELECTRIC_SPECULAR).all() and (pixels[..., 1] == DIELECTRIC_SPECULAR).all()
    assert (pixels[..., 3] == 140).all()
    assert any(f.code == "IMG_PACKED_SPECULAR_NEUTRALISED" for f in findings)


def test_other_images_are_left_alone(tmp_path: Path):
    context = _context(tmp_path)
    ordinary = CodirImage(name="~~-gsnow_cliff_4_s-rgb&~-rsno~a7869a28", source_game="t5",
                          file_path=str(_dds(tmp_path / "a.dds", (0, 255, 0, 140))))
    coloured = CodirImage(name="~$black-r&something~1234", source_game="t5",
                          file_path=str(_dds(tmp_path / "b.dds", (200, 180, 160, 255))))
    converter = ImageConverter()
    assert converter._neutral_packed_specular(ordinary, Path(ordinary.file_path), context, FindingLog()) is None
    assert converter._neutral_packed_specular(coloured, Path(coloured.file_path), context, FindingLog()) is None


def test_a_weapon_pack_uses_its_red_specular(tmp_path: Path):
    """`~weapon_foregrip_sc-r&$white-...`: red is the specular, green the constant $white."""
    source = _dds(tmp_path / "weapon.dds", (100, 255, 0, 90))
    image = CodirImage(name="~weapon_foregrip_sc-r&$white-~7487a445", source_game="t5", file_path=str(source))
    neutral = ImageConverter()._neutral_packed_specular(image, source, _context(tmp_path), FindingLog())
    pixels = np.array(Image.open(neutral).convert("RGBA"))
    expected = round(100 * DIELECTRIC_SPECULAR / 255.0)
    assert (pixels[..., :3] == expected).all()
    assert (pixels[..., 3] == 90).all()
