"""Regression for zombie_coast's null-model vehicle spawn crash."""
import pytest

from codport.bo2.native_world import WorldGltfBuilder
from codport.codir.entity import CodirEntity, EntityRole


@pytest.mark.parametrize("model,available", [(None, None), ("missing", set())])
def test_unusable_vehicle_becomes_named_anchor(model, available):
    keys = {"vehicletype": "misc_freefall", "targetname": "zipline_vehicle_0"}
    if model:
        keys["model"] = model
    entity = CodirEntity(classname="script_vehicle", role=EntityRole.VEHICLE, keys=keys)
    builder = WorldGltfBuilder("zombie_coast", "wc/test")
    builder.entity_models_available = available
    builder.add_entities([entity])
    extras = builder.nodes[-1]["extras"]
    assert extras["classname"] == "script_origin"
    assert extras["targetname"] == "zipline_vehicle_0"
    assert extras["codport_source_vehicletype"] == "misc_freefall"
    assert "vehicletype" not in extras and "model" not in extras
    assert entity.classname == "script_vehicle"  # source stays intact
    assert builder.notes


def test_vehicle_with_available_model_is_preserved():
    entity = CodirEntity(classname="script_vehicle", role=EntityRole.VEHICLE,
                         keys={"model": "vehicle", "vehicletype": "supported"})
    builder = WorldGltfBuilder("test", "wc/test")
    builder.entity_models_available = {"vehicle"}
    builder.entity_vehicles_available = {"supported"}
    builder.add_entities([entity])
    assert builder.nodes[-1]["extras"]["classname"] == "script_vehicle"


@pytest.mark.parametrize("vehicle_types", [None, {"defaultvehicle_mp"}])
def test_vehicle_type_no_zone_holds_becomes_named_anchor(vehicle_types):
    # zombie_coast v43: tag_origin was available, misc_freefall was not; the engine fell back to
    # defaultvehicle_mp, asked tag_origin for its tags and crashed on bone -1 (r5346, 0x6d64a5).
    entity = CodirEntity(classname="script_vehicle", role=EntityRole.VEHICLE,
                         keys={"model": "tag_origin", "vehicletype": "misc_freefall",
                               "targetname": "zipline_vehicle_0"})
    builder = WorldGltfBuilder("zombie_coast", "wc/test")
    builder.entity_models_available = {"tag_origin"}
    builder.entity_vehicles_available = vehicle_types
    builder.add_entities([entity])
    extras = builder.nodes[-1]["extras"]
    assert extras["classname"] == "script_origin"
    assert extras["targetname"] == "zipline_vehicle_0"
    assert extras["codport_source_vehicletype"] == "misc_freefall"
    assert "vehicletype" not in extras and "model" not in extras
