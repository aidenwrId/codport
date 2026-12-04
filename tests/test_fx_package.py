"""
FX package reading and the port-before-substitute rule.

The thing worth guarding here is that a T5 effect is *rebuilt*, not swapped for
whatever Black Ops II effect looks closest. Black Ops II ships no vent fumes,
no steam and no mist, so for a map like mp_area51 substitution can only ever
produce a blank -- which is what used to happen.
"""

from __future__ import annotations

import json

import pytest

from codport.convert.fx import FxMatcher, convert_effects
from codport.core.errors import FindingLog
from codport.formats.fxpkg import (
    ELEM_DEF_STRIDE,
    FxPackage,
    FxPackageError,
    discover,
)


def write_package(
    root,
    name,
    *,
    elements=None,
    elem_count=None,
    stride=ELEM_DEF_STRIDE,
    blob_size=None,
    version=1,
):
    """Writes a package the way the C++ dumper does."""
    elements = elements if elements is not None else [billboard("fx_material")]
    count = elem_count if elem_count is not None else len(elements)
    directory = root / "fxpkg" / name.replace("/", "@")
    directory.mkdir(parents=True, exist_ok=True)

    size = blob_size if blob_size is not None else count * ELEM_DEF_STRIDE
    (directory / "elems.bin").write_bytes(b"\0" * size)

    manifest = {
        "codportFxPackage": version,
        "asset": "fx",
        "sourceGame": "T5",
        "sourceZone": "mp_area51",
        "name": name,
        "elemDefCountLooping": count,
        "elemDefCountOneShot": 0,
        "elemDefCountEmission": 0,
        "msecLoopingLife": 1000,
        "elems": {"count": count, "file": "elems.bin", "stride": stride},
        "velSamplesFile": "",
        "visSamplesFile": "",
        "trailVertsFile": "",
        "trailIndsFile": "",
        "elements": elements,
    }
    (directory / "effect.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory


def element(index=0, type_name="sprite_billboard", visual_count=1, visuals=None, **kw):
    entry = {
        "index": index,
        "elemType": 0,
        "elemTypeName": type_name,
        "flags": 0,
        "visualCount": visual_count,
        "sortOrder": 0,
        "lightingFrac": 0,
        "velSamples": {"count": 0},
        "visSamples": {"count": 0},
        "visuals": visuals if visuals is not None else {"kind": "none", "names": []},
        "trail": None,
        "effectOnImpact": "",
        "effectOnDeath": "",
        "effectEmitted": "",
        "effectAttached": "",
        "spawnSound": "",
    }
    entry.update(kw)
    return entry


def billboard(material, index=0):
    return element(
        index=index,
        type_name="sprite_billboard",
        visuals={"kind": "material", "names": [material]},
    )


# ---- reading --------------------------------------------------------------


def test_reads_a_package_and_its_references(tmp_path):
    write_package(
        tmp_path,
        "maps/mp_maps/fx_mp_fumes_vent_md_ext",
        elements=[
            billboard("gfx_fxt_smk_light_z20"),
            element(
                index=1,
                type_name="model",
                visuals={"kind": "model", "names": ["fx_decal_burnt_paper"]},
            ),
            element(
                index=2,
                type_name="sound",
                visuals={"kind": "sound", "names": ["amb_spark_fx"]},
            ),
            element(
                index=3,
                type_name="runner",
                visuals={"kind": "effect", "names": ["env/fire/fx_fire_sm_fuel"]},
            ),
        ],
    )
    packages = discover(tmp_path)

    assert set(packages) == {"maps/mp_maps/fx_mp_fumes_vent_md_ext"}
    package = packages["maps/mp_maps/fx_mp_fumes_vent_md_ext"]
    assert package.elem_count == 4
    assert package.materials() == ["gfx_fxt_smk_light_z20"]
    assert package.models() == ["fx_decal_burnt_paper"]
    assert package.sounds() == ["amb_spark_fx"]
    assert package.child_effects() == ["env/fire/fx_fire_sm_fuel"]
    assert package.is_looping


def test_decal_element_contributes_both_mark_materials(tmp_path):
    write_package(
        tmp_path,
        "fx/decal",
        elements=[
            element(
                type_name="decal",
                visual_count=1,
                visuals={"kind": "mark", "marks": [["mark_a", "mark_b"]]},
            )
        ],
    )
    package = discover(tmp_path)["fx/decal"]
    assert package.materials() == ["mark_a", "mark_b"]


def test_reference_marker_is_stripped_from_names(tmp_path):
    """
    An asset the source zone only referenced is named ",foo" in the dump.

    Left in place it would be looked up as an asset literally called ",foo",
    which never resolves.
    """
    write_package(tmp_path, "fx/ref", elements=[billboard(",gfx_fxt_smk_light_z20")])
    package = discover(tmp_path)["fx/ref"]
    assert package.materials() == ["gfx_fxt_smk_light_z20"]


def test_rejects_a_blob_that_disagrees_with_the_manifest(tmp_path):
    """A short blob would be read past the end by the linker."""
    directory = write_package(tmp_path, "fx/short", elem_count=4, blob_size=100)
    with pytest.raises(FxPackageError, match="element blob"):
        FxPackage.read(directory)
    # discover() skips it rather than losing the rest of the map's effects.
    assert discover(tmp_path) == {}


def test_rejects_a_foreign_element_stride(tmp_path):
    """
    A different stride means the writer disagreed about FxElemDef's layout.

    Loading it anyway would shear every field of every emitter.
    """
    directory = write_package(tmp_path, "fx/stride", stride=296)
    with pytest.raises(FxPackageError, match="stride"):
        FxPackage.read(directory)


def test_rejects_an_unknown_package_version(tmp_path):
    directory = write_package(tmp_path, "fx/version", version=99)
    with pytest.raises(FxPackageError, match="version"):
        FxPackage.read(directory)


def test_element_claiming_visuals_with_no_material_is_flagged(tmp_path):
    write_package(
        tmp_path,
        "fx/blank",
        elements=[
            element(
                type_name="sprite_billboard",
                visual_count=2,
                visuals={"kind": "material", "names": []},
            )
        ],
    )
    package = discover(tmp_path)["fx/blank"]
    assert package.elements[0].draws_without_material


def test_zero_visual_count_is_not_an_error(tmp_path):
    """
    visualCount == 0 occurs in stock content -- mp_area51's own
    fx_mp_area51_sparks has it on element 0 -- so it must not be "fixed".
    """
    write_package(
        tmp_path,
        "fx/novisuals",
        elements=[
            element(
                type_name="sprite_billboard",
                visual_count=0,
                visuals={"kind": "material", "names": [""]},
            )
        ],
    )
    package = discover(tmp_path)["fx/novisuals"]
    assert not package.elements[0].draws_without_material


def test_a_directory_with_no_packages_reads_as_empty(tmp_path):
    assert discover(tmp_path) == {}


# ---- conversion -----------------------------------------------------------


class _Db:
    def __init__(self, stock):
        self.stock_fx = set(stock)


class _Context:
    def __init__(self, stock=()):
        self.bo2db = _Db(stock)


def test_an_effect_with_a_package_is_ported_not_substituted(tmp_path):
    """
    The whole point: a real port beats any stand-in, and keeps its own path so
    the map's loadfx calls do not need rewriting.
    """
    write_package(tmp_path, "maps/mp_maps/fx_mp_fumes_vent_md_ext")
    packages = discover(tmp_path)

    summary = convert_effects(
        {"maps/mp_maps/fx_mp_fumes_vent_md_ext"},
        # A tempting but wrong stand-in is available.
        _Context(stock=["env/smoke/fx_smoke_generic"]),
        FindingLog(),
        packages,
    )

    assert set(summary.ported) == {"maps/mp_maps/fx_mp_fumes_vent_md_ext"}
    assert summary.substitutions == {}
    assert summary.rewrites == {}, "a ported effect keeps its own path"
    assert summary.confidence() == pytest.approx(1.0)


def test_an_effect_without_a_package_still_falls_back_to_substitution(tmp_path):
    summary = convert_effects(
        {"impacts/fx_flesh_hit_splat"},
        _Context(stock=["impacts/fx_flesh_hit_splat"]),
        FindingLog(),
        {},
    )
    assert summary.ported == {}
    assert summary.rewrites == {"impacts/fx_flesh_hit_splat": "impacts/fx_flesh_hit_splat"}
    assert summary.substitutions["impacts/fx_flesh_hit_splat"].exact


def test_ported_and_substituted_effects_coexist(tmp_path):
    write_package(tmp_path, "maps/mp_maps/fx_mp_area51_morgue_mist")
    packages = discover(tmp_path)

    summary = convert_effects(
        {"maps/mp_maps/fx_mp_area51_morgue_mist", "impacts/fx_flesh_hit_splat"},
        _Context(stock=["impacts/fx_flesh_hit_splat"]),
        FindingLog(),
        packages,
    )

    assert set(summary.ported) == {"maps/mp_maps/fx_mp_area51_morgue_mist"}
    assert set(summary.substitutions) == {"impacts/fx_flesh_hit_splat"}
    assert summary.total_count == 2
    assert summary.resolved_count == 2
    assert summary.zone_entries() == ["maps/mp_maps/fx_mp_area51_morgue_mist"]


def test_an_empty_package_is_not_treated_as_a_port(tmp_path):
    """An effect with no elements would build an asset that does nothing."""
    write_package(tmp_path, "fx/empty", elements=[], elem_count=0)
    packages = discover(tmp_path)
    summary = convert_effects({"fx/empty"}, _Context(stock=["env/x"]), FindingLog(), packages)
    assert summary.ported == {}


def test_porting_reports_itself_as_a_port(tmp_path):
    write_package(tmp_path, "fx/ported")
    findings = FindingLog()
    convert_effects({"fx/ported"}, _Context(), findings, discover(tmp_path))
    codes = {f.code for f in findings}
    assert "FX_PORTED" in codes


def test_substitution_never_picks_something_far_off():
    """A wrong effect reads as deliberate and is worse than a missing one."""
    matcher = FxMatcher({"weapon/muzzle/fx_muzzleflash_pistol"})
    assert not matcher.match("maps/mp_maps/fx_mp_area51_morgue_mist").resolved


# ---------------------------------------------------------------------------
# effects that draw a model nothing provides
# ---------------------------------------------------------------------------

class TestFxModelReferences:
    """
    An effect whose model visual resolves nowhere must not be ported.

    Black Ops II resolves the name to an `XModel*` without checking, so a
    dangling one becomes a null that the renderer dereferences during culling
    -- `XModel::radius` at offset 0xA8 -- the first time the effect is in view.
    mp_area51 had fourteen such elements across `fx_decal_burnt_paper2` and
    `fx_decal_burnt_paper3`, which is a crash rather than a missing decal.
    """

    @staticmethod
    def _package(models):
        from types import SimpleNamespace
        return SimpleNamespace(elem_count=3, models=lambda: list(models))

    def test_an_effect_with_a_resolvable_model_is_ported(self):
        from codport.convert.fx import _unresolvable_models
        pkg = self._package(["p_glo_crate_01"])
        assert _unresolvable_models(pkg, {"p_glo_crate_01"}) == set()

    def test_a_dangling_model_is_reported(self):
        from codport.convert.fx import _unresolvable_models
        pkg = self._package(["fx_decal_burnt_paper2", "p_glo_crate_01"])
        assert _unresolvable_models(pkg, {"p_glo_crate_01"}) == {
            "fx_decal_burnt_paper2"
        }

    def test_nothing_is_rejected_when_nothing_is_known(self):
        # With no model set and no database, rejecting every effect would gut
        # the map on no evidence at all.
        from codport.convert.fx import _unresolvable_models
        pkg = self._package(["anything_at_all"])
        assert _unresolvable_models(pkg, None) == set()

    def test_an_effect_with_no_models_is_fine(self):
        from codport.convert.fx import _unresolvable_models
        assert _unresolvable_models(self._package([]), {"x"}) == set()

    def test_the_resolvable_set_unions_converted_and_stock(self):
        from types import SimpleNamespace
        from codport.convert.fx import _resolvable_models
        context = SimpleNamespace(
            scratch={"model_converter": SimpleNamespace(converted={"ours": 1})},
            bo2db=SimpleNamespace(linkable_models={"tag_origin"}),
        )
        assert _resolvable_models(context) == {"ours", "tag_origin"}

    def test_no_sources_means_unknown_not_empty(self):
        from types import SimpleNamespace
        from codport.convert.fx import _resolvable_models
        context = SimpleNamespace(scratch={}, bo2db=None)
        assert _resolvable_models(context) is None
