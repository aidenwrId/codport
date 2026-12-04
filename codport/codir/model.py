"""
CODIR model.

Mesh data is NOT held in memory. A single map can carry three million
triangles across hundreds of models, and the pipeline only ever needs to make
decisions about geometry, not to touch every vertex. So a CodirModel records:

    where the mesh lives (a glTF/GLB file on disk, per LOD)
    what is in it (counts, bounds, which materials each surface uses)
    what is structurally wrong with it for BO2

and geometry is streamed by whichever stage genuinely needs it.

The two hard BO2 limits that decide whether a model can exist at all:

    65535 vertices per LOD
    65535 faces  per surface

The vertex limit binds first in practice, because UV seams and split normals
duplicate vertices -- a mesh exported at ~0.94 verts/tri only fits about 55k
triangles in one model.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any

from codport.codir.common import Bounds, CodirAsset, Vec3

#: Engine limits. These are properties of the T6 xmodel format, not of the
#: linker, so they cannot be raised by configuration.
MAX_VERTS_PER_LOD = 65535
MAX_FACES_PER_SURFACE = 65535
MAX_LODS = 4
MAX_SURFACES_PER_LOD = 32


class ModelType(enum.StrEnum):
    RIGID = "rigid"
    ANIMATED = "animated"
    VIEWHANDS = "viewhands"
    VIEWMODEL = "viewmodel"
    PLAYERBODY = "playerbody"


@dataclass(slots=True)
class SurfaceInfo:
    """One material-contiguous chunk of a LOD."""

    index: int = 0
    material: str = ""
    vertex_count: int = 0
    face_count: int = 0
    has_normals: bool = True
    has_tangents: bool = False
    has_uvs: bool = True
    has_colors: bool = False
    has_weights: bool = False
    vertex_buffer: int = -1
    """Which vertex buffer the surface indexes (its glTF POSITION accessor); surfaces sharing one
    share their vertices, so a LOD counts each buffer once."""

    @property
    def over_face_limit(self) -> bool:
        return self.face_count > MAX_FACES_PER_SURFACE

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "material": self.material,
            "vertex_count": self.vertex_count,
            "vertex_buffer": self.vertex_buffer,
            "face_count": self.face_count,
            "has_normals": self.has_normals,
            "has_tangents": self.has_tangents,
            "has_uvs": self.has_uvs,
            "has_colors": self.has_colors,
            "has_weights": self.has_weights,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "SurfaceInfo":
        return cls(**{k: v for k, v in d.items() if k in cls.__slots__})


@dataclass(slots=True)
class Lod:
    """One level of detail, backed by a mesh file."""

    level: int = 0
    distance: float = 0.0
    mesh_path: str = ""
    """Workspace-relative path to a .glb/.gltf/.obj holding this LOD."""
    surfaces: list[SurfaceInfo] = field(default_factory=list)
    bounds: Bounds = field(default_factory=Bounds)

    @property
    def vertex_count(self) -> int:
        """Distinct vertices: a buffer several surfaces share counts once (see `SurfaceInfo`)."""
        seen: set[int] = set()
        total = 0
        for s in self.surfaces:
            if s.vertex_buffer >= 0:
                if s.vertex_buffer in seen:
                    continue
                seen.add(s.vertex_buffer)
            total += s.vertex_count
        return total

    @property
    def face_count(self) -> int:
        return sum(s.face_count for s in self.surfaces)

    @property
    def over_vertex_limit(self) -> bool:
        return self.vertex_count > MAX_VERTS_PER_LOD

    def materials(self) -> list[str]:
        seen: list[str] = []
        for s in self.surfaces:
            if s.material and s.material not in seen:
                seen.append(s.material)
        return seen

    def to_dict(self) -> dict[str, Any]:
        return {
            "level": self.level,
            "distance": self.distance,
            "mesh_path": self.mesh_path,
            "surfaces": [s.to_dict() for s in self.surfaces],
            "bounds": self.bounds.to_dict(),
            "vertex_count": self.vertex_count,
            "face_count": self.face_count,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Lod":
        return cls(
            level=d.get("level", 0),
            distance=d.get("distance", 0.0),
            mesh_path=d.get("mesh_path", ""),
            surfaces=[SurfaceInfo.from_dict(s) for s in d.get("surfaces", [])],
            bounds=Bounds.from_dict(d.get("bounds")),
        )


@dataclass(slots=True)
class Bone:
    name: str = ""
    parent: int = -1
    offset: Vec3 = field(default_factory=Vec3)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "parent": self.parent, "offset": self.offset.to_list()}

    @classmethod
    def from_dict(cls, d: dict) -> "Bone":
        return cls(name=d.get("name", ""), parent=d.get("parent", -1), offset=Vec3.parse(d.get("offset")))


@dataclass(slots=True)
class Skeleton:
    bones: list[Bone] = field(default_factory=list)
    root_name: str = ""

    @property
    def count(self) -> int:
        return len(self.bones)

    def valid_hierarchy(self) -> bool:
        """Every parent index must point backwards at a real bone."""
        for i, b in enumerate(self.bones):
            if b.parent == -1:
                continue
            if b.parent >= i or b.parent >= len(self.bones) or b.parent < -1:
                return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return {"root_name": self.root_name, "bones": [b.to_dict() for b in self.bones]}

    @classmethod
    def from_dict(cls, d: dict | None) -> "Skeleton":
        if not d:
            return cls()
        return cls(
            root_name=d.get("root_name", ""),
            bones=[Bone.from_dict(b) for b in d.get("bones", [])],
        )


@dataclass(slots=True)
class CollisionInfo:
    """
    What the source said about this model's collision.

    BO2 has no public BSP compiler, so brush-based collision cannot be
    authored. What survives a port is the xmodel collision LOD, which is what
    `coll_lod` selects.
    """

    coll_lod: int = -1
    """-1 means the source had no dedicated collision LOD."""
    has_collmap: bool = False
    physics_preset: str = ""
    contents: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "coll_lod": self.coll_lod,
            "has_collmap": self.has_collmap,
            "physics_preset": self.physics_preset,
            "contents": self.contents,
        }

    @classmethod
    def from_dict(cls, d: dict | None) -> "CollisionInfo":
        if not d:
            return cls()
        return cls(
            coll_lod=d.get("coll_lod", -1),
            has_collmap=d.get("has_collmap", False),
            physics_preset=d.get("physics_preset", ""),
            contents=list(d.get("contents") or []),
        )


@dataclass
class CodirModel(CodirAsset):
    kind: str = "model"

    model_type: ModelType = ModelType.RIGID
    lods: list[Lod] = field(default_factory=list)
    skeleton: Skeleton = field(default_factory=Skeleton)
    collision: CollisionInfo = field(default_factory=CollisionInfo)
    bounds: Bounds = field(default_factory=Bounds)
    scale: float = 1.0
    """Applied on the way into CODIR. 1.0 means the source was already in
    COD inches; anything else is recorded so the report can explain it."""
    flags: int = 0
    lighting_origin_offset: Vec3 = field(default_factory=Vec3)
    lighting_origin_range: float = 0.0

    # ---- derived ---------------------------------------------------------

    @property
    def lod0(self) -> Lod | None:
        return self.lods[0] if self.lods else None

    @property
    def vertex_count(self) -> int:
        return self.lod0.vertex_count if self.lod0 else 0

    @property
    def face_count(self) -> int:
        return self.lod0.face_count if self.lod0 else 0

    @property
    def is_skinned(self) -> bool:
        return self.skeleton.count > 1

    def materials(self) -> list[str]:
        seen: list[str] = []
        for lod in self.lods:
            for m in lod.materials():
                if m not in seen:
                    seen.append(m)
        return seen

    def problems(self) -> list[str]:
        """
        Structural reasons this model cannot be built for BO2 as-is.

        Returned as plain strings; the converter turns them into findings with
        codes and repair suggestions.
        """
        issues: list[str] = []
        if not self.lods:
            issues.append("no LODs")
        if len(self.lods) > MAX_LODS:
            issues.append(f"{len(self.lods)} LODs, BO2 allows {MAX_LODS}")
        for lod in self.lods:
            if lod.over_vertex_limit:
                issues.append(
                    f"LOD{lod.level} has {lod.vertex_count} vertices, limit is {MAX_VERTS_PER_LOD}"
                )
            if len(lod.surfaces) > MAX_SURFACES_PER_LOD:
                issues.append(
                    f"LOD{lod.level} has {len(lod.surfaces)} surfaces, limit is {MAX_SURFACES_PER_LOD}"
                )
            for s in lod.surfaces:
                if s.over_face_limit:
                    issues.append(
                        f"LOD{lod.level} surface {s.index} has {s.face_count} faces, "
                        f"limit is {MAX_FACES_PER_SURFACE}"
                    )
                if not s.material:
                    issues.append(f"LOD{lod.level} surface {s.index} has no material")
                if not s.has_uvs:
                    issues.append(f"LOD{lod.level} surface {s.index} has no UVs")
        if self.bounds.degenerate and self.lods:
            issues.append("degenerate bounding box")
        if self.is_skinned and not self.skeleton.valid_hierarchy():
            issues.append("bone parent indices are not a valid hierarchy")
        return issues

    def to_dict(self) -> dict[str, Any]:
        d = self.base_dict()
        d.update(
            {
                "model_type": str(self.model_type),
                "lods": [l.to_dict() for l in self.lods],
                "skeleton": self.skeleton.to_dict(),
                "collision": self.collision.to_dict(),
                "bounds": self.bounds.to_dict(),
                "scale": self.scale,
                "flags": self.flags,
                "lighting_origin_offset": self.lighting_origin_offset.to_list(),
                "lighting_origin_range": self.lighting_origin_range,
                "materials": self.materials(),
                "problems": self.problems(),
            }
        )
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "CodirModel":
        m = cls()
        m.load_base(d)
        m.model_type = ModelType(d.get("model_type", "rigid"))
        m.lods = [Lod.from_dict(x) for x in d.get("lods", [])]
        m.skeleton = Skeleton.from_dict(d.get("skeleton"))
        m.collision = CollisionInfo.from_dict(d.get("collision"))
        m.bounds = Bounds.from_dict(d.get("bounds"))
        m.scale = d.get("scale", 1.0)
        m.flags = d.get("flags", 0)
        m.lighting_origin_offset = Vec3.parse(d.get("lighting_origin_offset"))
        m.lighting_origin_range = d.get("lighting_origin_range", 0.0)
        return m
