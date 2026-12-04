"""
The 2026-11 tester list against Black Ops' own director and map scripts (George_code/bo1_original_*):
each fix is checked where it lives, as the failure class it closes.
"""

from codport.gsc.director import GEORGE_SERVER
from codport.gsc.map_patches import COAST_WATER_FEET
from codport.gsc import zombies_adapter


def _fn(name: str, text: str = GEORGE_SERVER) -> str:
    start = text.index("\n" + name + "(")
    end = text.find("\n}\n", start)
    return text[start:end + 3]


def test_the_lamp_follows_damage_only():
    # director_watch_damage flips the light flag on damage alone; calm and anger leave it.
    anger = _fn("codport_george_anger")
    assert "codport_george_light(" not in anger
    damage = _fn("codport_george_damage")
    assert damage.count("self thread codport_george_light( 1 + state );") == 3
    assert "is_true( self.codport_angry ) )\n\t\t\t{\n\t\t\t\tself thread codport_george_light" not in damage


def test_the_rage_scream_and_the_water_scream_stun_every_player():
    # scream_a_watcher / director_scream_delay -> director_blur: electrocution 1.7 s on every player.
    blur = _fn("codport_george_blur")
    assert 'ShellShock( "electrocution", 1.7, true );' in blur
    assert 'self waittillmatch( "boss_anim", "scream_a" );' in _fn("codport_george_scream_marker")
    assert "self thread codport_george_scream_marker();" in _fn("codport_george_anger")
    assert "codport_george_blur();" in _fn("codport_george_scream_shake")


def test_the_speed_buff_screams_instead_of_slamming():
    # director_zombie_speed_buff plays ai_zombie_boss_enrage_start_scream_coast, the rage state's substate 1.
    buffs = _fn("codport_george_buffs")
    assert "self.codport_custom_substate = 1;" in buffs
    assert buffs.index("self.codport_custom_substate = 1;") < buffs.index('self codport_george_setpiece( "zm_boss_enrage" );')


def test_his_walk_and_sprint_are_kept_as_black_ops_keeps_them():
    # director_zombie_choose_run sets walk or sprint every frame; nothing else may leave him running.
    assert "self thread codport_george_run_keeper();" in _fn("codport_george_setup")
    keeper = _fn("codport_george_run_keeper")
    assert 'want = "walk";' in keeper and "self set_zombie_run_cycle( want );" in keeper


def test_a_buffed_zombie_keeps_the_fast_sprint():
    buff = _fn("codport_zombie_speed_buff")
    # The map's water script reads Black Ops' own flag.
    assert "self.speed_buff = 1;" in buff
    assert 'self.zombie_move_speed != "super_sprint"' in buff


def test_a_cut_off_animation_gives_him_his_facing_back():
    setpiece = _fn("codport_george_setpiece")
    wait = setpiece.index('self waittill_any( "codport_custom_done", "killanimscript" );')
    assert setpiece.index('self orientmode( "face default" );') > wait


def test_downed_alone_everything_waits_at_the_exits():
    # Black Ops II's own default_find_exit_point does Black Ops' retreat; the port must give it dog locations
    # and must not drag the zombies back to the player while it lasts.
    assert 'flag( "wait_and_revive" )' in zombies_adapter.AI_STUCK_WATCH
    assert 'flag( "wait_and_revive" )' in _fn("codport_george_buffs")


def test_black_ops_dog_points_become_dog_locations():
    from codport.bo2.zombies_ai import restructure_spawns
    from codport.codir.common import Transform, Vec3
    from codport.codir.entity import CodirEntity, EntityRole

    def ent(classname, role, **keys):
        return CodirEntity(classname=classname, role=role, transform=Transform(origin=Vec3(0, 0, 0), angles=Vec3()), keys=keys)

    ents = [
        ent("info_volume", EntityRole.INFO_VOLUME, targetname="start_zone", target="start_zone_spawners",
            script_noteworthy="player_volume"),
        ent("script_struct", EntityRole.UNKNOWN if hasattr(EntityRole, "UNKNOWN") else EntityRole.INFO_VOLUME,
            targetname="start_zone_spawners_dog"),
    ]
    out = restructure_spawns(ents, [])
    dog = [e for e in out.entities if e.keys.get("script_noteworthy") == "dog_location"]
    assert out.dogs == 1 and dog and dog[0].keys.get("targetname") == "start_zone_spawners"


def test_the_sea_counts_only_at_the_feet():
    assert "level.codport_water_probe isTouching( trigger );" in COAST_WATER_FEET
    assert "self isTouching( trigger )" in COAST_WATER_FEET
