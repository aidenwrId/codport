"""v175: Black Ops' Ray Gun reloaded silently -- its notetracks were read as `wpn_ray_reload_opena`."""

import struct

from codport.convert.t5_weapons import animation_strings


def _s(text: str) -> bytes:
    return struct.pack("<I", len(text)) + text.encode()


def test_sound_notetracks_give_their_alias():
    data = b"\x00junk" + _s("sndnt#wpn_ray_reload_open") + b"P\xbd\x18?" + _s("sndnt#wpn_ray_reload_close") + _s("end")
    found = animation_strings(data)
    assert {"wpn_ray_reload_open", "wpn_ray_reload_close"} <= found
    assert "wpn_ray_reload_opena" not in found


def test_bone_names_still_come_through():
    assert "j_clip_release" in animation_strings(_s("j_clip_release"))
