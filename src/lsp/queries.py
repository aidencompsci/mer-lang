"""The LSP query core (dev-notes/plans/lsp.md L-2).

All feature logic lives here so it is testable without pygls attached; the
server handlers stay one-liners. Everything reads the document's side-maps —
`positions.spans` (id(node) -> Span), `resolved.references` (id(name node) ->
Symbol), `typed.expr_types` — and nothing here ever compiles: this module is
a pure query layer, never an emitter.

0-based `Position`/`Span` throughout (positions.py converts from Lark's
1-based coordinates at correlation time).
"""

from dataclasses import dataclass

from src.ast_models import (
    DotChainCallContinuation,
    DotChainExpression,
    DotChainIdentContinuation,
    Expression,
    FunctionCallExpression,
    FunctionDefinition,
    LambdaExpression,
    ParenExpression,
    TypeDefinition,
    UseStatement,
    VarDeclaration,
)
from src.ast_primitives import FcallIdent, Ident, StructInitIdent
from src.codegen.context import ResolvedModule, Scope, Symbol, SymbolKind
from src.codegen.infer import TypedModule
from src.codegen.types import (
    UNKNOWN,
    ExternalType,
    FuncType,
    ModuleType,
    Primitive,
    TypeRef,
    TypeExpr,
    Unknown,
    format_type,
)
from src.lsp.documents import Document, build_document
from src.lsp.modules import (
    module_class_member,
    module_class_members,
    module_member,
    module_members,
)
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
    fallback); for a member access, the field's type or the external
    module member's signature; else the expression's inferred type; else
    None. Markdown fence tagged `mylang` (plan decision #6)."""
    node = node_at(doc, pos)
    if node is None:
        return None
    if (markup := _use_path_hover_markup(doc, node)) is not None:
        return markup
    if isinstance(node, NAME_CLASSES):
        if (sym := _symbol_for(doc, node)) is not None:
            if sym.kind is SymbolKind.BUILTIN:
                # primitive annotation spellings (`age: int`) carry an
                # inferred Primitive type on the name node itself; prefer it
                # over the Python builtin's class doc, then fall back to the
                # builtin signature/doc in value/callee position
                t = doc.typed.expr_types.get(id(node))
                if t is not None and not isinstance(t, Unknown):
                    return _fence(format_type(t))
                if (markup := _builtin_hover_markup(str(node))) is not None:
                    return markup
            body = (
                f"{node}: {format_type(sym.type_)}"
                if sym.type_ is not None
                else f"{node}: {sym.kind.value}"
            )
            return _fence(body)
        if (markup := _member_hover_markup(doc, node)) is not None:
            return markup
        if (markup := _field_decl_hover_markup(doc, node)) is not None:
            return markup
    t = doc.typed.expr_types.get(id(node))
    if t is not None and not isinstance(t, Unknown):
        return _fence(format_type(t))
    return None


def _use_path_hover_markup(doc: Document, node) -> str | None:
    """Hover on the path string of a `use` statement (`use "random"`):
    the string is not a name node and has no symbol, so recognize it
    directly as the imported module."""
    if doc.module is None:
        return None
    for item in doc.module.start:
        if isinstance(item, UseStatement) and (item is node or item.path is node):
            module, _name = item.module_and_name()
            return _fence(f"{module}: module")
    return None


def _builtin_hover_markup(name: str) -> str | None:
    member = module_member("builtins", name)
    if member is None:
        return _fence(f"{name}: builtin")
    markup = _fence(member.label)
    if member.doc:
        markup += f"\n\n{member.doc}"
    return markup


def _member_hover_markup(doc: Document, node) -> str | None:
    """Hover for a member name after `.`: a module member's signature/type
    (from the imported Python module) or a type's field type."""
    found = _chain_receiver_at(doc, node)
    if found is None:
        return None
    recv_t, _kind = found
    name = str(node)
    if isinstance(recv_t, ModuleType):
        member = module_member(recv_t.module, name)
        if member is None:
            return None
        markup = _fence(member.label)
        if member.doc:
            markup += f"\n\n{member.doc}"
        return markup
    if isinstance(recv_t, ExternalType):
        method = _method_symbol_for(doc, recv_t, name)
        if method is not None and method.type_ is not None:
            return _fence(f"{name}: {format_type(method.type_)}")
        member = module_class_member(recv_t.module, recv_t.name, name)
        if member is None:
            return None
        markup = _fence(member.label)
        if member.doc:
            markup += f"\n\n{member.doc}"
        return markup
    if isinstance(recv_t, Primitive):
        method = _method_symbol_for(doc, recv_t, name)
        if method is not None and method.type_ is not None:
            return _fence(f"{name}: {format_type(method.type_)}")
        return None
    if isinstance(recv_t, TypeRef) and recv_t.symbol.kind in TYPE_KINDS:
        fields = doc.typed.field_types.get(id(recv_t.symbol))
        if fields is not None and (t := fields.get(name)) is not None:
            return _fence(f"{name}: {format_type(t)}")
        method = _method_symbol_for(doc, recv_t, name)
        if method is not None and method.type_ is not None:
            return _fence(f"{name}: {format_type(method.type_)}")
    return None


def _method_symbol_for(doc: Document, recv_t: TypeExpr, name: str) -> Symbol | None:
    from src.codegen.context import ReceiverKind

    for fn_sym in doc.resolved.methods.values():
        binding = fn_sym.method
        if binding is None or str(fn_sym.name) != name:
            continue
        if isinstance(recv_t, TypeRef):
            if (
                binding.type_sym is recv_t.symbol
                and binding.kind in (ReceiverKind.INSTANCE, ReceiverKind.CLASS)
            ):
                return fn_sym
        elif isinstance(recv_t, Primitive):
            if binding.kind is ReceiverKind.FREE and binding.type_name == recv_t.name:
                return fn_sym
        elif isinstance(recv_t, ExternalType):
            if (
                binding.kind is ReceiverKind.FREE
                and binding.type_name == f"{recv_t.module}.{recv_t.name}"
            ):
                return fn_sym
    return None


def _chain_receiver_at(doc: Document, node) -> tuple[TypeExpr, str] | None:
    """For a dot-chain member name node, the type of the expression
    immediately to its left and the link kind ('ident' or 'call'). The
    chain start and every intermediate link type were recorded by infer."""
    if doc.module is None:
        return None
    for chain_expr in iter_nodes(doc.module):
        if not isinstance(chain_expr, DotChainExpression):
            continue
        recv_t = doc.typed.expr_types.get(id(chain_expr.start), UNKNOWN)
        chain = chain_expr.chain
        while chain is not None:
            item = chain.item.item
            if isinstance(item, DotChainIdentContinuation):
                if item.ident is node:
                    return recv_t, "ident"
                recv_t = doc.typed.expr_types.get(id(item.ident), UNKNOWN)
                chain = item.chain
            elif isinstance(item, DotChainCallContinuation):
                if item.call.name is node:
                    return recv_t, "call"
                recv_t = doc.typed.expr_types.get(id(item.call), UNKNOWN)
                chain = item.chain
            elif isinstance(item, FunctionCallExpression):
                if item.name is node:
                    return recv_t, "call"
                break
            elif isinstance(item, Ident):
                if item is node:
                    return recv_t, "ident"
                break
            else:
                break
    return None


def _field_decl_hover_markup(doc: Document, node) -> str | None:
    """Hover on a field name in a `type` definition body (`age: int`)."""
    if doc.module is None:
        return None
    for item in doc.module.start:
        if not isinstance(item, TypeDefinition):
            continue
        for prop in item.body.properties:
            if prop.name is not node:
                continue
            sym = doc.resolved.definitions.get(id(item.name))
            if sym is None:
                return None
            fields = doc.typed.field_types.get(id(sym))
            if fields is None or (t := fields.get(str(node))) is None:
                return None
            return _fence(f"{node}: {format_type(t)}")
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
    diagnostic set for TI-5 (dev-notes/plans/diagnostics.md). All of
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
        return _free_methods_of(doc, t.name)
    if isinstance(t, ModuleType):
        return list(module_members(t.module))
    if isinstance(t, ExternalType):
        return [
            member.name for member in module_class_members(t.module, t.name)
        ] + _free_methods_of(doc, f"{t.module}.{t.name}")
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


def _free_methods_of(doc: Document, type_name: str) -> list[str]:
    # FREE methods named for this receiver type: `fn double(self: int)` /
    # `fn add(self: pyray.Vector2, ...)` on a type not defined in this
    # module is the FREE-function sugar (037 corpus, external Python
    # classes are matched by their full `module.Class` path)
    from src.codegen.context import ReceiverKind

    out: list[str] = []
    for fn_sym in doc.resolved.methods.values():
        binding = fn_sym.method
        if binding is None or binding.kind is not ReceiverKind.FREE:
            continue
        if binding.type_name == type_name:
            out.append(str(fn_sym.name))
    return out


# ------------------------------------------------------------- signature help

@dataclass(frozen=True)
class SignatureHint:
    """One call's declared signature, as the editor renders it (SH-1,
    dev-notes/plans/signature-help.md): the full label, per-parameter labels
    for highlighting, and the index of the parameter the cursor sits in
    (None past the last — over-arity is the diagnostics flag's business,
    not signature help's)."""
    label: str
    params: tuple[str, ...]
    active: int | None


def signature_help(doc: Document, pos: Position) -> SignatureHint | None:
    """The hint for a cursor sitting inside a call's parentheses: the
    callee's *declared* signature (annotations only — the same pre-pass
    hover reads), with the active parameter highlighted. A parseable
    document answers from its own calls; one that failed to parse
    (mid-typing) goes through the repair. Every miss is None, never a
    raise: annotation-less callees, unbound names, cursors outside any
    call — all just have no hint."""
    if doc.module is None:
        return _repaired_signature_help(doc, pos)
    call = _call_at(doc, pos)
    if call is None:
        return None
    return _hint_for(doc, call, _explicit_arg_index(doc, call, pos))


def _call_at(doc: Document, pos: Position) -> object | None:
    """The innermost call whose argument list contains pos. Spans can't
    answer this alone: the literal `(` `)` tokens record no spans (an
    empty-args call's span *is* its name's), so each call's argument
    region is bounded textually — the `(` after the callee name, and its
    matching `)`. Innermost = the tightest such region around the
    cursor."""
    pos_off = _offset_of(doc.text, pos)
    best = None
    best_close = -1
    for node in iter_nodes(doc.module):
        if not isinstance(node, FunctionCallExpression):
            continue
        name_span = doc.positions.span_for(node.name)
        if name_span is None:
            continue
        open_off = _open_paren_after(doc.text, _offset_of(doc.text, name_span.end))
        if open_off is None or open_off > pos_off:
            continue
        close_off = _matching_paren(doc.text, open_off)
        if close_off is None or close_off < pos_off:
            continue
        if best is None or close_off < best_close:
            best, best_close = node, close_off
    return best


def _explicit_arg_index(doc: Document, call: FunctionCallExpression, pos: Position) -> int:
    """Index of the argument the cursor sits in: the count of argument
    spans entirely at-or-before the cursor. Named args are approximated
    positionally (SH plan decision #3) — wrong only when named args
    precede positional ones, which the corpus never does."""
    p = (pos.line, pos.column)
    return sum(
        1
        for a in call.args.args
        if (s := doc.positions.span_for(a)) is not None
        and (s.end.line, s.end.column) <= p
    )


def _receiver_implicit(doc: Document, call: FunctionCallExpression) -> bool:
    """Is this a chain call (`recv.f(args)` / `recv?f(args)`)? The receiver
    occupies the callee's first parameter (`self: T` / `type: T` / FREE
    sugar), so the caller's explicit arguments start one parameter later.
    Detection is textual: the chain's `.`/`?` is the character before the
    callee name."""
    name_span = doc.positions.span_for(call.name)
    if name_span is None or name_span.start.column == 0:
        return False
    lines = doc.text.split("\n")
    if name_span.start.line >= len(lines):
        return False
    return lines[name_span.start.line][name_span.start.column - 1] in ".?"


def _hint_for(
    doc: Document, call: FunctionCallExpression, explicit: int
) -> SignatureHint | None:
    """The hint off a resolved call: the callee symbol's declared
    `FuncType`, labeled with the definition's parameter *names*
    (`format_type` alone drops them)."""
    sym = doc.resolved.references.get(id(call.name))
    if sym is None or not isinstance(sym.type_, FuncType):
        recv = _chain_receiver_at(doc, call.name)
        if recv is not None:
            sym = _method_symbol_for(doc, recv[0], str(call.name))
    if sym is None or not isinstance(sym.type_, FuncType):
        return None
    active = explicit + (1 if _receiver_implicit(doc, call) else 0)
    if active >= len(sym.type_.params):
        active = None
    params = tuple(
        _param_label(name, t)
        for name, t in zip(_param_names(doc, sym), sym.type_.params)
    )
    ret = sym.type_.ret
    label = f"{sym.name}({', '.join(params)})"
    if not isinstance(ret, Unknown):
        label += f" -> {format_type(ret)}"
    return SignatureHint(label, params, active)


def _param_names(doc: Document, sym: Symbol) -> list[str]:
    """The definition's parameter names, positional — `Symbol.node` is the
    *name* node, so the FunctionDefinition (or let-bound lambda) is found by
    matching the definition-site symbol."""
    for node in iter_nodes(doc.module):
        if isinstance(node, FunctionDefinition) and doc.resolved.definitions.get(
            id(node.name)
        ) is sym:
            return [str(a.name) for a in node.args.args]
        if isinstance(node, VarDeclaration) and any(
            doc.resolved.definitions.get(id(ident)) is sym
            for ident in node.idents.patterns
        ):
            value = node.expr
            while isinstance(value, (Expression, ParenExpression)):
                value = value.expr
            if isinstance(value, LambdaExpression):
                return [str(name) for name in value.params.names]
    return []


def _param_label(name: str, t: TypeExpr) -> str:
    # an Unknown parameter type renders as the bare name — never a lie
    # about what the pass knows
    if isinstance(t, Unknown):
        return name
    return f"{name}: {format_type(t)}"


def _repaired_signature_help(doc: Document, pos: Position) -> SignatureHint | None:
    """Mid-typing path (the document didn't parse): the innermost
    enclosing call paren around the cursor names a call; splice its
    partial argument list shut, re-parse, and answer off the repaired
    document — with the active index counted over the *original* text
    (the repaired args are gone by construction)."""
    cursor = _offset_of(doc.text, pos)
    call_paren = _enclosing_call_paren(doc.text, cursor)
    if call_paren is None:
        return None
    commas = _top_level_commas(doc.text, call_paren, cursor)
    rdoc = _repair_doc(doc, call_paren, cursor)
    if rdoc is None:
        return None
    call = _call_at(rdoc, _position_of(rdoc.text, call_paren))
    if call is None:
        return None
    return _hint_for(rdoc, call, commas)


def _enclosing_call_paren(text: str, cursor_off: int) -> int | None:
    """Offset of the `(` opening the innermost call-paren region around
    the cursor — closed or not (closed-but-unparseable is the trailing-
    comma case). Brackets nest, strings are skipped, and the token before
    the `(` must name the callee."""
    pairs: list[tuple[int, int]] = []  # (open offset, close offset | -1 unclosed)
    stack: list[int] = []
    in_str = False
    i = 0
    while i < len(text):
        ch = text[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "(":
            stack.append(i)
        elif ch == ")" and stack:
            pairs.append((stack.pop(), i))
        i += 1
    pairs.extend((open_off, -1) for open_off in stack)  # unclosed to EOF
    innermost = min(
        (
            (close, -open_off)
            for open_off, close in pairs
            if open_off <= cursor_off and (close == -1 or close >= cursor_off)
        ),
        default=None,
    )
    if innermost is None:
        return None
    open_off = -innermost[1]
    j = open_off - 1
    while j >= 0 and text[j].isspace():
        j -= 1
    ident_end = j + 1
    while j >= 0 and (text[j].isalnum() or text[j] == "_"):
        j -= 1
    if j + 1 == ident_end:
        return None  # nothing name-shaped before the paren: not a call
    return open_off


def _top_level_commas(text: str, open_off: int, cursor_off: int) -> int:
    """Commas between the call's `(` and the cursor at argument depth —
    the cursor's argument index, mid-typing."""
    depth = 0
    in_str = False
    n = 0
    i = open_off + 1
    while i < cursor_off:
        ch = text[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            n += 1
        i += 1
    return n


def _repair_doc(doc: Document, paren_off: int, cursor_off: int) -> Document | None:
    """The spliced-shut repair (SH plan decision #5): `text[:paren] +
    "()" + text[cursor:]` keeps the trailing text so later definitions
    survive, falling back to truncating at the call when the splice
    won't parse (the remainder starts mid-token). The repaired document
    is throwaway — no store entry, it exists only to resolve the callee."""
    for candidate in (
        doc.text[:paren_off] + "()" + doc.text[cursor_off:],
        doc.text[:paren_off] + "()",
    ):
        repaired = build_document(doc.uri, candidate)
        if repaired.module is not None:
            return repaired
    return None


def _offset_of(text: str, pos: Position) -> int:
    lines = text.split("\n")
    return sum(len(lines[i]) + 1 for i in range(pos.line)) + pos.column


def _position_of(text: str, off: int) -> Position:
    return Position(text.count("\n", 0, off), off - (text.rfind("\n", 0, off) + 1))


def _open_paren_after(text: str, off: int) -> int | None:
    i = off
    while i < len(text) and text[i].isspace():
        i += 1
    return i if i < len(text) and text[i] == "(" else None


def _matching_paren(text: str, open_off: int) -> int | None:
    depth = 0
    in_str = False
    i = open_off
    while i < len(text):
        ch = text[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None
    return out