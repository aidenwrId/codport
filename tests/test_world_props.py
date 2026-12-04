"""
Placing the props the source world positions.

A Call of Duty map keeps a handful of props in its entity list and the
overwhelming majority as static model instances inside the GfxWorld. Reading
only the entity list recovers almost none of a map's scenery -- on mp_area51,
194 props instead of 6964 -- which in a bunker map reads as whole walls being
absent rather than as a missing dependency.
"""

from __future__ import annotations

import json
import math
import struct

import pytest

from codport.bo2.native_world import WorldGltfBuilder, axis_to_angles
from codport.codir.common import Vec3
from codport.core.errors import FindingLog
from codport.formats.worldpkg import SMODEL, StaticModelPlacement, WorldPackage

IDENTITY = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)


def smodel_record(model_index, origin=(0.0, 0.0, 0.0), axis=IDENTITY, scale=1.0):
    """One gfx_smodels.bin record, laid out as the C++ dumper writes it."""
    return SMODEL.pack(
        model_index,      # modelIndex
        0,                # flags
        0.0,              # cullDist
        *origin,
        *axis,
        scale,
        0,                # lightingHandle
        0, 0,             # probe, light
        0.0, 0.0, 0.0,    # instMins
        0.0, 0.0, 0.0,    # instMaxs
        0.0, 0.0, 0.0,    # lightingOrigin
        0, 0, 0, 0,       # groundLighting
    )


def write_world(tmp_path, records, models):
    directory = tmp_path / "worldpkg" / "maps@mp@test.d3dbsp"
    directory.mkdir(parents=True)
    blob = b"".join(records)
    (directory / "gfx_smodels.bin").write_bytes(blob)
    (directory / "gfxworld.json").write_text(json.dumps({
        "codportWorldPackage": 1,
        "asset": "gfxworld",
        "sourceGame": "T5",
        "name": "maps/mp/test.d3dbsp",
        "models": models,
        "materials": [],
        "staticModels": {
            "count": len(records),
            "file": "gfx_smodels.bin",
            "stride": SMODEL.size,
        },
    }))
    return WorldPackage.load(directory)


def builder():
    return WorldGltfBuilder(map_name="test", world_material="wpc_test")


# ---- the record layout ----------------------------------------------------


def test_smodel_layout_is_108_bytes():
    """Mirrors the C++ dumper. A drift here shears every field of every prop."""
    assert SMODEL.size == 108


def test_reads_placement_fields(tmp_path):
    pkg = write_world(
        tmp_path,
        [smodel_record(2, origin=(10.0, -20.0, 30.0), scale=2.5)],
        ["a", "b", "c"],
    )
    placements = list(pkg.read_static_models())
    assert len(placements) == 1
    p = placements[0]
    assert p.model_index == 2
    assert p.origin == (10.0, -20.0, 30.0)
    assert p.scale == pytest.approx(2.5)
    assert p.axis == IDENTITY


def test_model_index_resolves_through_the_world_model_table(tmp_path):
    """A placement stores an index, not a name; order therefore matters."""
    pkg = write_world(tmp_path, [smodel_record(1)], ["first", "second"])
    assert pkg.model_names() == ["first", "second"]
    assert next(iter(pkg.read_static_models())).model_index == 1


# ---- orientation ----------------------------------------------------------


def test_identity_axis_is_no_rotation():
    angles = axis_to_angles(IDENTITY)
    assert angles.x == pytest.approx(0.0)
    assert angles.y == pytest.approx(0.0)
    assert angles.z == pytest.approx(0.0)


@pytest.mark.parametrize("yaw", [0.0, 30.0, 90.0, 180.0, -90.0, 145.0])
def test_yaw_survives_the_matrix_round_trip(yaw):
    """A prop rotated about Z must come back with that same yaw."""
    r = math.radians(yaw)
    c, s = math.cos(r), math.sin(r)
    # Rows are forward, left, up.
    axis = (c, s, 0.0, -s, c, 0.0, 0.0, 0.0, 1.0)
    got = axis_to_angles(axis)
    assert got.x == pytest.approx(0.0, abs=1e-6)
    assert math.cos(math.radians(got.y)) == pytest.approx(c, abs=1e-6)
    assert math.sin(math.radians(got.y)) == pytest.approx(s, abs=1e-6)


@pytest.mark.parametrize("pitch", [0.0, 25.0, -25.0, 60.0])
def test_pitch_survives_the_matrix_round_trip(pitch):
    r = math.radians(pitch)
    c, s = math.cos(r), math.sin(r)
    axis = (c, 0.0, -s, 0.0, 1.0, 0.0, s, 0.0, c)
    got = axis_to_angles(axis)
    assert got.x == pytest.approx(pitch, abs=1e-4)


def test_straight_up_does_not_divide_by_a_vanishing_horizontal():
    """Gimbal case: forward has no horizontal part, so roll folds into yaw."""
    axis = (0.0, 0.0, -1.0, 0.0, 1.0, 0.0, 1.0, 0.0, 0.0)
    got = axis_to_angles(axis)
    assert got.x == pytest.approx(90.0, abs=1e-4)
    assert math.isfinite(got.y) and math.isfinite(got.z)


# ---- placement -----------------------------------------------------------


def test_places_every_prop_whose_model_converted(tmp_path):
    pkg = write_world(
        tmp_path,
        [smodel_record(0), smodel_record(1), smodel_record(0)],
        ["wall", "crate"],
    )
    b = builder()
    placed = b.add_world_static_models(pkg, {"wall", "crate"}, FindingLog())
    assert placed == 3
    assert b.stats["xmodels"] == 3
    assert [n["extras"]["xmodel"] for n in b.nodes] == ["wall", "crate", "wall"]


def test_skips_a_prop_whose_model_is_not_in_the_zone(tmp_path):
    """Referencing an xmodel that did not convert fails the link."""
    pkg = write_world(tmp_path, [smodel_record(0), smodel_record(1)], ["wall", "absent"])
    b = builder()
    placed = b.add_world_static_models(pkg, {"wall"}, FindingLog())
    assert placed == 1
    assert [n["extras"]["xmodel"] for n in b.nodes] == ["wall"]
    assert any("not in the zone" in note for note in b.notes)


def test_skips_a_model_index_outside_the_world_table(tmp_path):
    """Corruption worth reporting, not an index worth clamping."""
    pkg = write_world(tmp_path, [smodel_record(7)], ["only"])
    b = builder()
    assert b.add_world_static_models(pkg, {"only"}, FindingLog()) == 0
    assert any("outside" in note for note in b.notes)


def test_position_is_converted_into_gltf_space(tmp_path):
    """Z-up left-handed -> Y-up right-handed, the same as every other node."""
    pkg = write_world(tmp_path, [smodel_record(0, origin=(1.0, 2.0, 3.0))], ["m"])
    b = builder()
    b.add_world_static_models(pkg, {"m"}, FindingLog())
    assert b.nodes[0]["translation"] == [1.0, 3.0, -2.0]


def test_unit_scale_is_left_off_the_node(tmp_path):
    pkg = write_world(tmp_path, [smodel_record(0, scale=1.0)], ["m"])
    b = builder()
    b.add_world_static_models(pkg, {"m"}, FindingLog())
    assert "scale" not in b.nodes[0]


def test_non_unit_scale_is_carried(tmp_path):
    pkg = write_world(tmp_path, [smodel_record(0, scale=3.0)], ["m"])
    b = builder()
    b.add_world_static_models(pkg, {"m"}, FindingLog())
    assert b.nodes[0]["scale"] == [3.0, 3.0, 3.0]


def test_zero_scale_is_not_applied(tmp_path):
    """The source writes 0 for "unset", which would collapse the prop."""
    pkg = write_world(tmp_path, [smodel_record(0, scale=0.0)], ["m"])
    b = builder()
    b.add_world_static_models(pkg, {"m"}, FindingLog())
    assert "scale" not in b.nodes[0]


def test_a_world_with_no_static_models_places_nothing(tmp_path):
    pkg = write_world(tmp_path, [], [])
    b = builder()
    assert b.add_world_static_models(pkg, set(), FindingLog()) == 0
    assert b.nodes == []


def test_placement_is_reported(tmp_path):
    pkg = write_world(tmp_path, [smodel_record(0), smodel_record(1)], ["m", "gone"])
    findings = FindingLog()
    builder().add_world_static_models(pkg, {"m"}, findings)
    codes = {f.code for f in findings}
    assert "WORLD_PROPS_PLACED" in codes
