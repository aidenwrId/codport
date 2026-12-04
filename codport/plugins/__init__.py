"""
Source plugins, one per Call of Duty generation.

Registration is explicit rather than discovered by scanning the filesystem: a
plugin that fails to import should be a loud error at startup, not a game that
quietly disappears from the supported list.

Support tiers, stated honestly:

    verified      fastfile reading confirmed against retail files -- t5, iw5, t6
    supported     OpenAssetTools claims support -- iw3, iw4
    experimental  attempted, unverified -- t4
    dump only     no public fastfile reader -- t7, iw6, iw7, s1, s2, iw8

The AssetDumpPlugin is the catch-all and is always last, so it only handles
inputs no dedicated plugin claimed.
"""

from codport.plugins.assetdump import AssetDumpPlugin
from codport.plugins.base import (
    EngineQuirks,
    PluginCapabilities,
    PluginRegistry,
    SourcePlugin,
)
from codport.plugins.infinityward import Iw3Plugin, Iw4Plugin, Iw5Plugin
from codport.plugins.oat import OatSourcePlugin
from codport.plugins.treyarch import T4Plugin, T5Plugin, T6Plugin

#: Engines whose fastfile reading has been confirmed against retail files.
VERIFIED: frozenset[str] = frozenset({"t5", "iw5", "t6"})

#: Support tier per engine, shown in the UI next to the detection result.
SUPPORT_TIER: dict[str, str] = {
    "iw3": "supported",
    "t4": "experimental",
    "iw4": "supported",
    "t5": "verified",
    "iw5": "verified",
    "t6": "verified",
    "t7": "dump only",
    "iw6": "dump only",
    "iw7": "dump only",
    "s1": "dump only",
    "s2": "dump only",
    "iw8": "dump only",
}


def build_registry() -> PluginRegistry:
    """Construct the registry. Called once at startup."""
    registry = PluginRegistry()
    registry.register(T6Plugin())
    registry.register(T5Plugin())
    registry.register(Iw5Plugin())
    registry.register(Iw4Plugin())
    registry.register(Iw3Plugin())
    registry.register(T4Plugin())
    registry.register(AssetDumpPlugin())
    return registry


#: Module-level singleton. Plugins are stateless, so sharing one is safe.
REGISTRY = build_registry()


def plugin_for(engine: str, input_kind: str = "") -> SourcePlugin:
    """
    Pick the plugin for a detected engine.

    An extracted asset dump always goes to the dump plugin regardless of which
    engine produced it -- the input shape decides the reader, not the game.
    """
    if input_kind == "asset_dump":
        return AssetDumpPlugin(engine_hint=engine)

    found = REGISTRY.for_engine(engine)
    if found is not None and found.engine != "*":
        return found
    return AssetDumpPlugin(engine_hint=engine)


def support_tier(engine: str) -> str:
    return SUPPORT_TIER.get(engine, "unsupported")


__all__ = [
    "REGISTRY",
    "SUPPORT_TIER",
    "VERIFIED",
    "AssetDumpPlugin",
    "EngineQuirks",
    "Iw3Plugin",
    "Iw4Plugin",
    "Iw5Plugin",
    "OatSourcePlugin",
    "PluginCapabilities",
    "PluginRegistry",
    "SourcePlugin",
    "T4Plugin",
    "T5Plugin",
    "T6Plugin",
    "build_registry",
    "plugin_for",
    "support_tier",
]
