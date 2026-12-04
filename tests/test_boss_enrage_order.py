from codport.bo2.boss_tree import EXTRA_STATES


def test_the_scream_is_the_rage_states_second_animation():
    # director.py's anger skips substate 1 of zm_boss_enrage, the scream with no wrench_hit.
    assert EXTRA_STATES["zm_boss_enrage"][1] == "enrage_start_scream"
