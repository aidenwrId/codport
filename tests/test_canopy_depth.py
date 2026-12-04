from codport.convert.shader_port import lays_own_depth, prepass_depth_state

PREPASS = {"alphaTest": "ge128", "depthWrite": True, "colorWriteRgb": False, "srcBlendRgb": "one", "dstBlendRgb": "zero"}
BLEND = {"alphaTest": "gt0", "depthWrite": False, "colorWriteRgb": True, "srcBlendRgb": "srcalpha",
         "dstBlendRgb": "invsrcalpha", "blendOpRgb": "add"}


def test_a_canopy_lit_pass_lays_the_depth_its_prepass_did():
    prepass = prepass_depth_state([PREPASS, BLEND], [0, 1])
    lit = lays_own_depth(BLEND, prepass)
    assert lit["depthWrite"] and lit["alphaTest"] == "ge128" and lit["blendOpRgb"] == "disabled"


def test_without_a_depth_prepass_nothing_changes():
    assert prepass_depth_state([BLEND], [-1]) is None
    opaque = dict(BLEND, depthWrite=True)
    assert lays_own_depth(opaque, PREPASS) is opaque
