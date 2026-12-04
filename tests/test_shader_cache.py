import pytest

from codport.shaders import d3d

pytestmark = pytest.mark.skipif(not d3d.available(), reason="d3dcompiler_47.dll is Windows-only")

SOURCE = "float4 main(float4 p : POSITION) : SV_Position { return p * 2.0; }"


def test_a_repeated_compile_is_served_from_the_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(d3d, "_cache_dir", lambda: tmp_path)
    d3d._MEMO.clear()
    first = d3d.compile_hlsl(SOURCE, "main", "vs_4_0", name="cache_test.hlsl")
    assert first[:4] == b"DXBC" and list(tmp_path.rglob("*.cso"))

    calls = []
    monkeypatch.setattr(d3d, "_compile_hlsl", lambda *a: calls.append(a) or b"")
    assert d3d.compile_hlsl(SOURCE, "main", "vs_4_0", name="cache_test.hlsl") == first
    d3d._MEMO.clear()   # the disk copy serves a new run
    assert d3d.compile_hlsl(SOURCE, "main", "vs_4_0", name="cache_test.hlsl") == first
    assert not calls


def test_a_failed_compile_is_not_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(d3d, "_cache_dir", lambda: tmp_path)
    with pytest.raises(d3d.ShaderCompileError):
        d3d.compile_hlsl("not hlsl", "main", "vs_4_0", name="broken.hlsl")
    assert not list(tmp_path.rglob("*.cso"))
