"""The LSP query core (docs/plans/lsp.md L-2).

All feature logic lives here so it is testable without pygls attached; the
server handlers stay one-liners. Everything reads the document's side-maps —
`positions.spans` (id(node) -> Span), `resolved.references` (id(name node) ->
Symbol), `typed.expr_types` — and nothing here ever compiles: this module is
a pure query layer, never an emitter.

0-based `Position`/`Span` throughout (positions.py converts from Lark's
1-based coordinates at correlation time).
"""

from src.ast_primitives import FcallIdent, Ident, StructInitIdent
from src.codegen.context import ResolvedModule, Scope, Symbol, SymbolKind
from src.codegen.infer import TypedModule
from src.codegen.types import (
    FuncType,
    Primitive,
    TypeRef,
    TypeExpr,
    Unknown,
    format_type,
)
from src.lsp.documents import Document, build_document
from src.positions import Position, PositionMap, Span

NAME_CLASSES = (Ident, FcallIdent, StructInitIdent)
TYPE_KINDS = (SymbolKind.TYPE, SymbolKind.TYPE_TAG, SymbolKind.TYPE_ALIAS)


# --------------------------------------------------------------- cursor → node

def node_at(doc: Document, pos: Position) -> object | None:
    """Innermost node whose span contains pos. Ties between equally tight
    spans go to name nodes: hovering a usage lands on the name, not the
    wrapping expression. Linear scan over `positions.spans` — corpus scale
    (no interval tree in v1, per the plan)."""
    if doc.module is None:
        return None
    best_node = None
    best_span: Span | None = None
    for node in iter_nodes(doc.module):
        span = doc.positions.span_for(node)
        if span is None or not _contains(span, pos):
            continue
        if best_span is None or _tighter(doc, node, span, best_node, best_span):
            best_node, best_span = node, span
    return best_node


def _tighter(
    doc: Document, node, span: Span, best_node, best_span: Span
) -> bool:
    """Is `node` a better pick than the current best? A strictly tighter
    span wins; on equal spans a name node wins over a non-name (the
    InfixOperatorExpression and its `self` operand tie only when the
    cursor is inside both — and then the name is what the user means)."""
    node_area = _area(span)
    best_area = _area(best_span)
    if node_area != best_area:
        return node_area < best_area
    return isinstance(node, NAME_CLASSES) and not isinstance(best_node, NAME_CLASSES)


def _area(span: Span) -> tuple[int, int]:
    return (span.end.line - span.start.line, span.end.column - span.start.column)


def iter_nodes(node):
    """Depth-first over every reachable AST node, terminal values included
    (Ident/Int/... — str/int subclasses, no dataclass fields)."""
    if node is None:
        return
    yield node
    if isinstance(node, NAME_CLASSES) or not hasattr(node, "__dataclass_fields__"):
        return
    for field in node.__dataclass_fields__.values():
        value = getattr(node, field.name)
        if isinstance(value, (list, tuple)) or (
            hasattr(value, "__iter__") and not isinstance(value, (str, bytes))
        ):
            try:
                values = list(value)
            except TypeError:
                values = []
        else:
            values = [value] if value is not None else []
        for child in values:
            yield from iter_nodes(child)


def _contains(span: Span, pos: Position) -> bool:
    if pos.line < span.start.line or pos.line > span.end.line:
        return False
    if pos.line == span.start.line and pos.column < span.start.column:
        return False
    if pos.line == span.end.line and pos.column >= span.end.column:
        return False
    return True


def symbol_at(doc: Document, pos: Position) -> Symbol | None:
    """The symbol a name at pos resolves to; None when the node under the
    cursor is not a name or is unbound. `references` covers uses and
    function-definition names (the resolver records those); every other
    definition site — `let` bindings, type names, args — is in
    `definitions`, so both maps are consulted."""
    node = node_at(doc, pos)
    if node is None or not isinstance(node, NAME_CLASSES):
        return None
    return _symbol_for(doc, node)


def _symbol_for(doc: Document, node) -> Symbol | None:
    return doc.resolved.references.get(id(node)) or doc.resolved.definitions.get(id(node))


# ------------------------------------------------------------- hover

def hover_markup(doc: Document, pos: Position) -> str | None:
    """`name: Type` for a name (its symbol's `type_`, else kind as a
    fallback); else the expression's inferred type; else None. Markdown
    fence tagged `mylang` (plan decision #6)."""
    node = node_at(doc, pos)
    if node is None:
        return None
    if isinstance(node, NAME_CLASSES):
        if (sym := _symbol_for(doc, node)) is not None:
            body = (
                f"{node}: {format_type(sym.type_)}"
                if sym.type_ is not None
                else f"{node}: {sym.kind.value}"
            )
            return _fence(body)
    t = doc.typed.expr_types.get(id(node))
    if t is not None and not isinstance(t, Unknown):
        return _fence(format_type(t))
    return None


def _fence(body: str) -> str:
    return f"```mylang\n{body}\n```"


# ------------------------------------------------------------- go to definition

def definition_location(doc: Document, sym: Symbol) -> Span | None:
    """Span of the symbol's defining name node — for a LOCAL its
    let/arg/match-bind site, for module symbols their module-level
    definition site. `Symbol.node` *is* the name node the resolver bound,
    so its span is the definition's span."""
    return doc.positions.span_for(sym.node)


def references_of(doc: Document, sym: Symbol) -> list[Span]:
    """Every span of every name node resolving to sym — definition site
    included (LSP convention). Both maps: uses live in `references`,
    non-fn definition sites in `definitions`. Linear scan at corpus scale."""
    out: list[Span] = []
    if doc.module is None:
        return out
    for node in iter_nodes(doc.module):
        if not isinstance(node, NAME_CLASSES):
            continue
        if _symbol_for(doc, node) is sym and (span := doc.positions.span_for(node)) is not None:
            out.append(span)
    return out


# ------------------------------------------------------------- diagnostics

def type_diagnostics(doc: Document) -> list[tuple[Span, str]]:
    """(span, message) per recorded type error, sorted by position — the
    diagnostic set for TI-5 (docs/plans/diagnostics.md). All of
    `typed.type_errors`, unfiltered (decision #7: the corpus audit found
    only real errors, so no suppression list); the empty document answers
    [] without raising (the placeholder contract). `err()` records by
    id(node), so the walk goes over the tree's own nodes."""
    out: list[tuple[Span, str]] = []
    if doc.module is None:
        return out
    for node in iter_nodes(doc.module):
        message = doc.typed.type_errors.get(id(node))
        if message is None:
            continue
        span = doc.positions.span_for(node)
        if span is None:
            # both current err() sites pass name terminals (always
            # spanned), but a future site on a no-token rule must not
            # break the server — skip, never raise
            continue
        out.append((span, message))
    out.sort(key=lambda s: (s[0].start.line, s[0].start.column))
    return out


# ------------------------------------------------------------- completion

def member_completions(doc: Document, pos: Position) -> list[str]:
    """After `.`: the receiver type's members. TypeRef → its definition's
    fields + attached methods (INSTANCE and CLASS); Primitive → the FREE
    methods named for that primitive; anything else → [] (plan decision #4:
    member completion only in v1)."""
    found = _receiver_doc_at(doc, pos)
    if found is None:
        return []
    receiver, repaired_doc = found
    return sorted(set(_members_of(repaired_doc, receiver)))


def _receiver_doc_at(doc: Document, pos: Position) -> tuple[TypeExpr, Document] | None:
    """The receiver type for a cursor sitting after (or inside the partial
    word following) a `.`: the typed expression ending at the last `.`
    before the cursor. `user.|` mid-typing cannot parse, so the partial word
    after that `.` is dropped, the repaired text re-parsed, and the
    innermost *typed* expression ending exactly at the `.` is the
    receiver. No `.` on the line before the cursor → None.

    Returns the repaired document alongside the type — member lookup reads
    `field_types`/`methods`, which are keyed by the *repaired* parse's
    symbol ids, not the original document's."""
    lines = doc.text.split("\n")
    line = lines[pos.line]
    before = line[: pos.column].rstrip()
    dot = before.rfind(".")
    if dot < 0:
        return None
    receiver_end = Position(pos.line, dot)
    # repair: when nothing or a partial member word follows the `.` on the
    # cursor's line (`user.|` / `user.|ag`), cut the line at the `.` — the
    # receiver expression ends right before it, and `user.` alone cannot
    # parse (DOT then `}`). A structured remainder (`get_age()`) parses as
    # a complete chain and is kept as-is.
    remainder = line[dot + 1 :]
    stripped = remainder.rstrip()
    if not stripped or all(ch.isalnum() or ch == "_" for ch in stripped):
        repaired_lines = list(lines)
        repaired_lines[pos.line] = line[:dot]
    else:
        repaired_lines = list(lines)
    repaired = "\n".join(repaired_lines)
    from src.parsing import parse_string_with_positions
    from src.codegen.resolver import resolve
    from src.codegen.infer import infer

    try:
        module2, pm2 = parse_string_with_positions(repaired)
        resolved2 = resolve(module2)
        typed2 = infer(module2, resolved2)
    except Exception:
        return None
    best: TypeExpr | None = None
    best_area: tuple[int, int] | None = None
    for node in iter_nodes(module2):
        span = pm2.span_for(node)
        if span is None or span.end != receiver_end:
            continue
        t = typed2.expr_types.get(id(node))
        if t is None:
            continue
        if best_area is None or _area(span) < best_area:
            best, best_area = t, _area(span)
    if best is None:
        return None
    return best, Document(doc.uri, repaired, module2, pm2, resolved2, typed2)


def _members_of(doc: Document, t: TypeExpr) -> list[str]:
    from src.codegen.context import ReceiverKind

    if isinstance(t, TypeRef):
        if t.symbol.kind not in TYPE_KINDS:
            return []
        return list(_fields_of(doc, t.symbol)) + _methods_of(doc, t.symbol)
    if isinstance(t, Primitive):
        return _free_methods_of(doc, t)
    return []


def _fields_of(doc: Document, sym: Symbol) -> list[str]:
    # the definition's property names (their types live in
    # typed.field_types — hover on a field can render them later)
    return list(doc.typed.field_types.get(id(sym), {}))


def _methods_of(doc: Document, sym: Symbol) -> list[str]:
    # methods attached to this type: module-level fns whose MethodBinding
    # names this symbol and binds INSTANCE or CLASS
    from src.codegen.context import ReceiverKind

    out: list[str] = []
    for fn_sym in doc.resolved.methods.values():
        binding = fn_sym.method
        if binding is None or binding.kind not in (ReceiverKind.INSTANCE, ReceiverKind.CLASS):
            continue
        if binding.type_sym is None or binding.type_sym is not sym:
            continue
        out.append(str(fn_sym.name))
    return out


def _free_methods_of(doc: Document, t: Primitive) -> list[str]:
    # FREE methods named for this primitive: `fn double(self: int)` with
    # int builtin (not module-defined) is the 037 corpus's sugar
    from src.codegen.context import ReceiverKind

    out: list[str] = []
    for fn_sym in doc.resolved.methods.values():
        binding = fn_sym.method
        if binding is None or binding.kind is not ReceiverKind.FREE:
            continue
        if binding.type_name == t.name:
            out.append(str(fn_sym.name))
    return out