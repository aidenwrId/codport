"""
No sound alias is looked up in a bank its audio is not in (codport/validate/output_audit.py).

zombie_coast v145: George's three primed aliases had their audio in the loaded bank (WAV), but
Black Ops II looks primed aliases up among the streamed entries -- "Unable to find sound bank entry
for streamed sound" -- and his beam and water exits were silent.
"""

from __future__ import annotations

from codport.validate.output_audit import check_alias_storage

HEADER = "Name,FileSource,Storage\n"


def _bank(tmp_path, rows: str):
    bank = tmp_path / "soundbank"
    bank.mkdir()
    (bank / "zmb_coast.all.aliases.csv").write_text(HEADER + rows, encoding="utf-8")
    return check_alias_storage(tmp_path)


def test_a_primed_alias_with_loaded_audio_blocks(tmp_path):
    result = _bank(tmp_path, "zmb_director_beam,sound/beam.wav,primed\nzmb_ok,sound/ok.wav,loaded\n")
    assert not result["ok"] and result["examples"] == ["zmb_director_beam (primed, wav)"]


def test_loaded_flac_and_streamed_wav_block(tmp_path):
    result = _bank(tmp_path, "a,sound/a.flac,loaded\nb,sound/b.wav,streamed\n")
    assert result["mismatched"] == 2


def test_matching_storage_is_fine(tmp_path):
    assert _bank(tmp_path, "a,sound/a.wav,loaded\nb,sound/b.flac,streamed\nc,,loaded\n")["ok"]
