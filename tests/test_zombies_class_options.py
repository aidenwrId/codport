"""
A zombies script never calls calcweaponoptions with two arguments (codport/validate/output_audit.py).

zombie_coast v73 crashed taking the nesting dolls from the box: Black Ops II reads two arguments as a
multiplayer class and slot (t6zm.exe 0x820a90) and looks the camo up in `customClass` stats, which a
zombies game does not have. v73's dolls script had two such calls.
"""

from __future__ import annotations

from codport.validate.output_audit import _call_arguments, check_zombies_class_options


def test_arguments_are_counted_at_the_top_level_only():
    text = ('a = self CalcWeaponOptions(x, f(1, 2));\nb = calcweaponoptions( "a,b", 0, 0, 0 );\n'
            "c = calcweaponoptions();\n")
    assert _call_arguments(text, "calcweaponoptions") == [(1, 2), (2, 4), (3, 0)]


def test_two_argument_calls_block_and_comments_do_not(tmp_path):
    maps = tmp_path / "maps" / "mp"
    maps.mkdir(parents=True)
    (maps / "_zombiemode_weap_nesting_dolls.gsc").write_text(
        "give()\n{\n\t// self CalcWeaponOptions(a, b);\n\tself giveweapon(w, 0, self CalcWeaponOptions(start_cammo, 0));\n}\n",
        encoding="utf-8")
    (maps / "other.gsc").write_text("f()\n{\n\tself calcweaponoptions(c, 0, 0, 0);\n}\n", encoding="utf-8")
    result = check_zombies_class_options(tmp_path / "maps")
    assert not result["ok"]
    assert result["two_argument_calls"] == ["mp/_zombiemode_weap_nesting_dolls.gsc:4"]
