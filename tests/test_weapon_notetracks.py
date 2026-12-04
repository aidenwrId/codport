"""Dumped weapon files are put back into the one-pair-per-line form the Linker reads."""

from codport.bo2.zombies_weapons import MARKER, donor_folder, reflow_notetrack_maps


def test_a_dump_codport_did_not_build_is_left_alone(tmp_path):
    (tmp_path / "donors" / "zm_tomb").mkdir(parents=True)  # a hand-made dump another build uses
    (tmp_path / "donors" / "zm_nuked").mkdir(parents=True)
    (tmp_path / "donors" / "zm_nuked" / MARKER).write_text("{}")
    assert donor_folder(tmp_path, "zm_tomb").name == "zm_tomb.codport"
    assert donor_folder(tmp_path, "zm_nuked").name == "zm_nuked"
    assert donor_folder(tmp_path, "zm_prison").name == "zm_prison"


def test_pairs_are_split_one_per_line_and_nothing_else_changes(tmp_path):
    weapons = tmp_path / "weapons"
    weapons.mkdir()
    original = (b"WEAPONFILE\\displayName\\RAY\\notetrackSoundMap\\"
                b"open open battery_out battery_out\nclose close\\reloadTime\\2")
    (weapons / "ray_gun_zm").write_bytes(original)
    (weapons / "plain_zm").write_bytes(b"WEAPONFILE\\displayName\\X")
    (weapons / "odd_zm").write_bytes(b"WEAPONFILE\\notetrackSoundMap\\a b c\\x\\y")

    assert reflow_notetrack_maps(weapons) == (1, ["odd_zm"])
    assert (weapons / "ray_gun_zm").read_bytes() == (
        b"WEAPONFILE\\displayName\\RAY\\notetrackSoundMap\\"
        b"open open\nbattery_out battery_out\nclose close\\reloadTime\\2")
    assert (weapons / "plain_zm").read_bytes() == b"WEAPONFILE\\displayName\\X"
    assert (weapons / "odd_zm").read_bytes() == b"WEAPONFILE\\notetrackSoundMap\\a b c\\x\\y"
    assert reflow_notetrack_maps(weapons) == (0, ["odd_zm"])
