"""v176: converted materials took the technique set's surfaceFlags (concrete and wood as metal) and no surface bits."""

from codport.convert.materials import carry_surface_type


def test_the_source_surface_is_carried_and_other_flags_kept():
    payload = {"surfaceFlags": 0xD00000 | 0x40030}
    carry_surface_type(payload, 1 << 4)            # concrete
    assert payload["surfaceTypeBits"] == 16
    assert payload["surfaceFlags"] == 0x500000 | 0x40030


def test_wood_and_snow():
    for bit, index in ((20, 21), (18, 19)):
        payload = {"surfaceFlags": 0xD00000}
        carry_surface_type(payload, 1 << bit)
        assert payload["surfaceFlags"] >> 20 == index


def test_no_or_several_surfaces_leave_it_alone():
    for bits in (0, (1 << 4) | (1 << 12)):
        payload = {"surfaceFlags": 0xD00000}
        carry_surface_type(payload, bits)
        assert payload == {"surfaceFlags": 0xD00000}
