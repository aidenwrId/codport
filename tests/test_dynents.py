"""A Black Ops map's breakable props (clipmap dynEnts) become script models its script breaks."""

import json
import math

from codport.convert.dynents import (DYNENT_SERVER, TARGETNAME, dynent_effects, dynent_entities, quat_to_angles,
                                     source_dynents)


def _clipmap(tmp_path, defs, models):
    root = tmp_path / "worldpkg" / "maps@zombie_coast.d3dbsp"
    root.mkdir(parents=True)
    (root / "clipmap.json").write_text(json.dumps({"models": models, "dynEntDefLists": [defs, []]}), encoding="utf-8")
    return tmp_path


def test_real_dynents_only_with_their_health_effect_and_hinge(tmp_path):
    models = ["$missing", "p_rus_crate_wood_2_snow", "p_dest_electric_panel02_lid01", "p_dest_paper_stack02"]
    defs = [
        {"xmodel": 0, "type": 0, "health": 0, "destroyFx": "", "origin": [0, 0, 0], "quat": [0, 0, 0, 1]},
        {"xmodel": 1, "type": 2, "health": 100, "destroyFx": "destructibles/fx_dest_wooden_crate_snow",
         "origin": [1390.13, -2266.97, 379.539], "quat": [0, 0, 0, 1]},
        {"xmodel": 2, "type": 1, "health": 1, "destroyFx": "destructibles/fx_dest_elec_box",
         "origin": [-496, 2079, 299], "quat": [0, 0, 0, 1]},
        {"xmodel": 3, "type": 2, "health": 0, "destroyFx": "destructibles/fx_dest_paper_pile",
         "origin": [-640, 986, 408], "quat": [0, 0, 0, 1]},
    ]
    found = source_dynents(_clipmap(tmp_path, defs, models))
    # Black Ops pads the list with "$missing" slots: they are not props.
    assert [d.model for d in found] == models[1:]
    assert [d.health for d in found] == [100, 1, 1]  # health 0 breaks at any hit
    assert [d.hinge for d in found] == [False, True, False]
    assert dynent_effects(found) == {"destructibles/fx_dest_wooden_crate_snow", "destructibles/fx_dest_elec_box",
                                     "destructibles/fx_dest_paper_pile"}

    ents = dynent_entities(found, first_index=500)
    crate, lid = ents[0], ents[1]
    assert crate.classname == "script_model" and crate.keys["targetname"] == TARGETNAME
    assert crate.keys["model"] == "p_rus_crate_wood_2_snow" and crate.model == "p_rus_crate_wood_2_snow"
    assert crate.keys["script_int"] == "100" and crate.keys["script_noteworthy"] == "destroy"
    assert crate.keys["script_string"] == "destructibles/fx_dest_wooden_crate_snow"
    assert lid.keys["script_noteworthy"] == "launch"
    assert crate.index == 500 and crate.transform.origin.x == 1390.13


def test_quaternion_to_call_of_duty_angles():
    def q(axis, degrees):
        half = math.radians(degrees) / 2
        return tuple(a * math.sin(half) for a in axis) + (math.cos(half),)

    assert [round(v, 3) for v in quat_to_angles(*q((0, 0, 1), 90))] == [0.0, 90.0, 0.0]   # yaw
    assert [round(v, 3) for v in quat_to_angles(*q((0, 1, 0), 30))] == [30.0, 0.0, 0.0]  # pitch: nose down
    assert [round(v, 3) for v in quat_to_angles(*q((1, 0, 0), 20))] == [0.0, 0.0, 20.0]  # roll


def test_server_script_compiles_and_breaks_props():
    from codport.core.toolchain import Toolchain

    assert 'GetEntArray( "codport_dynent", "targetname" )' in DYNENT_SERVER
    assert "self PhysicsLaunch(" in DYNENT_SERVER and "self Delete();" in DYNENT_SERVER
    tool = Toolchain.discover().gsc_tool
    if not tool.available:
        return
    import subprocess
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in" / "dyn.gsc"
        src.parent.mkdir()
        src.write_text("#include maps\\mp\\_utility;\n" + DYNENT_SERVER, encoding="utf-8")
        subprocess.run([str(tool.path), "-m", "comp", "-g", "t6", "-s", "pc", str(src)], cwd=tmp, capture_output=True)
        assert (Path(tmp) / "compiled" / "t6" / "dyn.gsc").is_file()
