"""
Fastfile signatures.

A fastfile starts with an 8-byte magic and a 32-bit version. Together they
identify the engine exactly, which is why format detection does not need to
ask the user anything.

Provenance matters here, so each signature records whether it was **verified
against a real retail file on a developer machine** or taken from public
reverse-engineering work. The detector surfaces that distinction: a match on an
unverified signature is reported with lower confidence, and the UI says so,
rather than asserting something that was never actually observed.

Verified on a retail install:

    IWffu100 / 473  ->  T5  (Black Ops)
    IWff0100 /   1  ->  IW5 (Modern Warfare 3)
    TAff0100 / 147  ->  T6  (Black Ops II)

The T6 header is followed by the literal "PHEEBs71", the Salsa20 key name --
BO2 fastfiles are encrypted as well as compressed, which is why they cannot be
read with zlib alone.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Signature:
    engine: str
    label: str
    magic: bytes
    version: int
    compression: str
    """zlib | zlib+salsa20 | lz4 | oodle | unknown"""
    verified: bool = False
    """True only if this exact pair was read off a real retail file here."""
    notes: str = ""

    @property
    def confidence(self) -> float:
        """Magic plus version is an exact match; provenance tempers it."""
        return 0.99 if self.verified else 0.90


#: Ordered most-specific first. Several engines share the IWff0100 magic and
#: are told apart purely by version, so the version must always be checked.
SIGNATURES: tuple[Signature, ...] = (
    Signature("iw3", "Call of Duty 4: Modern Warfare", b"IWff0100", 5, "zlib",
              notes="Also IWffu100 for uncompressed variants."),
    Signature("iw3", "Call of Duty 4: Modern Warfare", b"IWffu100", 5, "none"),
    Signature("t4", "Call of Duty: World at War", b"IWff0100", 387, "zlib"),
    Signature("t4", "Call of Duty: World at War", b"IWffu100", 387, "none"),
    Signature("iw4", "Call of Duty: Modern Warfare 2", b"IWff0100", 276, "zlib"),
    Signature("iw4", "Call of Duty: Modern Warfare 2", b"IWffu100", 276, "none"),
    Signature("t5", "Call of Duty: Black Ops", b"IWffu100", 473, "zlib", verified=True,
              notes="Header is uncompressed; the payload is a raw zlib stream."),
    Signature("t5", "Call of Duty: Black Ops", b"IWff0100", 473, "zlib"),
    Signature("iw5", "Call of Duty: Modern Warfare 3", b"IWff0100", 1, "zlib", verified=True,
              notes="Carries a signed header block before the zlib payload."),
    Signature("t6", "Call of Duty: Black Ops II", b"TAff0100", 147, "zlib+salsa20",
              verified=True,
              notes="Salsa20 key name 'PHEEBs71' follows the version field."),
    Signature("t6", "Call of Duty: Black Ops II", b"TAff0000", 147, "zlib"),
    Signature("t7", "Call of Duty: Black Ops III", b"TAff0000", 251, "lz4"),
    Signature("iw6", "Call of Duty: Ghosts", b"IWffu100", 1, "lz4"),
    Signature("s1", "Call of Duty: Advanced Warfare", b"S1ff0100", 1, "lz4"),
)

#: Engines whose fastfiles OpenAssetTools can actually read. Everything else is
#: detected and reported, but has to come in as exported assets instead.
OAT_SUPPORTED: frozenset[str] = frozenset({"iw3", "iw4", "iw5", "t4", "t5", "t6"})  # t4: tools/oat-t4

#: Engines that can only be brought in as an already-extracted asset dump
#: (Greyhound / Wraith style), because no public fastfile reader exists.
EXPORT_ONLY: frozenset[str] = frozenset({"t7", "iw6", "iw7", "s1", "s2", "iw8"})


def identify_fastfile(path: str | Path) -> tuple[Signature | None, str]:
    """
    Identify a single .ff by its header.

    Returns (signature, evidence). `evidence` is human-readable and always
    populated, so a failed identification still explains what it saw.
    """
    p = Path(path)
    try:
        with p.open("rb") as fh:
            head = fh.read(24)
    except OSError as exc:
        return None, f"{p.name}: unreadable ({exc})"

    if len(head) < 12:
        return None, f"{p.name}: too short to be a fastfile"

    magic = head[:8]
    version = int.from_bytes(head[8:12], "little")

    for sig in SIGNATURES:
        if sig.magic == magic and sig.version == version:
            tag = "verified" if sig.verified else "from published signatures"
            extra = ""
            if magic == b"TAff0100" and b"PHEEBs71" in head:
                extra = ", Salsa20 key marker present"
            return sig, (
                f"{p.name}: magic {magic.decode('ascii', 'replace')!r} "
                f"version {version} -> {sig.label} ({tag}{extra})"
            )

    printable = magic.decode("ascii", "replace")
    return None, (
        f"{p.name}: unrecognised header magic {printable!r} version {version}"
    )


def signature_for(engine: str) -> Signature | None:
    for sig in SIGNATURES:
        if sig.engine == engine:
            return sig
    return None


def engine_is_supported(engine: str) -> tuple[bool, str]:
    """Can we read this engine's fastfiles directly?"""
    if engine in OAT_SUPPORTED:
        return True, "fastfiles readable via OpenAssetTools"
    if engine in EXPORT_ONLY:
        return False, (
            "no public fastfile reader exists for this engine. Bring the map in "
            "as an exported asset dump (Greyhound/Wraith) instead."
        )
    return False, "engine not supported"
