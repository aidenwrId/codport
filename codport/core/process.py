"""
External process execution.

Every external tool call is funnelled through here so that stdout/stderr are
always captured, always logged to the workspace, and never lost when something
fails three hours into a batch conversion.
"""

from __future__ import annotations

import logging
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping, Sequence

log = logging.getLogger(__name__)

# OAT is chatty; a full map dump can take minutes.
DEFAULT_TIMEOUT = 1800.0


@dataclass(slots=True)
class ProcResult:
    argv: list[str]
    returncode: int
    stdout: str
    stderr: str
    duration: float
    timed_out: bool = False
    cwd: str | None = None

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    @property
    def output(self) -> str:
        """Combined stream, in the order a user would have seen it."""
        return self.stdout + (("\n" + self.stderr) if self.stderr else "")

    def lines(self) -> list[str]:
        return [ln.rstrip() for ln in self.output.splitlines()]

    def tail(self, n: int = 25) -> str:
        real = [ln for ln in self.lines() if ln.strip()]
        return "\n".join(real[-n:])

    def to_dict(self) -> dict[str, object]:
        return {
            "argv": self.argv,
            "returncode": self.returncode,
            "duration": round(self.duration, 3),
            "timed_out": self.timed_out,
            "cwd": self.cwd,
        }


@dataclass
class ProcessRunner:
    """
    Runs external tools.

    `log_dir` gets one .log file per invocation, named after the tool and a
    monotonic index, so the Build Output page can show exactly what was run.
    """

    log_dir: Path | None = None
    env_overrides: Mapping[str, str] = field(default_factory=dict)
    _index: int = 0

    def run(
        self,
        argv: Sequence[str | os.PathLike[str]],
        *,
        cwd: str | os.PathLike[str] | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        label: str | None = None,
        on_line: Callable[[str], None] | None = None,
    ) -> ProcResult:
        args = [str(a) for a in argv]
        env = dict(os.environ)
        env.update(self.env_overrides)
        # OAT colourises output; ANSI escapes would pollute parsed error text.
        env.setdefault("NO_COLOR", "1")

        started = time.perf_counter()
        timed_out = False

        log.debug("exec: %s", " ".join(args))
        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        try:
            completed = subprocess.run(
                args,
                cwd=str(cwd) if cwd else None,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=env,
                check=False,
                creationflags=creationflags,
            )
            rc, out, err = completed.returncode, completed.stdout or "", completed.stderr or ""
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            rc = -1
            out = _decode(exc.stdout)
            err = _decode(exc.stderr) + f"\n[codport] timed out after {timeout:.0f}s"
        except FileNotFoundError as exc:
            rc = -2
            out = ""
            err = f"[codport] executable not found: {exc}"

        result = ProcResult(
            argv=args,
            returncode=rc,
            stdout=out,
            stderr=err,
            duration=time.perf_counter() - started,
            timed_out=timed_out,
            cwd=str(cwd) if cwd else None,
        )

        if on_line:
            for line in result.lines():
                on_line(line)

        self._write_log(result, label)
        return result

    def _write_log(self, result: ProcResult, label: str | None) -> None:
        if self.log_dir is None:
            return
        self._index += 1
        self.log_dir.mkdir(parents=True, exist_ok=True)
        name = label or Path(result.argv[0]).stem if result.argv else "proc"
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)
        path = self.log_dir / f"{self._index:03d}_{safe}.log"
        header = (
            f"$ {' '.join(result.argv)}\n"
            f"# cwd={result.cwd}\n"
            f"# exit={result.returncode} duration={result.duration:.2f}s\n"
            f"{'-' * 72}\n"
        )
        path.write_text(header + result.output, encoding="utf-8", errors="replace")


def _decode(raw: object) -> str:
    if raw is None:
        return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", "replace")
    return str(raw)
