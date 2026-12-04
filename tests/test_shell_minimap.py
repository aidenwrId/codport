"""
A missing minimap image only blocks a map whose script actually asks for it.

Regression for zombie_coast v27: Call of the Dead comments out its setupMiniMap call -- zombies has
no minimap -- yet the port blocked on `compass_map_zombie_coast`, which Black Ops never shipped.
"""

from __future__ import annotations

from types import SimpleNamespace

from codport.convert.map_shell import _minimap_requested


def _context(*sources: str) -> SimpleNamespace:
    scripts = {f"maps/s{i}.gsc": SimpleNamespace(source=source) for i, source in enumerate(sources)}
    return SimpleNamespace(package=SimpleNamespace(scripts=scripts))


def test_a_multiplayer_map_script_requests_its_minimap():
    source = 'main()\n{\n\tmaps\\mp\\_compass::setupMiniMap( "compass_map_mp_area51" );\n}\n'
    assert _minimap_requested(_context(source))


def test_a_commented_out_call_is_not_a_request():
    source = 'main()\n{\n\t//maps\\_compass::setupMiniMap("menu_map_zombie_coast"); \n}\n'
    assert not _minimap_requested(_context(source))


def test_unknown_scripts_count_as_a_request():
    assert _minimap_requested(SimpleNamespace(package=None))
