"""
The Black Ops II destination backend.

Everything in this package knows about T6 and nothing about any source game.
That separation is the point of the architecture: adding a new source game
means writing a plugin, never touching this code.
"""

from codport.bo2.db import Bo2Database, Bo2DatabaseBuilder, load_or_build
from codport.bo2.schema import (
    BUILDABLE,
    INCOMPATIBILITIES,
    LIMITS,
    NOT_BUILDABLE,
    SCHEMAS,
    AssetType,
    describe_capabilities,
)
from codport.bo2.techsets import TechsetMatch, TechsetMatcher

__all__ = [
    "BUILDABLE",
    "INCOMPATIBILITIES",
    "LIMITS",
    "NOT_BUILDABLE",
    "SCHEMAS",
    "AssetType",
    "Bo2Database",
    "Bo2DatabaseBuilder",
    "TechsetMatch",
    "TechsetMatcher",
    "describe_capabilities",
    "load_or_build",
]
