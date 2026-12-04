"""
Models a script names, read when the script is ingested.

The pipeline chooses which models to convert from the dependency graph, and it builds that graph
before any script is translated. The translator records the models a script precaches, but only
while translating, which runs after the models were chosen. So a model named only in a script
never entered the graph and was never converted.

zombie_coast shows what that loses. Its zombies are characters:
- `character/c_zom_soldier.gsc` sets the body and precaches eight damage models and four gib
  models;
- it attaches a head chosen from `xmodelalias/c_zom_head_alias.gsc`, which is nothing but an
  array of model names.

The three bodies shipped, because the Black Ops spawners placed them. None of the 39 heads, hats,
damage or gib models did, because nothing but those scripts names them.

Reading them at ingest puts them in the graph where the model stage can see them. Three sources:
- the first argument of `precacheModel`, `setModel`, `attach` and `detach` when it is a string
  literal;
- every string literal in an `xmodelalias/` script, which is how Treyarch lists interchangeable
  heads and hats;
- nothing else. A variable argument names a model some other script lists, and guessing would
  ship assets nothing uses.
"""

from __future__ import annotations

from codport.gsc import ast
from codport.gsc.parser import parse

#: Calls whose first argument is a model name.
MODEL_CALLS: frozenset[str] = frozenset({"precachemodel", "setmodel", "attach", "detach"})


def _is_alias_script(path: str) -> bool:
    return path.replace("\\", "/").lower().lstrip("/").startswith("xmodelalias/")


def model_references(path: str, source: str) -> list[str]:
    """Model names `source` refers to, in first-seen order, without duplicates."""
    result = parse(source)
    if result.script is None:
        return []

    alias = _is_alias_script(path)
    found: list[str] = []
    seen: set[str] = set()

    def add(name: str) -> None:
        if name and name not in seen:
            seen.add(name)
            found.append(name)

    for function in result.script.functions:
        for node in function.walk():
            if alias and isinstance(node, ast.Literal) and node.kind == "string":
                add(node.value)
            elif (
                isinstance(node, ast.Call)
                and not node.is_pointer
                and (node.name or "").lower() in MODEL_CALLS
                and node.args
                and isinstance(node.args[0], ast.Literal)
                and node.args[0].kind == "string"
            ):
                add(node.args[0].value)
    return found
