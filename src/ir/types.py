"""The IR type model shared by both backends.

These types are deliberately independent of src/codegen/types.py: the
existing Python backend and the LSP keep using that model, while the
multi-target backends need the concrete numeric types, generics (before
monomorphization), maybe/error arms and channels described in
dev-notes/targets.md.
"""

from dataclasses import dataclass


class IType:
    """Base class for IR types (frozen dataclasses; hashable)."""


@dataclass(frozen=True)
class Prim(IType):
    """A concrete primitive: i8/i16/i32/i64/u8/u16/u32/u64/f32/f64/bool/string."""

    name: str


@dataclass(frozen=True)
class UnitT(IType):
    pass


@dataclass(frozen=True)
class UnknownT(IType):
    """Dynamic / not statically known (`Any`). JS: any; Go: any."""


@dataclass(frozen=True)
class StructT(IType):
    base: str
    args: tuple[IType, ...] = ()


@dataclass(frozen=True)
class TagT(IType):
    base: str
    args: tuple[IType, ...] = ()


@dataclass(frozen=True)
class ListT(IType):
    elem: IType


@dataclass(frozen=True)
class SetT(IType):
    elem: IType


@dataclass(frozen=True)
class MapT(IType):
    key: IType
    value: IType


@dataclass(frozen=True)
class TupleT(IType):
    elems: tuple[IType, ...]


@dataclass(frozen=True)
class FuncT(IType):
    params: tuple[IType, ...]
    ret: IType


@dataclass(frozen=True)
class MaybeT(IType):
    """`T?` (err is None) or `T?E` (err is the E type)."""

    inner: IType
    err: IType | None = None


@dataclass(frozen=True)
class IterableT(IType):
    """A built-in iterable that isn't one of the concrete collection types
    (today: `range`)."""

    elem: IType


@dataclass(frozen=True)
class ChanT(IType):
    elem: IType


@dataclass(frozen=True)
class TypeVarT(IType):
    """A generic type parameter, before monomorphization."""

    name: str


@dataclass(frozen=True)
class ExternalT(IType):
    """A type owned by an external/host module, e.g. ``pyray.Vector2``."""

    module: str
    name: str


UNIT = UnitT()
UNKNOWN = UnknownT()
I32 = Prim("i32")
I64 = Prim("i64")
U64 = Prim("u64")
F32 = Prim("f32")
F64 = Prim("f64")
BOOL = Prim("bool")
STRING = Prim("string")

# Source-level primitive spellings. `int` is signed 32-bit wrapping and
# `float` is f64 (dev-notes/targets.md, Numbers).
PRIMITIVE_NAMES: dict[str, str] = {
    "int": "i32",
    "i32": "i32",
    "i8": "i8",
    "i16": "i16",
    "i64": "i64",
    "u8": "u8",
    "u16": "u16",
    "u32": "u32",
    "u64": "u64",
    "float": "f64",
    "f64": "f64",
    "f32": "f32",
    "bool": "bool",
    "string": "string",
}

SIGNED_INT_WIDTHS = {"i8": 8, "i16": 16, "i32": 32, "i64": 64}
UNSIGNED_INT_WIDTHS = {"u8": 8, "u16": 16, "u32": 32, "u64": 64}
FLOAT_NAMES = {"f32", "f64"}

INT_NAMES = set(SIGNED_INT_WIDTHS) | set(UNSIGNED_INT_WIDTHS)


def is_int(t: IType) -> bool:
    return isinstance(t, Prim) and t.name in INT_NAMES


def is_float(t: IType) -> bool:
    return isinstance(t, Prim) and t.name in FLOAT_NAMES


def is_numeric(t: IType) -> bool:
    return is_int(t) or is_float(t)


def is_signed(t: IType) -> bool:
    return isinstance(t, Prim) and t.name in SIGNED_INT_WIDTHS


def is_unsigned(t: IType) -> bool:
    return isinstance(t, Prim) and t.name in UNSIGNED_INT_WIDTHS


def int_width(t: Prim) -> int:
    return (SIGNED_INT_WIDTHS | UNSIGNED_INT_WIDTHS)[t.name]


def int_range(t: Prim) -> tuple[int, int]:
    bits = int_width(t)
    if t.name in SIGNED_INT_WIDTHS:
        return (-(1 << (bits - 1)), (1 << (bits - 1)) - 1)
    return (0, (1 << bits) - 1)


def int_fits(t: Prim, value: int) -> bool:
    lo, hi = int_range(t)
    return lo <= value <= hi


def float_literal_ok(t: IType) -> bool:
    return is_float(t)


def promote_int(a: Prim, b: Prim) -> IType | None:
    """Same-kind promotion; signed/unsigned mixing returns None (needs an
    explicit cast)."""
    if a.name in SIGNED_INT_WIDTHS and b.name in SIGNED_INT_WIDTHS:
        return a if int_width(a) >= int_width(b) else b
    if a.name in UNSIGNED_INT_WIDTHS and b.name in UNSIGNED_INT_WIDTHS:
        return a if int_width(a) >= int_width(b) else b
    return None


def arithmetic_result(op: str, a: IType, b: IType) -> tuple[IType, IType, IType] | None:
    """Type of `a op b` for arithmetic ops, plus the operand types to
    evaluate under. Returns None when the operands are not both numeric.

    Rules (dev-notes/targets.md, Numbers):
    - no implicit narrowing
    - same-kind widening for ints; signed/unsigned mixing is an error
    - any float operand makes the result float: f64 dominates; int+f32 -> f32
    - `/` always produces a float (both ints -> f64)
    """
    if not (is_numeric(a) and is_numeric(b)):
        return None
    assert isinstance(a, Prim) and isinstance(b, Prim)
    if is_float(a) or is_float(b):
        if a == Prim("f64") or b == Prim("f64"):
            out: IType = F64
        else:
            out = F32
        return out, out, out
    if op == "/":
        # integral / is always float; both operands convert to f64
        return F64, F64, F64
    p = promote_int(a, b)
    if p is None:
        return None
    assert isinstance(p, Prim)
    return p, p, p


def comparison_operand_types(a: IType, b: IType) -> tuple[IType, IType] | None:
    """Operand types to compare `a` and `b` under, or None if incompatible."""
    if a == b:
        return a, b
    if is_numeric(a) and is_numeric(b):
        assert isinstance(a, Prim) and isinstance(b, Prim)
        if is_float(a) or is_float(b):
            if a == F64 or b == F64:
                return F64, F64
            return F32, F32
        p = promote_int(a, b)
        if p is None:
            return None
        return p, p
    return None


def join(a: IType, b: IType) -> IType:
    """Least common type of two branch/collection element types."""
    if a == b:
        return a
    if isinstance(a, UnitT):
        return b
    if isinstance(b, UnitT):
        return a
    if is_numeric(a) and is_numeric(b):
        assert isinstance(a, Prim) and isinstance(b, Prim)
        if is_float(a) or is_float(b):
            if a == F64 or b == F64:
                return F64
            return F32
        p = promote_int(a, b)
        if p is not None:
            return p
    if isinstance(a, MaybeT) and isinstance(b, MaybeT) and a.err is None and b.err is None:
        inner = join(a.inner, b.inner)
        return MaybeT(inner)
    if isinstance(a, MaybeT) and a.err is None:
        return MaybeT(join(a.inner, b))
    if isinstance(b, MaybeT) and b.err is None:
        return MaybeT(join(a, b.inner))
    if isinstance(a, ListT) and isinstance(b, ListT):
        return ListT(join(a.elem, b.elem))
    if isinstance(a, SetT) and isinstance(b, SetT):
        return SetT(join(a.elem, b.elem))
    if isinstance(a, MapT) and isinstance(b, MapT):
        return MapT(join(a.key, b.key), join(a.value, b.value))
    return UNKNOWN


def is_iterable(t: IType) -> bool:
    return isinstance(t, (ListT, SetT, MapT, IterableT)) or t == STRING


def iterable_elem(t: IType) -> IType | None:
    if isinstance(t, ListT):
        return t.elem
    if isinstance(t, SetT):
        return t.elem
    if isinstance(t, MapT):
        return t.key
    if isinstance(t, IterableT):
        return t.elem
    if t == STRING:
        return STRING
    return None


def subst(t: IType, env: dict[str, IType]) -> IType:
    if isinstance(t, TypeVarT):
        return env.get(t.name, t)
    if isinstance(t, StructT):
        return StructT(t.base, tuple(subst(a, env) for a in t.args))
    if isinstance(t, TagT):
        return TagT(t.base, tuple(subst(a, env) for a in t.args))
    if isinstance(t, ListT):
        return ListT(subst(t.elem, env))
    if isinstance(t, SetT):
        return SetT(subst(t.elem, env))
    if isinstance(t, MapT):
        return MapT(subst(t.key, env), subst(t.value, env))
    if isinstance(t, TupleT):
        return TupleT(tuple(subst(a, env) for a in t.elems))
    if isinstance(t, FuncT):
        return FuncT(tuple(subst(a, env) for a in t.params), subst(t.ret, env))
    if isinstance(t, MaybeT):
        return MaybeT(
            subst(t.inner, env),
            subst(t.err, env) if t.err is not None else None,
        )
    if isinstance(t, IterableT):
        return IterableT(subst(t.elem, env))
    if isinstance(t, ChanT):
        return ChanT(subst(t.elem, env))
    return t


def contains_typevar(t: IType) -> bool:
    if isinstance(t, TypeVarT):
        return True
    if isinstance(t, (ListT, SetT, IterableT, ChanT)):
        return contains_typevar(t.elem)
    if isinstance(t, MapT):
        return contains_typevar(t.key) or contains_typevar(t.value)
    if isinstance(t, (StructT, TagT)):
        return any(contains_typevar(a) for a in t.args)
    if isinstance(t, TupleT):
        return any(contains_typevar(a) for a in t.elems)
    if isinstance(t, FuncT):
        return any(contains_typevar(a) for a in t.params) or contains_typevar(t.ret)
    if isinstance(t, MaybeT):
        return contains_typevar(t.inner) or (
            t.err is not None and contains_typevar(t.err)
        )
    return False


def type_key(t: IType) -> str:
    """A deterministic, identifier-safe key for monomorphized names."""
    if isinstance(t, Prim):
        return t.name
    if isinstance(t, UnitT):
        return "unit"
    if isinstance(t, UnknownT):
        return "any"
    if isinstance(t, StructT):
        base = "S_" + t.base
        return base if not t.args else base + "__" + "__".join(type_key(a) for a in t.args)
    if isinstance(t, TagT):
        base = "T_" + t.base
        return base if not t.args else base + "__" + "__".join(type_key(a) for a in t.args)
    if isinstance(t, ListT):
        return f"list_{type_key(t.elem)}"
    if isinstance(t, SetT):
        return f"set_{type_key(t.elem)}"
    if isinstance(t, MapT):
        return f"map_{type_key(t.key)}_{type_key(t.value)}"
    if isinstance(t, TupleT):
        return "tup_" + "_".join(type_key(a) for a in t.elems)
    if isinstance(t, FuncT):
        return (
            "fn_"
            + "_".join(type_key(a) for a in t.params)
            + "__"
            + type_key(t.ret)
        )
    if isinstance(t, MaybeT):
        if t.err is None:
            return f"maybe_{type_key(t.inner)}"
        return f"maybeee_{type_key(t.inner)}_{type_key(t.err)}"
    if isinstance(t, IterableT):
        return f"iter_{type_key(t.elem)}"
    if isinstance(t, ChanT):
        return f"chan_{type_key(t.elem)}"
    if isinstance(t, TypeVarT):
        return f"tv_{t.name}"
    if isinstance(t, ExternalT):
        mod = "".join(c if c.isalnum() or c == "_" else "_" for c in t.module)
        name = "".join(c if c.isalnum() or c == "_" else "_" for c in t.name)
        return f"ext_{mod}_{name}"
    return "unknown"


def format_type(t: IType) -> str:
    if isinstance(t, Prim):
        return t.name
    if isinstance(t, UnitT):
        return "()"
    if isinstance(t, UnknownT):
        return "Any"
    if isinstance(t, StructT):
        return t.base + (f"[{', '.join(format_type(a) for a in t.args)}]" if t.args else "")
    if isinstance(t, TagT):
        return t.base + (f"[{', '.join(format_type(a) for a in t.args)}]" if t.args else "")
    if isinstance(t, ListT):
        return f"list[{format_type(t.elem)}]"
    if isinstance(t, SetT):
        return f"set{{{format_type(t.elem)}}}"
    if isinstance(t, MapT):
        return f"map{{{format_type(t.key)}:{format_type(t.value)}}}"
    if isinstance(t, TupleT):
        return "(" + ", ".join(format_type(a) for a in t.elems) + ")"
    if isinstance(t, FuncT):
        return f"fn({', '.join(format_type(a) for a in t.params)}){format_type(t.ret)}"
    if isinstance(t, MaybeT):
        return (
            format_type(t.inner) + "?"
            + (format_type(t.err) if t.err is not None else "")
        )
    if isinstance(t, IterableT):
        return f"iterable<{format_type(t.elem)}>"
    if isinstance(t, ChanT):
        return f"chan[{format_type(t.elem)}]"
    if isinstance(t, TypeVarT):
        return t.name
    if isinstance(t, ExternalT):
        return f"{t.module}.{t.name}"
    return "?"
