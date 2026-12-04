import json
from types import SimpleNamespace

import pytest

from codport.bo2.native_world import NativeWorldResult
from codport.core.errors import FindingLog
from codport.report.fidelity import build_fidelity, render_fidelity


@pytest.mark.parametrize("linked", [False, True])
@pytest.mark.parametrize("prepared", [False, True])
def test_link_and_world_preparation_never_prove_playability(linked, prepared):
    context = SimpleNamespace(
        package=None, bo2db=None,
        scratch={"native_world": NativeWorldResult(
            ok=prepared, stats={"floor_plates": 12})},
    )
    result = SimpleNamespace(findings=FindingLog(), link=SimpleNamespace(ok=linked))
    report = build_fidelity(context, result)
    assert report["build_complete"] is linked
    assert report["complete"] is linked  # legacy API remains compatible
    assert report["port_complete"] is False
    evidence = report["verification"]
    assert evidence["world_input_prepared"] is prepared
    assert evidence["playable"] is None
    assert evidence["world_assets_structurally_validated"] is None
    assert evidence["source_world_surfaces_recovered"] is None
    assert evidence["highest_observed_stage"] == (
        "linked" if linked else "world_input_prepared" if prepared
        else "analysis_or_conversion")
    assert "unverified" in render_fidelity(report)
    assert not any("No public Black Ops II world compiler exists" in c
                   for c in report["caveats"])


def test_the_report_does_not_record_its_own_stage_as_failed(tmp_path):
    """
    `pipeline.json` is a snapshot of the run, and writing it is part of the run.

    Serialising before marking the stage done left every report ever written
    claiming `Report ok=false`, which reads as a build failure on a build that
    succeeded -- the report accusing itself.
    """
    from codport.convert.pipeline import Pipeline
    from codport.core.workspace import Workspace

    workspace = Workspace.create(tmp_path / "proj")
    Pipeline(workspace).finish()

    written = json.loads((workspace.reports / "pipeline.json").read_text("utf-8"))
    stages = {s["name"]: s["ok"] for s in written["stages"]}
    assert stages["Report"] is True
