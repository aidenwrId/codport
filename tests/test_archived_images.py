"""Material bindings to images in the source game's archives are kept, and blanked only if they fail."""

import json
import zipfile
from types import SimpleNamespace

from codport.convert import map_shell
from codport.convert.materials import MaterialConverter
from codport.convert.texture_closure import _blank_unrecoverable


def test_archive_images_are_indexed_once_case_insensitively(tmp_path, monkeypatch):
    archive = tmp_path / "iw_04.iwd"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("images/~-gZombie_Vending_Jugg_col.iwi", b"x")
        zf.writestr("sound/x.wav", b"x")
    calls = []
    monkeypatch.setattr(map_shell, "source_archives", lambda context: calls.append(1) or [archive])
    context = SimpleNamespace(scratch={})
    assert MaterialConverter._archived_images(context) == {"~-gzombie_vending_jugg_col"}
    assert MaterialConverter._archived_images(context) == {"~-gzombie_vending_jugg_col"}
    assert calls == [1]


def test_an_archive_image_that_will_not_convert_gets_the_slot_filler(tmp_path):
    materials = tmp_path / "materials" / "mc"
    materials.mkdir(parents=True)
    path = materials / "mtl_jugg.json"
    path.write_text(json.dumps({"textures": [
        {"name": "colorMap", "image": "~-gjugg_col"},
        {"name": "normalMap", "image": "~-gjugg_col"},
        {"name": "specularMap", "image": "other"},
    ]}))
    blanked = _blank_unrecoverable(tmp_path, {"~-gjugg_col": ["mc/mtl_jugg"]})
    assert blanked == ["mc/mtl_jugg:~-gjugg_col"]
    images = [t["image"] for t in json.loads(path.read_text())["textures"]]
    assert images == ["$white", "$identitynormalmap", "other"]
