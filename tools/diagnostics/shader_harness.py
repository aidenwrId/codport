"""
Offline check of a 3D shader port (codport.shaders.harness): Black Ops' own shaders and codport's
translation run on the same inputs, and every output compared.

    python tools/diagnostics/shader_harness.py <extracted dump> <zone_raw materials> [material ...]
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from codport.shaders.harness import *  # noqa: E402,F401,F403
from codport.shaders.harness import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
