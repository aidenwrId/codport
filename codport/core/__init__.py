"""Engine-agnostic infrastructure: errors, workspace, graph, toolchain, seams."""

from codport.core.confidence import Grade, chain, clamp, combine, rank
from codport.core.errors import (
    Category,
    CodportError,
    Finding,
    FindingLog,
    RepairOutcome,
    Severity,
)
from codport.core.graph import DependencyGraph, Node, NodeId
from codport.core.interfaces import ConversionContext, NullProgress, Registry, Result
from codport.core.toolchain import Toolchain
from codport.core.workspace import Profile, ProjectConfig, Workspace

__all__ = [
    "Category",
    "CodportError",
    "ConversionContext",
    "DependencyGraph",
    "Finding",
    "FindingLog",
    "Grade",
    "Node",
    "NodeId",
    "NullProgress",
    "Profile",
    "ProjectConfig",
    "Registry",
    "RepairOutcome",
    "Result",
    "Severity",
    "Toolchain",
    "Workspace",
    "chain",
    "clamp",
    "combine",
    "rank",
]
