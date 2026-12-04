"""
GSC source -> Black Ops II ScriptParseTree bytecode.

Black Ops II does not read script *source* out of a fastfile. Dumping any stock
map shows its scripts listed as `script, maps/mp/<map>.gsc`, and the file behind
that entry starts with the bytes ``80 47 53 43`` (``\\x80GSC``) -- compiled T6
bytecode. `rawfile` is used for `.vision`, `.cfg` and similar verbatim data.

The distinction is not cosmetic and it fails silently. A `.gsc` listed as a
rawfile still links, still ships, and still shows up in the fastfile; the script
engine simply never looks at that asset type. The map then dies at load with::

    Unresolved external : "main" with 0 parameters
    in "maps/mp/mp_area51_fx.gsc" at line 1

which reads like a missing function but actually means a missing *file*.

Compilation is delegated to gsc-tool (xensik), invoked as a separate process.
See `tools/gsc-tool/README.txt` for the version and licensing note.

Two details of gsc-tool's behaviour shape this module:

* **Output goes to `<cwd>/compiled/<game>/`, not next to the input.** Given a
  directory it mirrors the input tree underneath; given a single file it
  flattens to the leaf name. Because a map legitimately contains both
  `maps/mp/x_fx.gsc` and `maps/mp/createfx/x_fx.gsc`, flattening would collide
  them -- so every compile here goes through a staged directory, one script at
  a time, which keeps the relative path *and* attributes errors to one file.

* **`-i client` is required for `.csc`.** Client scripts are a separate
  instance with their own builtin table; compiling one as a server script
  either fails or produces bytecode that resolves against the wrong table.
"""

from __future__ import annotations

import re
import shutil
import struct
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from codport.core.errors import Category, FindingLog, Severity

#: First bytes of a compiled T6 script. Verified against the scripts dumped out
#: of the stock `mp_hijacked.ff`, and used to prove the output is bytecode
#: rather than the source text passed straight through.
T6_SCRIPT_MAGIC: bytes = b"\x80GSC\x0d\x0a\x00\x06"

#: Offset of the u16 that points at the script's own name.
#:
#: Every one of the 315 scripts dumped out of Black Ops II holds 64 here, with
#: the full asset name -- `maps/mp/mp_hijacked_fx.gsc`, extension included --
#: as the first entry of the string table immediately after the 64-byte header.
#: gsc-tool reserves that slot and writes an empty string into it, which the
#: game rejects at load with::
#:
#:     server script maps/mp/mp_area51.gsc has incorrect internal script name ''
#:
#: followed by an access violation. So the name has to be written in afterwards.
T6_NAME_POINTER_OFFSET: int = 48

#: Where the name would live in a script the game itself compiled.
T6_HEADER_SIZE: int = 64

#: The name pointer is 16-bit, so the name must sit below 64 KiB. That is also
#: why no stock script is bigger than this: with the name first, the pointer
#: always fits, and Treyarch never shipped a script that would not.
T6_MAX_NAME_OFFSET: int = 0xFFFF

#: Extension -> gsc-tool `--instance`.
INSTANCE_FOR_SUFFIX: dict[str, str] = {".gsc": "server", ".csc": "client"}

#: `[ERROR]:compiler:<path>:<line>:<col>: <message>`
_ERROR_RE = re.compile(r"\[ERROR\]\s*:\s*\w+\s*:\s*(?P<rest>.+)", re.IGNORECASE)


def is_compiled_script(data: bytes) -> bool:
    """True if `data` looks like compiled T6 script bytecode."""
    return data[: len(T6_SCRIPT_MAGIC)] == T6_SCRIPT_MAGIC


def read_script_name(data: bytes) -> str:
    """The name a compiled script claims for itself, or "" if it claims none."""
    if len(data) < T6_HEADER_SIZE:
        return ""
    offset = struct.unpack_from("<H", data, T6_NAME_POINTER_OFFSET)[0]
    if not 0 < offset < len(data):
        return ""
    end = data.find(b"\x00", offset)
    if end < 0:
        return ""
    return data[offset:end].decode("ascii", "replace")


def write_script_name(data: bytes, name: str) -> bytes:
    """
    Make a compiled script declare its own asset name.

    The name is **appended** and the pointer aimed at it, rather than written
    into the empty slot the game itself uses at offset 64. Writing it in place
    would push every following byte along, and the string-table fixups store
    absolute positions -- a shifted file no longer decompiles, which is how
    this was established rather than assumed.

    Appending moves nothing, so every existing offset stays valid. The unused
    empty string at offset 64 simply stays where it is.

    Raises ValueError if the name would land beyond the 16-bit pointer.
    """
    blob = name.encode("ascii", "replace") + b"\x00"
    offset = len(data)
    if offset > T6_MAX_NAME_OFFSET:
        raise ValueError(
            f"compiled script is {offset} bytes; the name pointer is 16-bit, so "
            f"the name cannot be addressed beyond {T6_MAX_NAME_OFFSET}"
        )

    out = bytearray(data)
    out += blob
    struct.pack_into("<H", out, T6_NAME_POINTER_OFFSET, offset)
    return bytes(out)


@dataclass
class CompiledScript:
    """One script that reached bytecode."""

    name: str
    """Zone asset name, e.g. `maps/mp/mp_area51_fx.gsc`."""
    path: Path
    """Where the bytecode was written (inside zone_raw)."""
    instance: str
    source_bytes: int = 0
    compiled_bytes: int = 0


@dataclass
class CompileSummary:
    compiled: dict[str, CompiledScript] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)
    """Asset name -> first compiler error, already stripped of staging paths."""
    oversized: dict[str, int] = field(default_factory=dict)
    """Asset name -> compiled size, for scripts too large to name themselves."""
    split: dict[str, list[str]] = field(default_factory=dict)
    """Original asset name -> the extra part scripts it was divided into."""

    @property
    def ok(self) -> bool:
        return not self.failed

    def to_dict(self) -> dict[str, object]:
        return {
            "compiled": {
                k: {
                    "instance": v.instance,
                    "source_bytes": v.source_bytes,
                    "compiled_bytes": v.compiled_bytes,
                }
                for k, v in self.compiled.items()
            },
            "failed": self.failed,
        }


class GscCompiler:
    """Compiles translated GSC in place, inside the zone project."""

    def __init__(self, toolchain, game: str = "t6", system: str = "pc") -> None:
        self.tc = toolchain
        self.game = game
        self.system = system

    @property
    def available(self) -> bool:
        return bool(getattr(self.tc, "gsc_tool", None) and self.tc.gsc_tool.available)

    # ---- public ----------------------------------------------------------

    def compile_tree(
        self,
        zone_raw: Path,
        names: Iterable[str],
        findings: FindingLog,
        *,
        src_mirror: Path | None = None,
        timeout: float = 120.0,
    ) -> CompileSummary:
        """
        Compile each named script in `zone_raw`, replacing source with bytecode.

        The translated source is copied to `src_mirror` first so the port stays
        readable and diffable: zone_raw ends up holding bytecode, which is what
        the linker needs and what nobody can review.
        """
        zone_raw = Path(zone_raw)
        summary = CompileSummary()
        names = list(names)

        if not names:
            return summary

        if not self.available:
            findings.emit(
                "GSC_COMPILER_MISSING",
                Category.SCRIPT,
                Severity.FATAL,
                f"gsc-tool is not available; {len(names)} script(s) cannot be compiled",
                likely_cause=(
                    "gsc-tool.exe was not found. Black Ops II stores scripts as "
                    "compiled bytecode, so there is no way to ship a working "
                    "script without it."
                ),
                suggested_fix=(
                    "Place gsc-tool.exe in the tool's tools/ folder, or set its "
                    "path in Settings."
                ),
                detail={"scripts": names[:20]},
            )
            summary.failed = {n: "gsc-tool not available" for n in names}
            return summary

        exe = self.tc.gsc_tool.require()
        mirror_root = Path(src_mirror) if src_mirror else zone_raw.parent / "scripts_src"

        for name in names:
            target = zone_raw / name
            if not target.is_file():
                summary.failed[name] = "translated script not found on disk"
                continue

            raw = target.read_bytes()
            if is_compiled_script(raw):
                # Already compiled on an earlier pass. Still make sure it names
                # itself -- an earlier build may predate that being written.
                if read_script_name(raw) != name:
                    try:
                        target.write_bytes(write_script_name(raw, name))
                    except ValueError:
                        pass
                summary.compiled[name] = CompiledScript(
                    name=name, path=target, instance="", compiled_bytes=len(raw)
                )
                continue

            instance = INSTANCE_FOR_SUFFIX.get(target.suffix.lower(), "server")
            blob, error = self._compile_one(exe, name, raw, instance, timeout)

            if blob is None:
                summary.failed[name] = error
                findings.emit(
                    "GSC_COMPILE_FAILED",
                    Category.SCRIPT,
                    Severity.FATAL,
                    f"{name}: {error}",
                    likely_cause=(
                        "The translated script is not valid Black Ops II GSC. "
                        "Black Ops II loads scripts as compiled bytecode, so a "
                        "script that will not compile cannot ship at all."
                    ),
                    suggested_fix=(
                        "Open the translated source under scripts_src/ at the "
                        "reported line. A manual override can replace the "
                        "script outright."
                    ),
                    detail={"script": name, "instance": instance},
                )
                continue

            # The script has to declare its own asset name or the game refuses
            # it and then crashes.
            try:
                blob = write_script_name(blob, name)
            except ValueError:
                if self._split_and_compile(
                    exe, name, raw, blob, instance, timeout,
                    zone_raw, mirror_root, summary, findings,
                ):
                    continue
                summary.failed[name] = f"compiles to {len(blob)} bytes, over the limit"
                summary.oversized[name] = len(blob)
                continue

            # Keep the readable source before the bytecode overwrites it.
            mirror = mirror_root / name
            mirror.parent.mkdir(parents=True, exist_ok=True)
            mirror.write_bytes(raw)

            target.write_bytes(blob)
            summary.compiled[name] = CompiledScript(
                name=name,
                path=target,
                instance=instance,
                source_bytes=len(raw),
                compiled_bytes=len(blob),
            )

        return summary

    # ---- oversized scripts -----------------------------------------------

    def _split_and_compile(
        self,
        exe: Path,
        name: str,
        source: bytes,
        whole: bytes,
        instance: str,
        timeout: float,
        zone_raw: Path,
        mirror_root: Path,
        summary: CompileSummary,
        findings: FindingLog,
    ) -> bool:
        """
        Divide a script that will not fit, and compile the pieces.

        Returns True if every piece compiled. The root piece keeps the original
        asset name, so nothing referring to the script has to change.
        """
        from codport.gsc.splitter import split_script

        text = source.decode("utf-8", errors="replace")
        # Compiled size scales with the source, so ask for enough pieces to
        # land comfortably under the limit rather than exactly on it.
        wanted = max(2, -(-len(whole) // (T6_MAX_NAME_OFFSET // 2)))
        split = split_script(text, name, parts=wanted)
        if not split.ok:
            # Not a createfx script: move whole functions into a companion instead.
            from codport.gsc.splitter import split_by_functions

            by_functions = split_by_functions(text, name)
            if by_functions.ok:
                split = by_functions

        if not split.ok:
            findings.emit(
                "GSC_SCRIPT_TOO_LARGE",
                Category.SCRIPT,
                Severity.FATAL,
                f"{name}: compiles to {len(whole)} bytes and cannot be divided",
                likely_cause=(
                    "A compiled script stores its own name behind a 16-bit "
                    "pointer, so it must stay under 64 KiB. No script Black Ops "
                    "II ships reaches that, so the limit is the format's. "
                    f"{split.reason}."
                ),
                suggested_fix=(
                    "Reduce the script by hand, or drop it with a manual "
                    "override if the behaviour is not needed."
                ),
                detail={"script": name, "bytes": len(whole), "reason": split.reason},
            )
            return False

        produced: dict[str, bytes] = {}
        for part in split.parts:
            blob, error = self._compile_one(
                exe, part.name, part.source.encode("utf-8"), instance, timeout
            )
            if blob is None:
                findings.emit(
                    "GSC_SPLIT_FAILED",
                    Category.SCRIPT,
                    Severity.FATAL,
                    f"{part.name}: {error}",
                    likely_cause="A piece of a divided script did not compile.",
                    suggested_fix="Report this; the division is codport's doing.",
                    detail={"script": part.name, "original": name},
                )
                return False
            try:
                produced[part.name] = write_script_name(blob, part.name)
            except ValueError:
                findings.emit(
                    "GSC_SCRIPT_TOO_LARGE",
                    Category.SCRIPT,
                    Severity.FATAL,
                    f"{part.name}: still over the limit after dividing",
                    likely_cause="The pieces are not small enough.",
                    suggested_fix="Report this; more pieces are needed.",
                    detail={"script": part.name, "bytes": len(blob)},
                )
                return False

        for part in split.parts:
            target = zone_raw / part.name
            target.parent.mkdir(parents=True, exist_ok=True)

            mirror = mirror_root / part.name
            mirror.parent.mkdir(parents=True, exist_ok=True)
            mirror.write_text(part.source, encoding="utf-8")

            blob = produced[part.name]
            target.write_bytes(blob)
            summary.compiled[part.name] = CompiledScript(
                name=part.name,
                path=target,
                instance=instance,
                source_bytes=len(part.source),
                compiled_bytes=len(blob),
            )

        summary.split[name] = [p.name for p in split.parts if not p.is_root]
        findings.emit(
            "GSC_SCRIPT_SPLIT",
            Category.SCRIPT,
            Severity.NOTE,
            f"{name} was divided across {len(split.parts)} scripts to fit the "
            "64 KiB a Black Ops II script may occupy",
            likely_cause=(
                "Machine-generated createfx scripts are long lists of "
                "independent effect placements and routinely exceed it."
            ),
            suggested_fix="No action needed; behaviour is unchanged.",
            detail={"script": name, "parts": [p.name for p in split.parts]},
        )
        return True

    # ---- one script ------------------------------------------------------

    def _compile_one(
        self, exe: Path, name: str, source: bytes, instance: str, timeout: float
    ) -> tuple[bytes | None, str]:
        """
        Compile one script through a private staging tree.

        Staging rather than compiling in place is what preserves the relative
        path: gsc-tool mirrors the input tree under `compiled/<game>/`, and only
        a directory input keeps directories. A per-script staging directory also
        means a syntax error names exactly one script.
        """
        rel = Path(name)
        with tempfile.TemporaryDirectory(prefix="codport_gsc_") as tmp:
            tmp_path = Path(tmp)
            stage = tmp_path / "in"
            staged = stage / rel
            staged.parent.mkdir(parents=True, exist_ok=True)
            staged.write_bytes(source)

            argv = [
                exe,
                "-m", "comp",
                "-g", self.game,
                "-s", self.system,
                "-i", instance,
                "-w", stage,
                stage,
            ]
            proc = self.tc.runner.run(
                argv, cwd=tmp_path, timeout=timeout, label=f"gsc_{rel.stem}"
            )

            out = tmp_path / "compiled" / self.game / rel
            if out.is_file():
                blob = out.read_bytes()
                if not is_compiled_script(blob):
                    return None, "gsc-tool produced a file that is not T6 bytecode"
                return blob, ""

            return None, self._error_from(proc.output, stage, name)

    @staticmethod
    def _error_from(output: str, stage: Path, name: str) -> str:
        """Pull the compiler's complaint out, with staging paths made logical."""
        stage_str = str(stage).replace("\\", "/")
        for line in output.splitlines():
            match = _ERROR_RE.search(line.strip())
            if not match:
                continue
            text = match.group("rest").strip()
            text = text.replace(stage_str + "/", "").replace(stage_str, "")
            text = text.replace(str(stage) + "\\", "").replace(str(stage), "")
            # gsc-tool repeats the filename as a trailing " at <path>".
            text = re.sub(r"\s+at\s+\S+$", "", text)
            return text or f"{name} failed to compile"
        tail = output.strip().splitlines()
        return tail[-1].strip() if tail else "gsc-tool produced no output file"


def compiler_for(toolchain) -> GscCompiler:
    return GscCompiler(toolchain)


def strip_stage(path_like: str) -> str:
    """Exposed for tests: normalise a staged path back to an asset name."""
    return Path(path_like).as_posix()
