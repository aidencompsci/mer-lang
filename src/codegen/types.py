"""The inference layer's type model (dev-notes/plans/type-inference.md).

Pure frozen dataclasses — never AST nodes, never grammar symbols. Imports
only context.py (TypeRef needs Symbol), same import-direction rule as
context.py itself: this module must never import ast_models.

`Unknown` is a first-class result, not an error: the corpus freely uses
unannotated functions and undefined names, so inference is partial by
design (decisions register #2).
"""

from dataclasses import dataclass

from src.codegen.context import Symbol


@dataclass(frozen=True)
class TypeExpr:
    """Base: every type inference can produce. Equality is structural, so
    `join(a, b)` is a plain `a == b` comparison."""


@dataclass(frozen=True)
class Unknown(TypeExpr):
    pass  # inference failed / not attempted; all Unknowns compare equal


@dataclass(frozen=True)
class Primitive(TypeExpr):
    name: str  # "int" | "float" | "string" | "bool"


@dataclass(frozen=True)
class TypeRef(TypeExpr):
    symbol: Symbol  # TYPE / TYPE_TAG / TYPE_ALIAS


@dataclass(frozen=True)
class ModuleType(TypeExpr):
    module: str  # dotted Python module path (`use "pyray"` -> "pyray")


@dataclass(frozen=True)
class ExternalType(TypeExpr):
    """A class/type from an imported Python module. `module` is the
    Python module path; `name` is the class's name (`Vector2`)."""

    module: str
    name: str


@dataclass(frozen=True)
class ListType(TypeExpr):
    elem: TypeExpr


@dataclass(frozen=True)
class SetType(TypeExpr):
    elem: TypeExpr


@dataclass(frozen=True)
class MapType(TypeExpr):
    key: TypeExpr
    value: TypeExpr


@dataclass(frozen=True)
class IterableType(TypeExpr):
    """A sequence-like iterable whose exact container is not modeled (for
    example Python's `range`, `enumerate`, `zip`, or `reversed`). `elem`
    is what a `for` loop binds."""

    elem: TypeExpr


@dataclass(frozen=True)
class TupleType(TypeExpr):
    elems: tuple[TypeExpr, ...]


@dataclass(frozen=True)
class FuncType(TypeExpr):
    params: tuple[TypeExpr, ...]
    ret: TypeExpr


@dataclass(frozen=True)
class MaybeType(TypeExpr):
    inner: TypeExpr  # `int?` / a for-loop's `T | None` value
    err: "TypeExpr | None" = None  # `int?ErrType`'s error arm, if named


UNKNOWN = Unknown()

# primitive annotation spellings resolve to Primitive even when the name
# is not module-defined (the resolver never binds `int`/`string`/...)
PRIMITIVES = {"int": "int", "float": "float", "string": "string", "bool": "bool"}


def join(a: TypeExpr, b: TypeExpr) -> TypeExpr:
    """Equal types join to that type; anything else joins to Unknown
    (decision #4: no union types in v1). Unknown members vanish into
    Unknown, which is the intended partial-by-design behavior."""
    return a if a == b else UNKNOWN


def iterable_elem(t: TypeExpr) -> TypeExpr:
    """The element type yielded by iterating `t`, or Unknown when `t` is
    not a known iterable. Strings iterate as one-character strings; maps
    iterate their keys. Empty tuple has no element type to report."""
    if isinstance(t, (ListType, SetType, IterableType)):
        return t.elem
    if isinstance(t, MapType):
        return t.key
    if isinstance(t, TupleType):
        if not t.elems:
            return UNKNOWN
        out = t.elems[0]
        for other in t.elems[1:]:
            out = join(out, other)
        return out
    if isinstance(t, Primitive) and t.name == "string":
        return t
    return UNKNOWN


def format_type(t: TypeExpr) -> str:
    """Render for hover/diagnostics. Unknown renders as `?` — never as a
    lie about what the pass knows."""
    if isinstance(t, Unknown):
        return "?"
    if isinstance(t, Primitive):
        return t.name
    if isinstance(t, TypeRef):
        return t.symbol.name
    if isinstance(t, ModuleType):
        return "module"
    if isinstance(t, ExternalType):
        # unqualified names are not in mylang scope (`use "pyray"` gives
        # `pyray.Vector2`, not bare `Vector2`), so render the full path
        return f"{t.module}.{t.name}"
    if isinstance(t, ListType):
        return f"[{format_type(t.elem)}]"
    if isinstance(t, SetType):
        return f"{{{format_type(t.elem)}}}"
    if isinstance(t, MapType):
        return f"map{{{format_type(t.key)}: {format_type(t.value)}}}"
    if isinstance(t, IterableType):
        return f"iterable<{format_type(t.elem)}>"
    if isinstance(t, TupleType):
        return f"({', '.join(format_type(e) for e in t.elems)})"
    if isinstance(t, FuncType):
        params = ", ".join(format_type(p) for p in t.params)
        return f"fn({params}) {format_type(t.ret)}"
    if isinstance(t, MaybeType):
        err = f"?{format_type(t.err)}" if t.err is not None else "?"
        return f"{format_type(t.inner)}{err}"
    return repr(t)
