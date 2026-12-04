"""
The contracts every stage implements.

Each abstraction here is a seam. A new source game supplies parsers; a new
asset type supplies a converter and a serializer; a new rule supplies a
validator or a repair rule. None of them needs to know about the others, and
none of them needs the BO2 backend to change.

The only hard rule: a converter receives CODIR and returns CODIR or a BO2
artefact. Nothing may convert directly from one game's format to another's.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Generic, Protocol, Sequence, TypeVar, runtime_checkable

from codport.core.errors import Finding, FindingLog

T = TypeVar("T")


@dataclass(slots=True)
class Result(Generic[T]):
    """
    What every stage returns.

    A stage that partly succeeded returns the partial value *and* the findings
    explaining what was dropped. Callers must not treat `value is not None` as
    "it worked" -- check `ok`.
    """

    value: T | None = None
    findings: FindingLog = field(default_factory=FindingLog)
    confidence: float = 1.0

    @property
    def ok(self) -> bool:
        return self.value is not None and not self.findings.blocking()

    def merge(self, other: "Result[Any]") -> None:
        self.findings.extend(other.findings)
        self.confidence *= other.confidence

    def unwrap(self) -> T:
        if self.value is None:
            raise ValueError("Result has no value: " + self.findings.render())
        return self.value


# ---------------------------------------------------------------------------
# stage interfaces
# ---------------------------------------------------------------------------


class IAssetParser(abc.ABC):
    """Reads one source asset type off disk into CODIR."""

    #: CODIR asset kind this parser produces, e.g. "model".
    kind: str = ""
    #: File suffixes it recognises, lowercase with the dot.
    suffixes: tuple[str, ...] = ()

    @abc.abstractmethod
    def can_parse(self, path: Path) -> bool:
        """Cheap check. Must not read the whole file."""

    @abc.abstractmethod
    def parse(self, path: Path, context: "ConversionContext") -> Result[Any]:
        """Produce a CODIR object. Never mutate `path`."""


class IAssetConverter(abc.ABC):
    """CODIR in, BO2-shaped CODIR out."""

    kind: str = ""

    @abc.abstractmethod
    def convert(self, asset: Any, context: "ConversionContext") -> Result[Any]:
        ...


class IAssetSerializer(abc.ABC):
    """Writes a converted asset into the BO2 zone project on disk."""

    kind: str = ""

    @abc.abstractmethod
    def serialize(self, asset: Any, context: "ConversionContext") -> Result[list[Path]]:
        """Returns every file written, for the build manifest."""


class IValidator(abc.ABC):
    """Checks something and reports. Never modifies."""

    name: str = ""
    #: Stage after which this runs: analysis|conversion|build
    stage: str = "conversion"

    @abc.abstractmethod
    def validate(self, context: "ConversionContext") -> list[Finding]:
        ...


class IRepairRule(abc.ABC):
    """
    Fixes one class of finding.

    A rule must be idempotent: the iterative loop will call it again on the
    next pass if the finding survives, and a rule that keeps "fixing" the same
    thing forever is a bug.
    """

    name: str = ""
    #: Finding codes this rule can act on.
    handles: tuple[str, ...] = ()

    def applies_to(self, finding: Finding) -> bool:
        return finding.code in self.handles

    @abc.abstractmethod
    def repair(self, finding: Finding, context: "ConversionContext") -> bool:
        """Return True if the finding is now resolved."""


class IScriptTranslator(abc.ABC):
    """Source script dialect -> BO2 GSC."""

    source_engine: str = ""

    @abc.abstractmethod
    def translate(self, source: str, path: str, context: "ConversionContext") -> Result[str]:
        ...


class IMaterialConverter(IAssetConverter):
    kind = "material"


class IModelConverter(IAssetConverter):
    kind = "model"


class IWorldConverter(IAssetConverter):
    kind = "world"


class IFxConverter(IAssetConverter):
    kind = "fx"


class ISoundConverter(IAssetConverter):
    kind = "sound"


class IEntityConverter(IAssetConverter):
    kind = "entity"


class IImageConverter(IAssetConverter):
    kind = "image"


@runtime_checkable
class ProgressSink(Protocol):
    """
    How long-running stages report back.

    The GUI passes a sink that marshals onto the Qt thread; the CLI passes one
    that prints. Neither is allowed to block.
    """

    def stage(self, name: str, detail: str = "") -> None: ...
    def progress(self, done: int, total: int, detail: str = "") -> None: ...
    def message(self, text: str, level: str = "info") -> None: ...


class NullProgress:
    """Default sink. Does nothing, so stages never need a None check."""

    def stage(self, name: str, detail: str = "") -> None:
        pass

    def progress(self, done: int, total: int, detail: str = "") -> None:
        pass

    def message(self, text: str, level: str = "info") -> None:
        pass


# ---------------------------------------------------------------------------
# the object every stage is handed
# ---------------------------------------------------------------------------


@dataclass
class ConversionContext:
    """
    Shared state for one run.

    Deliberately concrete: stages need the workspace, the toolchain, the BO2
    database and somewhere to put findings, and threading five arguments
    through every call was worse than one context object.

    Declared here rather than in a stage module so that every interface above
    can reference it without importing the pipeline.
    """

    workspace: Any            # codport.core.workspace.Workspace
    toolchain: Any            # codport.core.toolchain.Toolchain
    findings: FindingLog = field(default_factory=FindingLog)
    progress: Any = field(default_factory=NullProgress)

    package: Any = None       # codport.codir.asset.CodirPackage
    bo2db: Any = None         # codport.bo2.db.Bo2Database
    graph: Any = None         # codport.core.graph.DependencyGraph

    iteration: int = 0
    """Which pass of the convert/build/test/repair loop we are on."""

    scratch: dict[str, Any] = field(default_factory=dict)
    """Stage-to-stage handoff. Keys are namespaced by the writing stage."""

    @property
    def config(self):
        return self.workspace.config

    def enabled(self, converter: str) -> bool:
        return converter in self.config.converters()

    def is_ignored(self, asset_name: str) -> bool:
        return asset_name in self.config.ignored_assets


class Registry(Generic[T]):
    """Tiny name -> instance registry used by the plugin and rule systems."""

    def __init__(self, what: str) -> None:
        self.what = what
        self._items: dict[str, T] = {}

    def register(self, key: str, item: T) -> T:
        if key in self._items:
            raise ValueError(f"duplicate {self.what}: {key}")
        self._items[key] = item
        return item

    def get(self, key: str) -> T | None:
        return self._items.get(key)

    def require(self, key: str) -> T:
        item = self._items.get(key)
        if item is None:
            raise KeyError(f"unknown {self.what}: {key} (have: {', '.join(sorted(self._items))})")
        return item

    def all(self) -> Sequence[T]:
        return list(self._items.values())

    def keys(self) -> list[str]:
        return sorted(self._items)

    def __contains__(self, key: str) -> bool:
        return key in self._items

    def __len__(self) -> int:
        return len(self._items)
