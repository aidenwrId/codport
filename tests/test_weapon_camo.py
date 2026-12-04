

def test_black_ops_zombie_and_usa_model_names_get_camo():
    # v108: the Porter's X2 (viewmodel_zombie_raygun_up, materials mtl_ray_gun*) got no camo.
    from codport.bo2.weapon_camo import body_materials, gun_token

    assert gun_token("viewmodel_zombie_raygun_up") == "raygun"
    assert gun_token("weapon_usa_ray_gun") == "ray_gun"
    assert gun_token("t5_spectre_viewmodel") == "spectre"
    assert body_materials(["mc/mtl_ray_gun", "mc/mtl_red_dot", "mc/mtl_zombie_teleporter_glow", "mc/mtl_ray_gun_p"],
                          "raygun") == ["mc/mtl_ray_gun", "mc/mtl_ray_gun_p"]
