from dataclasses import dataclass, field
from enum import Enum
from keyword import iskeyword
from collections.abc import Mapping

from lark.ast_utils import Ast


class SymbolKind(Enum):
    FUNCTION = "function"
    TYPE = "type"
    TYPE_TAG = "type_tag"
    TYPE_ALIAS = "type_alias"
    LOCAL = "local"


@dataclass
class Symbol:
    name: str          # source-level name
    kind: SymbolKind
    scope: "Scope"
    node: Ast          # the defining node
    py_name: str       # emitted (mangled) name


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
    # id(unresolved name node) -> message; non-fatal by design: the corpus
    # freely references undefined names, so resolve records and continues
    errors: Mapping[int, str]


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

    def indented(self) -> "EmitContext":
        return EmitContext(
            resolved=self.resolved,
            operator_table=self.operator_table,
            indent=self.indent + 1,
            _used_names=self._used_names,
            _fresh_counter=self._fresh_counter,
            hoisted=self.hoisted,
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

    def block_name(self) -> str:
        self._fresh_counter += 1
        name = f"__mylang_block_{self._fresh_counter}"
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


def hoist_stmt(ctx: EmitContext, node: Ast) -> str:
    """Hoist a statement-shaped node (assignment, for, block, ...) into a
    named function and return the call expression for use in expression
    position (docs/plans/codegen.md: hoisting, always)."""
    name = ctx.block_name()
    header = f"def {name}():"
    rel = ctx.relative()
    stmt_lines, value = node.emit_stmt(rel)  # pyright: ignore[reportAttributeAccessIssue]
    body_lines = list(stmt_lines)
    body_lines += ctx.take_hoisted(0)
    if value is not None:
        body_lines.append(f"return {value}")
    if not body_lines:
        body_lines = ["pass"]
    ctx.register_hoisted([header] + _indent_all(body_lines, 1))
    return f"{name}()"


def _indent_all(lines: list[str], levels: int) -> list[str]:
    pad = "    " * levels
    return [pad + ln if ln else ln for ln in lines]
