"""
Run Black Ops (t5) or Black Ops II (t6) through Plutonium in LAN mode and load gfxcap into it for frame captures.

    python tools/gfxcap/lan_capture.py t5          # Black Ops zombies (t5sp)
    python tools/gfxcap/lan_capture.py t6          # Black Ops II zombies (t6zm)
    python tools/gfxcap/lan_capture.py t5 --plain  # LAN without gfxcap (a baseline)

LAN only: Plutonium's LAN mode (`-lan`) runs without its online services or anti-cheat. gfxcap is never put
in Plutonium's folders: the game starts untouched, and once its window is up gfxcap is loaded into that one
process from tools\\gfxcap\\bin (tools\\gfxcap\\inject.exe). It goes away with the process. (A proxy d3d9.dll
in Plutonium's bin hung Plutonium T5; this is why.)

Wait for "READY" before loading the map -- Black Ops II's shaders are named as they are created, when the map
loads. In game, F11 captures the next frame; F10 captures it with every texture too. Each capture beeps.
Captures land in %LOCALAPPDATA%\\codport\\gfxcap\\<t5|t6>\\<time>\\.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUTONIUM = Path(os.environ["LOCALAPPDATA"]) / "Plutonium"
BIN = PLUTONIUM / "bin"
BOOTSTRAPPER = "plutonium-bootstrapper-win32.exe"
#: game -> (Plutonium mode, config key, gfxcap DLL, window title prefix)
GAMES = {"t5": ("t5sp", "t5Path", "gfxcap_t5.dll", "Plutonium T5"),
         "t6": ("t6zm", "t6Path", "gfxcap_t6.dll", "Plutonium T6")}
CAPTURES = Path(os.environ["LOCALAPPDATA"]) / "codport" / "gfxcap"


def game_pids() -> list[int]:
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH", "/FI", f"IMAGENAME eq {BOOTSTRAPPER}"],
                         capture_output=True, text=True).stdout
    return [int(line.split('","')[1]) for line in out.splitlines() if line.lower().startswith(f'"{BOOTSTRAPPER}')]


def visible_window(pid: int, prefix: str) -> bool:
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def each(hwnd, _):
        owner = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            title = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, title, 256)
            if title.value.startswith(prefix):
                found.append(title.value)
        return True
    user32.EnumWindows(each, 0)
    return bool(found)


def remove_old_proxies() -> None:
    """The first gfxcap put proxies in Plutonium's bin; take out any still there (only gfxcap's own)."""
    for name in ("d3d9.dll", "d3d11.dll"):
        target, ours = BIN / name, HERE / "bin" / name
        if target.is_file() and ours.is_file() and hashlib.sha256(target.read_bytes()).digest() == \
                hashlib.sha256(ours.read_bytes()).digest():
            target.unlink()
            print(f"removed an old gfxcap proxy from {target}")


def main(argv: list[str]) -> int:
    plain = "--plain" in argv
    argv = [a for a in argv if a != "--plain"]
    if len(argv) != 1 or argv[0] not in GAMES:
        print(__doc__)
        return 2
    mode, path_key, dll, title = GAMES[argv[0]]
    injector, capture_dll = HERE / "bin" / "inject.exe", HERE / "bin" / dll
    if not plain and not (injector.is_file() and capture_dll.is_file()):
        print("gfxcap is not built: run tools\\gfxcap\\build.bat")
        return 1
    config = json.loads((PLUTONIUM / "config.json").read_text(encoding="utf-8"))
    game_path = config.get(path_key) or ""
    if not game_path or not Path(game_path).is_dir():
        print(f"Plutonium has no {path_key} set: pick the game folder in the Plutonium launcher first")
        return 1
    if game_pids():
        print("a Plutonium game is already running: close it first")
        return 1
    remove_old_proxies()

    before = set((CAPTURES / argv[0]).glob("2*")) if (CAPTURES / argv[0]).is_dir() else set()
    print(f"starting {mode} in LAN mode ...")
    # Plutonium's own LAN form, run from its folder: bootstrapper <mode> "<game>" +name <name> -lan
    subprocess.Popen([str(BIN / BOOTSTRAPPER), mode, game_path, "+name", "aidenwrld", "-lan"], cwd=str(PLUTONIUM))
    if plain:
        return 0

    pid, started = None, time.time()
    while time.time() - started < 180:
        pids = game_pids()
        if pids and visible_window(pids[0], title):
            pid = pids[0]
            break
        time.sleep(1)
    if pid is None:
        print("the game window never appeared; nothing was loaded into it")
        return 1
    time.sleep(8)   # let the renderer finish starting
    result = subprocess.run([str(injector), str(pid), str(capture_dll)], capture_output=True, text=True)
    if result.returncode != 0:
        print(f"could not load gfxcap into the game: {result.stderr.strip() or result.stdout.strip()}")
        return 1
    time.sleep(3)
    log = CAPTURES / "gfxcap.log"
    tail = log.read_text(encoding="utf-8", errors="replace").splitlines()[-6:] if log.is_file() else []
    for line in tail:
        print("   ", line)
    print("READY: load the map now. F11 = capture a frame (F10 = with textures). Quit the game when done.")
    while pid in game_pids():
        time.sleep(2)
    after = sorted(p for p in (CAPTURES / argv[0]).glob("2*") if p not in before) if (CAPTURES / argv[0]).is_dir() else []
    for capture in after:
        draws = sum(1 for line in (capture / "draws.jsonl").open(encoding="utf-8") if line.startswith('{"d":'))
        print(f"capture {capture}: {draws} draws")
    if not after:
        print("no capture was taken")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
