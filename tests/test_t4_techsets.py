"""World at War technique sets are renumbered into Black Ops' slots by name."""

from codport.shaders.lit import t5_techniques
from codport.shaders.t4_techsets import T4_TECHNIQUES, renumber


def test_every_ported_slot_lands_on_its_black_ops_namesake():
    t5 = t5_techniques()
    techniques = [{"name": n, "passArray": [{"pixelShader": n}]} for n in T4_TECHNIQUES]
    out = renumber({"name": "x", "game": "t4", "techniques": techniques})["techniques"]
    assert len(out) == len(t5)
    for name in ("unlit", "lit", "lit sun shadow", "lit omni", "build floatz", "depth prepass"):
        source = "build float z" if name == "build floatz" else name
        assert out[t5.index(name)]["passArray"][0]["pixelShader"] == source


def test_a_black_ops_set_is_left_alone():
    techset = {"name": "x", "techniques": [{}] * 130}
    assert renumber(techset) is techset
