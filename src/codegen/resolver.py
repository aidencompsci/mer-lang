"""resolve(Start) -> ResolvedModule: one typed top-down walk answering, for
every name in the tree, what it is and where it came from.

The walk fills a private mutable accumulator that is frozen into a
ResolvedModule at the end. Side-maps are keyed by id(node); they are valid
only for the exact tree walked — one parse, one resolve, one desugar, one
emit, in that order, on the same objects (see docs/plans/codegen.md).

Unbound names are recorded in `errors` and the walk continues: the example
corpus freely references names it never defines, so the resolver reports
rather than aborts. The same records become LSP diagnostics later.
"""

from dataclasses import dataclass, field

from src.ast_models import (
    AssignableChainItem,
    DestructuringPattern,
    DotChainItem,
    Expression,
    ExpressionBodyBlock,
    ForBindingExpression,
    ForExpression,
    FunctionArg,
    FunctionCallExpression,
    FunctionCallNamedArg,
    FunctionDefinition,
    IfExpression,
    InitializationParamNamed,
    MatchExpression,
    MatchExpressionCase,
    TypeAnnotation,
    TypeDefinition,
    TypeDefinitionAlias,
    TypeDefinitionTag,
    TypeInitializationBodyProperty,
    VarDeclaration,
)
from src.ast_primitives import FcallIdent, Ident, StructInitIdent
from src.codegen.context import ResolvedModule, Scope, Symbol, SymbolKind

RESERVED_PREFIX = "__mylang_"


@dataclass
class _Acc:
    scopes: dict[int, Scope] = field(default_factory=dict)
    references: dict[int, Symbol] = field(default_factory=dict)
    definitions: dict[int, Symbol] = field(default_factory=dict)
    errors: dict[int, str] = field(default_factory=dict)
    module: Scope = field(default_factory=Scope)

    def bind(self, name_node, kind: SymbolKind, scope: Scope, defining: object | None, py_name: str | None = None) -> Symbol:
        sym = Symbol(
            name=str(name_node),
            kind=kind,
            scope=scope,
            node=name_node,
            py_name=py_name or str(name_node),
        )
        scope.declare(sym)
        self.scopes.setdefault(id(scope), scope)
        if defining is not None:
            self.definitions[id(name_node)] = sym
        return sym

    def reference(self, name_node, scope: Scope) -> None:
        if (sym := scope.lookup(str(name_node))) is not None:
            self.references[id(name_node)] = sym
        else:
            self.errors[id(name_node)] = f"unbound name: {name_node}"


def _walk_generics(acc: _Acc, generics, scope: Scope) -> None:
    # generic parameters `type Result[T, E]` / `fn get[T, E]` bind type
    # variables; uses inside annotations resolve against them
    if generics is None or generics.generics is None:
        return
    for ident in generics.generics.generics:
        acc.bind(ident, SymbolKind.LOCAL, scope, defining=ident)


def _walk_type_definition_ish(acc: _Acc, node, scope: Scope) -> None:
    _walk_generics(acc, node.generics, scope)
    body = getattr(node, "body", None) or getattr(node, "aliasing_type", None)
    for value in _child_values(body):
        _walk_type_annotation(acc, value, scope)


def resolve(module) -> ResolvedModule:
    acc = _Acc()
    acc.scopes[id(acc.module)] = acc.module

    # --- module scope population (definitions) ---
    for item in module.start:
        if isinstance(item, FunctionDefinition):
            acc.bind(item.name, SymbolKind.FUNCTION, acc.module, defining=item)
        elif isinstance(item, (TypeDefinition, TypeDefinitionTag, TypeDefinitionAlias)):
            kind = {
                TypeDefinition: SymbolKind.TYPE,
                TypeDefinitionTag: SymbolKind.TYPE_TAG,
                TypeDefinitionAlias: SymbolKind.TYPE_ALIAS,
            }[type(item)]
            acc.bind(item.name, kind, acc.module, defining=item)

    for name, sym in list(acc.module.symbols.items()):
        if name.startswith(RESERVED_PREFIX):
            raise ValueError(
                f"definitions starting {RESERVED_PREFIX} are reserved for the "
                f"backend: {name}"
            )

    # --- walk ---
    for item in module.start:
        _walk_any(acc, item, acc.module)

    return ResolvedModule(acc.scopes, acc.references, acc.definitions, acc.errors)


def _new_scope(acc: _Acc, node: object, parent: Scope) -> Scope:
    scope = Scope(parent=parent)
    acc.scopes[id(node)] = scope
    return scope


# ---------------------------------------------------------------- name nodes

def _is_name(x) -> bool:
    return isinstance(x, (Ident, FcallIdent, StructInitIdent))


def _walk_name(acc: _Acc, node, scope: Scope) -> None:
    if isinstance(node, Ident):
        acc.reference(node, scope)
    elif isinstance(node, (FcallIdent, StructInitIdent)):
        acc.reference(node, scope)
        # a call/init of a function/type name is also a use, but the node is
        # the name itself; already recorded above.


def _walk_type_annotation(acc: _Acc, ann, scope: Scope) -> None:
    # annotations are checked for shape, not truth: a named error type or a
    # RawTypeAnnotation may or may not resolve, and either is fine (the
    # corpus uses undefined types like `int`, `string` as annotations).
    # Unresolved idents inside annotations are *not* errors.
    if ann is None:
        return
    if isinstance(ann, TypeAnnotation):
        _walk_type_annotation(acc, ann.annot, scope)
        _walk_type_annotation(acc, ann.maybe, scope)
        return
    if isinstance(ann, Expression):
        # TypeTypeAnnotation fields and InitializationParamNamed carry
        # Expressions; walk them for names
        _walk_any(acc, ann.expr, scope)
        return
    if _is_name(ann):
        # record if it resolves; unbound annotation names are fine
        if (sym := scope.lookup(str(ann))) is not None:
            acc.references[id(ann)] = sym
        return
    if not getattr(ann, "__dataclass_fields__", None):
        # plain leaves: '?', operator strings, numbers — nothing to record
        return
    # structural nodes (function type annotations, tag bodies, generics,
    # tuple types, maybe-markers...): recurse via the ordinary walk, which
    # ignores non-name leaves
    for value in _child_values(ann):
        _walk_type_annotation(acc, value, scope)


# ---------------------------------------------------------------- generic walk

def _child_values(node):
    """Yield a node's *direct* children (field values, recursing only
    through lists and Repeater wrappers), so the walk visits every
    intermediate node rather than only the leaves. Note terminal classes
    like Ident carry an *empty* __dataclass_fields__ (a pydantic side
    effect), so emptiness — not mere presence — is what distinguishes a
    leaf."""
    if node is None:
        return
    if isinstance(node, (list, tuple)):
        for v in node:
            yield v
        return
    if (fields := getattr(node, "__dataclass_fields__", None)):
        for f in fields:
            yield getattr(node, f)
        return
    if hasattr(node, "values"):
        # Repeater-style wrapper: the list lives in .values
        yield from node.values
        return
    yield node


def _walk_any(acc: _Acc, node, scope: Scope) -> None:
    if node is None:
        return
    if isinstance(node, (list, tuple)):
        for v in node:
            _walk_any(acc, v, scope)
        return
    if _is_name(node):
        # Ident & friends are str subclasses: this check must precede the
        # plain-str early return below
        _walk_name(acc, node, scope)
        return
    if not getattr(node, "__dataclass_fields__", None):
        # plain strings, operator tokens, and terminal primitives
        # (Ident/Int/... carry an empty __dataclass_fields__): nothing to walk
        return

    # ---- no-name-lookup zones: attribute accesses in chains ----
    # A chain item after a dot is a property access, not a variable
    # reference; recording it as a lookup would produce bogus unbound errors
    # for every field name.
    if isinstance(node, (DotChainItem, AssignableChainItem)):
        return

    if isinstance(node, (InitializationParamNamed, TypeInitializationBodyProperty)):
        # struct-init / map-literal property keys: `User{name: e}` /
        # `map{a: e}` — the key names a field, not a variable; only the
        # value expression is walked
        _walk_any(acc, node.type if isinstance(node, InitializationParamNamed) else node.expr, scope)
        return

    if isinstance(node, FunctionCallNamedArg):
        # named call argument `f(named: e)` — the key is a parameter name,
        # not a variable
        _walk_any(acc, node.expr, scope)
        return

    if isinstance(node, FunctionArg) and isinstance(getattr(node, "name", None), Ident):
        # FunctionArg appears in two roles: a function parameter (bound by
        # the FunctionDefinition handler before we ever get here) and a
        # type-definition property (a field key, never a variable). A
        # FunctionArg reaching the generic walk is the second kind.
        _walk_type_annotation(acc, node.type, scope)
        return

    # ---- scopes introduced by specific nodes ----
    if isinstance(node, FunctionDefinition):
        fn_scope = _new_scope(acc, node, scope)
        _walk_generics(acc, node.generics, fn_scope)
        for arg in node.args.args:
            acc.bind(arg.name, SymbolKind.LOCAL, fn_scope, defining=arg)
            _walk_type_annotation(acc, arg.type, fn_scope)
            if arg.default_value is not None:
                _walk_any(acc, arg.default_value, fn_scope)
        if node.returns.type is not None:
            _walk_type_annotation(acc, node.returns.type, fn_scope)
        _walk_any(acc, node.body, fn_scope)
        return

    if isinstance(node, (TypeDefinition, TypeDefinitionTag, TypeDefinitionAlias)):
        # generics bind in a definition-local scope; the body / aliasing
        # type and tag variant names are structural, not variable references
        def_scope = _new_scope(acc, node, scope)
        _walk_type_definition_ish(acc, node, def_scope)
        return

    if isinstance(node, ExpressionBodyBlock):
        block_scope = _new_scope(acc, node, scope)
        for e in node.exprs:
            _walk_any(acc, e, block_scope)
        return

    if isinstance(node, VarDeclaration):
        # RHS is evaluated in the enclosing scope; idents bind after
        _walk_any(acc, node.expr, scope)
        _declare_idents(acc, node.idents, scope)
        return

    if isinstance(node, ForExpression):
        _walk_any(acc, node.cond, scope)
        for_scope = _new_scope(acc, node, scope)
        if node.binding.bind is not None:
            _declare_idents(acc, node.binding.bind.idents, for_scope)
        _walk_any(acc, node.body, for_scope)
        return

    if isinstance(node, MatchExpression):
        _walk_any(acc, node.expr, scope)
        for case in node.cases.cases:
            case_scope = _new_scope(acc, case, scope)
            for pattern in case.patterns.patterns:
                # Rust-style: unresolved Ident patterns bind; resolved idents
                # and primitives compare
                if isinstance(pattern.expr, Ident):
                    if scope.lookup(str(pattern.expr)) is None:
                        acc.bind(pattern.expr, SymbolKind.LOCAL, case_scope, defining=pattern)
                    else:
                        acc.reference(pattern.expr, scope)
                else:
                    _walk_any(acc, pattern.expr, case_scope)
            _walk_any(acc, case.expr, case_scope)
        return

    if isinstance(node, IfExpression):
        _walk_any(acc, node.cond, scope)
        _walk_any(acc, node.body, scope)
        if node.continuation is not None:
            _walk_any(acc, node.continuation, scope)
        return

    # ---- generic recursion over fields ----
    if isinstance(node, Expression):
        # unwrap: walk the inner expr in the same scope
        _walk_any(acc, node.expr, scope)
        return

    if isinstance(node, FunctionCallExpression):
        _walk_name(acc, node.name, scope)
        for arg in node.args.args:
            _walk_any(acc, arg, scope)
        return

    for value in _child_values(node):
        _walk_any(acc, value, scope)


def _declare_idents(acc: _Acc, pattern: DestructuringPattern, scope: Scope) -> None:
    for ident in pattern.patterns:
        acc.bind(ident, SymbolKind.LOCAL, scope, defining=ident)
