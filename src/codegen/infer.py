"""infer(Start, ResolvedModule) -> TypedModule: one typed bottom-up walk
over the *pre-desugar* tree, answering "what type is this expression /
this local?" (dev-notes/plans/type-inference.md).

Pipeline position — parallel to compile, never inside it:

    LSP:     Start ──resolve──▶ ResolvedModule ──infer──▶ TypedModule
    compile: Start ──resolve──▶ ResolvedModule ──desugar──▶ Start' ──emit──▶ Python

Side-map pass, the house pattern: AST nodes are never mutated; the only
state touched is `Symbol.type_` (symbols are resolver-set state, not
grammar). `expr_types` is keyed by id(expression node) — valid only for
the exact tree walked, the same lifetime rule as the resolver's maps.

Scope note: name lookups go through the resolver's precomputed
`references` / `definitions` maps (already scope-correct), so unlike the
resolver this walk threads no scope. The one live-scope use is
annotation -> type conversion, where module scope suffices: only
module-level type names are resolvable in v1 (generic type params bind
as LOCALs and stay Unknown — decision #3).

Partial by design (decision #2): Unknown is a first-class result. The
corpus freely uses undefined names and annotation-less functions; a walk
that crashed on either would light up every example file.
"""

import ast
from dataclasses import dataclass, field
from collections.abc import Mapping
from functools import cache

from src.ast_models import (
    DotChainCallContinuation,
    DotChainExpression,
    DotChainIdentContinuation,
    ElseExpression,
    Expression,
    ExpressionBodyBlock,
    ForExpression,
    FunctionCallExpression,
    FunctionCallNamedArg,
    FunctionDefinition,
    IfExpression,
    InitializationParamNamed,
    InfixLogicalOperator,
    InfixOperatorExpression,
    LambdaExpression,
    ListLiteralExpression,
    ListTypeAnnotation,
    MapLiteralExpression,
    MapTypeAnnotation,
    MatchExpression,
    ParenExpression,
    PrefixLogicalOperator,
    Primitives,
    QualifiedTypeAnnotation,
    RawTypeAnnotation,
    SetLiteralExpression,
    SetTypeAnnotation,
    TupleTypeAnnotation,
    TypeAnnotation,
    TypeAnnotationError,
    TypeDefinition,
    TypeDefinitionAlias,
    TypeDefinitionTag,
    TypeInitializationExpression,
    FunctionTypeAnnotation,
    TypeTagAnnotation,
    TypeTypeAnnotation,
    VarAssignment,
    VarDeclaration,
    WrappedExpression,
)
from src.ast_primitives import Bool, FcallIdent, Float, Ident, Int, String, StructInitIdent
from src.codegen.builtins import builtin_call_type
from src.codegen.context import (
    ReceiverKind,
    ResolvedModule,
    Scope,
    Symbol,
    SymbolKind,
)
from src.codegen.external_modules import (
    ModuleMember,
    module_class_member,
    module_member,
)
from src.codegen.types import (
    PRIMITIVES,
    UNKNOWN,
    ExternalType,
    FuncType,
    ListType,
    MapType,
    MaybeType,
    ModuleType,
    Primitive,
    SetType,
    TupleType,
    TypeExpr,
    TypeRef,
    Unknown,
    iterable_elem,
    join,
)

COMPARISON_OPS = {"==", "!=", "<", "<=", ">", ">="}
TYPE_KINDS = (SymbolKind.TYPE, SymbolKind.TYPE_TAG, SymbolKind.TYPE_ALIAS)

_PYTHON_PRIMITIVES = {
    "int": Primitive("int"),
    "float": Primitive("float"),
    "str": Primitive("string"),
    "string": Primitive("string"),
    "bool": Primitive("bool"),
}
_PYTHON_UNKNOWN_NAMES = {
    "None",
    "Any",
    "object",
    "bytes",
    "bytearray",
    "memoryview",
    "NoReturn",
    "Never",
    "Optional",
    "Union",
    "Literal",
    "Callable",
    "Type",
    "TypeVar",
}
_PYTHON_SEQUENCE_NAMES = {
    "list",
    "List",
    "Sequence",
    "Iterable",
    "Collection",
    "MutableSequence",
    "Reversible",
    "Deque",
    "deque",
}
_PYTHON_SET_NAMES = {
    "set",
    "Set",
    "frozenset",
    "FrozenSet",
    "AbstractSet",
    "MutableSet",
}
_PYTHON_MAP_NAMES = {
    "dict",
    "Dict",
    "Mapping",
    "MutableMapping",
    "DefaultDict",
    "defaultdict",
    "OrderedDict",
}


@cache
def _python_annotation_to_type(module: str, annotation: str) -> TypeExpr:
    """Convert an external Python annotation's source text into a
    TypeExpr. Unknown/unsupported annotations become UNKNOWN — the same
    partial-by-design stance as the mylang annotation bridge."""
    try:
        node = ast.parse(annotation, mode="eval").body
    except (SyntaxError, ValueError):
        return UNKNOWN
    return _python_type_node(module, node)


def _python_type_node(module: str, node: ast.AST) -> TypeExpr:
    if isinstance(node, ast.Name):
        return _plain_python_type(module, node.id)
    if isinstance(node, ast.Attribute):
        return _plain_python_type(module, node.attr)
    if isinstance(node, ast.Constant):
        if node.value is None or node.value is Ellipsis:
            return UNKNOWN
        if isinstance(node.value, str):
            return _python_annotation_to_type(module, node.value)
        return UNKNOWN
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _python_union_to_type(module, [node.left, node.right])
    if isinstance(node, ast.Subscript):
        base = _annotation_base_name(node.value)
        args = _subscript_args(node.slice)
        if base in _PYTHON_SEQUENCE_NAMES:
            return (
                ListType(_python_type_node(module, args[0]))
                if args
                else ListType(UNKNOWN)
            )
        if base in _PYTHON_SET_NAMES:
            return (
                SetType(_python_type_node(module, args[0]))
                if args
                else SetType(UNKNOWN)
            )
        if base in _PYTHON_MAP_NAMES:
            if len(args) == 2:
                return MapType(
                    _python_type_node(module, args[0]),
                    _python_type_node(module, args[1]),
                )
            return MapType(UNKNOWN, UNKNOWN)
        if base in ("tuple", "Tuple"):
            return _python_tuple_type(module, node.slice, args)
        if base == "Optional":
            if len(args) == 1:
                inner = _python_type_node(module, args[0])
                return UNKNOWN if isinstance(inner, Unknown) else MaybeType(inner)
            return UNKNOWN
        if base == "Union":
            return _python_union_to_type(module, args)
        if base == "Literal":
            return _python_literal_to_type(module, args)
        if base in ("Annotated",):
            return _python_type_node(module, args[0]) if args else UNKNOWN
        if base in ("Final", "ClassVar", "Required", "NotRequired", "ReadOnly"):
            return _python_type_node(module, args[0]) if args else UNKNOWN
        if base == "Callable":
            return _python_callable_type(module, args)
        if base is None:
            return UNKNOWN
        # external generic class (`Foo[int]`): keep the class name, ignore
        # type arguments in v1 (same as mylang generic definitions)
        return _plain_python_type(module, base)
    return UNKNOWN


def _plain_python_type(module: str, name: str) -> TypeExpr:
    if name in _PYTHON_PRIMITIVES:
        return _PYTHON_PRIMITIVES[name]
    if name in _PYTHON_UNKNOWN_NAMES:
        return UNKNOWN
    if name in _PYTHON_SEQUENCE_NAMES:
        return ListType(UNKNOWN)
    if name in _PYTHON_SET_NAMES:
        return SetType(UNKNOWN)
    if name in _PYTHON_MAP_NAMES:
        return MapType(UNKNOWN, UNKNOWN)
    if name in ("tuple", "Tuple"):
        return TupleType(())
    return ExternalType(module, name)


def _annotation_base_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _subscript_args(slice_node: ast.AST) -> list[ast.AST]:
    if isinstance(slice_node, ast.Tuple):
        return list(slice_node.elts)
    return [slice_node]


def _python_tuple_type(
    module: str, slice_node: ast.AST, args: list[ast.AST]
) -> TypeExpr:
    if not args:
        return TupleType(())
    if any(
        isinstance(a, ast.Constant) and a.value is Ellipsis for a in args
    ):
        rest = [
            a
            for a in args
            if not (isinstance(a, ast.Constant) and a.value is Ellipsis)
        ]
        return (
            ListType(_python_type_node(module, rest[0]))
            if len(rest) == 1
            else UNKNOWN
        )
    if not isinstance(slice_node, ast.Tuple):
        return TupleType((_python_type_node(module, args[0]),))
    return TupleType(tuple(_python_type_node(module, a) for a in args))


def _python_union_to_type(module: str, nodes: list[ast.AST]) -> TypeExpr:
    members: list[ast.AST] = []
    saw_none = False

    def collect(node: ast.AST) -> None:
        nonlocal saw_none
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            collect(node.left)
            collect(node.right)
        elif (isinstance(node, ast.Constant) and node.value is None) or (
            isinstance(node, ast.Name) and node.id == "None"
        ):
            saw_none = True
        else:
            members.append(node)

    for node in nodes:
        collect(node)
    types = [_python_type_node(module, node) for node in members]
    if any(isinstance(t, Unknown) for t in types):
        return UNKNOWN
    if not types:
        return UNKNOWN
    if saw_none:
        return MaybeType(types[0]) if len(types) == 1 else UNKNOWN
    t = types[0]
    for other in types[1:]:
        t = join(t, other)
    return t


def _python_literal_to_type(module: str, nodes: list[ast.AST]) -> TypeExpr:
    types: list[TypeExpr] = []
    for node in nodes:
        if not isinstance(node, ast.Constant):
            continue
        value = node.value
        if isinstance(value, bool):
            types.append(Primitive("bool"))
        elif isinstance(value, int):
            types.append(Primitive("int"))
        elif isinstance(value, float):
            types.append(Primitive("float"))
        elif isinstance(value, str):
            types.append(Primitive("string"))
    if not types:
        return UNKNOWN
    t = types[0]
    for other in types[1:]:
        t = join(t, other)
    return t


def _python_callable_type(module: str, args: list[ast.AST]) -> TypeExpr:
    if len(args) != 2:
        return UNKNOWN
    params_node, ret_node = args
    ret = _python_type_node(module, ret_node)
    if isinstance(params_node, ast.Constant) and params_node.value is Ellipsis:
        return UNKNOWN
    if not isinstance(params_node, (ast.List, ast.Tuple)):
        return UNKNOWN
    params = tuple(
        _python_type_node(module, param) for param in params_node.elts
    )
    return FuncType(params, ret)


@dataclass(frozen=True)
class TypedModule:
    resolved: ResolvedModule            # carried through; the LSP wants both
    expr_types: Mapping[int, TypeExpr]  # id(expression node) -> TypeExpr
    # id(node) -> message; recorded from day one but published to LSP only
    # behind a flag (decision #6) — corpus noise makes on-by-default wrong
    type_errors: Mapping[int, str]
    # the LSP's member completion reads these (dev-notes/plans/lsp.md L-2):
    # id(type symbol) -> its definition node, and id(type symbol) ->
    # {field name: TypeExpr} from the definition's property annotations
    def_nodes: Mapping[int, object] = field(default_factory=dict)
    field_types: Mapping[int, Mapping[str, TypeExpr]] = field(default_factory=dict)


@dataclass
class _Acc:
    resolved: ResolvedModule
    module_scope: Scope
    expr_types: dict[int, TypeExpr] = field(default_factory=dict)
    type_errors: dict[int, str] = field(default_factory=dict)
    # id(type symbol) -> definition node (TypeDefinition / ...Alias); a
    # Symbol's own `node` is the *name* node (resolver _Acc.bind), so
    # member lookup needs this map to reach the body
    def_nodes: dict[int, object] = field(default_factory=dict)
    # id(type symbol) -> {field name: TypeExpr} from the definition's
    # property annotations; type-definition fields have no symbols of
    # their own (the resolver never binds them), so field types live here
    field_types: dict[int, dict[str, TypeExpr]] = field(default_factory=dict)
    # tag variant name -> tag symbol: `Some{...}` (variant of a tag) has
    # the tag base's type, but variants are not bound as symbols either
    variant_tags: dict[str, Symbol] = field(default_factory=dict)

    def typed(self, node, t: TypeExpr) -> TypeExpr:
        self.expr_types[id(node)] = t
        return t

    def reference(self, name_node) -> Symbol | None:
        return self.resolved.references.get(id(name_node))

    def definition(self, name_node) -> Symbol | None:
        return self.resolved.definitions.get(id(name_node))

    def err(self, node, message: str) -> None:
        self.type_errors[id(node)] = message


# ------------------------------------------------------- annotations -> types

def annotation_to_type(acc: _Acc, ann) -> TypeExpr:
    """The bridge from parsed annotations to the TypeExpr model. The
    resolver already walked these nodes for shape; this reads them for
    truth. Unresolved names are Unknown, never errors — the resolver's
    existing stance (`_walk_type_annotation`: checked for shape, not
    truth)."""
    if ann is None:
        return UNKNOWN
    if isinstance(ann, TypeAnnotation):
        inner = annotation_to_type(acc, ann.annot)
        if ann.maybe is not None and ann.maybe.may is not None:
            err = None
            if ann.maybe.may.error is not None:
                err = annotation_to_type(acc, ann.maybe.may.error.error)
            return MaybeType(inner, err)
        return inner
    if isinstance(ann, RawTypeAnnotation):
        t = _name_to_type(acc, ann.type)
        if not isinstance(t, Unknown):
            acc.typed(ann.type, t)
        return t
    if isinstance(ann, QualifiedTypeAnnotation):
        t = _qualified_name_to_type(acc, ann)
        if not isinstance(t, Unknown):
            acc.typed(ann.name, t)
        return t
    if isinstance(ann, (Ident, FcallIdent, StructInitIdent)):
        t = _name_to_type(acc, ann)
        if not isinstance(t, Unknown):
            acc.typed(ann, t)
        return t
    if isinstance(ann, ListTypeAnnotation):
        return ListType(annotation_to_type(acc, ann.list_type))
    if isinstance(ann, SetTypeAnnotation):
        return SetType(annotation_to_type(acc, ann.set_type))
    if isinstance(ann, MapTypeAnnotation):
        return MapType(
            annotation_to_type(acc, ann.key_type),
            annotation_to_type(acc, ann.value_type),
        )
    if isinstance(ann, TupleTypeAnnotation):
        return TupleType(tuple(annotation_to_type(acc, t) for t in ann.types))
    if isinstance(ann, FunctionTypeAnnotation):
        return FuncType(
            tuple(annotation_to_type(acc, t) for t in ann.types.types),
            annotation_to_type(acc, ann.returns.type),
        )
    if isinstance(ann, (TypeTypeAnnotation, TypeTagAnnotation)):
        # type-of-type and tag annotations are structural declarations;
        # Unknown in v1 (generics parsed, not substituted — decision #3)
        return UNKNOWN
    if isinstance(ann, TypeAnnotationError):
        return annotation_to_type(acc, ann.error)
    # anything else (property keys in tag bodies, plain leaves): Unknown
    return UNKNOWN


def _name_to_type(acc: _Acc, name_node) -> TypeExpr:
    name = str(name_node)
    if name in PRIMITIVES:
        return Primitive(name)
    if (sym := acc.module_scope.lookup(name)) is not None and sym.kind in TYPE_KINDS:
        return TypeRef(sym)
    # Bare names do not reach into imported Python modules: `use "pyray"`
    # brings the module binding into scope, not its members. An external
    # class must be written qualified (`pyray.Vector2`).
    return UNKNOWN


def _qualified_name_to_type(acc: _Acc, ann: QualifiedTypeAnnotation) -> TypeExpr:
    """`module.Class` in annotation position: the module segment must be a
    `use` binding in scope (including `use "..." as alias`), and the
    class must be exported by that Python module."""
    module_sym = acc.module_scope.lookup(str(ann.module))
    if (
        module_sym is None
        or module_sym.kind is not SymbolKind.MODULE
        or module_sym.module is None
    ):
        return UNKNOWN
    class_name = str(ann.name)
    member = module_member(module_sym.module, class_name)
    if member is not None and member.kind == "class":
        return ExternalType(module_sym.module, class_name)
    return UNKNOWN


# --------------------------------------------------------------- signatures

def _fn_signature(acc: _Acc, fn: FunctionDefinition) -> FuncType:
    """Declared signature — annotations only, never a look at the body.
    Computing this in a module pre-pass (before any body is walked) is
    what breaks return-type cycles: a self-recursive fn's signature comes
    from its annotations, not from inferring its own body."""
    params = tuple(annotation_to_type(acc, a.type) for a in fn.args.args)
    ret = annotation_to_type(acc, fn.returns.type) if fn.returns.type is not None else UNKNOWN
    return FuncType(params, ret)


def _collect_type_definition(acc: _Acc, node) -> None:
    """Pre-pass over a type definition: record the definition node and
    its fields' annotation types for later member lookup. Tag variants
    map to the tag base's symbol (variant init `Some{...}` has type
    Option, how match-lowering discriminates)."""
    sym = acc.definition(node.name)
    if sym is None:
        return
    acc.def_nodes[id(sym)] = node
    if isinstance(node, TypeDefinition):
        fields: dict[str, TypeExpr] = {}
        for prop in node.body.properties:
            fields[str(prop.name)] = annotation_to_type(acc, prop.type)
        acc.field_types[id(sym)] = fields
    elif isinstance(node, TypeDefinitionTag):
        for variant in node.body.properties:
            acc.variant_tags[str(variant.ident)] = sym
    elif isinstance(node, TypeDefinitionAlias):
        pass  # the alias's target is computed on demand in _alias_target


def _alias_target(acc: _Acc, alias_sym: Symbol) -> TypeExpr:
    node = acc.def_nodes.get(id(alias_sym))
    if isinstance(node, TypeDefinitionAlias):
        return annotation_to_type(acc, node.aliasing_type)
    return UNKNOWN


# ------------------------------------------------------------------- the walk

def infer(module, resolved: ResolvedModule) -> TypedModule:
    module_scope = next(
        (s for s in resolved.scopes.values() if s.parent is None), Scope()
    )
    acc = _Acc(resolved=resolved, module_scope=module_scope)

    # --- signature pre-pass: declared types before any body is walked ---
    for item in module.start:
        if isinstance(item, FunctionDefinition):
            if (fn_sym := acc.definition(item.name)) is not None:
                fn_sym.type_ = _fn_signature(acc, item)
        elif isinstance(item, (TypeDefinition, TypeDefinitionTag, TypeDefinitionAlias)):
            _collect_type_definition(acc, item)
        # import statements (`use` / `use ... as ...`) define module
        # symbols with no type to collect; skip them

    for item in module.start:
        if isinstance(item, FunctionDefinition):
            _infer_function(acc, item)

    return TypedModule(
        acc.resolved,
        acc.expr_types,
        acc.type_errors,
        acc.def_nodes,
        acc.field_types,
    )


def _infer_function(acc: _Acc, fn: FunctionDefinition) -> None:
    # arg symbols were bound by the resolver; type them from their
    # annotations (an arg referenced before its annotation-converted type
    # is set can't happen — args are typed before the body walk below)
    for arg in fn.args.args:
        if (sym := acc.definition(arg.name)) is not None:
            sym.type_ = annotation_to_type(acc, arg.type)
        if arg.default_value is not None:
            _infer_expr(acc, arg.default_value.expr)
    body_t = _infer_body(acc, fn.body)
    # an annotation-less return is refined from the body's last expression
    # (the corpus never annotates returns; without this, every call to a
    # corpus fn would be Unknown). Functions are walked in module order,
    # so a call to an earlier-defined fn sees the refined signature; a
    # forward call sees the declared one — partial by design.
    if (fn_sym := acc.definition(fn.name)) is not None and isinstance(fn_sym.type_, FuncType):
        if isinstance(fn_sym.type_.ret, Unknown) and not isinstance(body_t, Unknown):
            fn_sym.type_ = FuncType(fn_sym.type_.params, body_t)


def _infer_body(acc: _Acc, body) -> TypeExpr:
    """Infer an ExpressionBodyEither (named fn or lambda body): walk every
    expression; the body's value type is the last expression's type, or
    Unknown for an empty block."""
    inner = body.body
    if isinstance(inner, ExpressionBodyBlock):
        if not inner.exprs:
            return UNKNOWN
        for e in inner.exprs:
            _infer_expr(acc, e)
        return acc.expr_types.get(id(inner.exprs[-1]), UNKNOWN)
    return _type_of_child(acc, inner.exprs)


def _type_of_lambda(acc: _Acc, node: LambdaExpression) -> TypeExpr:
    """Lambdas are FuncTypes with Unknown bare parameter types; the body is
    walked in the resolver-created lambda scope and its last expression type
    becomes the return type. Contextual parameter typing is out of scope in
    v1 (no unification), so parameters stay Unknown and are recorded on their
    symbols for honest hover (`x: ?`)."""
    params: list[TypeExpr] = []
    for ident in node.params.names:
        if (sym := acc.definition(ident)) is not None:
            sym.type_ = UNKNOWN
        params.append(UNKNOWN)
    return FuncType(tuple(params), _infer_body(acc, node.body))


def _infer_expr(acc: _Acc, node) -> None:
    """Infer and record the type of one expression node. The result lands
    in acc.expr_types[id(node)]; the walk is bottom-up (children first,
    then the node) because every construct's type depends only on its
    children plus *declared* — never inferred — function signatures."""
    if node is None:
        return
    acc.typed(node, _type_of(acc, node))


def _type_of_child(acc: _Acc, child) -> TypeExpr:
    _infer_expr(acc, child)
    return acc.expr_types.get(id(child), UNKNOWN)


# ------------------------------------------------------------- expressions

def _type_of(acc: _Acc, node) -> TypeExpr:
    # -- leaves -------------------------------------------------------------
    if isinstance(node, (Int, Float)):
        return Primitive("int" if isinstance(node, Int) else "float")
    if isinstance(node, String):
        return Primitive("string")
    if isinstance(node, Bool):
        return Primitive("bool")
    if isinstance(node, Ident):
        if (sym := acc.reference(node)) is None:
            return UNKNOWN
        if sym.kind in TYPE_KINDS:
            # a type name in value position (constructor / classmethod
            # receiver): its "value" is the type itself
            return TypeRef(sym)
        if sym.kind is SymbolKind.MODULE:
            # imported Python module (`use "pyray"`): typed so the LSP
            # can complete members after `pyray.`
            return ModuleType(sym.module or sym.name)
        return sym.type_ if sym.type_ is not None else UNKNOWN

    # -- wrappers: the inner expression's type -------------------------------
    if isinstance(node, (Primitives, Expression, ParenExpression, WrappedExpression)):
        inner = node.expr
        return _type_of_child(acc, inner)

    # -- lambdas ---------------------------------------------------------------
    if isinstance(node, LambdaExpression):
        return _type_of_lambda(acc, node)

    # -- bindings -------------------------------------------------------------
    if isinstance(node, VarDeclaration):
        rhs_t = _type_of_child(acc, node.expr)
        _bind_idents(acc, node, rhs_t)
        return rhs_t
    if isinstance(node, VarAssignment):
        # target keeps its existing type; the expression's value type is
        # the RHS's. A bare-ident target that resolves takes the RHS type
        # (the corpus's same-name rebind habit); dotted targets are
        # member writes, typed by their receiver, not the RHS. An Unknown
        # RHS erases nothing — symbols keep their last known type.
        rhs_t = _type_of_child(acc, node.expr)
        target = node.assign_to.expr  # AssignableExpression -> Ident | AssignableDotted
        if isinstance(target, Ident) and not isinstance(rhs_t, Unknown):
            if (sym := acc.reference(target)) is not None:
                sym.type_ = rhs_t
        return rhs_t

    # -- calls ------------------------------------------------------------------
    if isinstance(node, FunctionCallExpression):
        return _type_of_call(acc, node)
    if isinstance(node, TypeInitializationExpression):
        return _type_of_struct_init(acc, node)

    # -- dot chains -----------------------------------------------------------
    if isinstance(node, DotChainExpression):
        return _infer_chain(acc, node)

    # -- operators ---------------------------------------------------------------
    if isinstance(node, InfixOperatorExpression):
        return _type_of_infix(acc, node)
    if isinstance(node, InfixLogicalOperator):
        _type_of_child(acc, node.left_hand)
        _type_of_child(acc, node.right_hand)
        return Primitive("bool")
    if isinstance(node, PrefixLogicalOperator):
        _type_of_child(acc, node.expr)
        return Primitive("bool")

    # -- containers ------------------------------------------------------------
    if isinstance(node, ListLiteralExpression):
        return ListType(_join_all([_type_of_child(acc, e) for e in node.elements]))
    if isinstance(node, SetLiteralExpression):
        return SetType(_join_all([_type_of_child(acc, e) for e in node.elements]))
    if isinstance(node, MapLiteralExpression):
        # map-literal keys are literal names, not expressions; keys stay
        # Unknown in v1 (the emitted Python quotes them as strings)
        value_t = UNKNOWN
        for p in node.elements:
            value_t = _type_of_child(acc, p.expr)
        return MapType(UNKNOWN, value_t)

    # -- control flow -------------------------------------------------------------
    if isinstance(node, IfExpression):
        return _type_of_if(acc, node)
    if isinstance(node, MatchExpression):
        return _type_of_match(acc, node)
    if isinstance(node, ForExpression):
        return _type_of_for(acc, node)

    # -- blocks --------------------------------------------------------------------
    if isinstance(node, ExpressionBodyBlock):
        if not node.exprs:
            return UNKNOWN
        for e in node.exprs:
            _infer_expr(acc, e)
        return acc.expr_types.get(id(node.exprs[-1]), UNKNOWN)

    # FcallIdent / StructInitIdent reach expression position only inside
    # their call/init parents (handled above); anything else is untyped
    return UNKNOWN


def _join_all(types: list[TypeExpr]) -> TypeExpr:
    if not types:
        return UNKNOWN
    t = types[0]
    for other in types[1:]:
        t = join(t, other)
    return t


def _bind_idents(acc: _Acc, decl: VarDeclaration, rhs_t: TypeExpr) -> None:
    idents = list(decl.idents.patterns)
    if len(idents) == 1:
        if (sym := acc.definition(idents[0])) is not None:
            sym.type_ = rhs_t
        return
    # destructuring (decision #8): element-wise when the RHS is a
    # TupleType, else each ident gets Unknown — never the whole-RHS
    # type, so `let a, b = pair` must not claim both are the pair
    for i, ident in enumerate(idents):
        if (sym := acc.definition(ident)) is None:
            continue
        if isinstance(rhs_t, TupleType) and i < len(rhs_t.elems):
            sym.type_ = rhs_t.elems[i]
        else:
            sym.type_ = UNKNOWN


def _type_of_call(acc: _Acc, node: FunctionCallExpression) -> TypeExpr:
    positional: list[TypeExpr] = []
    named: dict[str, TypeExpr] = {}
    for a in node.args.args:
        arg = a.arg
        if isinstance(arg, FunctionCallNamedArg):
            named[str(arg.arg_name)] = _type_of_child(acc, arg.expr)
        else:
            positional.append(_type_of_child(acc, arg))
    sym = acc.reference(node.name)
    if sym is not None and sym.kind is SymbolKind.BUILTIN:
        return builtin_call_type(str(node.name), positional, named)
    if sym is None or not isinstance(sym.type_, FuncType):
        return UNKNOWN
    # arity check, recorded not published (decision #6)
    n_args = len(list(node.args.args))
    if n_args != len(sym.type_.params):
        acc.err(
            node.name,
            f"call to {sym.name} wants {len(sym.type_.params)} argument(s), got {n_args}",
        )
    return sym.type_.ret


def _type_of_struct_init(acc: _Acc, node: TypeInitializationExpression) -> TypeExpr:
    for p in node.body.properties.values:
        # InitializationParamNamedOrExpr.value is an Expression or a named
        # param whose *expression* field is `.type` (value is the key Ident)
        inner = p.value.type if isinstance(p.value, InitializationParamNamed) else p.value
        _infer_expr(acc, inner)
    if (sym := acc.reference(node.name)) is not None and sym.kind in TYPE_KINDS:
        if sym.kind is SymbolKind.TYPE_ALIAS:
            return _alias_target(acc, sym)
        return TypeRef(sym)
    # variant init (`Some{...}` of a tag): the variant itself is not a
    # symbol; its type is the tag base
    if (tag_sym := acc.variant_tags.get(str(node.name))) is not None:
        return TypeRef(tag_sym)
    return UNKNOWN


def _type_of_infix(acc: _Acc, node: InfixOperatorExpression) -> TypeExpr:
    left = _type_of_child(acc, node.left_hand)
    right = _type_of_child(acc, node.right_hand)
    op = str(node.operator)
    if op in COMPARISON_OPS:
        return Primitive("bool")
    if isinstance(left, Primitive) and isinstance(right, Primitive):
        numeric = ("int", "float")
        if op == "+" and left.name == "string" and right.name == "string":
            return Primitive("string")
        if left.name in numeric and right.name in numeric:
            # arithmetic: both int -> int; any float or true division -> float
            if "float" in (left.name, right.name) or op == "/":
                return Primitive("float")
            return Primitive("int")
        if left.name == "bool" and right.name == "bool":
            return Primitive("bool")
    return UNKNOWN


def _type_of_if(acc: _Acc, node: IfExpression) -> TypeExpr:
    _type_of_child(acc, node.cond)
    branch_types = [_type_of_body(acc, node.body)]
    cont = node.continuation
    saw_else = False
    while cont is not None:
        inner = cont.cont
        if isinstance(inner, ElseExpression):
            saw_else = True
        if hasattr(inner, "cond"):
            _type_of_child(acc, inner.cond)
        branch_types.append(_type_of_body(acc, inner.body))
        cont = getattr(inner, "continuation", None)
    if not saw_else:
        # an if without a final else yields None when the condition fails
        # (the emitted code assigns None), so the value type joins with
        # Unknown — decision #4: no unions in v1
        branch_types.append(UNKNOWN)
    return _join_all(branch_types)


def _type_of_body(acc: _Acc, body) -> TypeExpr:
    # ExpressionBodyThing.body is an Expression; a bare Expression here
    # is typed (and its children walked) by _type_of itself
    target = body.body if hasattr(body, "body") else body
    return _type_of_child(acc, target)


def _type_of_match(acc: _Acc, node: MatchExpression) -> TypeExpr:
    _type_of_child(acc, node.expr)
    case_types = [_type_of_child(acc, case.expr) for case in node.cases.cases]
    # Rust-style binding patterns (unresolved idents in patterns) bind
    # fresh locals; typing them from the matched expression's type is
    # deferred — a pattern match against a TypeRef doesn't tell which
    # variant bound the name, so Unknown is the honest v1 answer
    return _join_all(case_types)


def _type_of_for(acc: _Acc, node: ForExpression) -> TypeExpr:
    cond_t = _type_of_child(acc, node.cond)
    if node.binding.bind is not None:
        # the loop variable's type is the iterable's element type where
        # the iterable is a known type (list/set/iterable/tuple/map/string);
        # destructuring a tuple element binds each name positionally
        elem_t = iterable_elem(cond_t)
        idents = list(node.binding.bind.idents.patterns)
        for i, ident in enumerate(idents):
            if (sym := acc.definition(ident)) is None:
                continue
            if len(idents) == 1:
                sym.type_ = elem_t
            elif isinstance(elem_t, TupleType) and i < len(elem_t.elems):
                sym.type_ = elem_t.elems[i]
            else:
                sym.type_ = UNKNOWN
    body_t = _type_of_child(acc, node.body)
    # the loop's value is the last body value, None when it never runs —
    # matching the settled codegen decision (T | None)
    return MaybeType(body_t)


# ------------------------------------------------------------- dot chains

def _infer_chain(acc: _Acc, node: DotChainExpression) -> TypeExpr:
    """Type the chain start, then walk link by link, recording each
    link's result too (`expr_types` keyed on the link's name/call node —
    hover on a mid-chain `.get_age()` works). FREE-method sugar
    (`recv.f(args)` for a `self: T` fn, T external) flows through the
    renamed fn's declared return — nothing new to invent."""
    start_t = _type_of_child(acc, node.start)
    # the chain start is a WrappedExpression; unwrap to the real node so
    # the first link's receiver type and node line up
    start_inner = node.start.expr if isinstance(node.start, WrappedExpression) else node.start
    return _chain_walk(acc, node.chain, start_inner, start_t)


def _chain_walk(acc: _Acc, chain, recv_node, recv_t: TypeExpr) -> TypeExpr:
    item = chain.item.item
    if isinstance(item, DotChainIdentContinuation):
        t = _member_type(acc, item.ident, recv_t)
        acc.typed(item.ident, t)
        return _chain_walk(acc, item.chain, item.ident, t)
    if isinstance(item, DotChainCallContinuation):
        t = _call_type_in_chain(acc, item.call, recv_t)
        acc.typed(item.call, t)
        return _chain_walk(acc, item.chain, item.call, t)
    if isinstance(item, FunctionCallExpression):
        # bare call in chain position (`xs?join(", ")`): called on the
        # left value
        t = _call_type_in_chain(acc, item, recv_t)
        acc.typed(item, t)
        return t
    if isinstance(item, Ident):
        t = _member_type(acc, item, recv_t)
        acc.typed(item, t)
        return t
    return UNKNOWN


def _method_symbol(acc: _Acc, recv_t: TypeExpr, name: str) -> Symbol | None:
    """Find the method-marked mylang fn attached to `recv_t` with `name`.
    Receiver-based, so it still works when the method's source name is
    shadowed in module scope by an import/type (`use "random"` plus a
    `Box.random` method) or shared by methods on two types."""
    for fn_sym in acc.resolved.methods.values():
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


def _call_type_in_chain(acc: _Acc, call: FunctionCallExpression, recv_t: TypeExpr) -> TypeExpr:
    for a in call.args.args:
        arg = a.arg
        _infer_expr(acc, arg.expr if isinstance(arg, FunctionCallNamedArg) else arg)
    if isinstance(recv_t, ModuleType):
        return _call_external_type(
            recv_t.module, module_member(recv_t.module, str(call.name))
        )
    # a call name that resolves to a method on the receiver uses that fn's
    # declared signature — FREE-method sugar (fn(recv, args)) and
    # INSTANCE/CLASS method calls (recv.fn(args)) both bottom out in the
    # fn's declared return. Receiver lookup first keeps same-named methods
    # on different types (or an import with the same name) unambiguous.
    method_sym = _method_symbol(acc, recv_t, str(call.name))
    if method_sym is not None and isinstance(method_sym.type_, FuncType):
        return method_sym.type_.ret
    sym = acc.reference(call.name)
    if sym is not None and isinstance(sym.type_, FuncType):
        return sym.type_.ret
    if isinstance(recv_t, ExternalType):
        return _call_external_type(
            recv_t.module,
            module_class_member(recv_t.module, recv_t.name, str(call.name)),
        )
    return UNKNOWN


def _call_external_type(module: str, member: ModuleMember | None) -> TypeExpr:
    """The result of calling an external module member: a function's
    declared return annotation, or an instance of a class constructor."""
    if member is None:
        return UNKNOWN
    if member.kind == "function":
        if member.annotation is None:
            return UNKNOWN
        return _python_annotation_to_type(module, member.annotation)
    if member.kind == "class":
        return ExternalType(module, member.name)
    if member.kind == "value" and member.annotation is not None:
        t = _python_annotation_to_type(module, member.annotation)
        return t.ret if isinstance(t, FuncType) else UNKNOWN
    return UNKNOWN


def _member_external_type(module: str, member: ModuleMember | None) -> TypeExpr:
    """The type of reading an external member without calling it: a
    constant/property annotation, or the class itself."""
    if member is None:
        return UNKNOWN
    if member.kind == "class":
        return ExternalType(module, member.name)
    if member.kind == "value" and member.annotation is not None:
        return _python_annotation_to_type(module, member.annotation)
    return UNKNOWN


def _member_type(acc: _Acc, ident: Ident, recv_t: TypeExpr) -> TypeExpr:
    """Type of `recv.field`: a module member's type, an external class
    field's type, or the receiver definition's property type."""
    if isinstance(recv_t, ModuleType):
        return _member_external_type(
            recv_t.module, module_member(recv_t.module, str(ident))
        )
    if isinstance(recv_t, ExternalType):
        return _member_external_type(
            recv_t.module,
            module_class_member(recv_t.module, recv_t.name, str(ident)),
        )
    if not isinstance(recv_t, TypeRef):
        return UNKNOWN
    fields = acc.field_types.get(id(recv_t.symbol))
    if fields is None:
        # tag bases carry their fields on variants, not the base; a
        # TypeDefinitionAlias has no fields of its own either
        return UNKNOWN
    if (t := fields.get(str(ident))) is not None:
        return t
    acc.err(ident, f"{recv_t.symbol.name} has no field `{ident}`")
    return UNKNOWN
