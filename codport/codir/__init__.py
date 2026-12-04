"""
CODIR -- Call of Duty Intermediate Representation.

    Game A ─┐
    Game B ─┤
    Game C ─┼→ CODIR → BO2
    Game D ─┤
    Game E ─┘

Every source game converts *into* CODIR. Only the BO2 backend converts *out* of
it. That is the whole architecture: N source plugins and one destination
backend, instead of N x M direct conversion paths.
"""

from codport.codir.asset import AssetKind, CodirPackage, SourceInfo
from codport.codir.common import AssetRef, Bounds, CodirAsset, Transform, Vec3
from codport.codir.entity import (
    CodirEntity,
    CodirEntityList,
    EntityRole,
    classify_entity,
    parse_mapents,
)
from codport.codir.fx import CodirEffect, ElementType, FxElement
from codport.codir.image import ColorSpace, CodirImage, PixelFormat
from codport.codir.material import (
    BlendMode,
    CodirMaterial,
    MaterialSignature,
    RenderState,
    Semantic,
    SurfaceClass,
    TextureBinding,
    classify_blend,
    classify_surface,
    normalise_semantic,
)
from codport.codir.model import CodirModel, Lod, ModelType, Skeleton, SurfaceInfo
from codport.codir.script import CodirScript, ScriptDomain, ScriptKind
from codport.codir.sound import CodirSoundAlias, CodirSoundFile, SoundChannel
from codport.codir.world import CodirWorld, Lighting, PointLight, SunLight, WorldStrategy

__all__ = [
    "AssetKind", "AssetRef", "BlendMode", "Bounds", "CodirAsset", "CodirEffect",
    "CodirEntity", "CodirEntityList", "CodirImage", "CodirMaterial", "CodirModel",
    "CodirPackage", "CodirScript", "CodirSoundAlias", "CodirSoundFile", "CodirWorld",
    "ColorSpace", "ElementType", "EntityRole", "FxElement", "Lighting", "Lod",
    "MaterialSignature", "ModelType", "PixelFormat", "PointLight", "RenderState",
    "ScriptDomain", "ScriptKind", "Semantic", "Skeleton", "SoundChannel",
    "SourceInfo", "SunLight", "SurfaceClass", "SurfaceInfo", "TextureBinding",
    "Transform", "Vec3", "WorldStrategy", "classify_blend", "classify_entity",
    "classify_surface", "normalise_semantic", "parse_mapents",
]
