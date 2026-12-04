"""v175: the power-up announcer came a second late (StartDelay 1000 from Black Ops' table); only its rows go to 0."""

from codport.convert.announcer_timing import zero_announcer_delay


def test_only_the_announcer_loses_its_start_delay(tmp_path):
    table = tmp_path / "bank.english.aliases.csv"
    table.write_text("Name,FileSource,StartDelay\n"
                     "zmb_vox_ann_maxammo,a.flac,1000\n"
                     "zmb_door_open,b.flac,500\n", encoding="latin-1")
    assert zero_announcer_delay(tmp_path) == 1
    lines = table.read_text(encoding="latin-1").splitlines()
    assert lines[1].endswith(",0") and lines[2].endswith(",500")
