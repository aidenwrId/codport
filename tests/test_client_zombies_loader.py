"""A map that starts zombie mode on the server must start it on the client (EXE_CLIENT_FIELD_MISMATCH)."""

from codport.gsc.bootstrap import WAW_CLIENT_BOOTSTRAPS
from codport.validate.output_audit import check_client_zombies_loader


def _write(root, server, client):
    (root / "maps" / "mp").mkdir(parents=True)
    (root / "clientscripts" / "mp").mkdir(parents=True)
    (root / "maps" / "mp" / "m.gsc").write_text(server)
    (root / "clientscripts" / "mp" / "m.csc").write_text(client)


def test_a_client_without_the_loader_is_blocked(tmp_path):
    _write(tmp_path, "main()\n{\n\tmaps\\mp\\zombies\\_zm::init();\n}\n",
           "main()\n{\n\tclientscripts\\mp\\_utility::registerSystem();\n}\n")
    assert check_client_zombies_loader(tmp_path) == {"missing": ["m"], "ok": False}


def test_a_client_with_the_loader_passes(tmp_path):
    _write(tmp_path, "main()\n{\n\tmaps\\mp\\zombies\\_zm::init();\n}\n",
           "main()\n{\n\tclientscripts\\mp\\zombies\\_zm::init();\n}\n")
    assert check_client_zombies_loader(tmp_path)["ok"]


def test_world_at_war_client_load_becomes_the_zombies_loader():
    (boot,) = WAW_CLIENT_BOOTSTRAPS["zm"]
    assert boot.source == "clientscripts/_load::main"
    assert [(s.namespace, s.name) for s in boot.steps] == [("clientscripts/mp/zombies/_zm", "init")]
