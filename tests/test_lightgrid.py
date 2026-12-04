"""
Carrying the source map's baked light grid.

The lightmap lights world surfaces; the grid lights everything standing on them
— props, players, dropped weapons. A port with a real lightmap and a fabricated
grid therefore looks like correct architecture containing props that do not
belong to the scene, because every one of them is lit by the same flat value
wherever it stands.
"""

from __future__ import annotations

import json
import struct

import pytest

from codport.bo2.lightgrid import (FLAG_COLORS, FLAG_DC_ONLY,
                                   MAX_SAMPLES, OUT_ENTRY, OUT_ROWSTART,
                                   ROW_HEADER, ROW_OFFSET_UNIT, ROW_START_NONE,
                                   SOURCE_SAMPLE_DIRECTIONS,
                                   SOURCE_SAMPLE_STRIDE, HEADER,
                                   T6_COLOR_SAMPLE_SIZE, VERSION, VERSION_COLORS,
                                   collect_light_grid, decode_coeff,
                                   decode_t5_colors, encode_coeff,
                                   encode_t6_colors, read_light_grid,
                                   write_light_grid)
from codport.formats.worldpkg import WorldPackage


def source_sample(r, g, b):
    """One T5 grid sample: 56 directions, each the same three bytes."""
    return bytes([r, g, b] * SOURCE_SAMPLE_DIRECTIONS)


def pack_t5(y, u, w):
    """One Black Ops grid colour: 12-bit sqrt-luminance, two 6-bit chroma shares."""
    packed = (y << 12) | (u << 6) | w
    return bytes([packed & 0xFF, (packed >> 8) & 0xFF, packed >> 16])


def t6_decode(block):
    """t6zm.exe 0x755810: each colour byte is (b / 255)^2 * 32."""
    return [(block[i] / 255.0) ** 2 * 32.0 for i in range(len(block))]


#: One row record: no columns, no entries. The reader checks that every row start
#: addresses a whole `GfxLightGridRow`, so a fixture needs a real one.
EMPTY_ROW = ROW_HEADER.pack(0, 0, 0, 0, 0)


def write_package(tmp_path, samples, entries, *, row_starts=None,
                  raw_rows=EMPTY_ROW, mins=(0, 0, 0), maxs=(2, 0, 0),
                  row_axis=0, col_axis=1, stride=SOURCE_SAMPLE_STRIDE):
    """A world package holding just enough to exercise the grid reader."""
    directory = tmp_path / "worldpkg" / "maps@mp@test.d3dbsp"
    directory.mkdir(parents=True, exist_ok=True)

    (directory / "gfx_lightgrid_colors.bin").write_bytes(b"".join(samples))
    (directory / "gfx_lightgrid_entries.bin").write_bytes(
        b"".join(OUT_ENTRY.pack(*e) for e in entries)
    )
    (directory / "gfx_lightgrid_rawrows.bin").write_bytes(raw_rows)
    if row_starts is None:
        row_starts = [0] * (maxs[row_axis] - mins[row_axis] + 1)
    (directory / "gfx_lightgrid_rows.bin").write_bytes(
        b"".join(OUT_ROWSTART.pack(v) for v in row_starts)
    )

    (directory / "gfxworld.json").write_text(json.dumps({
        "codportWorldPackage": 1,
        "asset": "gfxworld",
        "sourceGame": "T5",
        "name": "maps/mp/test.d3dbsp",
        "materials": [],
        "models": [],
        "lightGrid": {
            "mins": list(mins),
            "maxs": list(maxs),
            "rowAxis": row_axis,
            "colAxis": col_axis,
            "sunPrimaryLightIndex": 1,
            "colorCount": len(samples),
            "colorStride": stride,
            "colorFile": "gfx_lightgrid_colors.bin",
            "entryCount": len(entries),
            "entryStride": 4,
            "entryFile": "gfx_lightgrid_entries.bin",
            "rawRowDataSize": len(raw_rows),
            "rawRowFile": "gfx_lightgrid_rawrows.bin",
            "rowCount": len(row_starts),
            "rowFile": "gfx_lightgrid_rows.bin",
            "hasLightRegions": True,
        },
    }))
    return WorldPackage.load(directory)


# ---- layout ---------------------------------------------------------------


def test_header_is_64_bytes():
    """Mirrored by the C++ reader; a drift here misreads every field after it."""
    assert HEADER.size == 64
    assert OUT_ENTRY.size == 4
    assert OUT_ROWSTART.size == 2


def test_coefficients_use_t6s_own_encoding():
    """t6zm.exe 0x755740 reads (u16 / 65535) * 32 - 16; mirrors encodeLightGridCoeff."""
    assert encode_coeff(0.0) == 32768
    for value in (0.25, 1.0, -1.0, 7.5):
        assert decode_coeff(encode_coeff(value)) == pytest.approx(value, abs=32 / 65535)


def test_coefficients_clamp_rather_than_wrap():
    """A wrapped coefficient turns a bright sample into a black one."""
    assert encode_coeff(1e6) == 0xFFFF
    assert encode_coeff(-1e6) == 0


# ---- the colour encodings -------------------------------------------------


def test_black_ops_colours_are_packed_luminance_and_chroma():
    """
    OpenBLOPS R_DecodeLightGridColors: one 24-bit value per colour, not three channels.
    Luminance is stored as its square root over a 31.875 range, and the two chroma shares
    are what red and blue contribute to Y = R/4 + G/2 + B/4.
    """
    (r, g, b), = decode_t5_colors(pack_t5(4095, 20, 10))
    y = 31.875
    assert r == pytest.approx(20 / 63 * y / 0.25)
    assert b == pytest.approx(10 / 63 * y / 0.25)
    assert 0.25 * r + 0.5 * g + 0.25 * b == pytest.approx(y)

    # Half the stored value is a quarter of the luminance.
    (r, g, b), = decode_t5_colors(pack_t5(2048, 16, 16))
    assert 0.25 * r + 0.5 * g + 0.25 * b == pytest.approx((2048 / 4095) ** 2 * y)

    # The low byte comes first.
    assert decode_t5_colors(bytes([0, 0, 0])) == [(0.0, 0.0, 0.0)]


def test_t6_colour_bytes_round_trip_within_quantisation():
    """What T6 decodes is what Black Ops lit with, to 8-bit precision in sqrt space."""
    colors = [(0.0, 0.5, 31.0), (2.0, 2.0, 2.0), (40.0, -1.0, 0.01)]
    back = t6_decode(encode_t6_colors(colors))
    assert back[0:3] == pytest.approx([0.0, 0.5, 31.0], rel=0.01, abs=0.01)
    assert back[3:6] == pytest.approx([2.0, 2.0, 2.0], rel=0.01)
    # Past T6's ceiling it clamps as T6's cube fill does; negative green (saturated
    # red/blue) clamps at zero as Black Ops' own fill does.
    assert back[6] == pytest.approx(32.0) and back[7] == 0.0


# ---- conversion -----------------------------------------------------------


def test_every_sample_carries_all_56_colours_exactly(tmp_path):
    """The Black Ops grid is re-encoded per slot, not fitted: T6 reads back what BO1 lit with."""
    block = b"".join(pack_t5(400 + 60 * i, (i * 7) % 64, (i * 3) % 32) for i in range(SOURCE_SAMPLE_DIRECTIONS))
    pkg = write_package(tmp_path, [block], [(0, 0, 0)])
    grid = collect_light_grid(pkg)
    assert grid.flags & FLAG_COLORS and not grid.flags & FLAG_DC_ONLY
    colors = grid.samples[0].colors
    assert len(colors) == T6_COLOR_SAMPLE_SIZE
    expected = [max(0.0, min(32.0, c)) for rgb in decode_t5_colors(block) for c in rgb]
    got = t6_decode(colors)
    for want, have in zip(expected, got):
        # One 8-bit step in sqrt space at this level.
        assert have == pytest.approx(want, abs=2 * (want * 32) ** 0.5 / 255 + 1e-3)
    assert any("directional" in n for n in grid.notes)


def test_dc_term_is_the_mean_of_the_decoded_directions(tmp_path):
    """The version 1 fallback: band 0 is the sphere's mean radiance, in T6's encoding."""
    block = pack_t5(1200, 16, 16) * SOURCE_SAMPLE_DIRECTIONS
    pkg = write_package(tmp_path, [block], [(0, 0, 0)])
    grid = collect_light_grid(pkg)
    decoded = decode_t5_colors(block)
    for channel in range(3):
        mean = sum(c[channel] for c in decoded) / len(decoded)
        assert decode_coeff(grid.samples[0].dc[channel]) == pytest.approx(mean, abs=32 / 65535)


def test_source_bytes_are_treated_as_unsigned(tmp_path):
    """A high byte is high luminance; read as signed, a bright sample would come out negative."""
    pkg = write_package(tmp_path, [source_sample(200, 200, 200)], [(0, 0, 0)])
    grid = collect_light_grid(pkg)
    assert grid.samples[0].dc[0] > encode_coeff(0.0)


def test_spatial_variation_survives(tmp_path):
    """The property the fabricated grid lacks entirely."""
    pkg = write_package(
        tmp_path,
        [source_sample(10, 10, 10), source_sample(200, 200, 200)],
        [(0, 0, 0), (1, 0, 0)],
    )
    grid = collect_light_grid(pkg)
    assert grid.samples[0].colors != grid.samples[1].colors
    assert grid.samples[0].dc != grid.samples[1].dc


def test_index_and_entries_are_carried_verbatim(tmp_path):
    """
    rowDataStart, rawRowData and GfxLightGridEntry are declared identically in
    T5 and T6, so they are copied rather than rebuilt -- as long as the primary
    light an entry names exists in the port.
    """
    # Three whole row records, at dword offsets 0, 3 and 6.
    raw = b"".join(ROW_HEADER.pack(i, 1, 0, 1, i) for i in range(3))
    pkg = write_package(
        tmp_path, [source_sample(5, 5, 5)], [(0, 3, 7)],
        raw_rows=raw, row_starts=[0, 3, 6],
    )
    grid = collect_light_grid(pkg, primary_light_count=4)
    assert grid.raw_row_data == raw
    assert grid.row_data_start == [0, 3, 6]
    assert grid.remapped_empty_rows == 0
    assert grid.entries[0].primary_light_index == 3
    assert grid.entries[0].visibility == 7
    assert grid.remapped_primary_lights == 0


def test_entries_naming_a_light_the_port_does_not_ship_are_remapped(tmp_path):
    """
    Regression: the renderer crash at 0x00786216. mp_area51's grid names Black
    Ops' own primary lights 2..26 in 2,697 entries while the port ships two (the
    empty slot and the sun). Drawing a model lit from such a cell looks the light
    up by this index and dereferences its null `def`.
    """
    pkg = write_package(
        tmp_path, [source_sample(5, 5, 5)],
        [(0, 0, 1), (0, 1, 2), (0, 3, 3), (0, 26, 4), (0, 255, 5)],
        maxs=(4, 0, 0),
    )
    grid = collect_light_grid(pkg)
    lights = [e.primary_light_index for e in grid.entries]
    assert lights == [0, 1, 0, 0, 255], "only indices the port ships, or 255 (none), may remain"
    assert [e.visibility for e in grid.entries] == [1, 2, 3, 4, 5], "nothing else about an entry changes"
    assert grid.remapped_primary_lights == 2
    assert any("primary light" in n for n in grid.notes)


def test_remapped_grid_round_trips_through_the_side_car(tmp_path):
    """What the compiler reads is the remapped grid, not the source's."""
    pkg = write_package(tmp_path, [source_sample(9, 9, 9)], [(0, 7, 0), (0, 1, 0)], maxs=(1, 0, 0))
    grid = collect_light_grid(pkg)
    path = write_light_grid(grid, tmp_path / "map_lightgrid.bin")
    back = read_light_grid(path)
    assert [e.primary_light_index for e in back.entries] == [0, 1]


# ---- refusals -------------------------------------------------------------


def test_entry_pointing_past_the_samples_is_refused(tmp_path):
    """Such an entry would read memory belonging to something else."""
    pkg = write_package(tmp_path, [source_sample(5, 5, 5)], [(0, 0, 0), (9, 0, 0)])
    grid = collect_light_grid(pkg)
    assert not grid.usable
    assert any("index a sample that does not exist" in n for n in grid.notes)


def test_row_table_disagreeing_with_the_bounds_is_refused(tmp_path):
    """The engine derives the table's length from the bounds."""
    pkg = write_package(
        tmp_path, [source_sample(5, 5, 5)], [(0, 0, 0)],
        mins=(0, 0, 0), maxs=(5, 0, 0), row_starts=[0, 0],
    )
    grid = collect_light_grid(pkg)
    assert not grid.usable
    assert any("row table" in n for n in grid.notes)


def test_unexpected_sample_stride_is_refused(tmp_path):
    """A different stride means a layout this converter does not understand."""
    pkg = write_package(
        tmp_path, [b"\x00" * 96], [(0, 0, 0)], stride=96,
    )
    grid = collect_light_grid(pkg)
    assert not grid.usable
    assert any("not a layout" in n for n in grid.notes)


def test_a_short_colour_blob_is_refused(tmp_path):
    pkg = write_package(tmp_path, [source_sample(1, 1, 1)], [(0, 0, 0)])
    (pkg.directory / "gfx_lightgrid_colors.bin").write_bytes(b"\x00" * 10)
    grid = collect_light_grid(pkg)
    assert not grid.usable
    assert any("expected" in n for n in grid.notes)


def test_a_world_with_no_grid_is_not_an_error(tmp_path):
    directory = tmp_path / "worldpkg" / "maps@mp@bare.d3dbsp"
    directory.mkdir(parents=True)
    (directory / "gfxworld.json").write_text(json.dumps({
        "codportWorldPackage": 1, "asset": "gfxworld", "sourceGame": "T5",
        "name": "maps/mp/bare.d3dbsp", "materials": [], "models": [],
    }))
    grid = collect_light_grid(WorldPackage.load(directory))
    assert not grid.usable
    assert grid.notes == []


# ---- the side-car ---------------------------------------------------------


def test_side_car_round_trips(tmp_path):
    pkg = write_package(
        tmp_path,
        [source_sample(10, 20, 30), source_sample(200, 100, 50)],
        [(0, 1, 2), (1, 3, 4)],
        raw_rows=bytes(range(48)), row_starts=[0, 1, 2],
    )
    grid = collect_light_grid(pkg)
    path = write_light_grid(grid, tmp_path / "map_lightgrid.bin")
    assert path is not None

    back = read_light_grid(path)
    assert back.mins == grid.mins and back.maxs == grid.maxs
    assert back.row_axis == grid.row_axis and back.col_axis == grid.col_axis
    assert back.row_data_start == grid.row_data_start
    assert back.raw_row_data == grid.raw_row_data
    # The colours go out as Black Ops II's coefficients (version 3), which light the model SH too.
    from codport.bo2.lightgrid import FLAG_COEFFS, VERSION_COEFFS, fit_t6_coeffs

    assert back.flags == (grid.flags & ~FLAG_COLORS) | FLAG_COEFFS
    assert [ (e.colors_index, e.primary_light_index, e.visibility) for e in back.entries ] == \
           [ (e.colors_index, e.primary_light_index, e.visibility) for e in grid.entries ]
    assert [s.coeffs for s in back.samples] == [fit_t6_coeffs(s.colors) for s in grid.samples]
    assert struct.unpack_from("<I", path.read_bytes(), 4)[0] == VERSION_COEFFS


def test_a_grid_without_colours_still_writes_version_1(tmp_path):
    """The DC-only side-car stays readable by the compiler for a grid with no colours."""
    pkg = write_package(tmp_path, [source_sample(10, 20, 30)], [(0, 0, 0)])
    grid = collect_light_grid(pkg)
    for sample in grid.samples:
        sample.colors = None
    grid.flags = FLAG_DC_ONLY
    path = write_light_grid(grid, tmp_path / "map_lightgrid.bin")
    assert struct.unpack_from("<I", path.read_bytes(), 4)[0] == VERSION
    back = read_light_grid(path)
    assert [s.dc for s in back.samples] == [s.dc for s in grid.samples]
    assert all(s.colors is None for s in back.samples)


def test_an_unusable_grid_writes_nothing(tmp_path):
    """
    Shipping half a grid is worse than shipping none: samples with no entries
    cannot be located, and entries with no samples index nothing.
    """
    from codport.bo2.lightgrid import LightGrid
    assert write_light_grid(LightGrid(), tmp_path / "map_lightgrid.bin") is None
    assert not (tmp_path / "map_lightgrid.bin").exists()


def test_reader_rejects_a_foreign_file(tmp_path):
    path = tmp_path / "map_lightgrid.bin"
    path.write_bytes(b"XXXX" + b"\x00" * 60)
    with pytest.raises(ValueError, match="not a light grid"):
        read_light_grid(path)


def test_reader_rejects_a_future_version(tmp_path):
    path = tmp_path / "map_lightgrid.bin"
    path.write_bytes(b"CPLG" + struct.pack("<I", 99) + b"\x00" * 56)
    with pytest.raises(ValueError, match="version"):
        read_light_grid(path)


def test_a_column_axis_of_zero_is_not_read_as_one(tmp_path):
    """
    Regression, measured in game 2026-09-17.

    The grid is walked along `rowAxis` and `colAxis`. Reading them with
    `int(section.get("colAxis") or 1)` turned a real 0 into 1, because 0 is falsy. Black Ops'
    zombie_coast has `rowAxis 1, colAxis 0`, so the port named axis 1 twice and every grid
    lookup asked the wrong question: the baked world still looked right, and everything lit
    from the grid -- zombies, players, dropped weapons, the mystery box -- rendered black. No
    stock Black Ops II map names one axis twice (mp_nuketown_2020 1/0, mp_dockside 0/1,
    mp_raid 1/0).
    """
    pkg = write_package(
        tmp_path, [source_sample(80, 80, 80)], [(0, 0, 0)],
        mins=(0, 0, 0), maxs=(0, 2, 0), row_axis=1, col_axis=0,
    )
    grid = collect_light_grid(pkg)
    assert (grid.row_axis, grid.col_axis) == (1, 0)
    assert grid.row_axis != grid.col_axis

    # And it survives the side-car the world compiler reads.
    path = write_light_grid(grid, tmp_path / "map_lightgrid.bin")
    assert read_light_grid(path).col_axis == 0


def test_a_sun_light_index_of_zero_survives_too(tmp_path):
    """The same falsy-zero trap on the other field read the same way."""
    pkg = write_package(tmp_path, [source_sample(80, 80, 80)], [(0, 0, 0)])
    import json as _json
    manifest = pkg.directory / "gfxworld.json"
    data = _json.loads(manifest.read_text())
    data["lightGrid"]["sunPrimaryLightIndex"] = 0
    manifest.write_text(_json.dumps(data))
    grid = collect_light_grid(WorldPackage.load(pkg.directory))
    assert grid.sun_primary_light_index == 0


# ---- rows the source stores nothing for ------------------------------------


def test_absent_rows_stop_pointing_at_black_ops_sentinel(tmp_path):
    """
    Black Ops marks a row it stores nothing for with 0xFFFF; zombie_coast does it
    for 194 of its 443 rows. Neither stock Black Ops II grid uses the value at all
    (zm_nuked's largest row start is 1,125 of 1,131, zm_transit's 11,560 of 11,566),
    so the port does not rely on T6 recognising it: the empty rows are given a real
    record that says "no columns, no entries", which is what the sentinel meant.
    Left alone, a row start of 0xFFFF sends the engine 262,140 bytes into a buffer
    of 14,372.
    """
    raw = ROW_HEADER.pack(0, 1, 0, 1, 0)
    pkg = write_package(
        tmp_path, [source_sample(5, 5, 5)], [(0, 0, 0)],
        raw_rows=raw, row_starts=[0, ROW_START_NONE, ROW_START_NONE],
    )
    grid = collect_light_grid(pkg)

    assert grid.remapped_empty_rows == 2
    assert ROW_START_NONE not in grid.row_data_start
    # Both absent rows share the one appended record, which sits past the source's
    # own row data and describes an empty row.
    appended = grid.row_data_start[1]
    assert grid.row_data_start[2] == appended
    assert appended * ROW_OFFSET_UNIT >= len(raw)
    assert ROW_HEADER.unpack_from(
        grid.raw_row_data, appended * ROW_OFFSET_UNIT
    ) == (0, 0, 0, 0, 0)
    assert any("0xFFFF" in note for note in grid.notes)


def test_a_row_start_past_the_row_data_is_refused(tmp_path):
    """
    A row start that does not address a whole row record means the row data and
    the table disagree, and the engine would read whatever follows as a row
    header. A wrongly indexed grid lights the map from the wrong cells, which is
    worse than the flat grid it would replace.
    """
    pkg = write_package(
        tmp_path, [source_sample(5, 5, 5)], [(0, 0, 0)],
        raw_rows=ROW_HEADER.pack(0, 1, 0, 1, 0), row_starts=[0, 0, 9],
    )
    grid = collect_light_grid(pkg)

    assert not grid.usable
    assert any("row 2" in note for note in grid.notes)
