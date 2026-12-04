"""
A script `light` entity is kept when the native world carries its light definition
(codport/convert/entities.py EntityConverter._carried_lightdefs).

zombie_coast v75 dropped 15 lights naming white_light although its built zone lists
`gfxlightdef,white_light`: the check knew only the definitions Black Ops II always loads.
"""

from __future__ import annotations

from types import SimpleNamespace as NS

import codport.bo2.primary_lights as primary_lights
import codport.formats.worldpkg as worldpkg
from codport.convert.entities import EntityConverter


def _context(native_world=True, usable=True):
    return NS(scratch={}, workspace=NS(config=NS(build=NS(native_world=native_world)), extracted="x"),
              package=NS(world=NS(source_world=NS(usable=usable, package="pkg"))))


def test_the_world_primary_lights_definitions_count_as_loaded(monkeypatch):
    calls = []
    monkeypatch.setattr(worldpkg.WorldPackage, "load", classmethod(lambda cls, d: calls.append(d) or "world"))
    monkeypatch.setattr(primary_lights, "collect_primary_lights",
                        lambda world, extracted: primary_lights.PrimaryLights(
                            defs=[primary_lights.LightDef("white_light", "whitesquare"),
                                  primary_lights.LightDef("gobo_grate", "gobo")]))
    context = _context()
    assert EntityConverter._carried_lightdefs(context) == {"white_light", "gobo_grate"}
    assert EntityConverter._carried_lightdefs(context) == {"white_light", "gobo_grate"}
    assert len(calls) == 1  # once per conversion


def test_nothing_is_carried_without_the_native_world_or_its_package(monkeypatch):
    monkeypatch.setattr(worldpkg.WorldPackage, "load", classmethod(lambda cls, d: (_ for _ in ()).throw(OSError())))
    assert EntityConverter._carried_lightdefs(_context(native_world=False)) == set()
    assert EntityConverter._carried_lightdefs(_context(usable=False)) == set()
    assert EntityConverter._carried_lightdefs(_context()) == set()  # unreadable package
