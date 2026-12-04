"""
A World at War mod's loose .iwd scripts added to the dump (codport/convert/t4_iwd_scripts.py).
"""

from __future__ import annotations

import zipfile

from codport.convert.t4_iwd_scripts import merge_iwd_scripts


def _iwd(path, files):
    with zipfile.ZipFile(path, "w") as zf:
        for name, text in files.items():
            zf.writestr(name, text)
    return path


def test_fastfile_scripts_win_and_missing_ones_are_added(tmp_path):
    dump = tmp_path / "dump"
    (dump / "maps").mkdir(parents=True)
    (dump / "maps" / "_load.gsc").write_text("fastfile")
    a = _iwd(tmp_path / "a_mod.iwd", {"maps/_load.gsc": "old", "maps/_utility.gsc": "from a",
                                      "images/x.iwi": "img"})
    b = _iwd(tmp_path / "ugx_mod.iwd", {"maps/_utility.gsc": "from ugx", "maps/ugxm_boss.gsc": "boss",
                                        "mp/table.csv": "1,2"})
    report = merge_iwd_scripts(dump, [a, b])
    assert (dump / "maps" / "_load.gsc").read_text() == "fastfile"
    assert (dump / "maps" / "_utility.gsc").read_text() == "from ugx"   # alphabetically last archive wins
    assert (dump / "maps" / "ugxm_boss.gsc").read_text() == "boss"
    assert (dump / "mp" / "table.csv").is_file() and not (dump / "images").exists()
    assert "maps/_load.gsc" in report.shadowed and report.added["maps/_utility.gsc"] == "ugx_mod.iwd"
