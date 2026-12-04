"""Versioned PC-space world mesh interchange with explicit surface validation.

This is an exporter input format, not a decoder for arbitrary compiled BSPs.
Units are COD game units, Z up; world transforms must already be applied.
"""
import json
import math
from pathlib import Path


def validate_world_mesh(data: dict) -> dict:
    if not isinstance(data, dict) or data.get('version') != 1 or data.get('coordinates') != 'cod_z_up':
        raise ValueError('world mesh needs version=1 and coordinates=cod_z_up')
    surfaces = data.get('surfaces')
    if not isinstance(surfaces, list) or not surfaces or len(surfaces) > 65535:
        raise ValueError('world mesh must have 1..65535 surfaces')
    for number, s in enumerate(surfaces):
        if not isinstance(s, dict):
            raise ValueError(f'surface {number} is not an object')
        material = s.get('material')
        if not isinstance(material, str) or not material or any(c in material for c in '\r\n,'):
            raise ValueError(f'surface {number} needs a material name')
        positions, normals, uvs, indices = (s.get(k) for k in ('positions', 'normals', 'uvs', 'indices'))
        if not isinstance(positions, list) or not 3 <= len(positions) <= 65535:
            raise ValueError(f'surface {number} vertex count outside supported limits; split the surface')
        for key, values, width in (('positions', positions, 3), ('normals', normals, 3), ('uvs', uvs, 2)):
            if not isinstance(values, list) or len(values) != len(positions):
                raise ValueError(f'surface {number} {key} count mismatch')
            if any(not isinstance(v, list) or len(v) != width or
                   any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or abs(x) > 1e30 for x in v)
                   for v in values):
                raise ValueError(f'surface {number} has invalid {key}')
        if any(sum(x*x for x in n) < 1e-12 for n in normals):
            raise ValueError(f'surface {number} has zero normals')
        if not isinstance(indices, list) or not indices or len(indices) % 3 or len(indices)//3 > 65535:
            raise ValueError(f'surface {number} has invalid triangle count')
        if any(type(i) is not int or not 0 <= i < len(positions) for i in indices):
            raise ValueError(f'surface {number} index outside vertex buffer')
        for i in range(0, len(indices), 3):
            a, b, c = (positions[indices[i+j]] for j in range(3))
            u, v = [b[j]-a[j] for j in range(3)], [c[j]-a[j] for j in range(3)]
            cross = [u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]]
            if sum(x*x for x in cross) < 1e-20:
                raise ValueError(f'surface {number} has a degenerate triangle')
        flags = s.get('flags', '')
        if flags not in ('', 'nonsolid', 'nodraw', 'nocastshadow', 'nonsolid,nocastshadow'):
            raise ValueError(f'surface {number} has unsupported flags')
    return data


def read_world_mesh(path: Path) -> dict:
    if path.stat().st_size > 256*1024*1024:
        raise ValueError('world mesh JSON exceeds 256 MiB; partition the input')
    return validate_world_mesh(json.loads(path.read_text(encoding='utf-8')))
