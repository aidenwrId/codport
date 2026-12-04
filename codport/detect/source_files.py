"""
A source folder's fastfiles, without the ones a codport project inside it built.

A project may be made inside the folder it converts (the user's MP build of Coast: source `Desktop/coast`,
project `Desktop/coast/New folder`). Searched as a whole, the folder then held the previous build's own
Black Ops II `zombie_coast.ff`, which was extracted beside the Black Ops one as more of the source: its
converted entities, with no path nodes and multiplayer spawn classes, replaced the map's own, and the
build stopped with "the map has no player spawns".
"""

from __future__ import annotations

import os
from pathlib import Path

#: The file that marks a codport project folder (codport.core.workspace.Workspace.CONFIG_NAME).
PROJECT_MARKER = "project.json"


def source_fastfiles(folder: Path) -> list[Path]:
    """Every `.ff` under `folder`, skipping any codport project folder below it."""
    folder = Path(folder)
    found: list[Path] = []
    for root, dirs, files in os.walk(folder):
        here = Path(root)
        if here != folder and (here / PROJECT_MARKER).is_file():
            dirs[:] = []
            continue
        found += [here / f for f in files if f.lower().endswith(".ff")]
    return sorted(found)
