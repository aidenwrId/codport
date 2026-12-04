"""A project made inside its source folder is not read as more of the source (codport/detect/source_files.py)."""

from codport.detect.source_files import source_fastfiles


def test_a_project_inside_the_source_folder_is_not_part_of_the_source(tmp_path):
    (tmp_path / "zombie_coast.ff").write_bytes(b"bo1")
    (tmp_path / "zone").mkdir()
    (tmp_path / "zone" / "zombie_coast_patch.ff").write_bytes(b"bo1")
    project = tmp_path / "New folder"
    (project / "bo2" / "zone_out" / "zombie_coast").mkdir(parents=True)
    (project / "project.json").write_text("{}", encoding="utf-8")
    (project / "bo2" / "zone_out" / "zombie_coast" / "zombie_coast.ff").write_bytes(b"bo2 build")

    assert source_fastfiles(tmp_path) == [tmp_path / "zombie_coast.ff", tmp_path / "zone" / "zombie_coast_patch.ff"]
