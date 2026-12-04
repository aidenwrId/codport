"""Black Ops' connect callbacks get their local client number on Black Ops II."""

import subprocess
import tempfile
from pathlib import Path

from codport.gsc.client_connect import NAME, adapt_connect_callbacks

COAST = Path(r"C:\Users\iibug\Documents\codport\zombie_coast_bo2_v66\scripts_src\clientscripts\mp\zombie_coast.csc")


def test_registration_goes_through_the_adapter_once():
    text = "main()\n{\n\tOnPlayerConnect_Callback(::coast_player_connect);\n\tonplayerconnect_callback( ::b );\n}\n"
    out, n = adapt_connect_callbacks(text)
    assert n == 2
    assert f"{NAME}(::coast_player_connect);" in out and f"{NAME}( ::b );" in out
    assert "self thread [[ level.codport_connect_funcs[i] ]]( localclientnum );" in out
    # Already adapted: nothing changes, the adapter is not appended twice.
    assert adapt_connect_callbacks(out) == (out, 0)
    # A namespaced call to some other script's function of that name is left alone.
    assert adapt_connect_callbacks("x::OnPlayerConnect_Callback(::f);")[1] == 0


def test_adapted_coast_client_script_compiles():
    from codport.core.toolchain import Toolchain

    tool = Toolchain.discover().gsc_tool
    if not tool.available or not COAST.is_file():
        return
    out, n = adapt_connect_callbacks(COAST.read_text(encoding="utf-8", errors="replace"))
    assert n >= 1 or f"{NAME}(" in out  # the installed build may already carry the adapter
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in" / "zombie_coast.csc"
        src.parent.mkdir()
        src.write_text(out, encoding="utf-8")
        proc = subprocess.run([str(tool.path), "-m", "comp", "-g", "t6", "-s", "pc", str(src)], cwd=tmp,
                              capture_output=True, text=True)
        assert (Path(tmp) / "compiled" / "t6" / "zombie_coast.csc").is_file(), proc.stdout + proc.stderr


def test_audit_blocks_raw_connect_registrations(tmp_path):
    from codport.validate.output_audit import check_connect_callbacks

    (tmp_path / "a.csc").write_text("main()\n{\n\tOnPlayerConnect_Callback(::f);\n}\n", encoding="utf-8")
    assert check_connect_callbacks(tmp_path)["raw_registrations"] == ["a.csc"]
    (tmp_path / "a.csc").write_text(adapt_connect_callbacks((tmp_path / "a.csc").read_text())[0], encoding="utf-8")
    assert check_connect_callbacks(tmp_path)["ok"]
