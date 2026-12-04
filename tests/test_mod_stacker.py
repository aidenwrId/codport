"""The mod stacker's loose-file rules (codport/mods/stacker.py); the fastfile merge needs the game's Linker."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from codport.mods.stacker import MARKER, stack


def _toolchain(tmp_path: Path):
    linker = tmp_path / "oat" / "Linker.exe"
    linker.parent.mkdir(exist_ok=True)
    linker.write_bytes(b"")
    (linker.parent / "Unlinker.exe").write_bytes(b"")
    return SimpleNamespace(linker=SimpleNamespace(require=lambda: linker), runner=None,
                           bo2_load_zones=lambda mode=None: [])


def _mod(root: Path, name: str, files: dict[str, str]) -> Path:
    folder = root / name
    for rel, text in files.items():
        (folder / rel).parent.mkdir(parents=True, exist_ok=True)
        (folder / rel).write_text(text)
    return folder


def test_the_higher_mod_wins_and_archives_never_replace_each_other(tmp_path):
    mods = tmp_path / "mods"
    a = _mod(mods, "a", {"scripts/zm/x.csc": "a", "ui/t6/menu.lua": "a", "z.iwd": "a", "mod.json": "{}",
                         "games_mp.log": "log"})
    b = _mod(mods, "b", {"scripts/zm/x.csc": "b", "images/i.iwi": "b", "z.iwd": "b"})
    result = stack([a, b], mods / "stack", _toolchain(tmp_path))
    out = mods / "stack"
    assert result.ok, result.messages
    assert (out / "scripts/zm/x.csc").read_text() == "a"
    assert (out / "images/i.iwi").read_text() == "b"
    assert {(out / "z.iwd").read_text(), (out / "a_z.iwd").read_text()} == {"a", "b"}
    assert not (out / "games_mp.log").exists()
    assert any("scripts/zm/x.csc" in c for c in result.conflicts)
    assert json.loads((out / MARKER).read_text())["mods"] == ["a", "b"]
    # The sources are untouched.
    assert (b / "scripts/zm/x.csc").read_text() == "b" and (a / "games_mp.log").is_file()


def test_a_folder_it_did_not_make_is_never_replaced(tmp_path):
    mods = tmp_path / "mods"
    a, b = _mod(mods, "a", {"x.txt": "a"}), _mod(mods, "b", {"y.txt": "b"})
    mine = _mod(mods, "mine", {"keep.txt": "keep"})
    result = stack([a, b], mine, _toolchain(tmp_path))
    assert not result.ok and (mine / "keep.txt").read_text() == "keep"
    assert not stack([a, b], a, _toolchain(tmp_path)).ok


def test_restacking_drops_a_mod_that_was_turned_off(tmp_path):
    mods = tmp_path / "mods"
    a = _mod(mods, "a", {"scripts/zm/a.csc": "a"})
    b = _mod(mods, "b", {"scripts/zm/b.csc": "b"})
    c = _mod(mods, "c", {"scripts/zm/c.csc": "c"})
    out = mods / "stack"
    assert stack([a, b, c], out, _toolchain(tmp_path)).ok
    assert stack([a, c], out, _toolchain(tmp_path)).ok
    assert not (out / "scripts/zm/b.csc").exists() and (out / "scripts/zm/c.csc").is_file()
