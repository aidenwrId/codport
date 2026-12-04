"""
The CODIR package: one whole map, normalised.

Everything a source plugin recovers ends up here, and everything the BO2
backend reads comes from here. Nothing downstream of this point is allowed to
know which game the map came from -- that is the entire point of the
indirection, and it is what makes adding a new source game a matter of writing
one plugin rather than touching the backend.

Serialised as a directory of JSON rather than one file: a big map produces tens
of megabytes of normalised data, and being able to open `materials.json` in an
editor while a conversion runs is worth more than atomicity here.
"""

from __future__ import annotations

import enum
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from codport.codir.entity import CodirEntityList
from codport.codir.fx import CodirEffect
from codport.codir.image import CodirImage
from codport.codir.material import CodirMaterial
from codport.codir.model import CodirModel
from codport.codir.script import CodirScript
from codport.codir.sound import CodirSoundAlias, CodirSoundFile
from codport.codir.world import CodirWorld
from codport.core.graph import DependencyGraph


class AssetKind(enum.StrEnum):
    """CODIR asset kinds. These are the node kinds in the dependency graph."""

    MODEL = "model"
    MATERIAL = "material"
    IMAGE = "image"
    TECHSET = "techset"
    FX = "fx"
    SOUND = "sound"
    SOUND_FILE = "sound_file"
    SCRIPT = "script"
    ENTITIES = "entities"
    WORLD = "world"
    ANIMATION = "animation"
    WEAPON = "weapon"
    STRINGTABLE = "stringtable"
    LOCALIZE = "localize"
    PHYSPRESET = "physpreset"
    UNKNOWN = "unknown"


#: Maps the asset-type names OAT prints onto CODIR kinds. Type names are
#: consistent across the games OAT supports, which is why one table works.
SOURCE_TYPE_TO_KIND: dict[str, AssetKind] = {
    "xmodel": AssetKind.MODEL,
    "material": AssetKind.MATERIAL,
    "image": AssetKind.IMAGE,
    "techniqueset": AssetKind.TECHSET,
    "fx": AssetKind.FX,
    "xanim": AssetKind.ANIMATION,
    "sound": AssetKind.SOUND,
    "soundbank": AssetKind.SOUND,
    "sound_alias": AssetKind.SOUND,
    "loaded_sound": AssetKind.SOUND_FILE,
    "rawfile": AssetKind.SCRIPT,
    "scriptfile": AssetKind.SCRIPT,
    "mapents": AssetKind.ENTITIES,
    "gfxworld": AssetKind.WORLD,
    "comworld": AssetKind.WORLD,
    "clipmap": AssetKind.WORLD,
    "clipmap_pvs": AssetKind.WORLD,
    "gameworldmp": AssetKind.WORLD,
    "gameworldsp": AssetKind.WORLD,
    "lightdef": AssetKind.WORLD,
    "weapon": AssetKind.WEAPON,
    "stringtable": AssetKind.STRINGTABLE,
    "localize": AssetKind.LOCALIZE,
    "physpreset": AssetKind.PHYSPRESET,
    "physconstraints": AssetKind.PHYSPRESET,
}


@dataclass
class SourceInfo:
    """What detection concluded about where this map came from."""

    engine: str = ""
    game_label: str = ""
    confidence: float = 0.0
    platform: str = "pc"
    map_name: str = ""
    map_type: str = ""
    """zombies | multiplayer | campaign | unknown"""
    fastfiles: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    """Why the detector concluded what it did. Shown in the UI so the user can
    judge an override."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "engine": self.engine,
            "game_label": self.game_label,
            "confidence": self.confidence,
            "platform": self.platform,
            "map_name": self.map_name,
            "map_type": self.map_type,
            "fastfiles": self.fastfiles,
            "evidence": self.evidence,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "SourceInfo":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class CodirPackage:
    """One map, fully normalised."""

    source: SourceInfo = field(default_factory=SourceInfo)

    models: dict[str, CodirModel] = field(default_factory=dict)
    materials: dict[str, CodirMaterial] = field(default_factory=dict)
    images: dict[str, CodirImage] = field(default_factory=dict)
    effects: dict[str, CodirEffect] = field(default_factory=dict)
    sounds: dict[str, CodirSoundAlias] = field(default_factory=dict)
    sound_files: dict[str, CodirSoundFile] = field(default_factory=dict)
    scripts: dict[str, CodirScript] = field(default_factory=dict)
    world: CodirWorld = field(default_factory=CodirWorld)
    entities: CodirEntityList = field(default_factory=CodirEntityList)

    techsets: dict[str, str] = field(default_factory=dict)
    """Source techset name -> the chosen BO2 techset. Filled by the matcher."""

    unconverted: dict[str, list[str]] = field(default_factory=dict)
    """Asset type -> names present in the source that this tool cannot
    convert. Reported prominently rather than buried."""

    inventory: dict[str, int] = field(default_factory=dict)
    """Raw asset-type counts from the source zone, before conversion. The
    differential report compares against this."""

    # ---- access ----------------------------------------------------------

    def all_assets(self) -> Iterable[Any]:
        yield from self.models.values()
        yield from self.materials.values()
        yield from self.images.values()
        yield from self.effects.values()
        yield from self.sounds.values()
        yield from self.sound_files.values()
        yield from self.scripts.values()
        yield self.world
        yield self.entities

    def counts(self) -> dict[str, int]:
        return {
            "models": len(self.models),
            "materials": len(self.materials),
            "images": len(self.images),
            "effects": len(self.effects),
            "sounds": len(self.sounds),
            "sound_files": len(self.sound_files),
            "scripts": len(self.scripts),
            "entities": len(self.entities),
        }

    def note_unconverted(self, kind: str, name: str) -> None:
        self.unconverted.setdefault(kind, [])
        if name not in self.unconverted[kind]:
            self.unconverted[kind].append(name)

    # ---- dependency graph ------------------------------------------------

    def build_graph(self) -> DependencyGraph:
        """
        Derive the dependency graph from the normalised assets.

        Built here rather than during extraction so that it always reflects
        what CODIR actually holds -- a graph built from the source zone listing
        would claim assets exist that the parsers failed on.
        """
        g = DependencyGraph()

        g.add(AssetKind.ENTITIES, "mapents", count=len(self.entities))
        g.mark_root(AssetKind.ENTITIES, "mapents")
        g.add(AssetKind.WORLD, self.world.map_name or "world")
        g.mark_root(AssetKind.WORLD, self.world.map_name or "world")
        for surface in self.world.extras.get('world_mesh', {}).get('surfaces', []):
            g.link(AssetKind.WORLD, self.world.map_name or 'world', AssetKind.MATERIAL, surface['material'])

        # Materials the decoded source world draws with. These must be in the
        # closure or the pipeline never converts them, and the world emit then has
        # nothing to reference -- which reads as missing geometry rather than as a
        # missing dependency.
        for material in self.world.extras.get('world_materials') or ():
            g.link(AssetKind.WORLD, self.world.map_name or 'world', AssetKind.MATERIAL, material)
        # The source's copies of the stock bullet marks (codport.bo2.impact_marks): the engine's impact
        # effects draw them, so nothing in the map references them.
        for material in self.world.extras.get('world_marks') or ():
            g.link(AssetKind.WORLD, self.world.map_name or 'world', AssetKind.MATERIAL, material)

        # The map's baked lightmap. Nothing else references it -- it is an image the
        # world samples directly, not through a material -- so without this link it
        # stays outside the closure and never gets converted.
        lightmap = self.world.extras.get('world_lightmap')
        if lightmap:
            g.link(AssetKind.WORLD, self.world.map_name or 'world', AssetKind.IMAGE, lightmap)
            # A source that baked into several (World at War; codport.convert.lightmap_t4): `<name>_<n>`.
            for n in range(1, int(self.world.extras.get('world_lightmap_count') or 1)):
                g.link(AssetKind.WORLD, self.world.map_name or 'world', AssetKind.IMAGE, f'{lightmap}_{n}')

        # The skybox model. Worldspawn names it in a key rather than referencing it
        # the way an entity references a model, so nothing pulls it into the closure
        # and it never ships -- and the compiled world then points its sky at a model
        # that is not in the zone, which renders as a black sky.
        skybox = self.world.extras.get('world_skybox_model')
        if skybox:
            g.link(AssetKind.WORLD, self.world.map_name or 'world', AssetKind.MODEL, skybox)

        for name, img in self.images.items():
            g.add(AssetKind.IMAGE, name, format=str(img.format),
                  width=img.width, height=img.height, semantic=str(img.semantic))

        for name, mat in self.materials.items():
            g.add(AssetKind.MATERIAL, name, techset=mat.source_techset,
                  blend=str(mat.state.blend), surface=str(mat.surface_class))
            if mat.source_techset:
                g.add(AssetKind.TECHSET, mat.source_techset)
                g.link(AssetKind.MATERIAL, name, AssetKind.TECHSET, mat.source_techset)
            for tex in mat.textures:
                if tex.image:
                    g.link(AssetKind.MATERIAL, name, AssetKind.IMAGE, tex.image)

        for name, mdl in self.models.items():
            g.add(AssetKind.MODEL, name, verts=mdl.vertex_count,
                  faces=mdl.face_count, lods=len(mdl.lods))
            for mat in mdl.materials():
                g.link(AssetKind.MODEL, name, AssetKind.MATERIAL, mat)

        for name, fx in self.effects.items():
            g.add(AssetKind.FX, name, decoded=fx.decoded, elements=len(fx.elements))
            for mat in fx.materials():
                g.link(AssetKind.FX, name, AssetKind.MATERIAL, mat)
            for child in fx.child_effects():
                g.link(AssetKind.FX, name, AssetKind.FX, child)
            for snd in fx.sounds():
                g.link(AssetKind.FX, name, AssetKind.SOUND, snd)

        for name, alias in self.sounds.items():
            g.add(AssetKind.SOUND, name, looping=alias.looping, is_3d=alias.is_3d)
            for f in alias.files:
                g.link(AssetKind.SOUND, name, AssetKind.SOUND_FILE, f)

        for name, snd in self.sound_files.items():
            g.add(AssetKind.SOUND_FILE, name, extracted=snd.extracted)

        for name, scr in self.scripts.items():
            g.add(AssetKind.SCRIPT, name, domain=str(scr.domain), lines=scr.line_count)
            g.mark_root(AssetKind.SCRIPT, name)
            for m in scr.precached_models:
                g.link(AssetKind.SCRIPT, name, AssetKind.MODEL, m)
            for fx_name in scr.referenced_fx:
                g.link(AssetKind.SCRIPT, name, AssetKind.FX, fx_name)
            for s in scr.referenced_sounds:
                g.link(AssetKind.SCRIPT, name, AssetKind.SOUND, s)
            for inc in scr.includes:
                g.link(AssetKind.SCRIPT, name, AssetKind.SCRIPT, inc)

        # Entities pull in the models they place.
        for model_name in self.entities.referenced_models():
            g.link(AssetKind.ENTITIES, "mapents", AssetKind.MODEL, model_name)

        # The world pulls in its static models and its sky.
        world_key = self.world.map_name or "world"
        for model_name in self.world.static_models + self.world.world_model_names:
            g.link(AssetKind.WORLD, world_key, AssetKind.MODEL, model_name)
        if self.world.lighting.sky_model:
            g.link(AssetKind.WORLD, world_key, AssetKind.MODEL, self.world.lighting.sky_model)

        return g

    # ---- serialisation ---------------------------------------------------

    #: filename -> (attribute, element class). Scripts and entities are
    #: special-cased because their payloads are large.
    _SECTIONS: tuple[tuple[str, str, Any], ...] = (
        ("models.json", "models", CodirModel),
        ("materials.json", "materials", CodirMaterial),
        ("images.json", "images", CodirImage),
        ("effects.json", "effects", CodirEffect),
        ("sounds.json", "sounds", CodirSoundAlias),
        ("sound_files.json", "sound_files", CodirSoundFile),
        ("scripts.json", "scripts", CodirScript),
    )

    def save(self, directory: Path) -> None:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)

        for filename, attr, _ in self._SECTIONS:
            table: dict[str, Any] = getattr(self, attr)
            payload = {name: obj.to_dict() for name, obj in table.items()}
            _write(directory / filename, payload)

        _write(directory / "world.json", self.world.to_dict())
        _write(directory / "entities.json", self.entities.to_dict())
        _write(
            directory / "package.json",
            {
                "source": self.source.to_dict(),
                "counts": self.counts(),
                "inventory": self.inventory,
                "techsets": self.techsets,
                "unconverted": self.unconverted,
            },
        )

        # Script bodies go next to the index as real files, so they can be
        # opened, diffed and edited by hand.
        src_dir = directory / "scripts"
        src_dir.mkdir(exist_ok=True)
        for name, scr in self.scripts.items():
            safe = name.replace("\\", "/").lstrip("/")
            path = src_dir / safe
            path.parent.mkdir(parents=True, exist_ok=True)
            if scr.source:
                path.write_text(scr.source, encoding="utf-8", errors="replace")

    @classmethod
    def load(cls, directory: Path) -> "CodirPackage":
        directory = Path(directory)
        pkg = cls()

        meta = _read(directory / "package.json")
        pkg.source = SourceInfo.from_dict(meta.get("source", {}))
        pkg.inventory = dict(meta.get("inventory") or {})
        pkg.techsets = dict(meta.get("techsets") or {})
        pkg.unconverted = {k: list(v) for k, v in (meta.get("unconverted") or {}).items()}

        for filename, attr, klass in cls._SECTIONS:
            data = _read(directory / filename)
            setattr(pkg, attr, {name: klass.from_dict(d) for name, d in data.items()})

        if (directory / "world.json").is_file():
            pkg.world = CodirWorld.from_dict(_read(directory / "world.json"))
        if (directory / "entities.json").is_file():
            pkg.entities = CodirEntityList.from_dict(_read(directory / "entities.json"))

        src_dir = directory / "scripts"
        for name, scr in pkg.scripts.items():
            path = src_dir / name.replace("\\", "/").lstrip("/")
            if path.is_file():
                scr.source = path.read_text(encoding="utf-8", errors="replace")

        return pkg


def _write(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, indent=1, default=str), encoding="utf-8")


def _read(path: Path) -> dict:
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))
