"""A Black Ops map's perk machines run in Black Ops II only with their assets, and flags match on both sides."""

import re
from types import SimpleNamespace

from codport.bo2.zombies_perks import DonorAssets, machines, plan_perks
from codport.gsc.zombies_adapter import ZombiesFacts, adapt_client, adapt_server

from tests.test_zombies_adapter import CLIENT, SERVER, ZONE


def _ent(**keys):
    return SimpleNamespace(keys=keys)


ENTITIES = [
    _ent(classname="trigger_use", targetname="zombie_vending", target="vending_jugg", script_noteworthy="specialty_armorvest"),
    _ent(classname="script_model", targetname="vending_jugg", model="zombie_vending_jugg"),
    _ent(classname="trigger_use", targetname="zombie_vending", target="vending_doubletap", script_noteworthy="specialty_rof"),
    _ent(classname="script_model", targetname="vending_doubletap", model="zombie_vending_doubletap"),
    _ent(classname="trigger_use", targetname="zombie_vending", target="vending_marathon", script_noteworthy="specialty_longersprint"),
    _ent(classname="script_model", targetname="vending_marathon", model="zombie_vending_marathon"),
    _ent(classname="trigger_use", targetname="zombie_vending", target="vending_divetonuke", script_noteworthy="specialty_flakjacket"),
    _ent(classname="script_model", targetname="vending_divetonuke", model="zombie_vending_nuke"),
    _ent(classname="trigger_use", targetname="zombie_vending_upgrade", target="pap", script_noteworthy="specialty_weapupgrade"),
    _ent(classname="script_model", targetname="pap", model="zombie_vending_packapunch"),
]

ASSETS = DonorAssets(
    weapons=frozenset({"zombie_perk_bottle_jugg", "zombie_perk_bottle_doubletap", "zombie_knuckle_crack"}),
    map_models=frozenset({"zombie_vending_jugg", "zombie_vending_doubletap", "zombie_vending_marathon",
                          "zombie_vending_nuke", "zombie_vending_packapunch"}),
    donor_models=frozenset({"zombie_vending_jugg_on"}),
    donor_materials=frozenset({"specialty_juggernaut_zombies"}),
    donor_fx=frozenset({"misc/fx_zombie_cola_jugg_on"}),
)


def test_machines_are_the_vending_triggers_and_their_models():
    assert machines(ENTITIES) == [
        ("specialty_armorvest", "zombie_vending_jugg"),
        ("specialty_rof", "zombie_vending_doubletap"),
        ("specialty_longersprint", "zombie_vending_marathon"),
        ("specialty_flakjacket", "zombie_vending_nuke"),
        ("specialty_weapupgrade", "zombie_vending_packapunch"),
    ]


def test_only_perks_the_zone_can_equip_are_switched_on():
    plan = plan_perks(ENTITIES, ASSETS, ["zombiemode_using_marathon_perk", "zombiemode_using_divetonuke_perk"])
    on = {m.spec.key: (m.off_model, m.on_model, m.shader, m.fx) for m in plan.enabled}
    assert on == {
        "juggernog": ("zombie_vending_jugg", "zombie_vending_jugg_on", "specialty_juggernaut_zombies",
                      "misc/fx_zombie_cola_jugg_on"),
        # no lit model, icon or light ships for these: the machine keeps its own model
        "doubletap": ("zombie_vending_doubletap", "zombie_vending_doubletap", None, None),
        "packapunch": ("zombie_vending_packapunch", "zombie_vending_packapunch", None, None),
    }
    assert set(plan.disabled) == {"marathon_perk", "divetonuke_perk"}
    assert {k: v for k, v in plan.assets.items() if v} == {
        "xmodel": {"zombie_vending_jugg_on"}, "material": {"specialty_juggernaut_zombies"},
        "fx": {"misc/fx_zombie_cola_jugg_on"}}


def _tomb(tmp_path):
    root = tmp_path / "zm_tomb"
    for rel in ("weapons/zombie_perk_bottle_marathon", "weapons/zombie_perk_bottle_nuke",
                "maps/mp/zombies/_zm_perk_divetonuke.gsc", "clientscripts/mp/zombies/_zm_perk_divetonuke.csc",
                "materials/specialty_divetonuke_zombies.json", "materials/specialty_marathon_zombies.json",
                "vision/zombie_cosmodrome_divetonuke.vision", "fxpkg/maps@zombie@fx_zmb_phdflopper_exp"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("x")
    return root


def test_a_second_donor_supplies_bottles_and_phd_runs_as_a_custom_perk(tmp_path):
    assets = DonorAssets.from_donors(
        ASSETS.weapons, ASSETS.map_models | {"zombie_vending_nuke_on", "zombie_vending_marathon_on"},
        [_tomb(tmp_path)])
    plan = plan_perks(ENTITIES, assets, ["zombiemode_using_divetonuke_perk"])
    assert "marathon" in {m.spec.key for m in plan.enabled}
    assert [c.flag for c in plan.custom] == ["divetonuke_perk"] and "divetonuke_perk" in plan.flags_on
    assert plan.disabled == {}
    assert plan.assets["weapon"] == {"zombie_perk_bottle_marathon", "zombie_perk_bottle_nuke"}
    assert plan.assets["script"] == {"maps/mp/zombies/_zm_perk_divetonuke.gsc",
                                     "clientscripts/mp/zombies/_zm_perk_divetonuke.csc"}
    assert plan.assets["rawfile"] == {"vision/zombie_cosmodrome_divetonuke.vision"}
    marathon = next(m for m in plan.enabled if m.spec.key == "marathon")
    assert marathon.on_model == "zombie_vending_marathon_on"  # the map's own lit machine

    facts = ZombiesFacts("zombie_test", ZONE, perks=plan)
    server = adapt_server(SERVER, facts).text
    client = adapt_client(CLIENT, facts, adapt_server(SERVER, facts).table).text
    for text, call in ((server, "maps\\mp\\zombies\\_zm_perk_divetonuke::enable_divetonuke_perk_for_level();"),
                       (client, "clientscripts\\mp\\zombies\\_zm_perk_divetonuke::enable_divetonuke_perk_for_level();")):
        main = text[text.index("\nmain()"):]
        assert main.index(call) < main.index("zombies\\_zm::init();")


def test_phd_stays_off_without_its_lit_machine(tmp_path):
    assets = DonorAssets.from_donors(ASSETS.weapons, ASSETS.map_models, [_tomb(tmp_path)])
    plan = plan_perks(ENTITIES, assets)
    assert plan.custom == []
    assert plan.disabled["divetonuke_perk"] == "its machine model zombie_vending_nuke_on is not in this zone"


def test_server_and_client_set_the_same_flags_and_the_server_precaches_the_machines():
    plan = plan_perks(ENTITIES, ASSETS, ["zombiemode_using_marathon_perk"])
    facts = ZombiesFacts("zombie_test", ZONE, perks=plan, perk_collision_model="zm_collision_perks1")
    server = adapt_server(SERVER, facts)
    client = adapt_client(CLIENT, facts, server.table)

    def flags(text):
        return sorted(re.findall(r"level\.zombiemode_using_(\w+) = (\d);", text))

    assert flags(server.text) == flags(client.text) == [
        ("divetonuke_perk", "0"), ("doubletap_perk", "1"), ("juggernaut_perk", "1"),
        ("marathon_perk", "0"), ("pack_a_punch", "1")]
    main = server.text[server.text.index("\nmain()"):]
    assert main.index("level.custom_vending_precaching = ::codport_vending_precaching;") < main.index(
        "maps\\mp\\zombies\\_zm::init();")
    assert ('codport_machine( "juggernog", "zombie_perk_bottle_jugg", "zombie_vending_jugg", '
            '"zombie_vending_jugg_on", "specialty_juggernaut_zombies", "jugger_light", '
            '"misc/fx_zombie_cola_jugg_on" );') in server.text
    assert ('codport_machine( "doubletap", "zombie_perk_bottle_doubletap", "zombie_vending_doubletap", '
            '"zombie_vending_doubletap", undefined, undefined, undefined );') in server.text
    assert 'setmodel( "zm_collision_perks1" )' in server.text


def test_the_collision_finds_the_machine_among_everything_its_trigger_targets():
    # v65: Quick Revive's trigger targets both its machine and its clip brush (`*108`); getent on
    # the shared name was a script error that ended the loop, so it alone could be walked through.
    plan = plan_perks(ENTITIES, ASSETS)
    text = adapt_server(SERVER, ZombiesFacts("zombie_test", ZONE, perks=plan,
                                             perk_collision_model="zm_collision_perks1")).text
    helper = text[text.index("\ncodport_perk_machine_collision()"):]
    assert 'getent( triggers[i].target' not in helper
    assert 'parts = getentarray( triggers[i].target, "targetname" );' in helper
    assert 'parts[j].classname == "script_model"' in helper


def test_no_collision_model_means_no_collision_thread():
    plan = plan_perks(ENTITIES, ASSETS)
    text = adapt_server(SERVER, ZombiesFacts("zombie_test", ZONE, perks=plan)).text
    assert "codport_perk_machine_collision" not in text


def test_machines_with_their_own_collision_are_held_by_a_copy_of_themselves():
    """v175 testers: Black Ops II's machine box stood out of Black Ops' PHD Flopper above the floor."""
    plan = plan_perks(ENTITIES, ASSETS)
    text = adapt_server(SERVER, ZombiesFacts("zombie_test", ZONE, perks=plan, perk_collision_model="zm_collision_perks1",
                                             perk_own_collision=("zombie_vending_nuke",))).text
    assert 'if ( model == "zombie_vending_nuke" )' in text
    assert "collision setmodel( machine.model );" in text and "collision hide();" in text
