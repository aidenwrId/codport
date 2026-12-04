"""
The output audit reads the shipped fastfile's dump, not the pipeline's intentions.
These cover the comparisons it makes on that dump.
"""

from __future__ import annotations

import json
import struct

from codport.validate.output_audit import check_light_grid, check_techsets, embedded_techsets, verify_installed

WORLD = "wpc_lit_sm_r0c0n0s0_1zzj1138"


def _techset(ps="pimp_shader_lmap_353f0d80.hlsl"):
    return {"name": WORLD, "worldVertFormat": 0,
            "techniques": [{"name": "t", "passArray": [{"pixelShader": {"name": ps}, "vertexShader": {}}]}]}


def _write(root, data, shader_bytes=b"DXBC1"):
    (root / "techniquesets").mkdir(parents=True, exist_ok=True)
    (root / "shader_bin").mkdir(parents=True, exist_ok=True)
    (root / "techniquesets" / f"{WORLD}.json").write_text(json.dumps(data))
    (root / "shader_bin" / "ps_pimp_shader_lmap_353f0d80.hlsl.cso").write_bytes(shader_bytes)


def test_only_single_comma_techsets_are_embedded():
    text = f">game,T6\ntechniqueset,,mc_ref_1\ntechniqueset,{WORLD}  // embedded\n"
    assert embedded_techsets(text) == [WORLD]


def test_identical_donor_and_shipped_techsets_pass(tmp_path):
    _write(tmp_path / "raw", _techset())
    _write(tmp_path / "dump", _techset())
    result = check_techsets(f"techniqueset,{WORLD}", tmp_path / "raw", tmp_path / "dump")
    assert result["ok"]


def test_a_changed_shader_is_caught(tmp_path):
    _write(tmp_path / "raw", _techset())
    _write(tmp_path / "dump", _techset(), shader_bytes=b"DXBC2")
    result = check_techsets(f"techniqueset,{WORLD}", tmp_path / "raw", tmp_path / "dump")
    assert not result["ok"] and result["shader_problems"]


def test_a_techset_missing_from_the_fastfile_is_caught(tmp_path):
    _write(tmp_path / "raw", _techset())
    (tmp_path / "dump").mkdir()
    result = check_techsets(f"techniqueset,{WORLD}", tmp_path / "raw", tmp_path / "dump")
    assert result["missing_from_fastfile"] == [WORLD]


def test_a_techset_linked_from_a_donor_search_path_is_checked_against_that_donor(tmp_path):
    # zombie_coast v27: the zombies weapons' technique sets came from the stock zm_nuked dump,
    # not the project folder, and the audit blocked on copies identical to that dump.
    _write(tmp_path / "donor", _techset())
    _write(tmp_path / "dump", _techset())
    (tmp_path / "raw").mkdir()
    text = f"techniqueset,{WORLD}"
    assert not check_techsets(text, tmp_path / "raw", tmp_path / "dump")["ok"]
    assert check_techsets(text, tmp_path / "raw", tmp_path / "dump", [tmp_path / "donor"])["ok"]


def test_a_donor_copy_that_differs_from_the_fastfile_is_still_caught(tmp_path):
    _write(tmp_path / "donor", _techset())
    _write(tmp_path / "dump", _techset(), shader_bytes=b"DXBC2")
    (tmp_path / "raw").mkdir()
    result = check_techsets(f"techniqueset,{WORLD}", tmp_path / "raw", tmp_path / "dump", [tmp_path / "donor"])
    assert not result["ok"] and result["shader_problems"]


def test_the_copy_the_linker_shipped_is_the_one_checked(tmp_path):
    # zombie_coast v28: the project held a stock multiplayer copy naming lprobe shaders, and the
    # linker shipped stock zm_nuked's copy from the extra search path.
    _write(tmp_path / "raw", _techset(ps="pimp_shader_lprobe_347155f7.hlsl"))
    _write(tmp_path / "donor", _techset())
    _write(tmp_path / "dump", _techset())
    result = check_techsets(f"techniqueset,{WORLD}", tmp_path / "raw", tmp_path / "dump", [tmp_path / "donor"])
    assert result["ok"], result


def test_a_fastfile_matching_no_candidate_is_caught(tmp_path):
    _write(tmp_path / "raw", _techset(ps="pimp_shader_lprobe_347155f7.hlsl"))
    _write(tmp_path / "donor", _techset(ps="pimp_shader_other_1.hlsl"))
    _write(tmp_path / "dump", _techset())
    result = check_techsets(f"techniqueset,{WORLD}", tmp_path / "raw", tmp_path / "dump", [tmp_path / "donor"])
    assert result["json_differs"] == [WORLD]


class _Pkg:
    def __init__(self, directory, light_count, entries):
        self.directory = directory
        (directory / "gfx_lightgrid_entries.bin").write_bytes(b"".join(struct.pack("<HBB", *e) for e in entries))
        self.gfx = {"lighting": {"primaryLightCount": light_count},
                    "lightGrid": {"entries": {"file": "gfx_lightgrid_entries.bin", "count": len(entries), "stride": 4}}}


def test_light_grid_entries_naming_missing_lights_are_counted(tmp_path):
    pkg = _Pkg(tmp_path, 2, [(0, 0, 0), (0, 1, 0), (0, 3, 0), (0, 255, 0), (0, 26, 0)])
    result = check_light_grid(pkg)
    assert result["entries_naming_missing_lights"] == 2
    assert result["missing_light_histogram"] == {3: 1, 26: 1}
    assert not result["ok"]


def test_entity_keys_naming_assets_nothing_provides_are_caught():
    from codport.validate.output_audit import check_entity_references

    ents = "\n".join([
        '{ "classname" "script_model" "model" "p_ported_crate" }',
        '{ "classname" "script_model" "model" "tag_origin" }',
        '{ "classname" "script_model" "model" "dest_rus_console_box_A_d0" }',
        '{ "classname" "trigger_multiple" "model" "*12" }',
        '{ "classname" "script_model" "model" "p_ported_crate" "destructibledef" "dest_a51_fueltank_01" }',
        '{ "classname" "light" "def" "white_light" }',
        '{ "classname" "light" "def" "light_dynamic" }',
    ])
    zone = "xmodel,p_ported_crate\nimage,,tv_lookup\n"
    runtime = {"xmodel": {"tag_origin"}, "lightdef": {"light_dynamic"}}
    result = check_entity_references(ents, zone, runtime)
    assert result["models_unavailable"] == {"dest_rus_console_box_A_d0": 1}
    assert result["destructibledefs_unavailable"] == {"dest_a51_fueltank_01": 1}
    assert result["lightdefs_unavailable"] == {"white_light": 1}
    assert result["vehicletypes_unavailable"] == {}
    assert not result["ok"]


def test_a_vehicle_type_no_zone_holds_is_caught():
    from codport.validate.output_audit import check_entity_references

    ents = "\n".join([
        '{ "classname" "script_vehicle" "model" "tag_origin" "vehicletype" "misc_freefall" }',
        '{ "classname" "script_vehicle" "model" "tag_origin" "vehicletype" "misc_freefall" }',
        '{ "classname" "script_vehicle" "model" "veh_t6_bus" "vehicletype" "zombie_bus" }',
        '{ "classname" "script_origin" "codport_source_vehicletype" "misc_freefall" }',
    ])
    runtime = {"xmodel": {"tag_origin", "veh_t6_bus"}, "vehicle": {"defaultvehicle_mp"}}
    result = check_entity_references(ents, "vehicle,zombie_bus\n", runtime)
    assert result["vehicletypes_unavailable"] == {"misc_freefall": 2}
    assert not result["ok"]


def test_installed_copy_must_match_the_audited_hash(tmp_path):
    ff = tmp_path / "a.ff"
    ff.write_bytes(b"one")
    from codport.validate.output_audit import sha256

    report = {"sha256": sha256(ff)}
    assert verify_installed(report, ff)["matches"]
    other = tmp_path / "b.ff"
    other.write_bytes(b"two")
    assert not verify_installed(report, other)["matches"]


class _PropPkg:
    def __init__(self, rows, collision):
        self.clip = {"staticModelContents": rows}
        self._collision = collision

    def read_static_model_collision(self):
        return self._collision


def test_props_shaped_like_stock_pass_and_the_old_port_shape_does_not():
    from codport.validate.output_audit import check_static_model_collision

    solid = {0: {"name": "p_crate", "collSurfs": [{"tris": [[0.0] * 12]}]}}
    stock_like = check_static_model_collision(
        _PropPkg([{"placementContents": 1, "modelContents": 1, "count": 5}], solid))
    assert stock_like["ok"] and stock_like["model_collision_triangles"] == 1

    # What v19 shipped: every placement at contents 1 over models with none.
    old_port = check_static_model_collision(
        _PropPkg([{"placementContents": 1, "modelContents": 0, "count": 7158}],
                 {0: {"name": "p_crate", "collSurfs": []}}))
    assert not old_port["ok"]
    assert old_port["contents_differ_from_model"] == 7158
    assert old_port["listed_models_without_surfaces"] == 1

    unrecorded = check_static_model_collision(_PropPkg([], {}))
    assert not unrecorded["recorded"] and not unrecorded["ok"]


class _GfxPkg:
    def __init__(self, nodes, static_surfaces):
        self.gfx = {"counts": {"staticSurfaceCount": static_surfaces}, "cells": [{"aabbTrees": nodes}]}


def _node(children=0, offset=0, surfaces=0, start=0, models=0):
    return {"childCount": children, "childrenOffset": offset * 40, "surfaceCount": surfaces,
            "startSurfIndex": start, "smodelIndexCount": models}


def test_surfaces_kept_on_the_root_alone_are_unreachable_like_in_game():
    from codport.validate.output_audit import check_cell_aabb_trees

    # mp_area51 v22: root holds every surface, children hold only models.
    broken = [_node(children=2, offset=1, surfaces=134), _node(models=10), _node(models=12)]
    result = check_cell_aabb_trees(_GfxPkg(broken, 134))
    assert not result["ok"]
    assert result["surfaces_in_no_leaf"] == 134
    assert result["problem_count"] == 2  # root: surfaceCount 134 but children hold 0; models 0 but children hold 22


def test_a_tree_whose_nodes_cover_their_subtrees_passes():
    from codport.validate.output_audit import check_cell_aabb_trees

    # The fixed layout: root -> [surface leaf, model subtree -> two model leaves].
    fixed = [
        _node(children=2, offset=1, surfaces=134, models=22),
        _node(surfaces=134),
        _node(children=2, offset=1, models=22),
        _node(models=10),
        _node(models=12),
    ]
    result = check_cell_aabb_trees(_GfxPkg(fixed, 134))
    assert result["ok"], result


class _RangePkg:
    def __init__(self, ranges, surface_materials, materials, skybox=True):
        from types import SimpleNamespace

        counts = {}
        for key, (begin, end) in ranges.items():
            counts[f"{key}SurfsBegin"], counts[f"{key}SurfsEnd"] = begin, end
        self.gfx = {"counts": counts, "materials": materials, "sky": {"boxModel": "skybox_mp_t"} if skybox else {}}
        rows = [(m,) + (0,) * 17 for m in surface_materials]
        self.surfaces = SimpleNamespace(records=lambda layout: iter(rows))


def _write_region(root, name, region, techset="wpc_lit_sm_r0c0n0s0_1zzj1138", sort_key=None):
    path = root / "materials" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    material = {"cameraRegion": region, "techniqueSet": techset}
    if sort_key is not None:
        material["sortKey"] = sort_key
    path.write_text(json.dumps(material))


def test_decals_and_a_sky_drawn_as_solid_world_block_like_mp_area51_v23(tmp_path):
    from codport.validate.output_audit import check_surface_draw_ranges

    _write_region(tmp_path, "wc/ground", "litOpaque")
    _write_region(tmp_path, "wc/dec_hangar", "emissiveTrans", "wpc_unlitdecalblend_multiply_35079164")
    _write_region(tmp_path, "wc/sky_night", "emissiveOpaque", "mc_skycubemaphdr_1f117w7u")
    everything_lit = {"lit": (0, 3), "litTrans": (3, 3), "emissiveOpaque": (3, 3), "emissiveTrans": (3, 3)}
    pkg = _RangePkg(everything_lit, [0, 1, 2], ["wc/ground", "wc/dec_hangar", "wc/sky_night"])
    result = check_surface_draw_ranges(pkg, tmp_path)
    assert not result["ok"]
    assert result["mismatched_count"] == 2  # the decal and the sky
    assert result["sky_surface_materials"] == ["wc/sky_night"]


def test_surfaces_in_their_regions_ranges_pass(tmp_path):
    from codport.validate.output_audit import check_surface_draw_ranges

    _write_region(tmp_path, "wc/ground", "litOpaque")
    _write_region(tmp_path, "wc/glass", "litTrans", "wpc_lit_sm_b0c0s0_33e5549e")
    _write_region(tmp_path, "wc/shadowcaster", "none", "wpc_shadowcaster_a1b2")
    _write_region(tmp_path, "wc/dec_hangar", "emissiveTrans", "wpc_unlitdecalblend_multiply_35079164")
    ranges = {"lit": (0, 1), "litTrans": (1, 2), "emissiveOpaque": (2, 3), "emissiveTrans": (3, 4)}
    pkg = _RangePkg(ranges, [0, 1, 2, 3], ["wc/ground", "wc/glass", "wc/shadowcaster", "wc/dec_hangar"])
    assert check_surface_draw_ranges(pkg, tmp_path)["ok"]


def test_surfaces_out_of_sort_key_order_inside_a_range_block(tmp_path):
    from codport.validate.output_audit import check_surface_draw_ranges

    _write_region(tmp_path, "wc/ground", "litOpaque", sort_key=4)
    _write_region(tmp_path, "wc/dirt_blend", "litTrans", "wpc_lit_sm_b0c0n0_19f3588f", sort_key=40)
    _write_region(tmp_path, "wc/dec_blood", "litTrans", "wpc_lit_sm_b0c0n0s0_8q6j695j", sort_key=12)
    names = ["wc/ground", "wc/dirt_blend", "wc/dec_blood"]
    ranges = {"lit": (0, 1), "litTrans": (1, 3), "emissiveOpaque": (3, 3), "emissiveTrans": (3, 3)}

    # Source order, as the fork linker kept it: a 40 blend layer before a 12 decal.
    source_order = check_surface_draw_ranges(_RangePkg(ranges, [0, 1, 2], names), tmp_path)
    assert not source_order["ok"] and source_order["sort_descending_steps"] == 1
    assert source_order["sort_descending"][0]["material"] == "wc/dec_blood"

    stock_order = check_surface_draw_ranges(_RangePkg(ranges, [0, 2, 1], names), tmp_path)
    assert stock_order["ok"] and stock_order["sort_descending_steps"] == 0


def _routing(*sources):
    return {"routing": [{"dest": i + 1, "source": s} for i, s in enumerate(sources)]}


def _write_techset(root, name, *sources):
    (root / "techniquesets").mkdir(parents=True, exist_ok=True)
    (root / "techniquesets" / f"{name}.json").write_text(json.dumps(
        {"name": name, "techniques": [None, {"passArray": [{"vertexDecl": _routing(*sources)}]}]}))


def _write_material(root, name, techset):
    path = root / "materials" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"techniqueSet": techset}))


def test_a_model_material_on_a_vertex_lit_techset_blocks_like_the_game_does(tmp_path):
    from codport.validate.output_audit import check_material_vertex_needs

    dump, cache = tmp_path / "dump", tmp_path / "cache"
    _write_techset(dump, "mlv_lit_sm_r0c0n0_3qf192ew", 1, 2, 3, 4, 5)   # embedded, needs source 5
    _write_techset(cache, "mc_lit_sm_r0c0n0_2z223015", 1, 2, 3, 4)     # stock common_mp set
    _write_techset(dump, "wpc_lit_sm_r0c0n0s0_1zzj1138", 1, 2, 3, 4, 5)
    _write_material(dump, "mc/mtl_p_us_street_light_bulb_off", "mlv_lit_sm_r0c0n0_3qf192ew")
    _write_material(dump, "mc/mtl_p_fence", "mc_lit_sm_r0c0n0_2z223015")
    _write_material(dump, "wc/mtl_ground", "wpc_lit_sm_r0c0n0s0_1zzj1138")  # world vertices carry it
    _write_material(dump, "mc/mtl_unknown", "mc_not_cached_anywhere")

    result = check_material_vertex_needs(dump, [cache])
    assert result["count"] == 1 and not result["ok"]
    assert result["needs_missing_vertex_data"][0]["material"] == "mc/mtl_p_us_street_light_bulb_off"
    assert result["needs_missing_vertex_data"][0]["vertex_sources_needed"] == [5]
    assert result["checked"] == 2 and result["unverified"] == 1
