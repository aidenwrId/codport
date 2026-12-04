"""
CODIR sound.

Two separate things get confused constantly, so CODIR keeps them apart:

  * a **sound file** -- the waveform on disk,
  * a **sound alias** -- the named entry scripts and FX actually reference,
    carrying volume, pitch, distance falloff, looping and channel.

Scripts call `playSound("zmb_laugh")`, never a filename. So an alias that
survives with the wrong falloff is a worse failure than a missing waveform: the
map still loads, and the audio is quietly wrong everywhere.

BO2 sound aliases live in CSV sound-alias files. Where the source waveform is
not extractable, the alias is still emitted pointing at a BO2 stock sound, and
the substitution is reported.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any

from codport.codir.common import CodirAsset


class SoundChannel(enum.StrEnum):
    AUTO = "auto"
    AMBIENT = "ambient"
    MUSIC = "music"
    VOICE = "voice"
    WEAPON = "weapon"
    EFFECT = "effect"
    LOCAL = "local"
    ANNOUNCER = "announcer"
    MENU = "menu"
    BODY = "body"


class SoundLoadType(enum.StrEnum):
    LOADED = "loaded"
    """Fully resident. Short one-shots."""
    STREAMED = "streamed"
    """Streamed from disk. Music and long ambience."""
    PRIMED = "primed"


@dataclass
class CodirSoundFile(CodirAsset):
    """The waveform itself."""

    kind: str = "sound_file"

    file_path: str = ""
    sample_rate: int = 0
    channels: int = 0
    bit_depth: int = 0
    duration: float = 0.0
    codec: str = ""
    byte_size: int = 0
    extracted: bool = False
    """False when only the reference was known and no audio data was recovered."""

    def to_dict(self) -> dict[str, Any]:
        d = self.base_dict()
        d.update(
            {
                "file_path": self.file_path,
                "sample_rate": self.sample_rate,
                "channels": self.channels,
                "bit_depth": self.bit_depth,
                "duration": self.duration,
                "codec": self.codec,
                "byte_size": self.byte_size,
                "extracted": self.extracted,
            }
        )
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "CodirSoundFile":
        s = cls()
        s.load_base(d)
        s.file_path = d.get("file_path", "")
        s.sample_rate = d.get("sample_rate", 0)
        s.channels = d.get("channels", 0)
        s.bit_depth = d.get("bit_depth", 0)
        s.duration = d.get("duration", 0.0)
        s.codec = d.get("codec", "")
        s.byte_size = d.get("byte_size", 0)
        s.extracted = d.get("extracted", False)
        return s


@dataclass
class CodirSoundAlias(CodirAsset):
    """The named entry scripts and FX reference."""

    kind: str = "sound"

    files: list[str] = field(default_factory=list)
    """One alias can hold several randomly-chosen waveforms."""
    channel: SoundChannel = SoundChannel.AUTO
    load_type: SoundLoadType = SoundLoadType.LOADED

    volume_min: float = 1.0
    volume_max: float = 1.0
    pitch_min: float = 1.0
    pitch_max: float = 1.0

    distance_min: float = 0.0
    distance_max: float = 0.0
    """0 means non-positional (2D)."""
    falloff_curve: str = "default"
    is_3d: bool = True
    looping: bool = False
    probability: float = 1.0
    subtitle: str = ""

    substituted: bool = False
    """True when the waveform could not be ported and a BO2 stock sound was
    put in its place. Always reported, never silent."""
    substituted_with: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = self.base_dict()
        d.update(
            {
                "files": self.files,
                "channel": str(self.channel),
                "load_type": str(self.load_type),
                "volume_min": self.volume_min,
                "volume_max": self.volume_max,
                "pitch_min": self.pitch_min,
                "pitch_max": self.pitch_max,
                "distance_min": self.distance_min,
                "distance_max": self.distance_max,
                "falloff_curve": self.falloff_curve,
                "is_3d": self.is_3d,
                "looping": self.looping,
                "probability": self.probability,
                "subtitle": self.subtitle,
                "substituted": self.substituted,
                "substituted_with": self.substituted_with,
            }
        )
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "CodirSoundAlias":
        a = cls()
        a.load_base(d)
        a.files = list(d.get("files") or [])
        a.channel = SoundChannel(d.get("channel", "auto"))
        a.load_type = SoundLoadType(d.get("load_type", "loaded"))
        a.volume_min = d.get("volume_min", 1.0)
        a.volume_max = d.get("volume_max", 1.0)
        a.pitch_min = d.get("pitch_min", 1.0)
        a.pitch_max = d.get("pitch_max", 1.0)
        a.distance_min = d.get("distance_min", 0.0)
        a.distance_max = d.get("distance_max", 0.0)
        a.falloff_curve = d.get("falloff_curve", "default")
        a.is_3d = d.get("is_3d", True)
        a.looping = d.get("looping", False)
        a.probability = d.get("probability", 1.0)
        a.subtitle = d.get("subtitle", "")
        a.substituted = d.get("substituted", False)
        a.substituted_with = d.get("substituted_with", "")
        return a


#: Column order of a BO2 sound alias CSV. The header must match exactly or the
#: engine silently drops the file.
BO2_ALIAS_COLUMNS: tuple[str, ...] = (
    "name", "file", "template", "loadspec", "secondaryaliasname", "chainaliasname",
    "subtitle", "aliasmindist", "aliasmaxdist", "sequence", "volmin", "volmax",
    "team_volmod", "dist_min", "dist_max", "dist_reverb_max", "volumefalloffcurve",
    "reverbfalloffcurve", "volumemindist", "reverbmindist", "limitcount", "limittype",
    "entitylimitcount", "entitylimittype", "pitchmin", "pitchmax", "distreverbscale",
    "spatialized", "type", "loop", "randomizetype", "probability", "startdelay",
    "reverbsend", "duck", "pan", "futzpatch", "voicelimit", "ignoremaxdist",
    "centersend", "envelopmin", "envelopmax", "enveloppercentage", "occlusionlevel",
    "isbig", "distancelpf", "move_type", "move_time", "real_delay", "sndcontext",
    "timescale", "music", "fade_in", "fade_out", "pauseable", "stoponentdeath",
    "bus", "snapshot", "contextType", "contextValue", "contextType1",
    "contextValue1", "contextType2", "contextValue2",
)
