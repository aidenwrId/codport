"""
Black Ops II alias tables checked the way OAT's soundbank loader (LoaderSoundBankT6) reads them, before the
link: one bad cell fails the whole bank, and the Linker reports only "Could not load asset" for it.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

from codport.convert.t4_sound import T6_COLUMN_RANGES

_OAT_LOADER = Path("ObjLoading/Game/T6/Sound/LoaderSoundBankT6.cpp")
_OAT_STRINGS = Path("ObjCommon/Game/T6/Sound/SoundConstantsT6.h")


def enum_columns(oat_src: Path) -> dict[str, list[str]]:
    """Column -> the names its enum accepts, read from the OAT source this build links with."""
    loader = (oat_src / _OAT_LOADER).read_text(encoding="utf-8")
    headers = dict((m, h) for h, m in re.findall(r'RequireIndexForHeader\("(\w+)", (m_\w+)\)', loader))
    tables: dict[str, list[str]] = {}
    for path in (oat_src / "ObjCommon" / "Game" / "T6").rglob("*.h"):
        text = path.read_text(encoding="utf-8", errors="replace")
        for name, body in re.findall(r"(SOUND_[A-Z_]+)\s*(?:\[\])?\s*\{(.*?)\};", text, re.S):
            tables.setdefault(name, re.findall(r'"([^"]*)"', body))
    out: dict[str, list[str]] = {}
    for member, table in re.findall(r"ReadColumnEnum(?:Flags)?\(headerRow, row, headers\.(m_\w+), rowIndex, \w+(?:\.\w+)?, (SOUND_\w+)\)", loader):
        if member in headers and table in tables:
            out[headers[member]] = tables[table]
    return out


def check_alias_table(path: Path, enums: dict[str, list[str]] | None = None) -> list[str]:
    """Every cell the loader would reject, as 'row N col: value'."""
    problems: list[str] = []
    with open(path, newline="", encoding="utf-8") as handle:
        for index, row in enumerate(csv.DictReader(handle), start=1):
            for column, (kind, low, high) in T6_COLUMN_RANGES.items():
                cell = row.get(column)
                if cell is None:
                    continue
                try:
                    value = float(cell or 0)
                except ValueError:
                    problems.append(f"row {index} {column}: {cell!r}")
                    continue
                if not low <= value <= high or (kind != "float" and not cell.lstrip("-").isdigit() and cell != ""):
                    problems.append(f"row {index} {column}: {cell!r}")
            for column, names in (enums or {}).items():
                cell = row.get(column)
                if cell is None or cell == "":
                    continue
                parts = cell.split() if column == "RandomizeType" else [cell]
                if any(p not in names for p in parts):
                    problems.append(f"row {index} {column}: {cell!r}")
    return problems
