"""
Tests for detection, the dependency graph, confidence maths, the BO2 backend
and the repair engine.
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from codport.bo2.db import Bo2Database, TechsetProfile
from codport.bo2.schema import (
    SCHEMAS,
    T6_STATE_BITS_ENTRY_COUNT,
    AssetType,
    incompatibility,
    limit,
)
from codport.bo2.techsets import TechsetMatcher
from codport.bo2.zone_writer import ZoneFile, validate_zone_name
from codport.codir.material import (
    BlendMode,
    MaterialSignature,
    Semantic,
    SurfaceClass,
)
from codport.core.confidence import Grade, chain, combine
from codport.core.errors import Category, Finding, FindingLog, Severity
from codport.core.graph import DependencyGraph
from codport.detect.signatures import identify_fastfile

# ---------------------------------------------------------------------------
# detection
# ---------------------------------------------------------------------------


def _fastfile(tmp_path: Path, magic: bytes, version: int, name: str) -> Path:
    path = tmp_path / name
    path.write_bytes(magic + struct.pack("<I", version) + b"\x00" * 64)
    return path


@pytest.mark.parametrize(
    "magic,version,engine",
    [
        (b"IWffu100", 473, "t5"),
        (b"IWff0100", 1, "iw5"),
        (b"TAff0100", 147, "t6"),
        (b"IWff0100", 5, "iw3"),
        (b"IWff0100", 387, "t4"),
    ],
)
def test_fastfile_signatures(tmp_path, magic, version, engine):
    path = _fastfile(tmp_path, magic, version, "zombie_test.ff")
    signature, evidence = identify_fastfile(path)
    assert signature is not None and signature.engine == engine
    assert evidence


def test_unknown_header_is_reported_not_guessed(tmp_path):
    path = _fastfile(tmp_path, b"NOPE0000", 999, "x.ff")
    signature, evidence = identify_fastfile(path)
    assert signature is None
    assert "unrecognised" in evidence


def test_verified_signatures_outrank_published_ones():
    t5, _ = identify_fastfile.__wrapped__ if False else (None, None)
    from codport.detect.signatures import SIGNATURES

    verified = [s for s in SIGNATURES if s.verified]
    unverified = [s for s in SIGNATURES if not s.verified]
    assert verified and unverified
    assert min(s.confidence for s in verified) > max(s.confidence for s in unverified)


# ---------------------------------------------------------------------------
# dependency graph
# ---------------------------------------------------------------------------


def test_graph_tracks_missing_references():
    g = DependencyGraph()
    g.add("material", "wall")
    g.link("material", "wall", "image", "wall_c")

    missing = g.missing()
    assert len(missing) == 1 and missing[0].name == "wall_c"

    g.add("image", "wall_c")
    assert not g.missing()


def test_build_order_puts_dependencies_first():
    g = DependencyGraph()
    g.add("model", "crate")
    g.link("model", "crate", "material", "wood")
    g.link("material", "wood", "image", "wood_c")
    g.add("material", "wood")
    g.add("image", "wood_c")
    g.mark_root("model", "crate")

    order = [str(n.id) for n in g.build_order()]
    assert order.index("image:wood_c") < order.index("material:wood")
    assert order.index("material:wood") < order.index("model:crate")


def test_cycles_are_detected():
    g = DependencyGraph()
    g.add("fx", "a")
    g.add("fx", "b")
    g.link("fx", "a", "fx", "b")
    g.link("fx", "b", "fx", "a")
    assert g.cycles()


def test_closure_only_includes_what_roots_need():
    g = DependencyGraph()
    g.add("model", "used")
    g.add("model", "unused")
    g.link("entities", "mapents", "model", "used")
    g.mark_root("entities", "mapents")

    closure = {str(n) for n in g.closure()}
    assert "model:used" in closure
    assert "model:unused" not in closure


def test_impact_reports_dependents():
    g = DependencyGraph()
    g.link("model", "crate", "material", "wood")
    g.link("model", "box", "material", "wood")
    assert len(g.impact("material", "wood")) == 2


def test_graph_round_trips():
    g = DependencyGraph()
    g.link("model", "m", "material", "mat")
    g.mark_root("model", "m")
    restored = DependencyGraph.from_dict(g.to_dict())
    assert len(restored) == len(g)
    assert [str(n.id) for n in restored.dependencies("model", "m")] == ["material:mat"]


# ---------------------------------------------------------------------------
# confidence
# ---------------------------------------------------------------------------


def test_chain_multiplies():
    assert chain(0.9, 0.9) == pytest.approx(0.81)


def test_combine_is_capped_by_a_heavy_failure():
    """One catastrophic component must not be averaged away."""
    score = combine([(0.0, 5.0), (1.0, 1.0), (1.0, 1.0), (1.0, 1.0)])
    assert score == 0.0


def test_combine_without_floor_is_a_plain_mean():
    score = combine([(0.0, 1.0), (1.0, 1.0)], floor_on_required=False)
    assert score == pytest.approx(0.5)


def test_grades():
    assert Grade.of(1.0) is Grade.EXACT
    assert Grade.of(0.9) is Grade.STRONG
    assert Grade.of(0.0) is Grade.FAILED


# ---------------------------------------------------------------------------
# findings
# ---------------------------------------------------------------------------


def test_blocking_excludes_repaired():
    log = FindingLog()
    finding = log.emit(
        "X", Category.BUILD, Severity.ERROR, "boom", auto_repairable=True
    )
    assert log.blocking()

    from codport.core.errors import RepairOutcome

    finding.record("rule", RepairOutcome.REPAIRED, "fixed")
    assert not log.blocking()
    assert finding.repaired


def test_worst_severity():
    log = FindingLog()
    log.emit("A", Category.BUILD, Severity.NOTE, "n")
    log.emit("B", Category.BUILD, Severity.ERROR, "e")
    assert log.worst is Severity.ERROR


# ---------------------------------------------------------------------------
# BO2 backend
# ---------------------------------------------------------------------------


def test_zone_name_must_be_mod():
    assert validate_zone_name("mod")[0]
    ok, message = validate_zone_name("myzone")
    assert not ok and "black screen" in message.lower()


def test_zone_reference_uses_double_comma():
    zone = ZoneFile()
    zone.add(AssetType.IMAGE, "tex")
    zone.add(AssetType.TECHNIQUE_SET, "ts", reference=True)

    rendered = zone.render()
    assert "image,tex" in rendered
    assert "techniqueset,,ts" in rendered


def test_zone_does_not_duplicate_entries():
    zone = ZoneFile()
    zone.add(AssetType.IMAGE, "tex")
    zone.add(AssetType.IMAGE, "tex")
    assert len(zone.of_type(AssetType.IMAGE)) == 1


def test_material_schema_matches_the_game():
    """Verified against 1395 stock Black Ops II materials."""
    schema = SCHEMAS[AssetType.MATERIAL]
    for key in ("layeredSurfaceTypes", "contents", "surfaceFlags", "stateBitsEntry"):
        assert key in schema.required
    assert T6_STATE_BITS_ENTRY_COUNT == 36


def test_schema_validation_reports_missing_keys():
    problems = SCHEMAS[AssetType.MATERIAL].validate({"_game": "t6"})
    assert any("techniqueSet" in p for p in problems)


def test_known_incompatibilities_are_documented():
    entry = incompatibility("EMBEDDED_SHARED_TECHSET")
    assert entry is not None and entry.silent and entry.remedy

    vertex = limit("max_vertices_per_lod")
    assert vertex is not None and vertex.value == 65535 and vertex.can_work_around


# ---------------------------------------------------------------------------
# techset matcher
# ---------------------------------------------------------------------------


def _database() -> Bo2Database:
    db = Bo2Database(degraded=False)

    lit = TechsetProfile(name="mc_lit_sm_r0c0n0s0_abcdefgh", usage=200)
    lit.semantics.update({"color": 200, "normal": 200, "specular": 200})
    lit.blends["opaque"] = 200
    lit.surfaces["model"] = 200
    lit.camera_regions["lit"] = 200

    effect = TechsetProfile(name="effect_12345678", usage=60)
    effect.semantics.update({"color": 60})
    effect.blends["blend"] = 60
    effect.surfaces["effect"] = 60
    effect.camera_regions["lit"] = 60

    db.techsets = {p.name: p for p in (lit, effect)}
    return db


def _signature(semantics, blend, surface=SurfaceClass.MODEL, textures=None):
    return MaterialSignature(
        semantics=frozenset(semantics),
        blend=blend,
        two_sided=False,
        decal=False,
        camera_region="lit",
        surface_class=surface,
        texture_count=textures if textures is not None else len(semantics),
    )


def test_matcher_picks_the_behavioural_equivalent():
    matcher = TechsetMatcher(_database())
    match = matcher.match(
        _signature(
            [Semantic.COLOR, Semantic.NORMAL, Semantic.SPECULAR], BlendMode.OPAQUE
        )
    )
    assert match.techset == "mc_lit_sm_r0c0n0s0_abcdefgh"
    assert match.reliable


def test_matcher_prefers_transparent_techset_for_transparent_material():
    matcher = TechsetMatcher(_database())
    match = matcher.match(
        _signature([Semantic.COLOR], BlendMode.BLEND, SurfaceClass.EFFECT)
    )
    assert match.techset == "effect_12345678"


def test_matcher_never_claims_certainty():
    matcher = TechsetMatcher(_database())
    match = matcher.match(
        _signature(
            [Semantic.COLOR, Semantic.NORMAL, Semantic.SPECULAR], BlendMode.OPAQUE
        )
    )
    assert match.score < 1.0


def test_unclassifiable_material_scores_as_unreliable():
    matcher = TechsetMatcher(_database())
    match = matcher.match(_signature([], BlendMode.OPAQUE, textures=3))
    assert not match.reliable


def test_matcher_avoids_techsets_with_unfillable_slots():
    """
    A colour-only material must not land on a technique set that samples
    normal and specular, because those slots would read uninitialised data.
    """
    matcher = TechsetMatcher(_database())
    match = matcher.match(_signature([Semantic.COLOR], BlendMode.OPAQUE))
    assert match.techset == "effect_12345678"
    assert not match.missing_semantics


def test_missing_semantics_are_reported_when_unavoidable():
    """When the only candidate needs more than the source has, say so."""
    db = _database()
    del db.techsets["effect_12345678"]

    matcher = TechsetMatcher(db)
    match = matcher.match(_signature([Semantic.COLOR], BlendMode.OPAQUE))

    assert match.techset == "mc_lit_sm_r0c0n0s0_abcdefgh"
    assert Semantic.NORMAL in match.missing_semantics
    assert Semantic.SPECULAR in match.missing_semantics


def test_degraded_database_is_never_reliable():
    matcher = TechsetMatcher(Bo2Database.seed())
    match = matcher.match(
        _signature([Semantic.COLOR, Semantic.NORMAL, Semantic.SPECULAR], BlendMode.OPAQUE)
    )
    assert not match.reliable


def test_stock_image_set_excludes_references():
    """
    An asset every zone merely references is contained by none of them, so it
    cannot be resolved at link time and must not be offered as available.
    """
    from codport.bo2.db import Bo2DatabaseBuilder
    from codport.core.toolchain import Toolchain

    db = Bo2Database(degraded=False)
    builder = Bo2DatabaseBuilder(Toolchain())
    builder._parse_listing(
        db,
        ["image, contained_one", "image, ,referenced_only", "techniqueset, ,ts"],
    )
    assert "contained_one" in db.stock_images
    assert "referenced_only" not in db.stock_images


# ---------------------------------------------------------------------------
# project configuration
# ---------------------------------------------------------------------------


def test_profile_stays_authoritative_across_a_save_load_cycle():
    """
    Persisting the profile's derived converter set froze it into the project,
    so the profile became inert: changing it, or fixing what a profile means,
    had no effect on any project that already existed. That silently shipped a
    multiplayer port with no scripts at all.
    """
    from codport.core.workspace import Profile, ProjectConfig

    config = ProjectConfig(name="x", profile=str(Profile.MULTIPLAYER))
    restored = ProjectConfig.from_dict(config.to_dict())

    assert restored.enabled_converters == []
    assert restored.converters() == config.converters()
    assert "scripts" in restored.converters()


def test_explicit_converter_override_is_preserved():
    from codport.core.workspace import Profile, ProjectConfig

    config = ProjectConfig(name="x", profile=str(Profile.FULL_PORT))
    config.enabled_converters = ["images", "materials"]

    restored = ProjectConfig.from_dict(config.to_dict())
    assert restored.converters() == {"images", "materials"}


def test_multiplayer_profile_includes_scripts():
    """A multiplayer map's own script is its gameplay layer."""
    from codport.core.workspace import PROFILE_CONVERTERS, Profile

    assert "scripts" in PROFILE_CONVERTERS[Profile.MULTIPLAYER]
    assert "scripts" in PROFILE_CONVERTERS[Profile.ZOMBIES]


# ---------------------------------------------------------------------------
# material binary safety
# ---------------------------------------------------------------------------


class _FakeConverted:
    def __init__(self, payload):
        self.payload = payload


class _FakeMatConverter:
    def __init__(self, payload):
        self.converted = {"mc/test": _FakeConverted(payload)}


def _validate_material(payload):
    from codport.core.interfaces import ConversionContext
    from codport.validate.validators import MaterialBinaryValidator

    ctx = ConversionContext(workspace=None, toolchain=None)
    ctx.scratch["material_converter"] = _FakeMatConverter(payload)
    return {f.code for f in MaterialBinaryValidator().validate(ctx)}


def test_all_zero_state_bits_entry_is_fatal():
    """
    This exact payload crashed Black Ops II with E_INVALIDARG on load.
    No stock BO2 material is all zeros; it must never ship again.
    """
    codes = _validate_material({"stateBitsEntry": [0] * 36, "stateBits": [{}]})
    assert "MAT_ALL_ZERO_STATEBITS" in codes


def test_valid_learned_pattern_passes():
    entry = [-1] * 36
    entry[2] = 0
    assert _validate_material({"stateBitsEntry": entry, "stateBits": [{}]}) == set()


def test_out_of_range_state_bits_index_is_fatal():
    entry = [-1] * 36
    entry[2] = 4
    codes = _validate_material({"stateBitsEntry": entry, "stateBits": [{}]})
    assert "MAT_STATEBITS_OUT_OF_RANGE" in codes


def test_wrong_state_bits_entry_length_is_an_error():
    """Black Ops uses 130 entries; Black Ops II uses 36."""
    codes = _validate_material({"stateBitsEntry": [-1] * 130, "stateBits": [{}]})
    assert "MAT_BAD_STATEBITS_LENGTH" in codes


def test_missing_state_bits_is_an_error():
    entry = [-1] * 36
    entry[2] = 0
    assert "MAT_NO_STATEBITS" in _validate_material(
        {"stateBitsEntry": entry, "stateBits": []}
    )


# ---------------------------------------------------------------------------
# choosing the linker
# ---------------------------------------------------------------------------


class _Tool:
    def __init__(self, available):
        self.available = available


class _Toolchain:
    def __init__(self, world_linker=True):
        self.world_linker = _Tool(world_linker)


class _BuildCfg:
    def effective_zone_name(self):
        return "zombie_coast"


class _Workspace:
    def __init__(self, root: Path):
        self.zone_source = root
        self.config = _BuildCfg()


class _Pipeline:
    """Only the two attributes `_needs_world_linker` reads."""

    def __init__(self, root: Path, world_linker=True):
        from codport.convert.pipeline import Pipeline

        self.workspace = _Workspace(root)
        self.toolchain = _Toolchain(world_linker)
        self.result = type("R", (), {"findings": FindingLog()})()
        self._needs_world_linker = Pipeline._needs_world_linker.__get__(self)


def _zone(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "zombie_coast.zone"
    path.write_text(body, encoding="utf-8")
    return path


def test_a_zone_declaring_a_map_needs_the_world_linker(tmp_path):
    """
    The stock Linker builds this zone without error and omits the world.

    It used to be decided from `scratch["native_world"]`, which the conversion
    stage sets -- so `codport build <project>` on an already-converted project
    found nothing there and silently used the stock Linker. The map then failed
    at load with `Couldn't find the bsp for this map`, which reads like a
    missing file and was really a downgraded build.
    """
    _zone(tmp_path, ">game,T6\n>map,ZM\nscript,maps/mp/zombie_coast.gsc\n")
    assert _Pipeline(tmp_path)._needs_world_linker() is True


def test_a_zone_with_no_map_does_not(tmp_path):
    _zone(tmp_path, ">game,T6\nmaterial,mc/lambert1\n")
    assert _Pipeline(tmp_path)._needs_world_linker() is False


def test_a_declared_map_with_no_world_linker_is_fatal(tmp_path):
    """Silently building a worldless 'map' is the failure being prevented."""
    _zone(tmp_path, ">game,T6\n>map,MP\n")
    pipeline = _Pipeline(tmp_path, world_linker=False)

    assert pipeline._needs_world_linker() is False
    assert any(f.code == "BUILD_NO_WORLD_LINKER" for f in pipeline.result.findings)
