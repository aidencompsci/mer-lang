"""IR node definitions.

The IR is imperative and expression-statement based: every source
expression lowers to an `Expr` (often a fresh local temp) plus statements
appended to the current block. That keeps both backends simple — JS and Go
both emit statements and expressions, and neither needs to hoist block
expressions into functions the way the Python backend does.
"""

from dataclasses import dataclass, field

from src.ir.types import IType, UnitT


# --------------------------------------------------------------------- module


@dataclass
class FieldDef:
    name: str
    type: IType
    default: "Expr | None" = None


@dataclass
class StructDef:
    """A monomorphized `type` definition. `name` is the IR-unique name
    (source name, plus type arguments for generic instantiations)."""

    name: str
    source_name: str
    fields: list[FieldDef] = field(default_factory=list)
    type_args: tuple[IType, ...] = ()


@dataclass
class VariantDef:
    name: str
    fields: list[FieldDef] = field(default_factory=list)


@dataclass
class TagDef:
    name: str
    source_name: str
    variants: list[VariantDef] = field(default_factory=list)
    type_args: tuple[IType, ...] = ()


@dataclass
class Param:
    name: str  # IR local name
    type: IType
    default: "Expr | None" = None


@dataclass
class Receiver:
    kind: str  # "instance" | "class"
    type: IType  # StructT / TagT (or builtin alias for class methods)


@dataclass
class FuncDef:
    name: str  # IR-unique function name
    source_name: str
    params: list[Param]
    ret: IType
    body: "Block"
    receiver: Receiver | None = None
    # local names of parameters (params[0] is the receiver for instance
    # methods) are already IR-unique and match `params`
    is_entry: bool = False


@dataclass
class Module:
    structs: list[StructDef] = field(default_factory=list)
    tags: list[TagDef] = field(default_factory=list)
    funcs: list[FuncDef] = field(default_factory=list)
    arg_names: list[str] = field(default_factory=list)  # `@entrypoint` args
    entry: str | None = None  # IR name of `main`, if defined
    hosts: set[str] = field(default_factory=set)  # external modules used

    def func_by_name(self) -> dict[str, FuncDef]:
        return {fn.name: fn for fn in self.funcs}


# ----------------------------------------------------------------- statements


@dataclass
class Stmt:
    pass


@dataclass
class Block:
    stmts: list[Stmt] = field(default_factory=list)


@dataclass
class DeclStmt(Stmt):
    """Declare a local variable without an initializer (zero value)."""

    name: str
    type: IType


@dataclass
class LetStmt(Stmt):
    name: str
    type: IType
    expr: "Expr"


class LValue:
    pass


@dataclass
class VarTarget(LValue):
    name: str
    type: IType


@dataclass
class FieldTarget(LValue):
    base: "Expr"  # a place expression (VarRef / FieldGetExpr chain)
    field: str
    type: IType


@dataclass
class AssignStmt(Stmt):
    target: LValue
    expr: "Expr"


@dataclass
class ExprStmt(Stmt):
    expr: "Expr"


@dataclass
class IfBranch:
    cond: "Expr"
    block: Block


@dataclass
class IfStmt(Stmt):
    cond: "Expr"
    then: Block
    elifs: list[IfBranch] = field(default_factory=list)
    else_: Block | None = None


@dataclass
class LoopStmt(Stmt):
    """`for { ... }` — an infinite loop; lowerer builds the condition check
    and break inside the body."""

    body: Block


@dataclass
class ForEachStmt(Stmt):
    """Iterate an iterable. `vars` has one entry per binding name; with
    more than one, elements are destructured (tuple / list)."""

    iter: "Expr"
    iter_type: IType
    elem_type: IType
    vars: list[tuple[str, IType]]
    body: Block


@dataclass
class BreakStmt(Stmt):
    pass


@dataclass
class ContinueStmt(Stmt):
    pass


@dataclass
class ReturnStmt(Stmt):
    expr: "Expr | None"


@dataclass
class PropagateStmt(Stmt):
    """`?` propagation: evaluate a maybe/error expr; if absent or an error,
    early-return from the enclosing function with that same absence/error;
    otherwise assign the unwrapped value to local `target`."""

    expr: "Expr"
    target: str
    target_type: IType


# ---------------------------------------------------------------- expressions


@dataclass
class Expr:
    type: IType


@dataclass
class IntLit(Expr):
    value: int


@dataclass
class FloatLit(Expr):
    value: float


@dataclass
class BoolLit(Expr):
    value: bool


@dataclass
class StringLit(Expr):
    value: str


@dataclass
class UnitLit(Expr):
    """The value of a unit/void expression."""


@dataclass
class NoneLit(Expr):
    """Mer `None` (absence). Its type is the maybe type it coerces to; it
    is only valid where a `T?` is expected."""


@dataclass
class VarRef(Expr):
    name: str


@dataclass
class FuncRef(Expr):
    name: str


@dataclass
class UnaryExpr(Expr):
    op: str  # "not"
    operand: Expr


@dataclass
class BinaryExpr(Expr):
    op: str  # + - * / // % %% == != < <= > >= is
    left: Expr
    right: Expr


@dataclass
class CastExpr(Expr):
    value: Expr
    target: IType


@dataclass
class CopyExpr(Expr):
    """Shallow copy of a value type (struct/tag). Backends without value
    semantics (JS) emit a copy; Go treats it as a no-op."""

    value: Expr


@dataclass
class CallUserExpr(Expr):
    func: str  # IR function name
    args: list[Expr]


@dataclass
class CallFuncExpr(Expr):
    callee: Expr
    args: list[Expr]


@dataclass
class CallBuiltinExpr(Expr):
    name: str
    args: list[Expr]


@dataclass
class FieldGetExpr(Expr):
    base: Expr
    field: str


@dataclass
class StructInitExpr(Expr):
    struct_name: str
    fields: list[tuple[str, Expr]]


@dataclass
class TagInitExpr(Expr):
    tag_name: str
    variant_index: int
    variant_name: str
    fields: list[tuple[str, Expr]]


@dataclass
class ListLitExpr(Expr):
    elements: list[Expr]


@dataclass
class SetLitExpr(Expr):
    elements: list[Expr]


@dataclass
class MapLitExpr(Expr):
    pairs: list[tuple[Expr, Expr]]


@dataclass
class TupleExpr(Expr):
    elements: list[Expr]


@dataclass
class TupleGetExpr(Expr):
    tuple: Expr
    index: int


@dataclass
class LambdaExpr(Expr):
    params: list[Param]
    ret: IType
    body: Block


@dataclass
class MaybeSomeExpr(Expr):
    value: Expr


@dataclass
class MaybeNoneExpr(Expr):
    pass


@dataclass
class MaybeErrExpr(Expr):
    value: Expr


@dataclass
class HostCallExpr(Expr):
    """Call into a portable host module, e.g. ``pyray.init_window(...)``."""

    module: str
    name: str
    args: list[Expr]


@dataclass
class HostCtorExpr(Expr):
    """Construct a host type value, e.g. ``pyray.Vector2(x, y)``."""

    module: str
    type_name: str
    args: list[Expr]


@dataclass
class HostConstExpr(Expr):
    """A constant exported by a host module, e.g. ``pyray.PURPLE``."""

    module: str
    name: str


def is_unit(t: IType) -> bool:
    return isinstance(t, UnitT)
