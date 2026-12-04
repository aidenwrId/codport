

def test_a_truncated_iwi_is_not_ready(tmp_path):
    """v134: images cut short by a stopped build were reused and failed the link."""
    import struct

    from codport.formats.iwi import is_bo2_ready, read_iwi_header

    header = b"IWi" + bytes([27]) + struct.pack("<BBHHHf", 0x0B, 0, 4, 4, 1, 0.0) + bytes(16) + struct.pack("<8I", 72, 0, 0, 0, 0, 0, 0, 0)
    whole = tmp_path / "whole.iwi"
    whole.write_bytes(header + bytes(8))
    cut = tmp_path / "cut.iwi"
    cut.write_bytes(header + bytes(3))
    assert is_bo2_ready(read_iwi_header(whole))[0]
    ok, why = is_bo2_ready(read_iwi_header(cut))
    assert not ok and "truncated" in why
