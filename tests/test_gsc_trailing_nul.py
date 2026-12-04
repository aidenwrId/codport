from codport.gsc.parser import parse

def test_extracted_script_trailing_nul_preserves_function():
    result = parse('main() { return 1; }\n\x00\n')
    assert not result.diagnostics
    assert "main" in result.script.render()

def test_embedded_nul_still_reports_corruption():
    assert parse('main() {\x00 return 1; }').diagnostics
