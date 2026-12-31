from dataclasses import dataclass, field
from enum import Enum
from keyword import iskeyword
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING

from lark.ast_utils import Ast

if TYPE_CHECKING:
    from src.codegen.types import TypeExpr


class SymbolKind(Enum):
    FUNCTION = "function"
    TYPE = "type"
    TYPE_TAG = "type_tag"
    TYPE_ALIAS = "type_alias"
    LOCAL = "local"
    MODULE = "module"
    BUILTIN = "builtin"


@dataclass
class Symbol:
    name: str          # source-level name
    kind: SymbolKind
    scope: "Scope"
    node: Ast | None    # the defining node; None for synthetic builtins
    py_name: str       # emitted (mangled) name
    # set by the resolver on a function whose first arg is `self: T` /
    # `type: T` (see MethodBinding); None on every other symbol
    method: "MethodBinding | None" = None
    # set by the inference pass (src/codegen/infer.py): the symbol's
    # declared or inferred type; None until inference runs. A string
    # annotation because types.py imports this module for Symbol — the
    # name resolves only under TYPE_CHECKING below.
    type_: "TypeExpr | None" = None
    # for MODULE symbols: the dotted Python module path from the use
    # statement (`use "core:fmt"` -> "core.fmt"); None otherwise
    module: str | None = None


@dataclass
class MethodBinding:
    """Marks a module-level fn as a method of its first arg's annotated
    type. Two cases:

    - base: the receiver type is defined in this module (type_sym is set,
      kind INSTANCE/CLASS) -> the fn is attached to the emitted class after
      every definition and becomes a real method (`User().get_age()` works
      for Python users).
    - alt: the receiver type is builtin/imported/otherwise not defined here
      (type_sym is None, kind FREE) -> there is no class we own to attach
      to, so the fn stays a plain function but the resolver renames it
      `T_fn` (type_name records the canonical receiver type: `int`,
      `pyray.Vector2`; the emitted prefix uses the short class name), and
      `recv.fn(args)` at call sites is sugar for `T_fn(recv, args)`."""

    type_sym: "Symbol | None"
    kind: "ReceiverKind"
    type_name: str = ""
    # the FunctionDefinition itself, so the receiver type's emit_code can
    # nest the def in its class body (base case)
    node: Ast | None = None


@dataclass
class Scope:
    parent: "Scope | None" = None
    symbols: dict[str, Symbol] = field(default_factory=dict)

    def declare(self, sym: Symbol) -> None:
        self.symbols[sym.name] = sym

    def lookup(self, name: str) -> Symbol | None:
        if (sym := self.symbols.get(name)) is not None:
            return sym
        if self.parent is not None:
            return self.parent.lookup(name)
        return None

    def is_visible(self, name: str) -> bool:
        return self.lookup(name) is not None


@dataclass(frozen=True)
class ResolvedModule:
    scopes: Mapping[int, Scope]        # id(node introducing a scope) -> Scope
    references: Mapping[int, Symbol]   # id(Ident/FcallIdent/StructInitIdent) -> Symbol
    definitions: Mapping[int, Symbol]  # id(defining node) -> Symbol
    # every method-marked function symbol, in module order — Start.emit_code
    # uses this to emit the attachment lines after all definitions
    methods: Mapping[int, Symbol]
    # id(unresolved name node) -> message; non-fatal by design: the corpus
    # freely references undefined names, so resolve records and continues
    errors: Mapping[int, str]


class ReceiverKind(Enum):
    INSTANCE = "instance"  # first arg `self: T`
    CLASS = "class"        # first arg `type: T`
    FREE = "free"          # first arg `self`/`type`-conventionally a receiver,
                           # but the annotated type is not defined in this
                           # module: the fn stays a plain function (the `alt`
                           # case; `recv.fn(args)` is sugar)


@dataclass
class EmitContext:
    resolved: ResolvedModule
    operator_table: Mapping[str, str]
    indent: int = 0
    _used_names: set[str] = field(default_factory=set)
    _fresh_counter: int = 0
    # hoisted block functions collected while emitting, as *relative*
    # lines (0-indent def header, indented body); flushed by the enclosing
    # statement container via take_hoisted, which prefixes the flush site's
    # indentation — so a hoisted def nests correctly wherever it lands
    hoisted: list[list[str]] = field(default_factory=list)
    # enclosing `for` bodies while emitting statements; `break` / `continue`
    # emit only when > 0 (a clear error instead of a Python SyntaxError).
    # Kept by indented(), zeroed by relative(): a hoisted block becomes its
    # own Python function, so loop control cannot cross into it.
    loop_depth: int = 0

    def indented(self) -> "EmitContext":
        return EmitContext(
            resolved=self.resolved,
            operator_table=self.operator_table,
            indent=self.indent + 1,
            _used_names=self._used_names,
            _fresh_counter=self._fresh_counter,
            hoisted=self.hoisted,
            loop_depth=self.loop_depth,
        )

    def relative(self) -> "EmitContext":
        """A context with indent reset to 0 for building a hoisted def's
        body; shares fresh-name state and the hoist buffer."""
        return EmitContext(
            resolved=self.resolved,
            operator_table=self.operator_table,
            indent=0,
            _used_names=self._used_names,
            _fresh_counter=self._fresh_counter,
            hoisted=self.hoisted,
            loop_depth=0,
        )

    def fresh(self, base: str) -> str:
        while True:
            self._fresh_counter += 1
            name = f"__mylang_{base}_{self._fresh_counter}"
            if name not in self._used_names:
                self._used_names.add(name)
                return name

    def mangled(self, name: Ast) -> str:
        """Emitted name for a terminal (Ident/FcallIdent/StructInitIdent):
        the symbol's py_name if the resolver recorded a reference, else the
        source name. Python keywords get a trailing underscore so the output
        stays parseable (`type` -> `type_`)."""
        key = str(name)
        if (sym := self.resolved.references.get(id(name))) is not None:
            key = sym.py_name
        return f"{key}_" if iskeyword(key) else key

    def symbol_for(self, node: Ast) -> Symbol:
        sym = self.resolved.references.get(id(node))
        if sym is None:
            raise KeyError(f"no symbol for {node!r}")
        return sym  # pyright: ignore[reportUnknownVariableType, reportReturnType]

    def block_name(self, base: str = "block") -> str:
        while True:
            self._fresh_counter += 1
            name = f"__mylang_{base}_{self._fresh_counter}"
            if name not in self._used_names:
                self._used_names.add(name)
                return name

    def register_hoisted(self, lines: list[str]) -> None:
        self.hoisted.append(lines)

    def take_hoisted(self, target_indent: int) -> list[str]:
        pad = "    " * target_indent
        out: list[str] = []
        for lines in self.hoisted:
            out.extend((pad + ln if ln else ln) for ln in lines)
        self.hoisted.clear()
        return out


def emit_block_stmts(ctx: EmitContext, exprs: list) -> tuple[list[str], str | None]:
    """Emit a sequence of expressions as statements; returns (lines, value)
    where value is the last expression's value expression (None if it had
    none). Callers decide what the value is for: `return` in a function
    body, a temp assignment in if/for/match, nothing for plain statements.
    A pure expression with no statement form still emits as an expression
    statement — side effects and errors must survive."""
    pad = "    " * ctx.indent
    lines: list[str] = []
    if not exprs:
        return [], None
    for expr in exprs[:-1]:
        stmt_lines, value = expr.emit_stmt(ctx)
        lines += ctx.take_hoisted(ctx.indent) + stmt_lines
        if value is not None and not stmt_lines:
            lines.append(f"{pad}({value})")
    stmt_lines, value = exprs[-1].emit_stmt(ctx)
    lines += ctx.take_hoisted(ctx.indent) + stmt_lines
    return lines, value


def _hoist_def(
    ctx: EmitContext,
    base: str,
    params: str,
    emit_body: Callable[[EmitContext], tuple[list[str], str | None]],
    *,
    call: bool,
) -> str:
    """Shared def-hoisting for expression-position blocks (called) and
    lambdas (returned as a function object)."""
    name = ctx.block_name(base)
    header = f"def {name}({params}):"
    rel = ctx.relative()
    # defs already pending in the buffer belong to the *enclosing* emission
    # (e.g. a sibling ternary branch) and must flush at the outer site;
    # only defs registered while emitting this block's body nest inside it
    pending = list(ctx.hoisted)
    ctx.hoisted.clear()
    stmt_lines, value = emit_body(rel)
    inner = ctx.take_hoisted(0)
    ctx.hoisted.extend(pending)
    # nested defs must precede the statements that reference them
    body_lines = list(inner) + list(stmt_lines)
    if value is not None:
        body_lines.append(f"return {value}")
    if not body_lines:
        body_lines = ["pass"]
    ctx.register_hoisted([header] + _indent_all(body_lines, 1))
    return f"{name}()" if call else name


def hoist_stmt(ctx: EmitContext, node: Ast) -> str:
    """Hoist a statement-shaped node (assignment, for, block, ...) into a
    named function and return the call expression for use in expression
    position (dev-notes/plans/codegen.md: hoisting, always)."""
    return _hoist_def(
        ctx,
        "block",
        "",
        lambda rel: node.emit_stmt(rel),  # pyright: ignore[reportAttributeAccessIssue]
        call=True,
    )


def hoist_lambda(ctx: EmitContext, params: str, body: Ast) -> str:
    """Hoist a lambda body into a nested def just before its use site and
    return the *function object* name (not a call) for expression position."""
    return _hoist_def(
        ctx,
        "lambda",
        params,
        lambda rel: body.emit_stmt(rel),  # pyright: ignore[reportAttributeAccessIssue]
        call=False,
    )


def _indent_all(lines: list[str], levels: int) -> list[str]:
    pad = "    " * levels
    return [pad + ln if ln else ln for ln in lines]
