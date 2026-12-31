import re
from keyword import iskeyword
from typing import Literal

from lark import Transformer
from lark.ast_utils import AsList as al
from lark.ast_utils import Ast as at
from pydantic.dataclasses import dataclass

from src.ast_primitives import (
    Bool,
    EmitsCode,
    FcallIdent,
    Float,
    Ident,
    Int,
    Literals,
    Repeater,
    String,
    StructInitIdent,
)
from src.codegen.context import (
    EmitContext,
    ReceiverKind,
    SymbolKind,
    emit_block_stmts,
    hoist_lambda,
    hoist_stmt,
)


@dataclass
class UseAlias(at, EmitsCode):
    """The `as alias` clause of a `use` statement."""

    as_ = "as"
    name: Ident

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class UseStatement(at, EmitsCode):
    """`use "pyray"` or `use "pyray" as rl` — import a Python module. `:`
    separates path segments (`"core:fmt"` -> `core.fmt`, Python's package
    separator); without `as`, the module is bound under its last segment."""

    use_ = "use"
    path: String
    alias: UseAlias | None = None

    def module_and_name(self) -> tuple[str, str]:
        module = str(self.path)[1:-1].replace(":", ".")
        if self.alias is not None:
            return module, str(self.alias.name)
        return module, module.rsplit(".", 1)[-1]

    def emit_code(self, ctx: EmitContext) -> str:
        module, name = self.module_and_name()
        py_name = f"{name}_" if iskeyword(name) else name
        if module == py_name:
            return f"import {module}"
        return f"import {module} as {py_name}"


@dataclass
class Start(at, al, EmitsCode):
    start: list[
        FunctionDefinition
        | TypeDefinition
        | TypeDefinitionTag
        | TypeDefinitionAlias
        | UseStatement
    ]

    def emit_code(self, ctx: EmitContext) -> str:
        from src.codegen.preamble import PREAMBLE

        lines: list[str] = [PREAMBLE.rstrip(), "", ""]
        for item in self.start:
            if (
                isinstance(item, FunctionDefinition)
                and (sym := ctx.resolved.methods.get(id(item))) is not None
                and (binding := sym.method) is not None
                and binding.type_sym is not None
                and binding.type_sym.kind
                in (SymbolKind.TYPE, SymbolKind.TYPE_TAG)
            ):
                # methods on a class-defining type (TypeDefinition /
                # TypeDefinitionTag) emit nested in that type's class body
                # (see their emit_code), not as module-level defs. FREE
                # methods (alt case) and alias receivers stay here: FREE as
                # plain renamed functions, alias receivers because their
                # post-hoc attach line below references the fn by name.
                continue
            lines.append(item.emit_code(ctx))
            lines += ctx.take_hoisted(0)
        # method attachment for alias receivers only: a `type X SomeType`
        # alias emits a plain assignment with no class body to nest a def
        # into, so its methods attach after every definition instead
        # (ordinary assignment is enough for instance methods; classmethods
        # need the wrapper). TypeDefinition/TypeDefinitionTag receivers
        # nested their methods at class emission and are skipped here.
        for item in self.start:
            if isinstance(item, FunctionDefinition) and id(item) in ctx.resolved.methods:
                sym = ctx.resolved.methods[id(item)]
                binding = sym.method
                if binding.kind is ReceiverKind.FREE:
                    continue
                if binding.type_sym.kind is not SymbolKind.TYPE_ALIAS:
                    continue
                fname = sym.py_name
                tname = binding.type_sym.py_name
                if binding.kind is ReceiverKind.CLASS:
                    lines.append(f"{tname}.{fname} = classmethod({fname})")
                else:
                    lines.append(f"{tname}.{fname} = {fname}")
        # entry point: a `main` function, if defined, runs on import
        if any(
            isinstance(item, FunctionDefinition) and str(item.name) == "main"
            for item in self.start
        ):
            lines += ["", "main()"]
        return "\n".join(lines) + "\n"


@dataclass
class Primitives(at, EmitsCode):
    expr: Int | Float | String | Bool

    def emit_code(self, ctx: EmitContext) -> str:
        return self.expr.emit_code(ctx)


@dataclass
class Expression(at, EmitsCode):
    expr: (
        VarDeclaration
        | VarAssignment
        | Ident
        | Primitives
        | TypeInitializationExpression
        | ListLiteralExpression
        | MapLiteralExpression
        | SetLiteralExpression
        | ExpressionBodyBlock
        | InfixOperatorExpression
        | InfixLogicalOperator
        | PrefixLogicalOperator
        | FunctionCallExpression
        | DotChainExpression
        | IfExpression
        | ForExpression
        | BreakExpression
        | ContinueExpression
        | MatchExpression
        | LambdaExpression
        | ParenExpression
    )

    def emit_code(self, ctx: EmitContext) -> str:
        # expression position: statement-shaped constructs hoist
        return self.expr.emit_code(ctx)

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        return self.expr.emit_stmt(ctx)


@dataclass
class ParenExpression(at, EmitsCode):
    open = "("
    expr: Expression
    close = ")"

    def emit_code(self, ctx: EmitContext) -> str:
        return f"({self.expr.emit_code(ctx)})"


@dataclass
class WrappedExpression(at, EmitsCode):
    expr: (
        Ident
        | Int
        | Float
        | String
        | Bool
        | TypeInitializationExpression
        | ListLiteralExpression
        | MapLiteralExpression
        | SetLiteralExpression
        | ExpressionBodyBlock
        | FunctionCallExpression
        | DotChainExpression
    )

    def emit_code(self, ctx: EmitContext) -> str:
        return self.expr.emit_code(ctx)


@dataclass
class DotChainExpression(at, EmitsCode):
    start: WrappedExpression
    chain: DotChain

    def emit_code(self, ctx: EmitContext) -> str:
        left = self.start.emit_code(ctx)
        # `1.a` would lex as a malformed float in Python: parenthesize a
        # numeric left value once, up front, so every later link — including
        # FREE-method sugar that embeds the left value inside a call — is a
        # valid standalone expression
        if left[-1:].isdigit():
            left = f"({left})"
        return _emit_chain(ctx, left, self.chain)


def _emit_chain(ctx: EmitContext, recv: str, chain: DotChain) -> str:
    """Flatten a DotChain onto its left value. Each chain link is `.` or
    `?` followed by an item; the item is either a direct access/call or a
    continuation node that pairs the access/call with the *next* chain
    link. The `?` optional-call marker is dropped (a v1 approximation: v1
    has no maybe-values, so `?` cannot propagate; see dev-notes/plans/codegen.md).

    `recv` is the *emitted* left value so far, updated at every link: a
    call item that resolves to a function marked FREE (the alt method
    case: `self: ExternalType`, no class in this module to attach to) is
    sugar for calling that function with recv as the first argument, so
    recv is embedded in the call, never re-emitted (single evaluation)."""
    item = chain.item.item
    if isinstance(item, DotChainIdentContinuation):
        return _emit_chain(ctx, f"{recv}.{item.ident.emit_code(ctx)}", item.chain)
    if isinstance(item, DotChainCallContinuation):
        return _emit_chain(ctx, _emit_chain_call(ctx, recv, item.call), item.chain)
    if isinstance(item, FunctionCallExpression):
        # bare call in chain position: called on the left value, e.g.
        # `xs?join(", ")` -> xs.join(", ")
        return _emit_chain_call(ctx, recv, item)
    return f"{recv}.{item.emit_code(ctx)}"


def _emit_chain_call(ctx: EmitContext, recv: str, call: FunctionCallExpression) -> str:
    """Emit the full value of `recv.name(args)`. If `name` resolves to a
    function marked FREE (a plain function whose first arg is the receiver
    by the `self: T` / `type: T` convention, T not defined in this module),
    the method syntax is sugar: emit `name(recv, args)` — the resolver
    already renamed the fn to `T_name`, so users of the emitted Python see
    a normal call instead of a failing attribute lookup."""
    sym = ctx.resolved.references.get(id(call.name))
    if sym is not None and sym.method is not None and sym.method.kind is ReceiverKind.FREE:
        args = call.args.emit_code(ctx)
        return f"{sym.py_name}({recv}{', ' if args else ''}{args})"
    return f"{recv}.{call.emit_code(ctx)}"


@dataclass
class DotChain(at, EmitsCode):
    dot: Literals[".,?", ","]
    item: DotChainItem

    def emit_code(self, ctx: EmitContext) -> str:
        return _emit_chain(ctx, self)


@dataclass
class DotChainItem(at, EmitsCode):
    item: (
        Ident
        | FunctionCallExpression
        | DotChainIdentContinuation
        | DotChainCallContinuation
    )

    def emit_code(self, ctx: EmitContext) -> str:
        return self.item.emit_code(ctx)


@dataclass
class DotChainIdentContinuation(at, EmitsCode):
    ident: Ident
    chain: DotChain

    def emit_code(self, ctx: EmitContext) -> str:
        return f"{self.ident.emit_code(ctx)}{_emit_chain(ctx, self.chain)}"


@dataclass
class DotChainCallContinuation(at, EmitsCode):
    call: FunctionCallExpression
    chain: DotChain

    def emit_code(self, ctx: EmitContext) -> str:
        return f"{self.call.emit_code(ctx)}{_emit_chain(ctx, self.chain)}"


@dataclass
class FunctionCallNamedArg(at, EmitsCode):
    arg_name: Ident
    colon = ":"
    expr: Expression

    def emit_code(self, ctx: EmitContext) -> str:
        return f"{ctx.mangled(self.arg_name)}={self.expr.emit_code(ctx)}"


@dataclass
class FunctionCallArg(at, EmitsCode):
    arg: FunctionCallNamedArg | Expression

    def emit_code(self, ctx: EmitContext) -> str:
        return self.arg.emit_code(ctx)


@dataclass
class FunctionCallArgs(at, al, EmitsCode):
    args: Repeater[FunctionCallArg, ","]

    def emit_code(self, ctx: EmitContext) -> str:
        # Python requires positional args before keyword args; mylang's
        # grammar allows them interleaved, so partition first
        positional = []
        named = []
        for a in self.args:
            arg = a.arg
            (named if isinstance(arg, FunctionCallNamedArg) else positional).append(arg)
        return ", ".join(a.emit_code(ctx) for a in [*positional, *named])


@dataclass
class FunctionCallExpression(at, EmitsCode):
    name: FcallIdent
    open = "("
    args: FunctionCallArgs
    close = ")"

    def emit_code(self, ctx: EmitContext) -> str:
        return f"{self.name.emit_code(ctx)}({self.args.emit_code(ctx)})"


@dataclass
class ListLiteralExpression(at, al, EmitsCode):
    start = "list"
    open = "["
    elements: Repeater[Expression, ","]
    close = "]"

    def emit_code(self, ctx: EmitContext) -> str:
        return f"[{', '.join(e.emit_code(ctx) for e in self.elements)}]"


@dataclass
class MapLiteralExpression(at, al, EmitsCode):
    start = "map"
    open = "{"
    elements: Repeater[TypeInitializationBodyProperty, ","]
    close = "}"

    def emit_code(self, ctx: EmitContext) -> str:
        return f"{{{', '.join(p.emit_code(ctx) for p in self.elements)}}}"


@dataclass
class SetLiteralExpression(at, al, EmitsCode):
    start = "set"
    open = "{"
    elements: Repeater[Expression, ","]
    close = "}"

    def emit_code(self, ctx: EmitContext) -> str:
        # `{}` is an empty dict in Python; the empty set is `set()`
        if not list(self.elements):
            return "set()"
        return f"{{{', '.join(e.emit_code(ctx) for e in self.elements)}}}"


@dataclass
class DestructuringPattern(at, al, EmitsCode):
    patterns: Repeater[Ident, ","]

    def emit_code(self, ctx: EmitContext) -> str:
        return ", ".join(ctx.mangled(i) for i in self.patterns)


@dataclass
class VarDeclaration(at, EmitsCode):
    let = "let"
    idents: DestructuringPattern
    eq: Literals["=", ","]
    expr: Expression

    def emit_code(self, ctx: EmitContext) -> str:
        # expression position: hoist the assignment into a function so the
        # declaration's value (the RHS) can be returned
        return hoist_stmt(ctx, self)

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        # the value of a declaration is the bound target(s) — never re-emit
        # the RHS: side effects would run twice and `return let x = f()`
        # would return a second, potentially different call result
        rhs = self.expr.emit_code(ctx)
        idents = list(self.idents.patterns)
        pad = "    " * ctx.indent
        if len(idents) == 1:
            target = ctx.mangled(idents[0])
            return [f"{pad}{target} = {rhs}"], target
        targets = ", ".join(ctx.mangled(i) for i in idents)
        return [f"{pad}{targets} = {rhs}"], f"({targets})"


@dataclass
class AssignableExpression(at, EmitsCode):
    expr: Ident | AssignableDotted

    def emit_code(self, ctx: EmitContext) -> str:
        return self.expr.emit_code(ctx)


@dataclass
class AssignableDotted(at, EmitsCode):
    start: WrappedExpression
    chain: AssignableChain

    def emit_code(self, ctx: EmitContext) -> str:
        return f"{self.start.emit_code(ctx)}{_emit_assignable_chain(ctx, self.chain)}"


def _emit_assignable_chain(ctx: EmitContext, chain: AssignableChain) -> str:
    item = chain.item
    if isinstance(item, AssignableIdentContinuation):
        return f".{item.ident.emit_code(ctx)}{_emit_assignable_chain(ctx, item.chain)}"
    if isinstance(item, AssignableCallContinuation):
        return f".{item.call.emit_code(ctx)}{_emit_assignable_chain(ctx, item.chain)}"
    return f".{item.emit_code(ctx)}"


@dataclass
class AssignableChain(at, EmitsCode):
    dot: Literals[".", ","]
    item: AssignableChainItem

    def emit_code(self, ctx: EmitContext) -> str:
        return _emit_assignable_chain(ctx, self)


@dataclass
class AssignableChainItem(at, EmitsCode):
    item: Ident | AssignableIdentContinuation | AssignableCallContinuation

    def emit_code(self, ctx: EmitContext) -> str:
        return self.item.emit_code(ctx)


@dataclass
class AssignableIdentContinuation(at, EmitsCode):
    ident: Ident
    chain: AssignableChain

    def emit_code(self, ctx: EmitContext) -> str:
        return f"{self.ident.emit_code(ctx)}{_emit_assignable_chain(ctx, self.chain)}"


@dataclass
class AssignableCallContinuation(at, EmitsCode):
    call: FunctionCallExpression
    chain: AssignableChain

    def emit_code(self, ctx: EmitContext) -> str:
        return f"{self.call.emit_code(ctx)}{_emit_assignable_chain(ctx, self.chain)}"


@dataclass
class VarAssignment(at, EmitsCode):
    # Should be 'assignment expression' (handle dots/fcalls/etc)
    assign_to: AssignableExpression
    assign_operator: Literals["=,+=,-=,*=,/=,//=,%=,%%=,and=,or=", ","]
    expr: Expression

    def emit_code(self, ctx: EmitContext) -> str:
        # expression position: hoist; the assignment's value is the RHS
        return hoist_stmt(ctx, self)

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        # the value of an assignment is the assigned target, not a re-emission
        # of the RHS (double evaluation); see VarDeclaration.emit_stmt
        pad = "    " * ctx.indent
        target = self.assign_to.emit_code(ctx)
        rhs = self.expr.emit_code(ctx)
        if self.assign_operator == "%%=":
            # no Python compound form: expand to the irem helper
            # (accepted v1 trade-off: the target chain evaluates twice)
            return [f"{pad}{target} = __mylang_irem({target}, {rhs})"], target
        if self.assign_operator in ("and=", "or="):
            # Python has no compound logical assignment pre-3.10-style; the
            # walrus-free expansion is fine (target evaluates twice, v1)
            py_op = "and" if self.assign_operator == "and=" else "or"
            return [f"{pad}{target} = ({target} {py_op} {rhs})"], target
        op = ctx.operator_table.get(self.assign_operator, self.assign_operator)
        return [f"{pad}{target} {op} {rhs}"], target


"""
a += 1  # a equals a add 1
a -= 1  # sub
a *= 1  # mul
a /= 1  # div
a //= 1 # idiv
a %= 1  # rem
a %%= 1 # irem
a and= b  # a equals a and b
a or= b   # a equals a or b
a if= b   # a equals b if b
a if+= b  # a equals a+b if b
a if-= b  # a equals a+b if b
"""


@dataclass
class GenericsRepeater(at, al, EmitsCode):
    open = "["
    generics: Repeater[Ident, ","]
    close = "]"

    def emit_code(self, ctx: EmitContext) -> str:
        return ", ".join(g.emit_code(ctx) for g in self.generics)


@dataclass
class GenericsDefinition(at, EmitsCode):
    generics: GenericsRepeater | None = None

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class TypeDefinitionBody(at, al, EmitsCode):
    open = "{"
    properties: Repeater[FunctionArg, ","]
    close = "}"

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


def _alias_hoisted(block: list[str], code: str) -> str:
    """Rewrite references in `code` (which sits inside a Python class body
    where `__`-prefixed names are private-name-mangled) to a
    single-underscore alias, and append that alias assignment to the hoisted
    def's lines. Extracts the name from a header with or without parameters
    (`def __mylang_block_1():` / `def __mylang_lambda_2(x):`) and matches
    both bare function-object references and calls."""
    header = block[0]
    def_name = header.removeprefix("def ").split("(", 1)[0]
    alias = "_" + def_name.lstrip("_")
    pattern = rf"(?<![A-Za-z0-9_]){re.escape(def_name)}(?![A-Za-z0-9_])"
    code = re.sub(pattern, alias, code)
    block.append(f"{alias} = {def_name}")
    return code


def _emit_nested_methods(ctx: EmitContext, type_sym) -> list[str]:
    """Emit every base-case method bound to `type_sym` as a def nested in the
    class body the caller is building (one indent deeper than ctx): a real
    method on the generated class, so users of the emitted Python see
    `def get_age(self):` inside `class User:` rather than a post-hoc
    `User.get_age = get_age` assignment line. Classmethods get the
    decorator; FREE methods never reach here (their type_sym is None)."""
    if type_sym is None:
        return []
    pad = "    " * (ctx.indent + 1)
    inner = ctx.indented()
    lines: list[str] = []
    for sym in ctx.resolved.methods.values():
        binding = sym.method
        if binding is None or binding.type_sym is not type_sym:
            continue
        # defs already pending in the buffer belong to the enclosing
        # emission and must not nest inside this method (same pending-
        # isolation as hoist_stmt)
        pending = list(ctx.hoisted)
        ctx.hoisted.clear()
        if binding.kind is ReceiverKind.CLASS:
            lines.append(f"{pad}@classmethod")
        code = binding.node.emit_code(inner)
        # FunctionDefinition now emits signature-default hoists inline
        # inside the class body (consistent mangling); any hoist still left
        # pending here would flush at module level, so route its references
        # through a single-underscore alias defined alongside the def (same
        # trick as defaulted type properties)
        for block in ctx.hoisted:
            code = _alias_hoisted(block, code)
        ctx.hoisted[:0] = pending
        lines.append(code)
    return lines


@dataclass
class TypeDefinition(at, EmitsCode):
    type = "type"
    name: Ident
    generics: GenericsDefinition
    body: TypeDefinitionBody

    def emit_code(self, ctx: EmitContext) -> str:
        # class with an __init__ assigning every property. A property with
        # a default emits a defaulted parameter; Python requires defaults
        # to be contiguous at the end, so every parameter positioned after
        # the first defaulted one also gets a `=None` default and falls
        # back to it when absent (v1: type checks would catch a missing
        # required property; the backend does not).
        name = ctx.mangled(self.name)
        pad = "    " * ctx.indent
        # duplicate property names in the source (the corpus has them):
        # last definition wins, like redeclaration elsewhere
        by_name: dict[str, FunctionArg] = {}
        for p in self.body.properties:
            by_name[ctx.mangled(p.name)] = p
        props = list(by_name.values())
        # build params first: a default expression may hoist a block def,
        # and it must land *before* the class so the body can call it.
        # Defaults do NOT go in the signature: Python private-name-mangles
        # any __-prefixed identifier appearing in class scope (turning
        # `__mylang_block_1()` into `_Default__mylang_block_1()`), so the
        # default value is applied in the body via a `is None` check
        # instead. (v1: mylang has no null, so passing an explicit None to
        # override a default cannot be expressed — acceptable.)
        hoisted = ctx.take_hoisted(0)
        arg_names = list(by_name)
        defaults: dict[str, str] = {}
        params = ""
        for a, p in zip(arg_names, props, strict=True):
            if p.default_value is not None:
                d = p.default_value.emit_code(ctx)
                # a default in expression position may have hoisted a
                # block/lambda def; its use lands inside the class body,
                # where Python private-name-mangles every __-prefixed
                # identifier. Alias each hoisted def to a
                # single-underscore module-level name (mangling needs two
                # leading underscores) and reference it through the alias.
                for block in ctx.hoisted:
                    d = _alias_hoisted(block, d)
                    hoisted += block
                ctx.hoisted.clear()
                defaults[a] = d
        # every parameter defaults to None: v1 does not enforce
        # requiredness (User{} with missing fields compiles and runs; the
        # resolver will catch this once type checking exists)
        lines = hoisted + [f"{pad}@dataclass(slots=True)", f"{pad}class {name}:"]
        body_pad = pad + "    "
        for a in arg_names:
            lines.append(f"{body_pad}{a}: Any = None")
        if defaults:
            # defaults apply in __post_init__ (a dunder, so class-body name
            # mangling never touches the block alias it may call): the
            # signature stays uniform (`field = None`) and v1 cannot express
            # an explicit None to override a default (mylang has no null)
            lines.append(f"{body_pad}def __post_init__(self):")
            for a, default in defaults.items():
                lines.append(f"{body_pad}    if self.{a} is None:")
                lines.append(f"{body_pad}        self.{a} = {default}")
        # base-case methods nest as real defs in the class body (the
        # resolver bound them to this type's symbol); with methods present
        # the body is never empty, so `pass` is only for the empty case.
        # definitions is keyed by the *name* node (see _Acc.bind).
        type_sym = ctx.resolved.definitions.get(id(self.name))
        method_lines = _emit_nested_methods(ctx, type_sym)
        # hoisted defs from method defaults are referenced textually inside
        # the class body; emit them (and their aliases) before the class so
        # they exist when Python evaluates method defaults at class creation
        method_hoisted = ctx.take_hoisted(0)
        if not arg_names and not defaults and not method_lines:
            lines.append(f"{body_pad}pass")
        lines += method_lines
        return "\n".join(method_hoisted + lines)


@dataclass
class InitializationParamNamed(at, EmitsCode):
    value: Ident
    colon = ":"
    type: Expression

    def emit_code(self, ctx: EmitContext) -> str:
        return f"{ctx.mangled(self.value)}={self.type.emit_code(ctx)}"


# @dataclass
# class DefaultSpread(at):
#     spread: Literals["..", ","]


@dataclass
class InitializationParamNamedOrExpr(at, EmitsCode):
    value: Expression | InitializationParamNamed

    def emit_code(self, ctx: EmitContext) -> str:
        return self.value.emit_code(ctx)


@dataclass
class InitializationParamList(at, al, EmitsCode):
    values: Repeater[InitializationParamNamedOrExpr, ","]

    def emit_code(self, ctx: EmitContext) -> str:
        return ", ".join(v.emit_code(ctx) for v in self.values)


@dataclass
class TypeAnnotationParamNamed(at, EmitsCode):
    value: Ident
    colon = ":"
    type: TypeAnnotation

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class TypeAnnotationTypeOrNamed(at, EmitsCode):
    value: TypeAnnotation | TypeAnnotationParamNamed

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class TagBodyVariantBody(at, al, EmitsCode):
    open = "{"
    properties: Repeater[TypeAnnotationTypeOrNamed, ","]
    close = "}"

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class TagBodyVariant(at, EmitsCode):
    ident: Ident
    tag_body: TagBodyVariantBody | None = None

    def emit_code(self, ctx: EmitContext) -> str:
        return ctx.mangled(self.ident)


@dataclass
class TypeDefinitionTagBody(at, al, EmitsCode):
    open = "{"
    properties: Repeater[TagBodyVariant, ","]
    close = "}"

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class TypeDefinitionTag(at, EmitsCode):
    type = "type"
    name: Ident
    generics: GenericsDefinition
    tag = "tag"
    body: TypeDefinitionTagBody

    def emit_code(self, ctx: EmitContext) -> str:
        # base class + one variant class per TagBodyVariant; each variant
        # carries its properties as positional fields
        name = ctx.mangled(self.name)
        pad = "    " * ctx.indent
        lines = [f"{pad}class {name}:", f"{pad}    pass"]
        for variant in self.body.properties:
            vname = ctx.mangled(variant.ident)
            props = (
                list(variant.tag_body.properties) if variant.tag_body is not None else []
            )
            # tag-body props are TypeAnnotationTypeOrNamed; the named ones
            # have `value: type`; emit all as positional fields
            field_names = [
                ctx.mangled(p.value.value) if hasattr(p.value, "value") else "__mylang_anon"
                for p in props
                if hasattr(p.value, "value")
            ]
            lines.append(f"{pad}class {vname}({name}):")
            if field_names:
                params = "".join(f", {f}=None" for f in field_names)
                lines.append(f"{pad}    def __init__(self{params}):")
                for f in field_names:
                    lines.append(f"{pad}        self.{f} = {f}")
            else:
                lines.append(f"{pad}    pass")
        # base-case methods nest in the tag base class; variants inherit
        # them (definitions is keyed by the name node, see _Acc.bind)
        type_sym = ctx.resolved.definitions.get(id(self.name))
        method_lines = _emit_nested_methods(ctx, type_sym)
        # the base class body is `class X: pass` above — replace the pass
        # with the method defs
        if method_lines:
            if lines[1] == f"{pad}    pass":
                lines.pop(1)
            lines[1:1] = method_lines
        return "\n".join(lines)


@dataclass
class TypeDefinitionAlias(at, EmitsCode):
    type = "type"
    name: Ident
    generics: GenericsDefinition
    aliasing_type: TypeAnnotation

    def emit_code(self, ctx: EmitContext) -> str:
        # class alias: `type MyInt int` -> MyInt = int's target if known,
        # else an alias assignment to the annotation's root name (v1:
        # annotations are dropped, so alias to the raw name or object)
        name = ctx.mangled(self.name)
        target = _annotation_root_name(self.aliasing_type)
        pad = "    " * ctx.indent
        if target is not None:
            return f"{pad}{name} = {target}"
        return f"{pad}{name} = object  # type alias; target not representable in v1"


def _annotation_root_name(ann: "TypeAnnotation") -> str | None:
    """Best-effort Python name for a type annotation (annotations are
    dropped at emit; aliases still want *some* target)."""
    annot = ann.annot if isinstance(ann, TypeAnnotation) else ann
    if isinstance(annot, QualifiedTypeAnnotation):
        return f"{annot.module}.{annot.name}"
    if hasattr(annot, "type") and isinstance(getattr(annot, "type"), Ident):
        return str(annot.type)
    return None


@dataclass
class TypeInitializationBodyProperty(at, EmitsCode):
    property: Ident
    colon = ":"
    expr: Expression

    def emit_code(self, ctx: EmitContext) -> str:
        # map-literal entry (the only user of this node): the key is a
        # literal name, never a variable read, so it emits as a quoted
        # string — `{a: 1}` in Python would read `a` as a variable
        return f'"{self.property}": {self.expr.emit_code(ctx)}'


@dataclass
class TypeInitializationBody(at, EmitsCode):
    open = "{"
    properties: InitializationParamList
    close = "}"

    def emit_code(self, ctx: EmitContext) -> str:
        return self.properties.emit_code(ctx)


@dataclass
class TypeInitializationExpression(at, EmitsCode):
    name: StructInitIdent
    body: TypeInitializationBody

    def emit_code(self, ctx: EmitContext) -> str:
        return f"{self.name.emit_code(ctx)}({self.body.emit_code(ctx)})"


@dataclass
class TypeAnnotationError(at, EmitsCode):
    error: TypeAnnotation

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class TypeAnnotationMaybe(at, EmitsCode):
    may: TypeAnnotationMaybeExpr | None = None

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class TypeAnnotationMaybeExpr(at, EmitsCode):
    may: Literals["?", ","]
    error: TypeAnnotationError | None = None

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class ListTypeAnnotation(at, EmitsCode):
    start = "list"
    open = "["
    list_type: TypeAnnotation
    close = "]"

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class SetTypeAnnotation(at, EmitsCode):
    start = "set"
    open = "{"
    set_type: TypeAnnotation
    close = "}"

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class MapTypeAnnotation(at, EmitsCode):
    start = "map"
    open = "{"
    key_type: RawTypeAnnotation
    colon = ":"
    value_type: TypeAnnotation
    close = "}"

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class FunctionTypeAnnotationArgs(at, al, EmitsCode):
    types: Repeater[TypeAnnotation, ","]

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class FunctionTypeAnnotation(at, EmitsCode):
    fn = "fn"
    open = "("
    types: FunctionTypeAnnotationArgs
    close = ")"
    returns: FunctionReturns

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class TypeTypeAnnotationPropField(at, EmitsCode):
    field: Ident
    colon = ":"
    type: TypeAnnotation

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class TypeTypeAnnotationPropFunc(at, EmitsCode):
    fn = "fn"
    name: FcallIdent
    open = "("
    types: FunctionTypeAnnotationArgs
    close = ")"
    returns: FunctionReturns

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class TypeTypeAnnotationProp(at, EmitsCode):
    prop: TypeTypeAnnotationPropField | TypeTypeAnnotationPropFunc

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class TypeTypeAnnotation(at, al, EmitsCode):
    type = "type"
    open = "{"
    props: Repeater[TypeTypeAnnotationProp, ","]
    close = "}"

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class TypeTagAnnotation(at, EmitsCode):
    type = "type"
    tag = "tag"
    props: TypeDefinitionTagBody

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class RawTypeAnnotation(at, EmitsCode):
    type: Ident

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class QualifiedTypeAnnotation(at, EmitsCode):
    """`module.Type` in annotation position, e.g. `self: pyray.Vector2`.
    The module must name a `use` binding in scope; a bare `Vector2` is not
    looked up through imports (it is Unknown unless defined locally)."""

    module: Ident
    dot: Literals["."]
    name: Ident

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class TupleTypeAnnotation(at, al, EmitsCode):
    open = "("
    types: Repeater[TypeAnnotation, ","]
    close = ")"

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class TypeAnnotation(at, EmitsCode):
    annot: (
        RawTypeAnnotation
        | QualifiedTypeAnnotation
        | ListTypeAnnotation
        | SetTypeAnnotation
        | MapTypeAnnotation
        | TupleTypeAnnotation
        | FunctionTypeAnnotation
        | TypeTypeAnnotation
        | TypeTagAnnotation
    )
    generics: GenericsDefinition
    maybe: TypeAnnotationMaybe

    def emit_code(self, ctx: EmitContext) -> str:
        # annotations are dropped at emit (v1: maybe-types are declarable
        # but not usable; see dev-notes/plans/codegen.md decisions register)
        return ""


@dataclass
class FunctionArgDefault(at, EmitsCode):
    equals: Literals["=", ","]
    expr: Expression

    def emit_code(self, ctx: EmitContext) -> str:
        return self.expr.emit_code(ctx)


@dataclass
class FunctionArg(at, EmitsCode):
    name: Ident
    colon = ":"
    type: TypeAnnotation
    default_value: FunctionArgDefault | None = None

    def emit_code(self, ctx: EmitContext) -> str:
        # a parameter spec, e.g. `value: int = 10` -> `value=10`
        if self.default_value is not None:
            return f"{ctx.mangled(self.name)}={self.default_value.emit_code(ctx)}"
        return ctx.mangled(self.name)


@dataclass
class FunctionArgs(at, al, EmitsCode):
    open = "("
    args: Repeater[FunctionArg, ","]
    close = ")"

    def emit_code(self, ctx: EmitContext) -> str:
        # same contiguity rule as TypeDefinition: once a defaulted param
        # appears, every later param needs a default too
        out: list[str] = []
        seen_default = False
        for a in self.args:
            if a.default_value is not None:
                seen_default = True
                out.append(f"{ctx.mangled(a.name)}={a.default_value.emit_code(ctx)}")
            elif seen_default:
                out.append(f"{ctx.mangled(a.name)}=None")
            else:
                out.append(ctx.mangled(a.name))
        return ", ".join(out)


@dataclass
class ExpressionBodyBlock(at, al, EmitsCode):
    open = "{"
    exprs: list[Expression]
    close = "}"

    def emit_code(self, ctx: EmitContext) -> str:
        # block in expression position: hoist into a named function just
        # before the use site and call it (dev-notes/plans/codegen.md: hoisting,
        # always)
        return hoist_stmt(ctx, self)

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        # block as a statement: its value is the last expression's value
        return emit_block_stmts(ctx, self.exprs)


@dataclass
class ExpressionBodySingle(at, EmitsCode):
    colon = ":"
    exprs: Expression

    def emit_code(self, ctx: EmitContext) -> str:
        return self.exprs.emit_code(ctx)

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        return self.exprs.emit_stmt(ctx)


@dataclass
class ExpressionBodyEither(at, EmitsCode):
    body: ExpressionBodySingle | ExpressionBodyBlock

    def emit_code(self, ctx: EmitContext) -> str:
        return self.body.emit_code(ctx)

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        return self.body.emit_stmt(ctx)


@dataclass
class LambdaParameters(at, al, EmitsCode):
    """Bare lambda parameter list: `fn a, b: ...`; empty means `fn: ...`."""

    names: Repeater[Ident, ","]

    def emit_code(self, ctx: EmitContext) -> str:
        return ", ".join(ctx.mangled(name) for name in self.names)


@dataclass
class LambdaExpression(at, EmitsCode):
    """Anonymous function: `fn x: x + 1` or `fn x, y { x + y }`. Params
    are bare identifiers (untyped in v1); the body reuses the named-function
    body forms. `fn` is reserved (src/ast_primitives.py), so it cannot be
    mistaken for an identifier in expression position. Hoisted into a nested
    Python def just before the use site; the emitted value is the function
    object name, not a call."""

    fn = "fn"
    params: LambdaParameters
    body: ExpressionBodyEither

    def emit_code(self, ctx: EmitContext) -> str:
        return hoist_lambda(ctx, self.params.emit_code(ctx), self.body)


@dataclass
class ExpressionBodyThing(at, EmitsCode):
    body: Expression

    def emit_code(self, ctx: EmitContext) -> str:
        return self.body.emit_code(ctx)

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        return self.body.emit_stmt(ctx)


@dataclass
class FunctionReturns(at, EmitsCode):
    type: TypeAnnotation | None = None

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class FunctionDefinition(at, EmitsCode):
    fn = "fn"
    name: Ident
    generics: GenericsDefinition
    args: FunctionArgs
    returns: FunctionReturns
    body: ExpressionBodyEither

    def emit_code(self, ctx: EmitContext) -> str:
        pad = "    " * ctx.indent
        # Python evaluates parameter defaults when the def statement executes,
        # so defs hoisted while emitting the signature (e.g. a lambda default)
        # must land immediately before the def (and be isolated from body
        # hoists). At method indent this places them in the class body, where
        # Python mangles both the def and its default reference consistently.
        pending = list(ctx.hoisted)
        ctx.hoisted.clear()
        args_code = self.args.emit_code(ctx)
        arg_hoisted = ctx.take_hoisted(ctx.indent)
        ctx.hoisted.extend(pending)
        header = f"{pad}def {ctx.mangled(self.name)}({args_code}):"
        body_ctx = ctx.indented()
        inner = self.body.body
        if isinstance(inner, ExpressionBodySingle):
            exprs = [inner.exprs]
        else:
            exprs = list(inner.exprs)
        body_lines, value = emit_block_stmts(body_ctx, exprs)
        if value is not None:
            body_lines.append("    " * body_ctx.indent + f"return {value}")
        if not body_lines:
            body_lines.append("    " * body_ctx.indent + "pass")
        return "\n".join(arg_hoisted + [header] + body_lines)


@dataclass
class MatchExpression(at, EmitsCode):
    match = "match"
    expr: Expression
    open = "{"
    cases: MatchExpressionCases
    close = "}"

    def emit_code(self, ctx: EmitContext) -> str:
        # v1: match is lowered at desugar; reaching emit_code means the
        # desugar pass did not run. Hoist a statement form instead.
        return hoist_stmt(ctx, self)

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        from src.codegen.match_lowering import lower_match_stmts

        return lower_match_stmts(self, ctx)


@dataclass
class MatchExpressionCases(at, al, EmitsCode):
    cases: list[MatchExpressionCase]

    def emit_code(self, ctx: EmitContext) -> str:
        return ""


@dataclass
class MatchExpressionCasePatternType(at, EmitsCode):
    expr: Ident | Primitives

    def emit_code(self, ctx: EmitContext) -> str:
        return self.expr.emit_code(ctx)


@dataclass
class MatchExpressionCasePattern(at, al, EmitsCode):
    patterns: Repeater[MatchExpressionCasePatternType, ","]

    def emit_code(self, ctx: EmitContext) -> str:
        return ", ".join(p.emit_code(ctx) for p in self.patterns)


@dataclass
class MatchExpressionCase(at, EmitsCode):
    case = "case"
    patterns: MatchExpressionCasePattern
    expr: Expression

    def emit_code(self, ctx: EmitContext) -> str:
        return self.expr.emit_code(ctx)


@dataclass
class ForExpression(at, EmitsCode):
    # `for` is the language's only loop keyword. `while` is deliberately
    # absent from the grammar and will not be added: a bool condition already
    # loops (see dev-notes/plans/codegen.md decisions register #7).
    for_ = "for"
    cond: Expression
    binding: ForBinding
    body: Expression

    def emit_code(self, ctx: EmitContext) -> str:
        # value-carrying loop in expression position: hoist
        return hoist_stmt(ctx, self)

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        # `for <expr>`: an iterable is iterated (for-each); a bool loops
        # while truthy, the condition re-evaluated each round through the
        # thunk (see __mylang_each in the preamble). The value is the last
        # body value across iterations, None when the loop runs zero times
        pad = "    " * ctx.indent
        acc = ctx.fresh("for")
        lines = [f"{pad}{acc} = None"]
        iter_name = ctx.fresh("iter")
        cond = self.cond.emit_code(ctx)
        lines.append(f"{pad}for {iter_name} in __mylang_each(lambda: ({cond})):")
        body_ctx = ctx.indented()
        body_ctx.loop_depth = ctx.loop_depth + 1
        if self.binding.bind is not None:
            idents = list(self.binding.bind.idents.patterns)
            targets = ", ".join(ctx.mangled(i) for i in idents)
            bpad = "    " * body_ctx.indent
            if len(idents) == 1:
                lines.append(f"{bpad}{targets} = {iter_name}")
            else:
                lines.append(f"{bpad}{targets} = {iter_name}")
        stmts, value = self.body.emit_stmt(body_ctx)
        body_lines = ctx.take_hoisted(body_ctx.indent) + stmts
        if value is not None:
            body_lines.append("    " * body_ctx.indent + f"{acc} = {value}")
        if not body_lines:
            # `for x in xs { }` — Python still needs an indented block
            body_lines.append("    " * body_ctx.indent + "pass")
        lines += body_lines
        return lines, acc


@dataclass
class ForBindingExpression(at, EmitsCode):
    let = "let"
    idents: DestructuringPattern

    def emit_code(self, ctx: EmitContext) -> str:
        return ", ".join(ctx.mangled(i) for i in self.idents.patterns)


@dataclass
class ForBinding(at, EmitsCode):
    bind: ForBindingExpression | None = None

    def emit_code(self, ctx: EmitContext) -> str:
        return self.bind.emit_code(ctx) if self.bind is not None else ""


def _emit_loop_control(ctx: EmitContext, keyword: str) -> tuple[list[str], str | None]:
    # break/continue only make sense as statements directly in a `for` body:
    # outside a loop Python would reject the generated code with a
    # SyntaxError, and an expression-position block hoists into its own def
    # where loop control cannot cross, so reject both with a clear error
    if ctx.loop_depth == 0:
        raise ValueError(
            f"`{keyword}` outside a loop: `{keyword}` is only valid as a "
            "statement inside a `for` body"
        )
    return ["    " * ctx.indent + keyword], None


@dataclass
class BreakExpression(at, EmitsCode):
    break_ = "break"

    def emit_code(self, ctx: EmitContext) -> str:
        raise ValueError(
            "`break` cannot be used as a value; use it as a statement inside "
            "a `for` body"
        )

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        return _emit_loop_control(ctx, "break")


@dataclass
class ContinueExpression(at, EmitsCode):
    continue_ = "continue"

    def emit_code(self, ctx: EmitContext) -> str:
        raise ValueError(
            "`continue` cannot be used as a value; use it as a statement "
            "inside a `for` body"
        )

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        return _emit_loop_control(ctx, "continue")


@dataclass
class IfExpression(at, EmitsCode):
    if_ = "if"
    cond: Expression
    body: ExpressionBodyThing
    continuation: IfContinuation | None = None

    def emit_code(self, ctx: EmitContext) -> str:
        # conditional expression: Python ternary over block bodies via
        # hoisting when needed
        cond = self.cond.emit_code(ctx)
        then_val = self.body.emit_code(ctx)
        if self.continuation is None:
            return f"({then_val} if {cond} else None)"
        cont = self.continuation.cont
        else_val = cont.emit_code(ctx)
        return f"({then_val} if {cond} else {else_val})"

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        # statement form: Python if/elif/else; each branch body emits its
        # own statements and the branch value goes to a temp
        pad = "    " * ctx.indent
        acc = ctx.fresh("if")
        lines = [f"{pad}{acc} = None"]
        cur_pad = pad
        cond = self.cond.emit_code(ctx)
        lines.append(f"{cur_pad}if {cond}:")
        body_ctx = ctx.indented()
        stmts, value = self.body.emit_stmt(body_ctx)
        lines += ctx.take_hoisted(body_ctx.indent) + stmts
        if value is not None:
            lines.append("    " * body_ctx.indent + f"{acc} = {value}")
        cont = self.continuation
        while cont is not None:
            node = cont.cont
            cont_pad = "    " * ctx.indent
            if isinstance(node, ElseIfExpression):
                cond = node.cond.emit_code(ctx)
                lines.append(f"{cont_pad}elif {cond}:")
                stmts, value = node.body.emit_stmt(body_ctx)
                lines += ctx.take_hoisted(body_ctx.indent) + stmts
                if value is not None:
                    lines.append("    " * body_ctx.indent + f"{acc} = {value}")
                cont = node.continuation
            else:
                lines.append(f"{cont_pad}else:")
                stmts, value = node.body.emit_stmt(body_ctx)
                lines += ctx.take_hoisted(body_ctx.indent) + stmts
                if value is not None:
                    lines.append("    " * body_ctx.indent + f"{acc} = {value}")
                cont = None
        return lines, acc


@dataclass
class IfContinuation(at, EmitsCode):
    cont: ElseIfExpression | ElseExpression

    def emit_code(self, ctx: EmitContext) -> str:
        return self.cont.emit_code(ctx)


@dataclass
class ElseIfExpression(at, EmitsCode):
    elif_ = "elif"
    cond: Expression
    body: ExpressionBodyThing
    continuation: IfContinuation | None = None

    def emit_code(self, ctx: EmitContext) -> str:
        cond = self.cond.emit_code(ctx)
        then_val = self.body.emit_code(ctx)
        if self.continuation is None:
            return f"({then_val} if {cond} else None)"
        return f"({then_val} if {cond} else {self.continuation.emit_code(ctx)})"


@dataclass
class ElseExpression(at, EmitsCode):
    else_ = "else"
    body: ExpressionBodyThing

    def emit_code(self, ctx: EmitContext) -> str:
        return self.body.emit_code(ctx)


@dataclass
class InfixOperatorExpression(at, EmitsCode):
    # should have an 'ident expression'
    # same for variable assignment, a.b.c() + 10 + a, but disallow arbitrary expressions? or do I allow?
    left_hand: Expression
    operator: Literals["+,-,*,/,//,%,%%,==,!=,<,<=,>,>=", ","]
    right_hand: Expression

    def emit_code(self, ctx: EmitContext) -> str:
        op = ctx.operator_table.get(self.operator, self.operator)
        left = self.left_hand.emit_code(ctx)
        right = self.right_hand.emit_code(ctx)
        if not op.isidentifier() or op in ("and", "or", "not"):
            return f"({left} {op} {right})"
        # non-Python operators route to helper calls: a %% b -> __mylang_irem(a, b)
        return f"{op}({left}, {right})"


@dataclass
class InfixLogicalOperator(at, EmitsCode):
    left_hand: Expression
    operator: Literals["and,or", ","]
    right_hand: Expression

    def emit_code(self, ctx: EmitContext) -> str:
        op = ctx.operator_table.get(self.operator, self.operator)
        return (
            f"({self.left_hand.emit_code(ctx)} {op} {self.right_hand.emit_code(ctx)})"
        )


@dataclass
class PrefixLogicalOperator(at, EmitsCode):
    prefix: Literals["not", ","]
    expr: Expression

    def emit_code(self, ctx: EmitContext) -> str:
        return f"(not {self.expr.emit_code(ctx)})"


# Assignment Operators: = += -= and= or= etc


class ToAst(Transformer):
    IDENT = Ident
    FCALLIDENT = FcallIdent
    STRUCTINITIDENT = StructInitIdent
    FLOAT = Float
    INT = Int
    STRING = String
    BOOL = Bool
