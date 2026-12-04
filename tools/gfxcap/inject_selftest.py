"""
Offline check of the injected capture: each test app runs on the plain system DLL, gfxcap is injected into it
mid-run (as lan_capture.py does to the games), and a frame is captured (GFXCAP_AUTO). Run selftest.bat first
(it builds everything and the test apps).
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SYSWOW = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "SysWOW64"
CAPTURES = Path(os.environ["LOCALAPPDATA"]) / "codport" / "gfxcap"
failed = False
for game, app, system_dll, dll in (("t5", "test_d3d9.exe", "d3d9.dll", "gfxcap_t5.dll"),
                                   ("t6", "test_d3d11.exe", "d3d11.dll", "gfxcap_t6.dll")):
    before = set((CAPTURES / game).glob("2*")) if (CAPTURES / game).is_dir() else set()
    env = dict(os.environ, GFXCAP_AUTO="30")
    proc = subprocess.Popen([str(HERE / "obj" / app), str(SYSWOW / system_dll), "long"], env=env)
    time.sleep(0.7)
    inj = subprocess.run([str(HERE / "bin" / "inject.exe"), str(proc.pid), str(HERE / "bin" / dll)],
                         capture_output=True, text=True)
    code = proc.wait(timeout=60)
    new = sorted(set((CAPTURES / game).glob("2*")) - before)
    draws = []
    if new:
        draws = [json.loads(l) for l in (new[-1] / "draws.jsonl").read_text().splitlines() if l.startswith('{"d"')]
    want = 2 if game == "t5" else 3          # t6: two immediate draws and one deferred (Black Ops II's way)
    ok = inj.returncode == 0 and code == 0 and len(draws) == want and all(d["ps"] != "0" * 16 for d in draws[:1] if game == "t5")
    if game == "t6" and ok:
        deferred = [d for d in draws if d.get("pass") == -1]
        # the deferred draw's constants are the ones it mapped (0.3), not the immediate context's
        ok = len(deferred) == 1 and deferred[0]["vcb"] and deferred[0]["vcb"][0][3] == "mapped"
    failed |= not ok
    print(f"{game}: inject {inj.returncode} {inj.stdout.strip() or inj.stderr.strip()}; app exit {code}; "
          f"capture {new[-1].name if new else None} with {len(draws)} draws -> {'OK' if ok else 'FAILED'}")
    for d in draws:
        print("   ", {k: d.get(k) for k in ("d", "pass", "call", "ps", "pcb", "psc", "tex", "ptex")})
sys.exit(1 if failed else 0)
