"""Images linked from extra search paths are copied where the installers look."""

from pathlib import Path

from codport.bo2.linked_images import listed_images, materialize

LISTING = (
    "\x1b[37mmaterial, mc/mtl_viewarm_zom_suit\x1b[0m\n"
    "\x1b[37mimage, ~-gviewarm_zom_suit_c\x1b[0m\n"
    "image, specialty_juggernaut_zombies\n"
    "image, ,$black\n"
    "image, own_texture\n"
    "image, $white\n"
    "image, nowhere_at_all\n"
)


def test_listing_keeps_zone_images_and_drops_references():
    assert listed_images(LISTING) == ["$white", "nowhere_at_all", "own_texture", "specialty_juggernaut_zombies",
                                      "~-gviewarm_zom_suit_c"]


def test_materialize_copies_donor_images_and_keeps_project_ones(tmp_path: Path):
    project = tmp_path / "zone_raw" / "images"
    project.mkdir(parents=True)
    (project / "own_texture.iwi").write_bytes(b"project")
    donor_a, donor_b = tmp_path / "donor_a", tmp_path / "donor_b"
    (donor_a / "images").mkdir(parents=True)
    (donor_b / "images").mkdir(parents=True)
    (donor_a / "images" / "specialty_juggernaut_zombies.iwi").write_bytes(b"a")
    (donor_b / "images" / "specialty_juggernaut_zombies.iwi").write_bytes(b"b")
    (donor_b / "images" / "~-gviewarm_zom_suit_c.iwi").write_bytes(b"hands")
    (donor_a / "images" / "own_texture.iwi").write_bytes(b"donor")

    report = materialize(listed_images(LISTING), project, [donor_a, donor_b])

    assert sorted(report.copied) == ["specialty_juggernaut_zombies", "~-gviewarm_zom_suit_c"]
    assert (project / "specialty_juggernaut_zombies.iwi").read_bytes() == b"a"  # first search path wins
    assert (project / "own_texture.iwi").read_bytes() == b"project"             # never overwritten
    assert report.already_present == 1
    assert report.missing == ["nowhere_at_all"]                                  # $white is built in
