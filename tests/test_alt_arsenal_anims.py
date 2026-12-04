"""Black Ops II guns keep their own view animations where the map has one of the same name (tester list, 2026-11)."""

from pathlib import Path

from codport.bo2.alt_arsenal import AltArsenal, renamed_cpxa, write_alt_arsenal


def _cpxa(name: str, payload: bytes = b"\x01\x02\x03") -> bytes:
    encoded = name.encode()
    return b"CPXA" + (1).to_bytes(4, "little") + len(encoded).to_bytes(4, "little") + encoded + payload


def test_a_cpxa_is_renamed_inside_its_header():
    out = renamed_cpxa(_cpxa("viewmodel_m14_reload"), "viewmodel_m14_reload_t6")
    assert out == _cpxa("viewmodel_m14_reload_t6")


def test_a_donor_gun_naming_the_maps_animation_gets_its_own_copy(tmp_path: Path):
    donor = tmp_path / "donor"
    (donor / "weapons").mkdir(parents=True)
    (donor / "xanim").mkdir()
    (donor / "weapons" / "m14_zm").write_text(
        "WEAPONFILE\\reloadAnim\\viewmodel_m14_reload\\idleAnim\\viewmodel_m14_t6_idle\\gunModel\\t6_wpn_ar_m14_view",
        encoding="latin-1")
    (donor / "xanim" / "viewmodel_m14_reload.cpxa").write_bytes(_cpxa("viewmodel_m14_reload", b"bo2"))
    zone_raw = tmp_path / "zone_raw"
    plan = AltArsenal(weapons={"m14_t6_zm": donor / "weapons" / "m14_zm"}, renames={"m14_zm": "m14_t6_zm"})
    write_alt_arsenal(plan, zone_raw, map_anims=["viewmodel_m14_reload"])
    text = (zone_raw / "weapons" / "m14_t6_zm").read_text(encoding="latin-1")
    assert "\\reloadAnim\\viewmodel_m14_reload_t6\\" in text
    assert "\\idleAnim\\viewmodel_m14_t6_idle\\" in text
    assert (zone_raw / "xanim" / "viewmodel_m14_reload_t6.cpxa").read_bytes() == _cpxa("viewmodel_m14_reload_t6", b"bo2")
    assert plan.anim_renames == {"viewmodel_m14_reload": "viewmodel_m14_reload_t6"}


def test_an_animation_identical_to_the_maps_stays_shared(tmp_path: Path):
    donor = tmp_path / "donor"
    (donor / "weapons").mkdir(parents=True)
    (donor / "xanim").mkdir()
    (donor / "weapons" / "m14_zm").write_text("WEAPONFILE\\reloadAnim\\viewmodel_m14_reload", encoding="latin-1")
    (donor / "xanim" / "viewmodel_m14_reload.cpxa").write_bytes(_cpxa("viewmodel_m14_reload"))
    ours = tmp_path / "map" / "viewmodel_m14_reload.cpxa"
    ours.parent.mkdir()
    ours.write_bytes(_cpxa("viewmodel_m14_reload"))
    zone_raw = tmp_path / "zone_raw"
    plan = AltArsenal(weapons={"m14_t6_zm": donor / "weapons" / "m14_zm"})
    write_alt_arsenal(plan, zone_raw, map_anims={"viewmodel_m14_reload": ours})
    assert "viewmodel_m14_reload_t6" not in (zone_raw / "weapons" / "m14_t6_zm").read_text(encoding="latin-1")
    assert plan.anim_renames == {}
