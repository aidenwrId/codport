from codport.convert.t5_weapons import one_zoom_fov


def test_a_fixed_sight_zooms_one_way():
    aug = {"adsZoomFov1": "50", "adsZoomFov2": "50", "adsZoomFov3": "40", "adsOverlayReticle": "none"}
    assert one_zoom_fov(aug)
    assert aug["adsZoomFov3"] == "50"


def test_a_scoped_sniper_keeps_its_zoom_steps():
    sniper = {"adsZoomFov1": "10", "adsZoomFov2": "15", "adsZoomFov3": "30", "adsOverlayReticle": "crosshair"}
    assert not one_zoom_fov(sniper)
    assert sniper["adsZoomFov3"] == "30"
