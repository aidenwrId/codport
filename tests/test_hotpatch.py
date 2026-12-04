"""
The script hot-patch (tools/dev/hotpatch.py): only functions that changed are swapped into the installed
build, comments and line endings do not count as changes, and the map's own functions it calls are named
by their file.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "dev"))

import hotpatch  # noqa: E402

BS = chr(92)
CRLF2 = chr(13) + chr(13) + chr(10)


def test_functions_are_read_from_a_build_with_doubled_line_endings():
    text = CRLF2.join(["// header", "", "codport_a( x )", "{", "\tx = 1;", "}", "", "codport_b()", "{", "}", ""])
    found = hotpatch.functions(text)
    assert list(found) == ["codport_a", "codport_b"]
    assert found["codport_a"] == chr(10).join(["codport_a( x )", "{", "\tx = 1;", "}"])


def test_comments_and_blank_lines_are_not_changes():
    a = chr(10).join(["f()", "{", "\t// old note", "\tx = 1;", "}"])
    b = chr(10).join(["f()", "{", "", "\tx = 1;   // new note", "}"])
    assert hotpatch.normal(a) == hotpatch.normal(b)
    assert hotpatch.normal(a) != hotpatch.normal(a.replace("1", "2"))


def test_only_changed_functions_already_in_the_build_are_swapped_and_map_calls_name_their_file():
    part1 = BS.join(["maps", "mp", "zombie_coast_part1"])
    baseline = {
        "codport_george_setup": (part1, "codport_george_setup()\n{\n\tself.a = 1;\n}"),
        "codport_george_reach": (part1, "codport_george_reach()\n{\n}"),
        "codport_array_add": (BS.join(["maps", "mp", "zombie_coast"]), "codport_array_add( a, b )\n{\n}"),
    }
    candidates = {
        "codport_george_setup": "codport_george_setup()\n{\n\tself.a = 2;\n\tx = codport_array_add( 1, 2 );"
                                "\n\tself thread codport_george_reach();\n\tf = ::codport_array_add;\n}",
        "codport_george_reach": "codport_george_reach()\n{\n}",
    }
    text = hotpatch.hot_script("zombie_coast", ["codport_george_setup"], candidates, baseline, ["#include x;"])
    assert f"replacefunc( {part1}::codport_george_setup, ::codport_george_setup );" in text
    assert "replacefunc( " + part1 + "::codport_george_reach" not in text
    main = BS.join(["maps", "mp", "zombie_coast"])
    assert f"x = {main}::codport_array_add( 1, 2 );" in text
    assert f"f = {main}::codport_array_add;" in text
    # Its own functions stay local: the patched copies call each other.
    assert "self thread codport_george_reach();" in text
    assert 'if ( getdvar( "mapname" ) != "zombie_coast" )' in text


def test_the_current_george_code_is_a_set_of_functions_the_hot_patch_can_read():
    found = hotpatch.candidate_functions("zombie_coast")
    assert "codport_george_setup" in found and "codport_george_setpiece" in found
