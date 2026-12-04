"""
A ported model must keep its physics preset, and the preset must ship with the map.

zombie_coast crashed mid-round at 0x008E8CF2 on 2026-09-18: the engine launched a gibbed limb as a
physics object and read the model's physics preset through a null pointer. In Black Ops the six
limb models every Coast zombie throws carry preset "gib"; codport read that and never wrote it.
"""

from __future__ import annotations

import json

from codport.bo2.physpresets import referenced_physpresets, resolve_physpresets
from codport.codir.model import CodirModel
from codport.convert.models import ModelConverter


def _model(tmp_path, name, preset=None):
    folder = tmp_path / "zone_raw" / "xmodel"
    folder.mkdir(parents=True, exist_ok=True)
    data = {"lods": [], "type": "rigid"}
    if preset:
        data["physPreset"] = preset
    (folder / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")


def _preset(folder, name):
    (folder / "physic").mkdir(parents=True, exist_ok=True)
    (folder / "physic" / name).write_text("PHYSIC\\mass\\3", encoding="utf-8")
    return folder / "physic" / name


def test_the_converter_keeps_the_source_preset():
    limb = CodirModel(name="c_zom_barechest_body_g_rarmspawn")
    limb.collision.physics_preset = "gib"
    assert ModelConverter._physics_preset(limb) == "gib"


def test_a_model_without_a_preset_keeps_none():
    # Most props have none; inventing one would change how they behave when launched.
    assert ModelConverter._physics_preset(CodirModel(name="p_zom_lighthouse")) is None
    blank = CodirModel(name="p_zom_crate")
    blank.collision.physics_preset = "  "
    assert ModelConverter._physics_preset(blank) is None


def test_every_named_preset_is_collected_with_its_models(tmp_path):
    _model(tmp_path, "c_zom_barechest_body_g_rarmspawn", "gib")
    _model(tmp_path, "c_zom_scuba_body_g_llegspawn", "gib")
    _model(tmp_path, "fx_debris_brick_03_clump", "brick")
    _model(tmp_path, "p_zom_lighthouse")
    refs = referenced_physpresets(tmp_path / "zone_raw")
    assert refs == {"brick": ["fx_debris_brick_03_clump"],
                    "gib": ["c_zom_barechest_body_g_rarmspawn", "c_zom_scuba_body_g_llegspawn"]}


def test_presets_resolve_nearest_first_and_stock_ones_are_copied(tmp_path):
    raw = tmp_path / "zone_raw"
    for name, preset in [("a", "local_one"), ("b", "gib"), ("c", "brick"), ("d", "cork_board")]:
        _model(tmp_path, name, preset)
    _preset(raw, "local_one")
    donor = tmp_path / "donor"
    _preset(donor, "gib")
    stock = _preset(tmp_path / "stock_dump", "cork_board")
    asked = []

    def fetch(name):
        asked.append(name)
        return (stock, "zm_prison") if name == "cork_board" else None

    report = resolve_physpresets(raw, [donor], runtime_presets=["brick"], fetch=fetch)
    assert report.local == ["local_one"]
    assert report.search_path == ["gib"]
    assert report.runtime == ["brick"]            # referenced, never copied
    assert report.staged == {"cork_board": "zm_prison"}
    assert (raw / "physic" / "cork_board").is_file()
    assert not (raw / "physic" / "brick").exists()
    assert asked == ["cork_board"]                # only what nothing closer provides
    assert report.ok


def test_a_preset_nothing_provides_is_reported_with_its_models(tmp_path):
    _model(tmp_path, "c_zom_barechest_body_g_rarmspawn", "gib")
    report = resolve_physpresets(tmp_path / "zone_raw", fetch=lambda name: None)
    assert not report.ok
    assert report.unresolved == {"gib": ["c_zom_barechest_body_g_rarmspawn"]}
