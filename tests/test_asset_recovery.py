import copy
import json
import struct
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from codport.formats.soundbank import read_bank, extract_bank
from codport.formats.packages import inspect_ipak
from codport.formats.worldmesh import validate_world_mesh
from codport.bo2.native_world import WorldGltfBuilder
from codport.codir.asset import CodirPackage
from codport.codir.sound import CodirSoundAlias
from codport.plugins.audio import audio_path, ingest_audio
from codport.convert.audio import build_original_audio
from codport.core.errors import FindingLog
from codport.bo2.zone_writer import ZoneFile


def bank_fixture(path):
    data = bytearray(2120)
    struct.pack_into('<4s6I', data, 0, b'2UX#', 14, 20, 16, 0, 1, 0)
    struct.pack_into('<3q', data, 32, len(data), 2080, 2100)
    struct.pack_into('<4I4B', data, 2080, 123, 8, 2048, 4, 6, 1, 0, 0)
    data[2048:2056] = b'\x01\0'*4
    path.write_bytes(data)
    return data


def test_bank_extract_preserves_pcm_and_metadata(tmp_path):
    source = tmp_path/'input.sabl'
    bank_fixture(source)
    result = extract_bank(source, tmp_path/'out')
    assert result['extracted_count'] == 1
    with wave.open(str(tmp_path/'out'/result['entries'][0]['output'])) as f:
        assert f.getframerate() == 48000
        assert f.readframes(4) == b'\x01\0'*4
    assert result['alias_names_resolved'] is False
    with pytest.raises(ValueError):
        extract_bank(source, tmp_path/'out')


@pytest.mark.parametrize('offset,value', [(4, 99), (8, 999), (12, 0), (20, 0xffffffff), (2088, 3000)])
def test_bank_rejects_malformed_tables(tmp_path, offset, value):
    source = tmp_path/'bad.sabs'
    data = bank_fixture(source)
    struct.pack_into('<I', data, offset, value)
    source.write_bytes(data)
    with pytest.raises(ValueError):
        read_bank(source)


@pytest.mark.parametrize('name', ['../escape.wav', '/abs.wav', 'C:/x.wav', 'raw/../../x.wav'])
def test_audio_paths_cannot_escape(tmp_path, name):
    with pytest.raises(ValueError):
        audio_path(tmp_path, name)


def mesh_fixture():
    return {'version': 1, 'coordinates': 'cod_z_up', 'surfaces': [
        {'material': 'wall', 'positions': [[0,0,0], [2,0,0], [0,0,3]],
         'normals': [[0,-1,0]]*3, 'uvs': [[0,0],[1,0],[0,1]], 'indices': [0,1,2]},
        {'material': 'floor', 'positions': [[0,0,0], [2,0,0], [0,2,0]],
         'normals': [[0,0,1]]*3, 'uvs': [[0,0],[1,0],[0,1]], 'indices': [0,1,2]}]}


def test_imported_world_has_original_materials_and_no_generated_floor():
    b = WorldGltfBuilder('test', 'fallback')
    b.add_source_world(mesh_fixture())
    doc = b.build()
    nodes = [n for n in doc['nodes'] if 'mesh' in n]
    assert len(nodes) == 2
    assert {doc['materials'][doc['meshes'][n['mesh']]['primitives'][0]['material']]['name'] for n in nodes} == {'wall','floor'}
    assert b.stats['floor_plates'] == 0
    assert b.stats['source_triangles'] == 2
    assert len(doc['scenes'][0]['nodes']) == len(doc['nodes'])


@pytest.mark.parametrize('field,value', [('indices', [0,1,3]), ('indices', [0,0,0]),
                                       ('positions', [[float('nan'),0,0]]*3), ('uvs', []), ('flags','guessed_flag')])
def test_world_rejects_corrupt_input(field, value):
    data = mesh_fixture()
    data['surfaces'][0][field] = value
    with pytest.raises(ValueError):
        validate_world_mesh(data)


def test_world_materials_are_graph_dependencies():
    package = CodirPackage()
    package.world.extras['world_mesh'] = mesh_fixture()
    graph = package.build_graph()
    assert any('wall' in str(x) for x in graph.missing())


def test_ipak_bounds(tmp_path):
    path = tmp_path/'test.ipak'
    data = bytearray(84)
    struct.pack_into('<4s3I', data, 0, b'KAPI', 0x50000, 84, 2)
    struct.pack_into('<4I', data, 16, 1, 48, 16, 1)
    struct.pack_into('<4I', data, 32, 2, 64, 20, 1)
    struct.pack_into('<4I', data, 48, 1, 2, 0, 20)
    path.write_bytes(data)
    assert inspect_ipak(path)['image_entries'] == 1
    struct.pack_into('<I', data, 60, 21)
    path.write_bytes(data)
    with pytest.raises(ValueError):
        inspect_ipak(path)


def test_original_audio_does_not_guess_foreign_alias_compatibility(tmp_path):
    package = CodirPackage()
    package.sounds['source'] = CodirSoundAlias(name='source', source_game='t5')
    context = SimpleNamespace(workspace=SimpleNamespace(zone_raw=tmp_path),
                              config=SimpleNamespace(source_map='test'), scratch={})
    assert build_original_audio(package, context, ZoneFile(), FindingLog()) == set()
