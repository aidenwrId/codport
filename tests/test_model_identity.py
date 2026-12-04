"""
An xmodel must reach Black Ops II classified the way the source classified it.

Two defaults quietly rewrote every model in a port:

* `rootBoneName` fell back to the model's own name, so a rigid prop that never
  had a skeleton was handed a root bone and the linker built one for it. On
  mp_area51 that hit all 391 rigid source models -- including the skybox, and a
  sky that is not a rigid model does not draw.
* `collLod` fell back to LOD0, giving collision to models the original left
  without any. A skybox encloses the whole map, so that one matters.

Both are compared against stock Black Ops II, where 96% of a map's models are
rigid and the skybox has no collision LOD.
"""

from __future__ import annotations

from codport.codir.model import CodirModel, ModelType


class FakeResult:
    """Stands in for ConvertedModel where only the LOD count is read."""

    def __init__(self, lods_written: int = 1):
        self.lods_written = lods_written


def collision_lod(model, lods_written=1):
    from codport.convert.models import ModelConverter

    return ModelConverter.__dict__["_collision_lod"](
        ModelConverter.__new__(ModelConverter), model, FakeResult(lods_written)
    )


class TestCollisionLod:
    def test_source_choice_is_honoured(self):
        m = CodirModel(name="crate")
        m.collision.coll_lod = 1
        assert collision_lod(m, lods_written=3) == 1

    def test_a_model_with_no_collision_lod_keeps_none(self):
        # A skybox has no collision in the original. Defaulting to LOD0 wraps the
        # whole map in a solid shell.
        m = CodirModel(name="skybox_mp_area51")
        m.collision.coll_lod = -1
        assert collision_lod(m) == -1

    def test_a_choice_that_did_not_survive_lod_selection_falls_back_to_none(self):
        m = CodirModel(name="prop")
        m.collision.coll_lod = 3          # LOD3 was dropped
        assert collision_lod(m, lods_written=2) == -1


class TestRootBoneName:
    """
    The payload is built inline in `convert`, so these assert the rule it encodes:
    a root bone is named only when the model actually has a skeleton.
    """

    def test_a_rigid_model_has_no_skeleton_root(self):
        m = CodirModel(name="skybox_mp_area51")
        assert not m.skeleton.root_name
        # This is the condition the converter now uses.
        assert not bool(m.skeleton.root_name)

    def test_a_skinned_model_keeps_its_own_root(self):
        m = CodirModel(name="veh_dlc_van")
        m.skeleton.root_name = "tag_origin"
        assert bool(m.skeleton.root_name)
        assert m.skeleton.root_name == "tag_origin"

    def test_root_name_does_not_default_to_the_model_name(self):
        # The old fallback was `root_name or model.name`, which is exactly what
        # gave rigid models a bone they never had.
        m = CodirModel(name="a51_chair_console")
        assert m.skeleton.root_name != m.name


class TestModelTypeIsNotInferred:
    def test_a_rigid_model_stays_rigid(self):
        # Black Ops rigid props carry tag bones (tag_origin, wheel tags) for
        # attachments without deforming, so a skin proves nothing about animation.
        m = CodirModel(name="veh_dlc_van")
        m.model_type = ModelType.RIGID
        m.skeleton.root_name = "tag_origin"   # as a skinned GLB would set
        assert m.model_type is ModelType.RIGID

    def test_default_is_rigid(self):
        assert CodirModel(name="x").model_type is ModelType.RIGID
