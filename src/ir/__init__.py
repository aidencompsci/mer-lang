"""Typed, desugared intermediate representation for the JS and Go backends.

Pipeline:

    Start ──resolve──▶ ResolvedModule
          ──lower───▶ ir.nodes.Module
          ──emit────▶ JavaScript (src/backends/js.py) or Go (src/backends/go.py)

The Python backend in src/codegen is untouched and still authoritative for
the existing test corpus. See dev-notes/targets.md for the language
semantics the IR and backends implement.
"""

from src.ir.types import (
    ChanT,
    FuncT,
    IType,
    IterableT,
    ListT,
    MapT,
    MaybeT,
    Prim,
    SetT,
    StructT,
    TagT,
    TupleT,
    TypeVarT,
    UnitT,
    UnknownT,
)

__all__ = [
    "ChanT",
    "FuncT",
    "IType",
    "IterableT",
    "ListT",
    "MapT",
    "MaybeT",
    "Prim",
    "SetT",
    "StructT",
    "TagT",
    "TupleT",
    "TypeVarT",
    "UnitT",
    "UnknownT",
]
