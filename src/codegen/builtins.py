"""Python builtin functions and types, modeled for type inference.

The language emits Python directly, so Python's builtins (`len`, `range`,
`min`, `int`, ...) are callable in mylang source without an import. The
resolver binds them in module scope (only when the user has not defined or
imported the same name) and inference consults `builtin_call_type` for the
result of calling one. Many builtins are generic or variadic, which the
plain `FuncType` model cannot express, so their result types are computed
from the inferred argument types here instead of from a fixed signature.
Anything not modeled returns Unknown, the same partial-by-design answer as
every other unresolved construct.
"""

import builtins as _py_builtins
from keyword import iskeyword

from src.codegen.types import (
    UNKNOWN,
    FuncType,
    IterableType,
    ListType,
    MapType,
    Primitive,
    SetType,
    TupleType,
    TypeExpr,
    Unknown,
    iterable_elem,
    join,
)

# Public builtin names that are valid mylang identifiers. Python keywords
# (None/True/False/...) are excluded: they cannot be referenced by Ident.
BUILTIN_NAMES = frozenset(
    name
    for name in dir(_py_builtins)
    if not name.startswith("_") and not iskeyword(name)
)


def _numeric(a: TypeExpr, b: TypeExpr) -> TypeExpr:
    """Result of an arithmetic combination of two values, when both are
    numeric primitives. Anything else is Unknown."""
    if not (isinstance(a, Primitive) and isinstance(b, Primitive)):
        return UNKNOWN
    if a.name in ("int", "float") and b.name in ("int", "float"):
        return Primitive("float") if "float" in (a.name, b.name) else Primitive("int")
    return UNKNOWN


def _join_all(types: list[TypeExpr]) -> TypeExpr:
    if not types:
        return UNKNOWN
    t = types[0]
    for other in types[1:]:
        t = join(t, other)
    return t


def _elem(arg: TypeExpr) -> TypeExpr:
    return iterable_elem(arg)


def builtin_call_type(
    name: str,
    positional: list[TypeExpr],
    named: dict[str, TypeExpr] | None = None,
) -> TypeExpr:
    """The inferred result type of calling builtin `name`.

    `positional` holds the inferred types of positional arguments in
    order; `named` maps keyword argument names to their inferred types.
    Returns Unknown for builtins whose result cannot be modeled (including
    the void-like `print`, which has no useful value type)."""
    named = named or {}
    args = positional

    if name == "int":
        return Primitive("int")
    if name == "float":
        return Primitive("float")
    if name == "str":
        return Primitive("string")
    if name == "bool":
        return Primitive("bool")

    if name == "abs":
        if (
            args
            and isinstance(args[0], Primitive)
            and args[0].name in ("int", "float")
        ):
            return args[0]
        return UNKNOWN

    if name == "round":
        if not args:
            return UNKNOWN
        if len(args) >= 2 or "ndigits" in named:
            # ndigits given: same numeric type as the input (None would
            # return int, but its value is not tracked)
            return args[0] if isinstance(args[0], Primitive) else UNKNOWN
        return Primitive("int")

    if name == "pow":
        if len(args) >= 2:
            return _numeric(args[0], args[1])
        if args and isinstance(args[0], Primitive) and args[0].name in ("int", "float"):
            return args[0]
        return UNKNOWN

    if name == "divmod":
        if len(args) >= 2:
            n = _numeric(args[0], args[1])
            return TupleType((n, n))
        return UNKNOWN

    if name in ("min", "max"):
        if not args:
            result: TypeExpr = UNKNOWN
        elif len(args) == 1:
            result = _elem(args[0])
        else:
            result = _join_all(args)
        if "default" in named and not isinstance(result, Unknown):
            # `min(xs, default=...)` can return the default when empty;
            # only keep a type when both arms agree
            result = join(result, named["default"])
        return result

    if name == "len":
        return Primitive("int")

    if name == "sum":
        if not args:
            return Primitive("int")
        elem = _elem(args[0])
        start = args[1] if len(args) >= 2 else Primitive("int")
        return _numeric(elem, start)

    if name in ("any", "all", "isinstance", "issubclass", "callable", "hasattr"):
        return Primitive("bool")

    if name in ("ord", "hash", "id"):
        return Primitive("int")
    if name in ("chr", "hex", "oct", "bin", "ascii", "repr", "format", "input"):
        return Primitive("string")

    if name == "sorted":
        return ListType(_elem(args[0]) if args else UNKNOWN)

    if name == "reversed":
        return IterableType(_elem(args[0])) if args else UNKNOWN

    if name == "range":
        return IterableType(Primitive("int"))

    if name == "list":
        return ListType(_elem(args[0]) if args else UNKNOWN)

    if name == "set":
        return SetType(_elem(args[0]) if args else UNKNOWN)

    if name == "frozenset":
        return SetType(_elem(args[0]) if args else UNKNOWN)

    if name == "dict":
        if not args:
            return MapType(UNKNOWN, UNKNOWN)
        t = args[0]
        if isinstance(t, MapType):
            return t
        elem = _elem(t)
        if isinstance(elem, TupleType) and len(elem.elems) >= 2:
            return MapType(elem.elems[0], elem.elems[1])
        return MapType(UNKNOWN, UNKNOWN)

    if name == "tuple":
        if not args:
            return TupleType(())
        if isinstance(args[0], TupleType):
            return args[0]
        # an iterable of unknown length cannot be represented as a fixed
        # TupleType without fabricating an arity
        return UNKNOWN

    if name == "enumerate":
        elem = _elem(args[0]) if args else UNKNOWN
        return IterableType(TupleType((Primitive("int"), elem)))

    if name == "zip":
        return IterableType(TupleType(tuple(_elem(a) for a in args)))

    if name == "map":
        if not args:
            return UNKNOWN
        fn = args[0]
        if isinstance(fn, FuncType):
            return IterableType(fn.ret)
        return UNKNOWN

    if name == "filter":
        if len(args) >= 2:
            return IterableType(_elem(args[1]))
        return UNKNOWN

    if name == "iter":
        return IterableType(_elem(args[0])) if args else UNKNOWN

    if name == "next":
        if not args:
            return UNKNOWN
        elem = _elem(args[0])
        if not isinstance(elem, Unknown):
            return elem
        return args[1] if len(args) >= 2 else UNKNOWN

    if name == "print":
        return UNKNOWN

    return UNKNOWN
