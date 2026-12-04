from codport.gsc.clientflag_guard import (
    PREFIX,
    apply_player_flag_plan,
    guard_clientflag_callbacks,
    plan_player_flags,
)


CLIENT = """main()
{
	register_clientflag_callback("player", level._CF_A, ::on_a);
	register_clientflag_callback("actor", level._CF_B, clientscripts\\mp\\other::on_b);
}

on_a(localClientNum, set, newEnt)
{
}
"""


def test_every_registration_goes_through_a_change_only_wrapper():
    result = guard_clientflag_callbacks(CLIENT)
    assert result.guarded == ["::on_a", "clientscripts\\mp\\other::on_b"]
    assert f'register_clientflag_callback("player", level._CF_A, ::{PREFIX}0)' in result.text
    assert f"self on_a( localclientnum, set, newent );" in result.text
    assert f"self clientscripts\\mp\\other::on_b( localclientnum, set, newent );" in result.text
    # A repeat of the same value, and a first delivery of a clear flag, are not passed on.
    assert "else if ( self._codport_cf[key] == set )" in result.text
    assert "if ( !set )" in result.text
    # Idempotent.
    assert guard_clientflag_callbacks(result.text).text == result.text


def test_player_flags_on_engine_bits_move_to_free_numbers_on_both_sides():
    server = "init()\n{\n\tlevel._F_HIT = 10;\n\tlevel._F_UP = 11;\n\tlevel._ACTOR = 10;\n}\n"
    client = (server + 'x()\n{\n\tregister_clientflag_callback("player", level._F_HIT, ::a);\n'
              '\tregister_clientflag_callback("player", level._F_UP, ::b);\n'
              '\tregister_clientflag_callback("actor", level._ACTOR, ::c);\n}\n')
    plan = plan_player_flags([server, client])
    # Bit 10 is the engine's clip-empty flag; the actor flag of the same number is left alone.
    assert plan == {"_F_HIT": (10, 15)}
    for text in (server, client):
        out, moved = apply_player_flag_plan(text, plan)
        assert "level._F_HIT = 15;" in out and "level._ACTOR = 10;" in out
        assert moved == ["_F_HIT 10 -> 15"]
