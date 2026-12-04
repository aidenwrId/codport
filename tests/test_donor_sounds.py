"""
The weapon donor's aliases join the port's bank; the port's own always win a name.

Regression for zombie_coast v50 (2026-09-25): the donor weapons' fire and reload aliases and
Black Ops II's zombie vocals live in zm_nuked's bank, which a usermap never loads -- the guns and
the zombies were silent.
"""

from __future__ import annotations

import csv
import io
import struct

from codport.bo2.donor_sounds import merge_donor_aliases, snd_hash

HEADER = ["Name", "FileSource", "Storage", "Duck", "LimitType"]


def _table(path, rows):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(HEADER)
    writer.writerows(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(out.getvalue(), encoding="utf-8")


def _wav(path):
    data = b"\0\0" * 8
    fmt = struct.pack("<HHIIHH", 1, 1, 48000, 96000, 2, 16)
    blob = b"RIFF" + struct.pack("<I", 36 + len(data) + 10) + b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt \
        + b"LIST" + struct.pack("<I", 2) + b"xx" + b"data" + struct.pack("<I", len(data)) + data
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)


def test_snd_hash_is_openassettools_own():
    # Common::SND_HashName: 0x1505 seed, times 0x1003F, lower-cased, 0 becomes 1.
    assert snd_hash("a") == (0x1505 * 0x1003F + ord("a")) & 0xFFFFFFFF
    assert snd_hash("A") == snd_hash("a")


def test_missing_aliases_join_with_their_audio_and_stock_references(tmp_path):
    zone = tmp_path / "zone_raw"
    donor = tmp_path / "donor"
    _table(zone / "soundbank" / "zmb_coast.all.aliases.csv", [["zmb_laugh", "sound/vox/laugh.wav", "loaded", "", "none"]])
    external = r"raw\sound\zmb\vox\zombie\attack_00.LN55.pc.snd"
    _table(donor / "soundbank" / "zmb_nuked_real.all.aliases.csv", [
        ["zmb_laugh", r"raw\sound\nuked\laugh.pc.snd.wav", "loaded", "snp_x", "none"],            # port wins
        ["wpn_1911_fire_plr", r"raw\sound\wpn\1911\fire.LN55.pc.snd.wav", "loaded", "snp_wpn", "none"],
        ["zmb_vocals_zombie_attack", external, "loaded", "", "none"],                              # stock bank
        ["zmb_vocals_zombie_behind", r"raw\sound\zmb\vox\gone.LN55.pc.snd", "loaded", "", "none"],  # nowhere
    ])
    _wav(donor / "sound" / "wpn" / "1911" / "fire.LN55.pc.snd.wav")

    report = merge_donor_aliases(donor, zone, "zmb_coast", {snd_hash(external)})

    rows = list(csv.reader(open(zone / "soundbank" / "zmb_coast.all.aliases.csv", encoding="utf-8")))
    by_name = {r[0]: r for r in rows[1:]}
    assert set(by_name) == {"zmb_laugh", "wpn_1911_fire_plr", "zmb_vocals_zombie_attack"}
    assert by_name["zmb_laugh"][1] == "sound/vox/laugh.wav"
    assert by_name["wpn_1911_fire_plr"][1] == "sound/wpn/1911/fire.LN55.pc.snd.wav"
    assert by_name["wpn_1911_fire_plr"][3] == ""          # no duck list in the port's bank
    assert by_name["zmb_vocals_zombie_attack"][1] == external
    copied = (zone / "sound" / "wpn" / "1911" / "fire.LN55.pc.snd.wav").read_bytes()
    assert len(copied) == 44 + 16 and copied[36:40] == b"data"   # the 44-byte header OAT strips
    assert report.added == 2 and report.external == 1 and report.no_audio == ["zmb_vocals_zombie_behind"]


def _stock_bank(path, entries):
    """A minimal PC T6 v14 sound bank holding 16-bit PCM `entries` [(id, pcm bytes)]."""
    data = bytearray()
    table = []
    offset = 0x800
    for ident, pcm in entries:
        table.append(struct.pack("<4I4B", ident, len(pcm), offset + len(data), len(pcm) // 2, 6, 1, 0, 0))
        data += pcm
    entry_offset = 0x800 + len(data)
    checksum_offset = entry_offset + 20 * len(entries)
    size = checksum_offset + 16 * len(entries)
    header = bytearray(0x800)
    header[:4] = b"2UX#"
    struct.pack_into("<6I", header, 4, 14, 20, 16, 0, len(entries), 0)
    struct.pack_into("<3q", header, 32, size, entry_offset, checksum_offset)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(header) + bytes(data) + b"".join(table) + b"\0" * (16 * len(entries)))


def test_stock_loaded_audio_is_written_into_the_ports_bank(tmp_path):
    # zombie_coast v71: 8,825 loaded rows named cmn_root / zmb_common assets. Loading the bank copies
    # them into its own buffer, which the Linker had not sized for them: 2,504 sounds were refused.
    from codport.bo2.donor_sounds import stock_loaded_audio

    zone, donor, sound = tmp_path / "zone_raw", tmp_path / "donor", tmp_path / "sound"
    _table(zone / "soundbank" / "zmb_coast.all.aliases.csv", [["zmb_laugh", "sound/vox/laugh.wav", "loaded", "", "none"]])
    attack = r"raw\sound\zmb\vox\zombie\attack_00.LN55.pc.snd"
    _table(donor / "soundbank" / "zmb_nuked_real.all.aliases.csv", [
        ["zmb_vocals_zombie_attack", attack, "loaded", "", "none"],
        ["wpn_hk416_fire_plr", attack, "loaded", "", "none"],       # a gun the port does not ship
        ["amb_nuked_siren", attack, "loaded", "", "none"],          # another map's own
    ])
    pcm = struct.pack("<4h", 1, -1, 2, -2)
    _stock_bank(sound / "cmn_root.all.sabl", [(snd_hash(attack), pcm)])

    stock = stock_loaded_audio(sound)
    report = merge_donor_aliases(donor, zone, "zmb_coast", stock,
                                 keep=lambda n: "nuked" not in n and not n.startswith("wpn_"))

    rows = list(csv.reader(open(zone / "soundbank" / "zmb_coast.all.aliases.csv", encoding="utf-8")))
    by_name = {r[0]: r for r in rows[1:]}
    assert set(by_name) == {"zmb_laugh", "zmb_vocals_zombie_attack"} and report.left_out == 2
    source = by_name["zmb_vocals_zombie_attack"][1]
    assert source == f"sound/codport_stock/{snd_hash(attack):08x}.wav" and report.stock_copied == 1
    wav = (zone / source).read_bytes()
    assert wav[:4] == b"RIFF" and len(wav) == 44 + len(pcm) and wav[44:] == pcm
    assert struct.unpack_from("<HHI", wav, 20) == (1, 1, 48000)


def test_the_audit_blocks_loaded_rows_naming_stock_audio(tmp_path):
    from codport.validate.output_audit import check_loaded_sound_budget

    _table(tmp_path / "soundbank" / "zmb_coast.all.aliases.csv", [
        ["zmb_a", "sound/a.wav", "loaded", "", "none"],
        ["zmb_b", r"raw\sound\b.LN55.pc.snd", "loaded", "", "none"],
        ["mus_c", r"raw\sound\c.pc.snd", "streamed", "", "none"],
    ])
    result = check_loaded_sound_budget(tmp_path)
    assert result["external_loaded_rows"] == {"zmb_coast.all.aliases.csv": 1} and not result["ok"]
