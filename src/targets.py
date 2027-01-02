"""Public API for the JS and Go target backends.

Same shape as ``src.codegen`` for the legacy Python backend: parse once,
resolve once (the resolver's side-maps are keyed by ``id(node)``, so the same
tree must flow through resolve and lower without reparsing), then lower to
the typed IR and emit for the requested target.

    parse ──resolve──▶ ResolvedModule
          ──lower───▶ ir.Module
          ──emit────▶ JavaScript (Node / browser ES module) or Go
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

TARGETS = ("js", "go")


def lower_module(module: Any) -> Any:
    from src.codegen.resolver import resolve
    from src.ir.lower import lower

    resolved = resolve(module)
    return lower(module, resolved)


def lower_source(source: str) -> Any:
    from src.parsing import parse_string

    return lower_module(parse_string(source))


def lower_file(path: str | Path) -> Any:
    from src.parsing import parse_file

    return lower_module(parse_file(str(path)))


def emit_module(module: Any, target: str) -> str:
    if target == "js":
        from src.backends import js

        return js.emit(module)
    if target == "go":
        from src.backends import go

        return go.emit(module)
    raise ValueError(f"unknown target {target!r}; expected one of {', '.join(TARGETS)}")


def emit_source(source: str, target: str) -> str:
    return emit_module(lower_source(source), target)


def emit_file(path: str | Path, target: str) -> str:
    return emit_module(lower_file(path), target)
