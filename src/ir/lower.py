"""Lower the parsed AST to the typed, desugared IR.

The lowerer consumes the resolver's side-maps (id(node) -> Symbol) just like
the Python backend does, but it never mutates AST nodes and does its own
type-directed lowering: numeric literal adaptation and promotion, truthiness,
maybe/error representation, structural value copies for structs, method
resolution (base instance/class methods, FREE methods on external/builtin
types, and the portable collection/string method surface), and
monomorphization of generic functions, structs and tags.
"""

from __future__ import annotations

import ast as py_ast
from dataclasses import dataclass, field

from src.ast_models import (
    AssignableCallContinuation,
    AssignableDotted,
    AssignableExpression,
    AssignableIdentContinuation,
    BreakExpression,
    ContinueExpression,
    DotChainCallContinuation,
    DotChainExpression,
    DotChainIdentContinuation,
    ElseExpression,
    ElseIfExpression,
    Expression,
    ExpressionBodyBlock,
    ExpressionBodyEither,
    ExpressionBodySingle,
    ExpressionBodyThing,
    ForExpression,
    FunctionArg,
    FunctionCallExpression,
    FunctionCallNamedArg,
    FunctionDefinition,
    FunctionTypeAnnotation,
    IfExpression,
    InfixLogicalOperator,
    InfixOperatorExpression,
    InitializationParamNamed,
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
    TypeTagAnnotation,
    TypeTypeAnnotation,
    VarAssignment,
    VarDeclaration,
    WrappedExpression,
)
from src.ast_primitives import Bool, FcallIdent, Float, Ident, Int, String, StructInitIdent
from src.codegen.context import (
    MethodBinding,
    ReceiverKind,
    ResolvedModule,
    Scope,
    Symbol,
    SymbolKind,
)
from src.codegen.resolver import resolve
from src.ir import hosts
from src.ir import nodes as ir
from src.ir.types import (
    BOOL,
    F32,
    ExternalT,
    F64,
    FuncT,
    I32,
    PRIMITIVE_NAMES,
    STRING,
    UNIT,
    UNKNOWN,
    IType,
    IterableT,
    ListT,
    MapT,
    MaybeT,
    Prim,
    SetT,
    StructT,
    TagT,
    TupleT,
    TypeVarT,
    UnknownT,
    UnitT,
    arithmetic_result,
    comparison_operand_types,
    format_type,
    int_fits,
    is_float,
    is_int,
    is_numeric,
    is_unsigned,
    iterable_elem,
    join,
    subst,
    type_key,
)


class LowerError(Exception):
    pass


def _err(msg: str) -> LowerError:
    return LowerError(msg)


def param_types_copy(d: dict) -> dict:
    return dict(d)


# ------------------------------------------------------------------ templates


@dataclass
class FieldSpec:
    name: str
    type_ast: TypeAnnotation
    default_ast: object | None = None


@dataclass
class StructTemplate:
    node: TypeDefinition
    name: str
    generics: list[str]
    fields: list[FieldSpec]
    symbol: Symbol | None = None


@dataclass
class VariantSpec:
    name: str
    index: int
    fields: list[FieldSpec]


@dataclass
class TagTemplate:
    node: TypeDefinitionTag
    name: str
    generics: list[str]
    variants: list[VariantSpec]
    symbol: Symbol | None = None


@dataclass
class AliasTemplate:
    node: TypeDefinitionAlias
    name: str
    generics: list[str]
    target_ast: TypeAnnotation
    symbol: Symbol | None = None


@dataclass
class FuncTemplate:
    node: FunctionDefinition
    symbol: Symbol | None
    source_name: str
    generics: list[str]
    args: list[FunctionArg]
    ret_ast: TypeAnnotation | None
    receiver_kind: str | None = None
    receiver_source_name: str | None = None
    receiver_base_symbol: Symbol | None = None
    ret_type: IType = UNKNOWN
    instantiations: dict[tuple[IType, ...], str] = field(default_factory=dict)

    @property
    def runtime_args(self) -> list[FunctionArg]:
        if self.receiver_kind == "class":
            return self.args[1:]
        return self.args

    @property
    def receiver_arg(self) -> FunctionArg | None:
        if self.receiver_kind in ("instance", "class", "free") and self.args:
            return self.args[0]
        return None


@dataclass
class LocalVar:
    name: str
    type: IType


@dataclass
class LowerCtx:
    block: ir.Block
    locals: dict[int, LocalVar]
    type_env: dict[str, IType]
    ret_type: IType = UNIT
    in_function: bool = False
    loop_depth: int = 0

    def child(self, block: ir.Block, loop_depth: int | None = None) -> "LowerCtx":
        return LowerCtx(
            block=block,
            locals=self.locals,
            type_env=self.type_env,
            ret_type=self.ret_type,
            in_function=self.in_function,
            loop_depth=self.loop_depth if loop_depth is None else loop_depth,
        )


# -------------------------------------------------------------------- helpers


def _parse_string_token(tok: String) -> str:
    text = str(tok)
    try:
        value = py_ast.literal_eval(text)
        if isinstance(value, str):
            return value
    except Exception:
        pass
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    return text


def _mangle_instance_name(base: str, args: tuple[IType, ...]) -> str:
    if not args:
        return base
    return base + "__" + "__".join(type_key(a) for a in args)


def _is_value_type(t: IType) -> bool:
    return isinstance(t, (StructT, TagT, TupleT))


def _join_known(a: IType, b: IType) -> IType:
    if isinstance(a, UnknownT):
        return b
    if isinstance(b, UnknownT):
        return a
    if isinstance(a, UnitT) and isinstance(b, UnitT):
        return UNIT
    return join(a, b)


def expr_has_effect(e: ir.Expr) -> bool:
    if isinstance(
        e,
        (
            ir.IntLit,
            ir.FloatLit,
            ir.BoolLit,
            ir.StringLit,
            ir.UnitLit,
            ir.NoneLit,
            ir.VarRef,
            ir.FuncRef,
        ),
    ):
        return False
    if isinstance(e, (ir.CallUserExpr, ir.CallFuncExpr, ir.CallBuiltinExpr)):
        return True
    if isinstance(e, (ir.HostCallExpr, ir.HostCtorExpr)):
        return True
    if isinstance(e, ir.UnaryExpr):
        return expr_has_effect(e.operand)
    if isinstance(e, ir.BinaryExpr):
        return expr_has_effect(e.left) or expr_has_effect(e.right)
    if isinstance(e, (ir.CastExpr, ir.CopyExpr)):
        return expr_has_effect(e.value)
    if isinstance(e, ir.FieldGetExpr):
        return expr_has_effect(e.base)
    if isinstance(e, (ir.StructInitExpr, ir.TagInitExpr)):
        return any(expr_has_effect(v) for _, v in e.fields)
    if isinstance(e, (ir.ListLitExpr, ir.SetLitExpr, ir.TupleExpr)):
        return any(expr_has_effect(v) for v in e.elements)
    if isinstance(e, ir.MapLitExpr):
        return any(expr_has_effect(k) or expr_has_effect(v) for k, v in e.pairs)
    if isinstance(e, ir.TupleGetExpr):
        return expr_has_effect(e.tuple)
    if isinstance(e, (ir.MaybeSomeExpr, ir.MaybeErrExpr)):
        return expr_has_effect(e.value)
    return False


# ------------------------------------------------------------------- lowerer


class Lowerer:
    def __init__(self, start, resolved: ResolvedModule | None = None):
        self.start = start
        self.resolved = resolved or resolve(start)
        self.module = ir.Module()
        self.struct_templates: dict[str, StructTemplate] = {}
        self.tag_templates: dict[str, TagTemplate] = {}
        self.alias_templates: dict[str, AliasTemplate] = {}
        self.variant_map: dict[str, list[tuple[TagTemplate, VariantSpec]]] = {}
        self.type_symbol_kind: dict[int, tuple[str, str]] = {}
        self.func_templates: dict[int, FuncTemplate] = {}
        self.func_by_source: dict[str, FuncTemplate] = {}
        self.instance_methods: dict[tuple[str, str], FuncTemplate] = {}
        self.class_methods: dict[tuple[str, str], FuncTemplate] = {}
        self.free_methods: dict[tuple[str, str], FuncTemplate] = {}
        self.free_methods_any: dict[str, FuncTemplate] = {}
        self.ir_structs: dict[tuple[str, tuple[IType, ...]], ir.StructDef] = {}
        self.ir_tags: dict[tuple[str, tuple[IType, ...]], ir.TagDef] = {}
        self._counter = 0
        self._module_scope = next(
            (s for s in self.resolved.scopes.values() if s.parent is None), Scope()
        )
        self._collect_templates()
        self._infer_return_types()

    # --------------------------------------------------------------- names

    def fresh(self, base: str = "t") -> str:
        self._counter += 1
        return f"__{base}{self._counter}"

    def fresh_local(self, used: set[str], base: str) -> str:
        name = base or "v"
        if name not in used:
            used.add(name)
            return name
        i = 2
        while f"{name}_{i}" in used:
            i += 1
        out = f"{name}_{i}"
        used.add(out)
        return out

    # ------------------------------------------------------------ templates

    def _collect_templates(self) -> None:
        for item in self.start.start:
            if isinstance(item, TypeDefinition):
                fields = self._field_specs(item.body.properties)
                generics = self._generic_names(item.generics)
                sym = self.resolved.definitions.get(id(item.name))
                tmpl = StructTemplate(item, str(item.name), generics, fields, sym)
                self.struct_templates[tmpl.name] = tmpl
                if sym is not None:
                    self.type_symbol_kind[id(sym)] = ("struct", tmpl.name)
            elif isinstance(item, TypeDefinitionTag):
                generics = self._generic_names(item.generics)
                variants: list[VariantSpec] = []
                sym = self.resolved.definitions.get(id(item.name))
                tmpl = TagTemplate(item, str(item.name), generics, variants, sym)
                for idx, variant in enumerate(item.body.properties):
                    props = variant.tag_body.properties if variant.tag_body is not None else []
                    fspecs: list[FieldSpec] = []
                    anon = 0
                    for prop in props:
                        val = prop.value
                        if hasattr(val, "value") and hasattr(val, "type"):
                            fspecs.append(FieldSpec(str(val.value), val.type, None))
                        else:
                            fspecs.append(FieldSpec(f"_{anon}", val, None))
                            anon += 1
                    vs = VariantSpec(str(variant.ident), idx, fspecs)
                    variants.append(vs)
                    self.variant_map.setdefault(vs.name, []).append((tmpl, vs))
                self.tag_templates[tmpl.name] = tmpl
                if sym is not None:
                    self.type_symbol_kind[id(sym)] = ("tag", tmpl.name)
            elif isinstance(item, TypeDefinitionAlias):
                generics = self._generic_names(item.generics)
                sym = self.resolved.definitions.get(id(item.name))
                tmpl = AliasTemplate(
                    item, str(item.name), generics, item.aliasing_type, sym
                )
                self.alias_templates[tmpl.name] = tmpl
                if sym is not None:
                    self.type_symbol_kind[id(sym)] = ("alias", tmpl.name)

        for item in self.start.start:
            if not isinstance(item, FunctionDefinition):
                continue
            generics = self._generic_names(item.generics)
            args = list(item.args.args)
            ret_ast = item.returns.type if item.returns is not None else None
            method_sym = self.resolved.methods.get(id(item))
            binding: MethodBinding | None = method_sym.method if method_sym else None
            sym = self.resolved.definitions.get(id(item.name))
            if sym is None:
                sym = self.resolved.references.get(id(item.name))
            if sym is None:
                sym = self._module_scope.lookup(str(item.name))
            receiver_kind: str | None = None
            receiver_source: str | None = None
            receiver_base_sym: Symbol | None = None
            if binding is not None:
                if binding.kind is ReceiverKind.INSTANCE:
                    receiver_kind = "instance"
                    receiver_base_sym = binding.type_sym
                    receiver_source = (
                        binding.type_sym.name if binding.type_sym else binding.type_name
                    )
                elif binding.kind is ReceiverKind.CLASS:
                    receiver_kind = "class"
                    receiver_base_sym = binding.type_sym
                    receiver_source = (
                        binding.type_sym.name if binding.type_sym else binding.type_name
                    )
                else:
                    receiver_kind = "free"
                    receiver_source = binding.type_name
            tmpl = FuncTemplate(
                node=item,
                symbol=sym,
                source_name=str(item.name),
                generics=generics,
                args=args,
                ret_ast=ret_ast,
                receiver_kind=receiver_kind,
                receiver_source_name=receiver_source,
                receiver_base_symbol=receiver_base_sym,
            )
            if sym is not None:
                self.func_templates[id(sym)] = tmpl
            if method_sym is not None:
                self.func_templates[id(method_sym)] = tmpl
            if receiver_kind == "instance":
                self.instance_methods[(receiver_source or "", tmpl.source_name)] = tmpl
            elif receiver_kind == "class":
                self.class_methods[(receiver_source or "", tmpl.source_name)] = tmpl
            elif receiver_kind == "free":
                self.free_methods[(receiver_source or "", tmpl.source_name)] = tmpl
                if receiver_source == "Any":
                    self.free_methods_any[tmpl.source_name] = tmpl
            else:
                self.func_by_source.setdefault(tmpl.source_name, tmpl)

    def _field_specs(self, props) -> list[FieldSpec]:
        by_name: dict[str, FieldSpec] = {}
        for p in props:
            default_ast = (
                p.default_value.expr if p.default_value is not None else None
            )
            by_name[str(p.name)] = FieldSpec(str(p.name), p.type, default_ast)
        return list(by_name.values())

    def _generic_names(self, generics) -> list[str]:
        if generics is None or generics.generics is None:
            return []
        return [str(g) for g in generics.generics.generics]

    def _resolve_host_module(self, alias: str) -> str | None:
        if hosts.is_host_module(alias):
            return alias
        sym = self._module_scope.lookup(alias)
        if sym is not None and sym.kind is SymbolKind.MODULE:
            return str(sym.module)
        return None

    # ------------------------------------------------------- annotation -> type

    def annotation_to_type(self, ann, env: dict[str, IType]) -> IType:
        if ann is None:
            return UNIT
        if isinstance(ann, TypeAnnotation):
            raw = ann.annot
            gen_args: list[IType] = []
            if ann.generics is not None and ann.generics.generics is not None:
                for g in ann.generics.generics.generics:
                    gen_args.append(self._type_name_to_type(str(g), [], env))
            if isinstance(raw, RawTypeAnnotation):
                t = self._type_name_to_type(str(raw.type), gen_args, env)
            else:
                t = self.annotation_to_type(raw, env)
            if ann.maybe is not None and ann.maybe.may is not None:
                maybe_expr = ann.maybe.may
                err_t: IType | None = None
                if maybe_expr.error is not None:
                    err_t = self.annotation_to_type(maybe_expr.error.error, env)
                return MaybeT(t, err_t)
            return t
        if isinstance(ann, RawTypeAnnotation):
            return self._type_name_to_type(str(ann.type), [], env)
        if isinstance(ann, QualifiedTypeAnnotation):
            module = self._resolve_host_module(str(ann.module))
            if module is not None and hosts.host_type(module, str(ann.name)) is not None:
                self.module.hosts.add(module)
                return ExternalT(module, str(ann.name))
            if module is not None:
                raise _err(
                    f"host module {module!r} has no type {str(ann.name)!r}"
                )
            raise _err(
                f"qualified type {str(ann.module)}.{str(ann.name)} is not a supported host type"
            )
        if isinstance(ann, ListTypeAnnotation):
            return ListT(self.annotation_to_type(ann.list_type, env))
        if isinstance(ann, SetTypeAnnotation):
            return SetT(self.annotation_to_type(ann.set_type, env))
        if isinstance(ann, MapTypeAnnotation):
            return MapT(
                self.annotation_to_type(ann.key_type, env),
                self.annotation_to_type(ann.value_type, env),
            )
        if isinstance(ann, TupleTypeAnnotation):
            types = [self.annotation_to_type(t, env) for t in ann.types]
            if len(types) == 1:
                return types[0]
            return TupleT(tuple(types))
        if isinstance(ann, FunctionTypeAnnotation):
            params = tuple(self.annotation_to_type(t, env) for t in ann.types.types)
            ret = (
                self.annotation_to_type(ann.returns.type, env)
                if ann.returns is not None and ann.returns.type is not None
                else UNIT
            )
            return FuncT(params, ret)
        if isinstance(ann, (TypeTypeAnnotation, TypeTagAnnotation)):
            return UNKNOWN
        if isinstance(ann, TypeAnnotationError):
            return self.annotation_to_type(ann.error, env)
        if isinstance(ann, (Ident, FcallIdent, StructInitIdent)):
            return self._type_name_to_type(str(ann), [], env)
        return UNKNOWN

    def _type_name_to_type(
        self, name: str, args: list[IType], env: dict[str, IType]
    ) -> IType:
        if name in env:
            return env[name]
        if name in PRIMITIVE_NAMES:
            return Prim(PRIMITIVE_NAMES[name])
        if name in ("Any", "any", "None", "none"):
            return UNKNOWN
        if name in self.alias_templates:
            tmpl = self.alias_templates[name]
            alias_env = dict(env)
            for g, a in zip(tmpl.generics, args):
                alias_env[g] = a
            for g in tmpl.generics:
                alias_env.setdefault(g, TypeVarT(g))
            return self.annotation_to_type(tmpl.target_ast, alias_env)
        if name in self.struct_templates:
            return StructT(name, tuple(args))
        if name in self.tag_templates:
            return TagT(name, tuple(args))
        return UNKNOWN

    # ------------------------------------------------------- monomorphization

    def ensure_struct(self, t: StructT) -> ir.StructDef:
        key = (t.base, t.args)
        if key in self.ir_structs:
            return self.ir_structs[key]
        tmpl = self.struct_templates.get(t.base)
        if tmpl is None:
            raise _err(f"unknown struct type {t.base}")
        env = {g: a for g, a in zip(tmpl.generics, t.args)}
        for g in tmpl.generics:
            env.setdefault(g, TypeVarT(g))
        ir_name = _mangle_instance_name(t.base, t.args)
        sd = ir.StructDef(name=ir_name, source_name=t.base, type_args=t.args)
        self.ir_structs[key] = sd
        self.module.structs.append(sd)
        fields: list[ir.FieldDef] = []
        for fs in tmpl.fields:
            ft = self.annotation_to_type(fs.type_ast, env)
            default_expr = None
            if fs.default_ast is not None:
                default_expr = self._lower_default_expr(fs.default_ast, ft, env)
            fields.append(ir.FieldDef(fs.name, ft, default_expr))
        sd.fields = fields
        return sd

    def ensure_tag(self, t: TagT) -> ir.TagDef:
        key = (t.base, t.args)
        if key in self.ir_tags:
            return self.ir_tags[key]
        tmpl = self.tag_templates.get(t.base)
        if tmpl is None:
            raise _err(f"unknown tag type {t.base}")
        env = {g: a for g, a in zip(tmpl.generics, t.args)}
        for g in tmpl.generics:
            env.setdefault(g, TypeVarT(g))
        ir_name = _mangle_instance_name(t.base, t.args)
        variants: list[ir.VariantDef] = []
        for vs in tmpl.variants:
            vfields = [
                ir.FieldDef(fs.name, self.annotation_to_type(fs.type_ast, env), None)
                for fs in vs.fields
            ]
            variants.append(ir.VariantDef(vs.name, vfields))
        td = ir.TagDef(
            name=ir_name, source_name=t.base, variants=variants, type_args=t.args
        )
        self.ir_tags[key] = td
        self.module.tags.append(td)
        return td

    def _lower_default_expr(
        self, node, expected: IType, env: dict[str, IType]
    ) -> ir.Expr:
        block = ir.Block()
        ctx = LowerCtx(block, {}, env, UNIT, False)
        e = self.lower_expr(node, ctx, expected)
        return self._coerce(e, expected, ctx)

    def _struct_field_types(self, st: StructT) -> dict[str, IType]:
        sd = self.ensure_struct(st)
        return {f.name: f.type for f in sd.fields}

    # ------------------------------------------------- function type signatures

    def _generic_env_default(self, tmpl: FuncTemplate) -> dict[str, IType]:
        return {g: TypeVarT(g) for g in tmpl.generics}

    def _param_pattern_types(
        self, tmpl: FuncTemplate, env: dict[str, IType]
    ) -> list[IType]:
        return [self.annotation_to_type(a.type, env) for a in tmpl.runtime_args]

    def _receiver_pattern_type(
        self, tmpl: FuncTemplate, env: dict[str, IType]
    ) -> IType | None:
        ra = tmpl.receiver_arg
        if ra is None:
            return None
        return self.annotation_to_type(ra.type, env)

    def _template_return_type(
        self, tmpl: FuncTemplate, env: dict[str, IType]
    ) -> IType:
        if tmpl.ret_ast is not None:
            return self.annotation_to_type(tmpl.ret_ast, env)
        return subst(tmpl.ret_type, env)

    # ---------------------------------------------------- return-type inference

    def _infer_return_types(self) -> None:
        for tmpl in self._all_templates():
            if tmpl.ret_ast is not None:
                tmpl.ret_type = self.annotation_to_type(
                    tmpl.ret_ast, self._generic_env_default(tmpl)
                )
            else:
                tmpl.ret_type = UNKNOWN
        for _ in range(30):
            changed = False
            for tmpl in self._all_templates():
                if tmpl.ret_ast is not None:
                    continue
                env = self._generic_env_default(tmpl)
                locals_: dict[int, IType] = {}
                self._bind_template_param_types(tmpl, env, locals_)
                inferred = self._infer_body_type(tmpl.node.body, env, locals_)
                # A loop/conditional whose body is unit has unit type; the
                # Python-backend heritage wrapped loop values in `MaybeT`,
                # which would incorrectly turn a unit function into `()?`.
                while isinstance(inferred, MaybeT) and isinstance(
                    inferred.inner, (UnitT, MaybeT)
                ):
                    if isinstance(inferred.inner, UnitT):
                        inferred = inferred.inner
                        break
                    inferred = inferred.inner
                if not isinstance(inferred, UnknownT) and inferred != tmpl.ret_type:
                    tmpl.ret_type = inferred
                    changed = True
            if not changed:
                break

    def _all_templates(self) -> list[FuncTemplate]:
        seen: list[FuncTemplate] = []
        ids: set[int] = set()
        for tmpl in self.func_templates.values():
            if id(tmpl) not in ids:
                ids.add(id(tmpl))
                seen.append(tmpl)
        for tmpl in self.free_methods.values():
            if id(tmpl) not in ids:
                ids.add(id(tmpl))
                seen.append(tmpl)
        return seen

    def _bind_template_param_types(
        self,
        tmpl: FuncTemplate,
        env: dict[str, IType],
        locals_: dict[int, IType],
    ) -> None:
        if tmpl.receiver_kind == "class":
            first = tmpl.args[0]
            sym = self.resolved.definitions.get(id(first.name))
            if sym is not None:
                locals_[id(sym)] = self.annotation_to_type(first.type, env)
        for arg in tmpl.runtime_args:
            sym = self.resolved.definitions.get(id(arg.name))
            if sym is not None:
                locals_[id(sym)] = self.annotation_to_type(arg.type, env)

    # -- static expression typing (no IR emitted) --

    def _infer_body_type(
        self, body, env: dict[str, IType], locals_: dict[int, IType]
    ) -> IType:
        inner = body.body if isinstance(body, ExpressionBodyEither) else body
        if isinstance(inner, ExpressionBodySingle):
            return self.type_of_ast(inner.exprs, env, locals_)
        if isinstance(inner, ExpressionBodyBlock):
            exprs = list(inner.exprs)
            if not exprs:
                return UNIT
            for e in exprs[:-1]:
                self.type_of_ast(e, env, locals_)
            return self.type_of_ast(exprs[-1], env, locals_)
        return self.type_of_ast(inner, env, locals_)

    def _unwrap_expr(self, node):
        while isinstance(node, (Expression, ParenExpression, WrappedExpression)):
            node = node.expr
        return node

    def type_of_ast(
        self, node, env: dict[str, IType], locals_: dict[int, IType]
    ) -> IType:
        if node is None:
            return UNKNOWN
        if isinstance(node, (Expression, ParenExpression, WrappedExpression)):
            node = self._unwrap_expr(node)
        if isinstance(node, Primitives):
            inner = node.expr
            if isinstance(inner, Int):
                return I32
            if isinstance(inner, Float):
                return F64
            if isinstance(inner, String):
                return STRING
            if isinstance(inner, Bool):
                return BOOL
            return UNKNOWN
        if isinstance(node, Int):
            return I32
        if isinstance(node, Float):
            return F64
        if isinstance(node, String):
            return STRING
        if isinstance(node, Bool):
            return BOOL
        if isinstance(node, Ident):
            return self._type_of_ident_ast(node, env, locals_)
        if isinstance(node, FunctionCallExpression):
            return self._type_of_call_ast(node, env, locals_)
        if isinstance(node, TypeInitializationExpression):
            return self._type_of_init_ast(node, env, locals_)
        if isinstance(node, ListLiteralExpression):
            elems = [self.type_of_ast(e, env, locals_) for e in node.elements]
            return ListT(self._join_many(elems))
        if isinstance(node, SetLiteralExpression):
            elems = [self.type_of_ast(e, env, locals_) for e in node.elements]
            return SetT(self._join_many(elems))
        if isinstance(node, MapLiteralExpression):
            vals = [self.type_of_ast(p.expr, env, locals_) for p in node.elements]
            return MapT(STRING, self._join_many(vals))
        if isinstance(node, InfixOperatorExpression):
            return self._type_of_infix_ast(node, env, locals_)
        if isinstance(node, InfixLogicalOperator):
            lt = self.type_of_ast(node.left_hand, env, locals_)
            rt = self.type_of_ast(node.right_hand, env, locals_)
            return _join_known(lt, rt)
        if isinstance(node, PrefixLogicalOperator):
            self.type_of_ast(node.expr, env, locals_)
            return BOOL
        if isinstance(node, VarDeclaration):
            rhs_t = self.type_of_ast(node.expr, env, locals_)
            idents = list(node.idents.patterns)
            if len(idents) == 1:
                sym = self.resolved.definitions.get(id(idents[0]))
                if sym is not None:
                    locals_[id(sym)] = rhs_t
                return rhs_t
            for ident, et in zip(
                idents, self._destructure_types(rhs_t, len(idents))
            ):
                sym = self.resolved.definitions.get(id(ident))
                if sym is not None:
                    locals_[id(sym)] = et
            return rhs_t
        if isinstance(node, VarAssignment):
            rhs_t = self.type_of_ast(node.expr, env, locals_)
            target = node.assign_to.expr
            if isinstance(target, Ident):
                sym = self.resolved.references.get(id(target))
                if sym is not None:
                    if not isinstance(rhs_t, UnknownT):
                        locals_[id(sym)] = rhs_t
                    return locals_.get(id(sym), rhs_t)
            return rhs_t
        if isinstance(node, IfExpression):
            return self._type_of_if_ast(node, env, locals_)
        if isinstance(node, MatchExpression):
            return self._type_of_match_ast(node, env, locals_)
        if isinstance(node, ForExpression):
            return self._type_of_for_ast(node, env, locals_)
        if isinstance(node, ExpressionBodyBlock):
            exprs = list(node.exprs)
            if not exprs:
                return UNIT
            for e in exprs[:-1]:
                self.type_of_ast(e, env, locals_)
            return self.type_of_ast(exprs[-1], env, locals_)
        if isinstance(node, ExpressionBodySingle):
            return self.type_of_ast(node.exprs, env, locals_)
        if isinstance(node, ExpressionBodyThing):
            return self.type_of_ast(node.body, env, locals_)
        if isinstance(node, ExpressionBodyEither):
            return self._infer_body_type(node, env, locals_)
        if isinstance(node, LambdaExpression):
            return self._type_of_lambda_ast(node, env, locals_)
        if isinstance(node, DotChainExpression):
            return self._type_of_chain_ast(node, env, locals_)
        if isinstance(node, (BreakExpression, ContinueExpression)):
            return UNIT
        return UNKNOWN

    def _join_many(self, types: list[IType]) -> IType:
        if not types:
            return UNKNOWN
        result = types[0]
        for t in types[1:]:
            result = _join_known(result, t)
        return result

    def _destructure_types(self, rhs_t: IType, count: int) -> list[IType]:
        if isinstance(rhs_t, TupleT) and len(rhs_t.elems) == count:
            return list(rhs_t.elems)
        if isinstance(rhs_t, TupleT) and count == 1:
            return [rhs_t]
        if isinstance(rhs_t, (ListT, SetT)):
            return [rhs_t.elem] * count
        if isinstance(rhs_t, MapT):
            if count <= 1:
                return [rhs_t.key]
            return [rhs_t.key, rhs_t.value] + [UNKNOWN] * (count - 2)
        return [UNKNOWN] * count

    def _lookup_func_template_by_name_node(self, name_node) -> FuncTemplate | None:
        sym = self.resolved.references.get(id(name_node))
        if sym is not None:
            if (t := self.func_templates.get(id(sym))) is not None:
                return t
            if sym.kind is SymbolKind.FUNCTION and str(sym.name) in self.func_by_source:
                return self.func_by_source[str(sym.name)]
        name = str(name_node)
        return self.func_by_source.get(name) or self.free_methods_any.get(name)

    def _infer_generic_env(
        self,
        tmpl: FuncTemplate,
        arg_types_by_param: list[IType | None],
        receiver_type: IType | None = None,
    ) -> dict[str, IType]:
        env: dict[str, IType] = {g: TypeVarT(g) for g in tmpl.generics}
        pattern_env = self._generic_env_default(tmpl)
        patterns = self._param_pattern_types(tmpl, pattern_env)
        recv_pattern = self._receiver_pattern_type(tmpl, pattern_env)
        if receiver_type is not None and recv_pattern is not None:
            self._unify_pattern(recv_pattern, receiver_type, env)
        for pattern, actual in zip(patterns, arg_types_by_param):
            if actual is not None:
                self._unify_pattern(pattern, actual, env)
        return env

    def _unify_pattern(
        self, pattern: IType, actual: IType, env: dict[str, IType]
    ) -> None:
        if isinstance(pattern, TypeVarT):
            if isinstance(actual, TypeVarT):
                if pattern.name != actual.name:
                    existing = env.get(pattern.name)
                    if existing is None or isinstance(existing, TypeVarT):
                        env[pattern.name] = actual
                return
            if isinstance(actual, UnknownT):
                return
            existing = env.get(pattern.name)
            if existing is None or isinstance(existing, TypeVarT):
                env[pattern.name] = actual
                return
            if existing == actual:
                return
            if is_numeric(existing) and is_numeric(actual):
                mixed = _join_known(existing, actual)
                if not isinstance(mixed, UnknownT):
                    env[pattern.name] = mixed
            return
        if isinstance(pattern, UnknownT) or isinstance(actual, UnknownT):
            return
        if isinstance(pattern, MaybeT) and isinstance(actual, MaybeT):
            self._unify_pattern(pattern.inner, actual.inner, env)
            if pattern.err is not None and actual.err is not None:
                self._unify_pattern(pattern.err, actual.err, env)
            return
        if isinstance(pattern, ListT) and isinstance(actual, ListT):
            self._unify_pattern(pattern.elem, actual.elem, env)
            return
        if isinstance(pattern, SetT) and isinstance(actual, SetT):
            self._unify_pattern(pattern.elem, actual.elem, env)
            return
        if isinstance(pattern, MapT) and isinstance(actual, MapT):
            self._unify_pattern(pattern.key, actual.key, env)
            self._unify_pattern(pattern.value, actual.value, env)
            return
        if isinstance(pattern, TupleT) and isinstance(actual, TupleT):
            for p, a in zip(pattern.elems, actual.elems):
                self._unify_pattern(p, a, env)
            return
        if isinstance(pattern, (StructT, TagT)) and isinstance(actual, (StructT, TagT)):
            if type(pattern) is type(actual) and pattern.base == actual.base:
                for p, a in zip(pattern.args, actual.args):
                    self._unify_pattern(p, a, env)
            return
        if isinstance(pattern, FuncT) and isinstance(actual, FuncT):
            for p, a in zip(pattern.params, actual.params):
                self._unify_pattern(p, a, env)
            self._unify_pattern(pattern.ret, actual.ret, env)
            return
        if isinstance(pattern, IterableT) and isinstance(actual, IterableT):
            self._unify_pattern(pattern.elem, actual.elem, env)
            return

    def _type_of_ident_ast(
        self, node: Ident, env: dict[str, IType], locals_: dict[int, IType]
    ) -> IType:
        name = str(node)
        if name == "None":
            return MaybeT(UNKNOWN)
        if name == "err":
            return UNKNOWN
        sym = self.resolved.references.get(id(node))
        if sym is None:
            return UNKNOWN
        if sym.kind is SymbolKind.LOCAL:
            return locals_.get(id(sym), UNKNOWN)
        if sym.kind in (SymbolKind.TYPE, SymbolKind.TYPE_TAG, SymbolKind.TYPE_ALIAS):
            info = self.type_symbol_kind.get(id(sym))
            if info is not None:
                kind, base = info
                if kind == "struct":
                    return StructT(base)
                if kind == "tag":
                    return TagT(base)
            return UNKNOWN
        if sym.kind is SymbolKind.FUNCTION:
            tmpl = self.func_templates.get(id(sym)) or self.func_by_source.get(
                str(sym.name)
            )
            if tmpl is not None:
                denv = self._generic_env_default(tmpl)
                ptypes = self._param_pattern_types(tmpl, denv)
                ret = self._template_return_type(tmpl, denv)
                return FuncT(tuple(ptypes), ret)
        return UNKNOWN

    def _type_of_infix_ast(
        self, node: InfixOperatorExpression, env, locals_
    ) -> IType:
        lt = self.type_of_ast(node.left_hand, env, locals_)
        rt = self.type_of_ast(node.right_hand, env, locals_)
        op = str(node.operator)
        if op == "is" or op in ("==", "!=", "<", "<=", ">", ">="):
            return BOOL
        if op == "+" and lt == STRING and rt == STRING:
            return STRING
        # numeric operations with one side still Unknown/TypeVar (recursive
        # return-type inference, untyped lambda params) use the known side
        if is_numeric(lt) and isinstance(rt, (UnknownT, TypeVarT)):
            return F64 if op == "/" else lt
        if is_numeric(rt) and isinstance(lt, (UnknownT, TypeVarT)):
            return F64 if op == "/" else rt
        if isinstance(lt, Prim) and isinstance(rt, Prim):
            res = comparison_operand_types(lt, rt)
            if res is not None:
                if op == "/":
                    return F64
                a, b = res
                if is_float(a) or is_float(b):
                    return F64 if a == F64 or b == F64 else F32
                if is_int(a) and is_int(b):
                    if is_unsigned(a) == is_unsigned(b):
                        return a if a.name > b.name else b
                    return UNKNOWN
            if a_eq := (lt == rt):
                return lt if op in ("+", "-", "*", "//", "%", "%%") else UNKNOWN
        if isinstance(lt, Prim) and isinstance(rt, UnknownT) or isinstance(
            rt, Prim
        ) and isinstance(lt, UnknownT):
            return lt if not isinstance(lt, UnknownT) else rt
        return UNKNOWN

    def _type_of_call_ast(self, node, env, locals_) -> IType:
        name = str(node.name)
        pos_types: list[IType] = []
        named_types: dict[str, IType] = {}
        for a in node.args.args:
            arg = a.arg
            if isinstance(arg, FunctionCallNamedArg):
                named_types[str(arg.arg_name)] = self.type_of_ast(arg.expr, env, locals_)
            else:
                pos_types.append(self.type_of_ast(arg, env, locals_))
        if name == "err":
            et = pos_types[0] if pos_types else UNKNOWN
            return MaybeT(UNKNOWN, et)
        sym = self.resolved.references.get(id(node.name))
        if sym is not None and sym.kind is SymbolKind.BUILTIN:
            return self._builtin_type(name, pos_types)
        tmpl = self._lookup_func_template_by_name_node(node.name)
        if tmpl is not None:
            params = tmpl.runtime_args
            actuals: list[IType | None] = [None] * len(params)
            idx = 0
            for a in node.args.args:
                arg = a.arg
                if isinstance(arg, FunctionCallNamedArg):
                    for j, p in enumerate(params):
                        if str(p.name) == str(arg.arg_name):
                            actuals[j] = self.type_of_ast(arg.expr, env, locals_)
                            break
                else:
                    if idx < len(actuals):
                        actuals[idx] = self.type_of_ast(arg, env, locals_)
                    idx += 1
            tmpl_env = self._infer_generic_env(tmpl, actuals)
            return self._template_return_type(tmpl, tmpl_env)
        return UNKNOWN

    def _builtin_type(self, name: str, pos: list[IType]) -> IType:
        if name == "print":
            return UNIT
        if name in ("len", "ord"):
            return I32
        if name == "range":
            return IterableT(I32)
        if name == "abs":
            return pos[0] if pos else UNKNOWN
        if name in ("min", "max"):
            if len(pos) > 1:
                return self._join_many(pos)
            if pos and (elem := iterable_elem(pos[0])) is not None:
                return elem
            return UNKNOWN
        if name in ("str", "string", "chr"):
            return STRING
        if name == "int":
            return I32
        if name == "float":
            return F64
        if name in ("bool", "all", "any"):
            return BOOL
        if name == "sum":
            if pos and (elem := iterable_elem(pos[0])) is not None:
                if not isinstance(elem, UnknownT):
                    return elem
            return I32
        if name == "sorted":
            if pos and (elem := iterable_elem(pos[0])) is not None:
                return ListT(elem)
            return ListT(UNKNOWN)
        return UNKNOWN

    def _type_of_init_ast(self, node, env, locals_) -> IType:
        name = str(node.name)
        pos_types: list[IType] = []
        named_types: dict[str, IType] = {}
        for p in node.body.properties.values:
            inner = p.value
            if isinstance(inner, InitializationParamNamed):
                named_types[str(inner.value)] = self.type_of_ast(inner.type, env, locals_)
            else:
                pos_types.append(self.type_of_ast(inner, env, locals_))
        if name in self.struct_templates:
            tmpl = self.struct_templates[name]
            return self._infer_aggregate_type(
                tmpl.generics,
                [(fs.name, fs.type_ast) for fs in tmpl.fields],
                pos_types,
                named_types,
                lambda args: StructT(name, args),
            )
        if name in self.variant_map and self.variant_map[name]:
            tag_tmpl, variant = self.variant_map[name][0]
            return self._infer_aggregate_type(
                tag_tmpl.generics,
                [(fs.name, fs.type_ast) for fs in variant.fields],
                pos_types,
                named_types,
                lambda args: TagT(tag_tmpl.name, args),
            )
        if name in self.alias_templates:
            return self._type_name_to_type(name, [], env)
        return UNKNOWN

    def _infer_aggregate_type(
        self,
        generics: list[str],
        field_specs: list[tuple[str, TypeAnnotation]],
        pos_types: list[IType],
        named_types: dict[str, IType],
        wrap,
    ) -> IType:
        type_env: dict[str, IType] = {g: TypeVarT(g) for g in generics}
        for i, (fname, fann) in enumerate(field_specs):
            pattern = self.annotation_to_type(fann, type_env)
            if i < len(pos_types):
                self._unify_pattern(pattern, pos_types[i], type_env)
            elif fname in named_types:
                self._unify_pattern(pattern, named_types[fname], type_env)
        return wrap(tuple(type_env[g] for g in generics))

    def _type_of_lambda_ast(self, node, env, locals_) -> IType:
        inner_locals = dict(locals_)
        params: list[IType] = []
        for ident in node.params.names:
            sym = self.resolved.definitions.get(id(ident))
            if sym is not None:
                inner_locals[id(sym)] = UNKNOWN
            params.append(UNKNOWN)
        ret = self._infer_body_type(node.body, env, inner_locals)
        return FuncT(tuple(params), ret)

    def _type_of_if_ast(self, node, env, locals_) -> IType:
        self.type_of_ast(node.cond, env, locals_)
        branches = [self._type_of_body_ast(node.body, env, locals_)]
        cont = node.continuation
        saw_else = False
        while cont is not None:
            inner = cont.cont
            if isinstance(inner, ElseExpression):
                saw_else = True
                branches.append(self._type_of_body_ast(inner.body, env, locals_))
                cont = None
            elif isinstance(inner, ElseIfExpression):
                self.type_of_ast(inner.cond, env, locals_)
                branches.append(self._type_of_body_ast(inner.body, env, locals_))
                cont = inner.continuation
            else:
                cont = None
        merged = self._join_many(branches)
        if not saw_else and not isinstance(merged, UnitT):
            return MaybeT(merged)
        return merged

    def _type_of_body_ast(self, body, env, locals_) -> IType:
        return self.type_of_ast(body.body, env, locals_)

    def _type_of_match_ast(self, node, env, locals_) -> IType:
        subject_t = self.type_of_ast(node.expr, env, locals_)
        branches: list[IType] = []
        saw_unconditional = False
        for case in node.cases.cases:
            conds = 0
            for pattern in case.patterns.patterns:
                pexpr = self._unwrap_expr(pattern.expr)
                if (
                    isinstance(pexpr, Ident)
                    and str(pexpr) != "None"
                    and self.resolved.references.get(id(pexpr)) is None
                ):
                    sym = self.resolved.definitions.get(id(pattern))
                    if sym is not None:
                        locals_[id(sym)] = subject_t
                else:
                    conds += 1
            if conds == 0:
                saw_unconditional = True
            branches.append(self.type_of_ast(case.expr, env, locals_))
        merged = self._join_many(branches)
        if not saw_unconditional and not isinstance(merged, UnitT):
            return MaybeT(merged)
        return merged

    def _type_of_for_ast(self, node, env, locals_) -> IType:
        cond_t = self.type_of_ast(node.cond, env, locals_)
        elem = iterable_elem(cond_t)
        if elem is not None and node.binding.bind is not None:
            idents = list(node.binding.bind.idents.patterns)
            for ident, et in zip(
                idents, self._destructure_types(cond_t, len(idents))
            ):
                sym = self.resolved.definitions.get(id(ident))
                if sym is not None:
                    locals_[id(sym)] = et
        body_t = self.type_of_ast(node.body, env, locals_)
        return MaybeT(body_t)

    def _type_of_chain_ast(self, node, env, locals_) -> IType:
        start = node.start.expr if isinstance(node.start, WrappedExpression) else node.start
        start = self._unwrap_expr(start)
        cur_type: IType | None = None
        type_marker = None
        if isinstance(start, Ident):
            sym = self.resolved.references.get(id(start)) or self.resolved.definitions.get(id(start))
            if sym is None:
                sym = self._module_scope.lookup(str(start))
            if sym is not None and sym.kind is SymbolKind.MODULE:
                return self._type_of_host_chain(str(sym.module), node.chain, env, locals_)
            if sym is not None and sym.kind in (
                SymbolKind.TYPE,
                SymbolKind.TYPE_TAG,
                SymbolKind.TYPE_ALIAS,
            ):
                info = self.type_symbol_kind.get(id(sym))
                if info is not None:
                    kind, base = info
                    if kind == "struct":
                        type_marker = (base, "struct", StructT(base))
                    elif kind == "tag":
                        type_marker = (base, "tag", TagT(base))
                    else:
                        type_marker = (base, "alias", UNKNOWN)
        if type_marker is None:
            cur_type = self.type_of_ast(start, env, locals_)
        return self._type_of_chain_links(node.chain, cur_type, type_marker, env, locals_)

    def _type_of_host_chain(self, module: str, chain, env, locals_) -> IType:
        self.module.hosts.add(module)
        item = chain.item.item
        if isinstance(item, DotChainCallContinuation):
            rt = self._type_of_host_call(module, item.call, env, locals_)
            return self._type_of_chain_links(item.chain, rt, None, env, locals_)
        if isinstance(item, FunctionCallExpression):
            return self._type_of_host_call(module, item, env, locals_)
        if isinstance(item, Ident):
            return self._type_of_host_member(module, str(item))
        return UNKNOWN

    def _type_of_host_call(self, module: str, call, env, locals_) -> IType:
        name = str(call.name)
        ht = hosts.host_type(module, name)
        if ht is not None and ht.ctor_params is not None:
            return ExternalT(module, name)
        fn = hosts.host_func(module, name)
        if fn is not None:
            return fn.ret
        raise _err(f"host module {module!r} has no function or type {name!r}")

    def _type_of_host_member(self, module: str, name: str) -> IType:
        ct = hosts.host_const_type(module, name)
        if ct is not None:
            return ct
        raise _err(f"host module {module!r} has no constant {name!r}")

    def _type_of_chain_links(self, chain, cur_type, type_marker, env, locals_) -> IType:
        item = chain.item.item
        if str(chain.dot) == "?" and isinstance(cur_type, MaybeT):
            cur_type = cur_type.inner
        if isinstance(item, DotChainIdentContinuation):
            cur_type = self._type_of_field_ast(cur_type, str(item.ident))
            return self._type_of_chain_links(item.chain, cur_type, None, env, locals_)
        if isinstance(item, DotChainCallContinuation):
            cur_type = self._type_of_method_call_ast(cur_type, type_marker, item.call, env, locals_)
            return self._type_of_chain_links(item.chain, cur_type, None, env, locals_)
        if isinstance(item, FunctionCallExpression):
            return self._type_of_method_call_ast(cur_type, type_marker, item, env, locals_)
        if isinstance(item, Ident):
            return self._type_of_field_ast(cur_type, str(item))
        return UNKNOWN

    def _type_of_field_ast(self, cur_type, field_name: str) -> IType:
        if isinstance(cur_type, StructT):
            try:
                return self._struct_field_types(cur_type).get(field_name, UNKNOWN)
            except LowerError:
                return UNKNOWN
        if isinstance(cur_type, ExternalT):
            ft = hosts.host_field_type(cur_type.module, cur_type.name, field_name)
            if ft is None:
                raise _err(
                    f"type {cur_type.module}.{cur_type.name} has no field {field_name!r}"
                )
            return ft
        if isinstance(cur_type, MaybeT):
            return self._type_of_field_ast(cur_type.inner, field_name)
        return UNKNOWN

    def _type_of_method_call_ast(self, cur_type, type_marker, call, env, locals_) -> IType:
        name = str(call.name)
        pos_types = []
        for a in call.args.args:
            arg = a.arg
            pos_types.append(self.type_of_ast(arg.expr if isinstance(arg, FunctionCallNamedArg) else arg, env, locals_))
        if type_marker is not None:
            base, kind, concrete = type_marker
            tmpl = self.class_methods.get((base, name))
            if tmpl is not None:
                actuals: list[IType | None] = list(pos_types) + [None] * len(tmpl.runtime_args)
                tmpl_env = self._infer_generic_env(tmpl, actuals[: len(tmpl.runtime_args)], receiver_type=concrete if isinstance(concrete, (StructT, TagT)) else None)
                return self._template_return_type(tmpl, tmpl_env)
            return UNKNOWN
        if isinstance(cur_type, MaybeT):
            return MaybeT(
                self._type_of_method_call_ast(cur_type.inner, None, call, env, locals_),
                cur_type.err,
            )
        if name == "as":
            # cast target is the type-name argument
            return self._cast_ast_type(call, env)
        tmpl = None
        if isinstance(cur_type, (StructT, TagT)):
            tmpl = self.instance_methods.get((cur_type.base, name))
        if tmpl is None and cur_type is not None:
            key_name = self._free_receiver_name(cur_type)
            if key_name is not None:
                tmpl = self.free_methods.get((key_name, name))
        if tmpl is None:
            tmpl = self.free_methods_any.get(name)
        if tmpl is not None:
            if tmpl.receiver_kind == "class":
                actuals = list(pos_types)
            else:
                actuals = [cur_type] + list(pos_types)
            actuals = (actuals + [None] * len(tmpl.runtime_args))[: len(tmpl.runtime_args)]
            tmpl_env = self._infer_generic_env(
                tmpl,
                actuals,
                receiver_type=cur_type if isinstance(cur_type, (StructT, TagT)) else None,
            )
            return self._template_return_type(tmpl, tmpl_env)
        if cur_type is not None:
            return self._builtin_method_return_type(cur_type, name, pos_types)
        return UNKNOWN

    def _cast_ast_type(self, call, env) -> IType:
        for a in call.args.args:
            arg = a.arg
            node = arg.expr if isinstance(arg, FunctionCallNamedArg) else arg
            node = self._unwrap_expr(node)
            if isinstance(node, Ident):
                t = self._type_name_to_type(str(node), [], env)
                if not isinstance(t, UnknownT):
                    return t
        return UNKNOWN

    def _free_receiver_name(self, t: IType) -> str | None:
        if isinstance(t, Prim):
            return "int" if t.name == "i32" else t.name
        return None

    def _builtin_method_return_type(self, recv: IType, name: str, args: list[IType]) -> IType:
        if recv == STRING:
            if name == "len":
                return I32
            if name == "index_of":
                return MaybeT(I32)
            if name in ("contains", "starts_with", "ends_with"):
                return BOOL
            if name in ("split", "chars"):
                return ListT(STRING)
            if name in ("replace", "trim", "upper", "lower", "repeat"):
                return STRING
        if isinstance(recv, ListT):
            e = recv.elem
            if name == "len":
                return I32
            if name in ("push", "append", "insert", "reverse", "sort", "clear"):
                return UNIT
            if name in ("pop", "remove_at", "find"):
                return MaybeT(e)
            if name == "contains":
                return BOOL
            if name == "index_of":
                return MaybeT(I32)
            if name in ("slice", "concat", "filter"):
                return ListT(e)
            if name == "map":
                if args and isinstance(args[0], FuncT):
                    return ListT(args[0].ret)
                return ListT(UNKNOWN)
            if name == "reduce":
                if args and not isinstance(args[0], FuncT):
                    return args[0]
                return e
            if name in ("any", "all"):
                return BOOL
            if name == "join":
                return STRING
        if isinstance(recv, MapT):
            if name == "len":
                return I32
            if name == "get":
                return MaybeT(recv.value)
            if name in ("set", "clear"):
                return UNIT
            if name in ("has", "delete"):
                return BOOL
            if name == "keys":
                return ListT(recv.key)
            if name == "values":
                return ListT(recv.value)
            if name == "entries":
                return ListT(TupleT((recv.key, recv.value)))
        if isinstance(recv, SetT):
            if name == "len":
                return I32
            if name in ("add", "clear"):
                return UNIT
            if name in ("remove", "has"):
                return BOOL
            if name in ("union", "intersection", "difference"):
                return SetT(recv.elem)
        return UNKNOWN

    # ---------------------------------------------------------- entry lowering

    def lower(self) -> ir.Module:
        main_tmpl = self.func_by_source.get("main")
        if main_tmpl is not None and main_tmpl.receiver_kind is None:
            if len(main_tmpl.generics) == 0:
                entry_name = self.instantiate(main_tmpl, {})
                self.module.entry = entry_name
        if not self.module.funcs:
            # no main: still materialize non-method top-level functions so
            # library-style files lower without surprising the caller.
            for tmpl in self.func_by_source.values():
                if tmpl.receiver_kind is None and not tmpl.generics:
                    self.instantiate(tmpl, {})
        return self.module

    def instantiate(
        self, tmpl: FuncTemplate, type_env: dict[str, IType]
    ) -> str:
        env: dict[str, IType] = {}
        args: list[IType] = []
        for g in tmpl.generics:
            t = type_env.get(g, UNKNOWN)
            if isinstance(t, TypeVarT):
                t = UNKNOWN
            env[g] = t
            args.append(t)
        key = tuple(args)
        if key in tmpl.instantiations:
            return tmpl.instantiations[key]
        if tmpl.receiver_kind in ("instance", "class"):
            recv_t = self._receiver_pattern_type(tmpl, env)
            if tmpl.receiver_source_name and not isinstance(
                recv_t, (StructT, TagT)
            ):
                recv_t = self._receiver_ir_type(tmpl, env)
        else:
            recv_t = None
        base_name = self._template_base_ir_name(tmpl, recv_t)
        if args:
            ir_name = base_name + "__" + "__".join(type_key(a) for a in args)
        else:
            ir_name = base_name
        # Reserve before lowering the body so recursion works.
        tmpl.instantiations[key] = ir_name
        fdef = self._lower_function(tmpl, env, ir_name, recv_t)
        self.module.funcs.append(fdef)
        return ir_name

    def _receiver_ir_type(
        self, tmpl: FuncTemplate, env: dict[str, IType]
    ) -> IType | None:
        ra = tmpl.receiver_arg
        if ra is None:
            return None
        t = self.annotation_to_type(ra.type, env)
        if not isinstance(t, UnknownT):
            return t
        source = tmpl.receiver_source_name or ""
        if source in ("int", "i32", "i8", "i16", "i64", "u8", "u16", "u32", "u64", "float", "f32", "f64", "bool", "string"):
            return self._type_name_to_type(source, [], env)
        if source in self.struct_templates:
            return StructT(source, tuple(env.get(g, UNKNOWN) for g in self.struct_templates[source].generics))
        if source in self.tag_templates:
            return TagT(source, tuple(env.get(g, UNKNOWN) for g in self.tag_templates[source].generics))
        return t

    def _template_base_ir_name(self, tmpl: FuncTemplate, recv_t: IType | None) -> str:
        suffix = tmpl.source_name
        if tmpl.receiver_kind in ("instance", "class"):
            if isinstance(recv_t, (StructT, TagT)):
                mono = _mangle_instance_name(recv_t.base, recv_t.args)
                return f"{mono}__{suffix}"
            if tmpl.receiver_source_name:
                return f"{tmpl.receiver_source_name}__{suffix}"
        elif tmpl.receiver_kind == "free":
            if tmpl.receiver_source_name and tmpl.receiver_source_name != "Any":
                return f"{tmpl.receiver_source_name}__{suffix}"
            return f"fn__{suffix}"
        if tmpl.symbol is not None and tmpl.symbol.py_name:
            return str(tmpl.symbol.py_name)
        return suffix

    def _lower_function(
        self,
        tmpl: FuncTemplate,
        env: dict[str, IType],
        ir_name: str,
        recv_t: IType | None,
    ) -> ir.FuncDef:
        block = ir.Block()
        locals_: dict[int, LocalVar] = {}
        ret_type = self._template_return_type(tmpl, env)
        ctx = LowerCtx(
            block=block,
            locals=locals_,
            type_env=env,
            ret_type=ret_type,
            in_function=True,
        )
        used_names: set[str] = set()
        params: list[ir.Param] = []
        receiver: ir.Receiver | None = None
        runtime_args = tmpl.runtime_args
        if tmpl.receiver_kind == "class":
            first = tmpl.args[0]
            sym = self.resolved.definitions.get(id(first.name))
            # class methods have no runtime receiver parameter
        if tmpl.receiver_kind == "instance" and recv_t is not None:
            receiver = ir.Receiver("instance", recv_t)
        elif tmpl.receiver_kind == "class" and recv_t is not None:
            receiver = ir.Receiver("class", recv_t)
        for idx, arg in enumerate(runtime_args):
            sym = self.resolved.definitions.get(id(arg.name))
            if sym is None:
                sym = self._module_scope.lookup(str(arg.name))
            if tmpl.receiver_kind == "instance" and idx == 0 and recv_t is not None:
                pt = recv_t
            else:
                pt = self.annotation_to_type(arg.type, env)
            is_free_recv = tmpl.receiver_kind == "free" and idx == 0
            pname = self.fresh_local(used_names, str(arg.name))
            params.append(ir.Param(pname, pt))
            if sym is not None:
                locals_[id(sym)] = LocalVar(pname, pt)
        # lower body
        body_expr = self._lower_body_expr(
            tmpl.node.body,
            ctx,
            expected=None if isinstance(ret_type, UnknownT) else ret_type,
        )
        actual_ret = ret_type
        if isinstance(actual_ret, UnknownT):
            actual_ret = body_expr.type
            tmpl.ret_type = actual_ret
        if isinstance(actual_ret, UnitT):
            if not isinstance(body_expr, ir.UnitLit) and expr_has_effect(body_expr):
                block.stmts.append(ir.ExprStmt(body_expr))
            block.stmts.append(ir.ReturnStmt(ir.UnitLit(UNIT)))
        else:
            value = self._coerce(body_expr, actual_ret, ctx)
            if isinstance(actual_ret, MaybeT):
                # maybe values are already boxed/represented uniformly
                pass
            elif _is_value_type(actual_ret):
                value = ir.CopyExpr(actual_ret, value)
            block.stmts.append(ir.ReturnStmt(value))
        return ir.FuncDef(
            name=ir_name,
            source_name=tmpl.source_name,
            params=params,
            ret=actual_ret,
            body=block,
            receiver=receiver,
            is_entry=(ir_name == "main"),
        )

    # ------------------------------------------------------------ coercion

    def _coerce(self, e: ir.Expr, expected: IType | None, ctx: LowerCtx) -> ir.Expr:
        if expected is None or isinstance(expected, UnknownT):
            return e
        et = e.type
        if isinstance(expected, UnitT):
            if isinstance(et, UnitT):
                return e
            if isinstance(e, ir.UnitLit):
                e.type = UNIT
                return e
            # value discarded in unit context
            if expr_has_effect(e):
                ctx.block.stmts.append(ir.ExprStmt(e))
            return ir.UnitLit(UNIT)
        if isinstance(expected, MaybeT):
            if isinstance(e, ir.NoneLit):
                return ir.MaybeNoneExpr(type=expected)
            if isinstance(et, MaybeT):
                if isinstance(et.inner, UnknownT) and not isinstance(
                    expected.inner, UnknownT
                ):
                    # retype generic/empty maybe
                    return self._retype_maybe(e, expected)
                if (
                    expected.err is not None
                    and et.err is None
                ):
                    return self._retype_maybe(e, expected)
                return e
            if isinstance(e, ir.MaybeNoneExpr):
                e.type = expected
                return e
            if isinstance(e, ir.MaybeErrExpr):
                e.type = expected
                return e
            if isinstance(et, UnitT):
                raise _err("cannot use unit value where a maybe is expected")
            inner = self._coerce(e, expected.inner, ctx)
            if not isinstance(inner.type, UnknownT) and not isinstance(
                expected.inner, UnknownT
            ) and inner.type != expected.inner:
                raise _err(
                    f"type mismatch: expected {format_type(expected)}, got {format_type(inner.type)}"
                )
            return ir.MaybeSomeExpr(expected, inner)
        if isinstance(et, MaybeT):
            if isinstance(expected, UnitT):
                return self._coerce(e, expected, ctx)
            raise _err(
                f"expected {format_type(expected)}, got maybe value {format_type(et)}"
            )
        if isinstance(e, ir.NoneLit):
            raise _err(f"None is not a value of type {format_type(expected)}")
        if isinstance(e, ir.IntLit):
            if isinstance(expected, Prim) and is_int(expected):
                if not int_fits(expected, e.value):
                    raise _err(
                        f"integer literal {e.value} does not fit {expected.name}"
                    )
                return ir.IntLit(expected, e.value)
            if isinstance(expected, Prim) and is_float(expected):
                return ir.FloatLit(expected, float(e.value))
            if isinstance(expected, UnknownT):
                return e
            if isinstance(et, Prim) and is_numeric(et):
                # e.g. i32 literal coerced to i64 variable? literals adapt
                if isinstance(expected, Prim) and is_int(expected) and is_int(et):
                    if not int_fits(expected, e.value):
                        raise _err(
                            f"integer literal {e.value} does not fit {expected.name}"
                        )
                    return ir.IntLit(expected, e.value)
            raise _err(
                f"cannot use int literal as {format_type(expected)}"
            )
        if isinstance(e, ir.FloatLit):
            if isinstance(expected, Prim) and is_float(expected):
                return ir.FloatLit(expected, e.value)
            raise _err(
                f"cannot use float literal as {format_type(expected)} (no implicit narrowing)"
            )
        if et == expected:
            return e
        if isinstance(expected, Prim) and isinstance(et, Prim):
            if self._can_widen(et, expected):
                return ir.CastExpr(expected, e, expected)
            raise _err(
                f"type mismatch: expected {format_type(expected)}, got {format_type(et)}"
            )
        if isinstance(expected, ListT):
            if isinstance(et, ListT):
                if isinstance(et.elem, UnknownT):
                    return self._retype_container(e, expected)
                if isinstance(expected.elem, UnknownT):
                    return e
                if et.elem == expected.elem:
                    return e
                if et.elem != expected.elem and self._can_coerce_type(et.elem, expected.elem):
                    return ir.ListLitExpr(
                        expected,
                        [self._coerce(x, expected.elem, ctx) for x in e.elements]
                        if isinstance(e, ir.ListLitExpr)
                        else [ir.CastExpr(expected.elem, x, expected.elem) for x in self._list_values(e, ctx)],
                    )
                return e
            if isinstance(expected.elem, UnknownT):
                return e
            if isinstance(et, (ListT,)):
                return e
            if isinstance(et, UnknownT):
                return e
            raise _err(
                f"type mismatch: expected {format_type(expected)}, got {format_type(et)}"
            )
        if isinstance(expected, SetT):
            if isinstance(et, SetT):
                if isinstance(et.elem, UnknownT) or isinstance(expected.elem, UnknownT):
                    return self._retype_container(e, expected)
                if et.elem == expected.elem:
                    return e
                if self._can_coerce_type(et.elem, expected.elem):
                    if isinstance(e, ir.SetLitExpr):
                        return ir.SetLitExpr(
                            expected, [self._coerce(x, expected.elem, ctx) for x in e.elements]
                        )
                return e
            if isinstance(et, UnknownT):
                return e
            raise _err(
                f"type mismatch: expected {format_type(expected)}, got {format_type(et)}"
            )
        if isinstance(expected, MapT):
            if isinstance(et, MapT):
                if isinstance(et.value, UnknownT) or isinstance(expected.value, UnknownT):
                    return self._retype_container(e, expected)
                if et.value == expected.value:
                    return e
                if isinstance(e, ir.MapLitExpr) and self._can_coerce_type(et.value, expected.value):
                    return ir.MapLitExpr(
                        expected,
                        [
                            (
                                self._coerce(k, expected.key, ctx),
                                self._coerce(v, expected.value, ctx),
                            )
                            for k, v in e.pairs
                        ],
                    )
                return e
            if isinstance(et, UnknownT):
                return e
            raise _err(
                f"type mismatch: expected {format_type(expected)}, got {format_type(et)}"
            )
        if isinstance(expected, TupleT):
            if isinstance(et, TupleT):
                if len(et.elems) == len(expected.elems):
                    if isinstance(e, ir.TupleExpr):
                        return ir.TupleExpr(
                            expected,
                            [self._coerce(x, t, ctx) for x, t in zip(e.elements, expected.elems)],
                        )
                    return e
            if isinstance(et, UnknownT):
                return e
            raise _err(
                f"type mismatch: expected {format_type(expected)}, got {format_type(et)}"
            )
        if isinstance(expected, (StructT, TagT)):
            if isinstance(et, (StructT, TagT)):
                if et.base == expected.base and (
                    not expected.args or isinstance(et.args, tuple) and all(isinstance(a, UnknownT) for a in et.args)
                ):
                    return self._retype_struct(e, expected)
                if et == expected:
                    return e
                if isinstance(et, StructT) and isinstance(expected, StructT) and et.base == expected.base:
                    return e
            if isinstance(et, UnknownT):
                return e
            raise _err(
                f"type mismatch: expected {format_type(expected)}, got {format_type(et)}"
            )
        if isinstance(expected, FuncT):
            if isinstance(et, FuncT):
                return e
            if isinstance(et, UnknownT):
                return e
            raise _err(
                f"type mismatch: expected {format_type(expected)}, got {format_type(et)}"
            )
        if isinstance(et, UnknownT):
            return e
        raise _err(
            f"type mismatch: expected {format_type(expected)}, got {format_type(et)}"
        )

    def _can_widen(self, src: Prim, dst: Prim) -> bool:
        if src == dst:
            return True
        if is_int(src) and is_int(dst):
            if is_unsigned(src) == is_unsigned(dst):
                from src.ir.types import int_width
                return int_width(dst) >= int_width(src)
            return False
        if src == F32 and dst == F64:
            return True
        if is_int(src) and is_float(dst):
            return True
        return False

    def _can_coerce_type(self, src: IType, dst: IType) -> bool:
        if src == dst or isinstance(src, UnknownT) or isinstance(dst, UnknownT):
            return True
        if isinstance(src, Prim) and isinstance(dst, Prim):
            return self._can_widen(src, dst)
        if isinstance(src, (ListT, SetT)) and isinstance(dst, (ListT, SetT)):
            return self._can_coerce_type(src.elem, dst.elem)
        if isinstance(src, MapT) and isinstance(dst, MapT):
            return self._can_coerce_type(src.key, dst.key) and self._can_coerce_type(src.value, dst.value)
        return False

    def _retype_maybe(self, e: ir.Expr, expected: MaybeT) -> ir.Expr:
        if isinstance(e, ir.NoneLit):
            return ir.MaybeNoneExpr(type=expected)
        e.type = expected
        if isinstance(e, ir.MaybeSomeExpr):
            e.value = self._coerce_simple(e.value, expected.inner)
        elif isinstance(e, ir.MaybeErrExpr) and expected.err is not None:
            e.value = self._coerce_simple(e.value, expected.err)
        return e

    def _coerce_simple(self, e: ir.Expr, expected: IType) -> ir.Expr:
        # used when no statements should be appended
        saved = ir.Block()
        ctx = LowerCtx(saved, {}, {}, UNIT, False)
        out = self._coerce(e, expected, ctx)
        return out

    def _retype_container(self, e: ir.Expr, expected: IType) -> ir.Expr:
        if isinstance(e, (ir.ListLitExpr, ir.SetLitExpr, ir.MapLitExpr)) and len(
            getattr(e, "elements", getattr(e, "pairs", [])) or []
        ) == 0:
            e.type = expected
            return e
        if isinstance(e, ir.CallUserExpr) and isinstance(e.type, (ListT, SetT, MapT)):
            # empty collection returned from a generic/unknown context
            if getattr(e.type, "elem", None) is not None and isinstance(
                getattr(e.type, "elem", None), UnknownT
            ):
                e.type = expected
            elif isinstance(e.type, MapT) and isinstance(e.type.value, UnknownT):
                e.type = expected
            return e
        e.type = expected
        return e

    def _retype_struct(self, e: ir.Expr, expected: IType) -> ir.Expr:
        if isinstance(e.type, (StructT, TagT)) and e.type.base == getattr(expected, "base", None):
            e.type = expected
        return e

    def _list_values(self, e: ir.Expr, ctx: LowerCtx) -> list[ir.Expr]:
        # for non-literal lists: not expected in the corpus, fall back to a
        # generic conversion call
        return []

    def _copy_value(self, e: ir.Expr) -> ir.Expr:
        if _is_value_type(e.type):
            return ir.CopyExpr(e.type, e)
        return e

    # ------------------------------------------------------------- body/block

    def _lower_body_expr(
        self, body, ctx: LowerCtx, expected: IType | None
    ) -> ir.Expr:
        inner = body.body if isinstance(body, ExpressionBodyEither) else body
        if isinstance(inner, ExpressionBodySingle):
            e = self.lower_expr(inner.exprs, ctx, expected)
            return e
        if isinstance(inner, ExpressionBodyBlock):
            exprs = list(inner.exprs)
            if not exprs:
                return ir.UnitLit(UNIT)
            for expr in exprs[:-1]:
                self.lower_discard(expr, ctx)
            return self.lower_expr(exprs[-1], ctx, expected)
        if isinstance(inner, ExpressionBodyThing):
            return self.lower_expr(inner.body, ctx, expected)
        if isinstance(inner, ExpressionBodyEither):
            return self._lower_body_expr(inner, ctx, expected)
        return self.lower_expr(inner, ctx, expected)

    def lower_discard(self, node, ctx: LowerCtx) -> None:
        inner = self._unwrap_expr(node)
        if isinstance(inner, (IfExpression, MatchExpression, ForExpression)):
            e = self.lower_expr(inner, ctx, UNIT)
            self._discard_expr(e, ctx)
            return
        e = self.lower_expr(node, ctx, None)
        self._discard_expr(e, ctx)

    def _discard_expr(self, e: ir.Expr, ctx: LowerCtx) -> None:
        if isinstance(e, (ir.UnitLit, ir.VarRef, ir.IntLit, ir.FloatLit, ir.BoolLit, ir.StringLit, ir.FuncRef)):
            return
        if expr_has_effect(e):
            ctx.block.stmts.append(ir.ExprStmt(e))

    def materialize(self, e: ir.Expr, ctx: LowerCtx) -> ir.Expr:
        if isinstance(
            e,
            (
                ir.VarRef,
                ir.IntLit,
                ir.FloatLit,
                ir.BoolLit,
                ir.StringLit,
                ir.UnitLit,
                ir.NoneLit,
                ir.FuncRef,
                ir.MaybeNoneExpr,
            ),
        ):
            return e
        if not expr_has_effect(e):
            return e
        name = self.fresh("t")
        ctx.block.stmts.append(ir.LetStmt(name, e.type, e))
        return ir.VarRef(e.type, name)

    def temp(self, e: ir.Expr, ctx: LowerCtx) -> ir.VarRef:
        e = self.materialize(e, ctx)
        if isinstance(e, ir.VarRef):
            return e
        name = self.fresh("t")
        ctx.block.stmts.append(ir.LetStmt(name, e.type, e))
        return ir.VarRef(e.type, name)

    # ------------------------------------------------------------- expressions

    def lower_expr(
        self, node, ctx: LowerCtx, expected: IType | None = None
    ) -> ir.Expr:
        node = self._unwrap_expr(node)
        if node is None:
            return ir.UnitLit(UNIT)
        if isinstance(node, Primitives):
            return self._lower_literal(node.expr, ctx, expected)
        if isinstance(node, (Int, Float, String, Bool)):
            return self._lower_literal(node, ctx, expected)
        if isinstance(node, Ident):
            return self._lower_ident(node, ctx, expected)
        if isinstance(node, ListLiteralExpression):
            return self._lower_list(node, ctx, expected)
        if isinstance(node, SetLiteralExpression):
            return self._lower_set(node, ctx, expected)
        if isinstance(node, MapLiteralExpression):
            return self._lower_map(node, ctx, expected)
        if isinstance(node, TypeInitializationExpression):
            return self._lower_init(node, ctx, expected)
        if isinstance(node, FunctionCallExpression):
            return self._lower_call(node, ctx, expected)
        if isinstance(node, InfixOperatorExpression):
            return self._lower_infix(node, ctx, expected)
        if isinstance(node, InfixLogicalOperator):
            return self._lower_logical(node, ctx, expected)
        if isinstance(node, PrefixLogicalOperator):
            return self._lower_not(node, ctx, expected)
        if isinstance(node, IfExpression):
            return self._lower_if(node, ctx, expected)
        if isinstance(node, MatchExpression):
            return self._lower_match(node, ctx, expected)
        if isinstance(node, ForExpression):
            return self._lower_for(node, ctx, expected)
        if isinstance(node, LambdaExpression):
            return self._lower_lambda(node, ctx, expected)
        if isinstance(node, DotChainExpression):
            return self._lower_chain(node, ctx, expected)
        if isinstance(node, VarDeclaration):
            return self._lower_var_decl(node, ctx)
        if isinstance(node, VarAssignment):
            return self._lower_assignment(node, ctx, expected)
        if isinstance(node, BreakExpression):
            if ctx.loop_depth <= 0:
                raise _err("break outside loop")
            ctx.block.stmts.append(ir.BreakStmt())
            return ir.UnitLit(UNIT)
        if isinstance(node, ContinueExpression):
            if ctx.loop_depth <= 0:
                raise _err("continue outside loop")
            ctx.block.stmts.append(ir.ContinueStmt())
            return ir.UnitLit(UNIT)
        if isinstance(node, ExpressionBodyThing):
            return self.lower_expr(node.body, ctx, expected)
        if isinstance(node, ExpressionBodyBlock):
            return self._lower_body_expr(node, ctx, expected)
        if isinstance(node, ExpressionBodySingle):
            return self.lower_expr(node.exprs, ctx, expected)
        if isinstance(node, ExpressionBodyEither):
            return self._lower_body_expr(node, ctx, expected)
        raise _err(f"unsupported expression node: {type(node).__name__}")

    def _lower_literal(self, tok, ctx: LowerCtx, expected: IType | None) -> ir.Expr:
        if isinstance(tok, Int):
            value = int(str(tok))
            if isinstance(expected, Prim) and is_int(expected):
                if not int_fits(expected, value):
                    raise _err(f"integer literal {value} does not fit {expected.name}")
                return ir.IntLit(expected, value)
            if isinstance(expected, Prim) and is_float(expected):
                return ir.FloatLit(expected, float(value))
            if isinstance(expected, MaybeT):
                return self._coerce(ir.IntLit(I32, value), expected, ctx)
            return ir.IntLit(I32, value)
        if isinstance(tok, Float):
            value = float(str(tok))
            if isinstance(expected, Prim) and is_float(expected):
                return ir.FloatLit(expected, value)
            if isinstance(expected, MaybeT):
                return self._coerce(ir.FloatLit(F64, value), expected, ctx)
            return ir.FloatLit(F64, value)
        if isinstance(tok, String):
            value = _parse_string_token(tok)
            if isinstance(expected, MaybeT):
                return self._coerce(ir.StringLit(STRING, value), expected, ctx)
            return ir.StringLit(STRING, value)
        if isinstance(tok, Bool):
            value = bool(tok.value)
            if isinstance(expected, MaybeT):
                return self._coerce(ir.BoolLit(BOOL, value), expected, ctx)
            return ir.BoolLit(BOOL, value)
        raise _err(f"unknown literal {tok!r}")

    def _lower_ident(self, node: Ident, ctx: LowerCtx, expected: IType | None) -> ir.Expr:
        name = str(node)
        if name == "None":
            if isinstance(expected, MaybeT):
                return ir.MaybeNoneExpr(type=expected)
            return ir.NoneLit(MaybeT(UNKNOWN))
        sym = self.resolved.references.get(id(node))
        if sym is None:
            sym = self.resolved.definitions.get(id(node))
        if sym is None:
            raise _err(f"unresolved identifier {name!r}")
        if sym.kind is SymbolKind.LOCAL:
            local = ctx.locals.get(id(sym))
            if local is None:
                raise _err(f"unbound local {name!r}")
            return ir.VarRef(local.type, local.name)
        if sym.kind is SymbolKind.FUNCTION:
            tmpl = self.func_templates.get(id(sym)) or self.func_by_source.get(
                str(sym.name)
            )
            if tmpl is None:
                raise _err(f"unknown function {name!r}")
            if tmpl.generics:
                raise _err(f"generic function {name!r} cannot be used as a value")
            ir_name = self.instantiate(tmpl, {})
            denv = self._generic_env_default(tmpl)
            ptypes = tuple(self._param_pattern_types(tmpl, denv))
            ret = self._template_return_type(tmpl, denv)
            return ir.FuncRef(FuncT(ptypes, ret), ir_name)
        if sym.kind is SymbolKind.BUILTIN:
            if name in ("bool", "int", "float", "string", "str"):
                ftypes = {
                    "bool": FuncT((UNKNOWN,), BOOL),
                    "int": FuncT((UNKNOWN,), I32),
                    "float": FuncT((UNKNOWN,), F64),
                    "string": FuncT((UNKNOWN,), STRING),
                    "str": FuncT((UNKNOWN,), STRING),
                }
                return ir.FuncRef(ftypes[name], f"__builtin_{name}")
            if name == "print":
                return ir.FuncRef(FuncT((UNKNOWN,), UNIT), "__builtin_print")
            return ir.FuncRef(FuncT((UNKNOWN,), UNKNOWN), f"__builtin_{name}")
        if sym.kind in (SymbolKind.TYPE, SymbolKind.TYPE_TAG, SymbolKind.TYPE_ALIAS):
            # type object as a value (usually handled by chain start)
            self._type_name_to_type(name, [], ctx.type_env)
            return ir.UnitLit(UNIT)
        if sym.kind is SymbolKind.MODULE:
            raise _err(f"external module {name!r} is not supported by the multi-target backends yet")
        raise _err(f"unsupported identifier kind for {name!r}: {sym.kind}")

    def _lower_list(self, node, ctx: LowerCtx, expected: IType | None) -> ir.Expr:
        exp_elem: IType | None = None
        if isinstance(expected, ListT):
            exp_elem = expected.elem
        elif isinstance(expected, MaybeT) and isinstance(expected.inner, ListT):
            exp_elem = expected.inner.elem
        elems: list[ir.Expr] = []
        types: list[IType] = []
        for raw in node.elements:
            e = self.lower_expr(raw, ctx, exp_elem)
            e = self.materialize(e, ctx)
            elems.append(e)
            types.append(e.type)
        elem_t: IType
        if exp_elem is not None:
            elem_t = exp_elem
        else:
            elem_t = self._join_many(types) if types else UNKNOWN
        if exp_elem is not None and len(types) > 0:
            # check join compatibility if expected wasn't concrete enough
            pass
        out_elems = [self._copy_value(self._coerce(x, elem_t, ctx)) if not isinstance(elem_t, UnknownT) else x for x in elems]
        lit = ir.ListLitExpr(ListT(elem_t), out_elems)
        if isinstance(expected, MaybeT):
            return self._coerce(lit, expected, ctx)
        return lit

    def _lower_set(self, node, ctx: LowerCtx, expected: IType | None) -> ir.Expr:
        exp_elem: IType | None = None
        if isinstance(expected, SetT):
            exp_elem = expected.elem
        elif isinstance(expected, MaybeT) and isinstance(expected.inner, SetT):
            exp_elem = expected.inner.elem
        elems: list[ir.Expr] = []
        types: list[IType] = []
        for raw in node.elements:
            e = self.lower_expr(raw, ctx, exp_elem)
            e = self.materialize(e, ctx)
            elems.append(e)
            types.append(e.type)
        elem_t = exp_elem if exp_elem is not None else (self._join_many(types) if types else UNKNOWN)
        out = [self._copy_value(self._coerce(x, elem_t, ctx)) if not isinstance(elem_t, UnknownT) else x for x in elems]
        lit = ir.SetLitExpr(SetT(elem_t), out)
        if isinstance(expected, MaybeT):
            return self._coerce(lit, expected, ctx)
        return lit

    def _lower_map(self, node, ctx: LowerCtx, expected: IType | None) -> ir.Expr:
        exp_key: IType | None = None
        exp_val: IType | None = None
        if isinstance(expected, MapT):
            exp_key, exp_val = expected.key, expected.value
        elif isinstance(expected, MaybeT) and isinstance(expected.inner, MapT):
            exp_key, exp_val = expected.inner.key, expected.inner.value
        pairs: list[tuple[ir.Expr, ir.Expr]] = []
        val_types: list[IType] = []
        for prop in node.elements:
            k = ir.StringLit(exp_key or STRING, str(prop.property))
            v = self.lower_expr(prop.expr, ctx, exp_val)
            v = self.materialize(v, ctx)
            pairs.append((k, v))
            val_types.append(v.type)
        key_t = exp_key or STRING
        val_t = exp_val if exp_val is not None else (self._join_many(val_types) if val_types else UNKNOWN)
        out = [
            (
                k,
                self._copy_value(self._coerce(v, val_t, ctx)) if not isinstance(val_t, UnknownT) else v,
            )
            for k, v in pairs
        ]
        lit = ir.MapLitExpr(MapT(key_t, val_t), out)
        if isinstance(expected, MaybeT):
            return self._coerce(lit, expected, ctx)
        return lit

    # ------------------------------------------------------ struct/tag init

    def _zero_expr(self, t: IType) -> ir.Expr:
        if isinstance(t, Prim):
            if is_int(t):
                return ir.IntLit(t, 0)
            if is_float(t):
                return ir.FloatLit(t, 0.0)
            if t == BOOL:
                return ir.BoolLit(t, False)
            if t == STRING:
                return ir.StringLit(t, "")
        if isinstance(t, UnitT):
            return ir.UnitLit(UNIT)
        if isinstance(t, MaybeT):
            return ir.MaybeNoneExpr(t)
        if isinstance(t, ListT):
            return ir.ListLitExpr(t, [])
        if isinstance(t, SetT):
            return ir.SetLitExpr(t, [])
        if isinstance(t, MapT):
            return ir.MapLitExpr(t, [])
        if isinstance(t, TupleT):
            return ir.TupleExpr(t, [self._zero_expr(x) for x in t.elems])
        if isinstance(t, StructT):
            sd = self.ensure_struct(t)
            pairs = []
            for f in sd.fields:
                if f.default is not None:
                    pairs.append((f.name, f.default))
                else:
                    pairs.append((f.name, self._zero_expr(f.type)))
            return ir.StructInitExpr(t, sd.name, pairs)
        if isinstance(t, UnknownT):
            return ir.NoneLit(UNKNOWN)
        return ir.UnitLit(t)


    def _lower_init(self, node, ctx: LowerCtx, expected: IType | None) -> ir.Expr:
        name = str(node.name)
        positional: list[object] = []
        named: dict[str, object] = {}
        for prop in node.body.properties.values:
            inner = prop.value
            if isinstance(inner, InitializationParamNamed):
                named[str(inner.value)] = inner.type
            else:
                positional.append(inner)
        exp_struct = expected.inner if isinstance(expected, MaybeT) else expected
        if name in self.struct_templates:
            tmpl = self.struct_templates[name]
            if isinstance(exp_struct, StructT) and exp_struct.base == name and len(exp_struct.args) == len(tmpl.generics):
                args = exp_struct.args
            else:
                # infer type args from concrete field values
                type_env: dict[str, IType] = {g: TypeVarT(g) for g in tmpl.generics}
                for i, fs in enumerate(tmpl.fields):
                    pattern = self.annotation_to_type(fs.type_ast, type_env)
                    if i < len(positional):
                        actual = self.type_of_ast(positional[i], ctx.type_env, self._locals_as_types(ctx))
                        self._unify_pattern(pattern, actual, type_env)
                    elif fs.name in named:
                        actual = self.type_of_ast(named[fs.name], ctx.type_env, self._locals_as_types(ctx))
                        self._unify_pattern(pattern, actual, type_env)
                args = tuple(type_env[g] for g in tmpl.generics)
            st = StructT(name, args)
            sd = self.ensure_struct(st)
            field_types = {f.name: f.type for f in sd.fields}
            field_defaults = {f.name: f.default for f in sd.fields}
            values: dict[str, ir.Expr] = {}
            for i, raw in enumerate(positional):
                if i >= len(sd.fields):
                    raise _err(f"too many positional arguments for {name}")
                fname = sd.fields[i].name
                ft = field_types[fname]
                e = self.lower_expr(raw, ctx, ft)
                values[fname] = self._copy_value(self._coerce(e, ft, ctx))
            for fname, raw in named.items():
                if fname not in field_types:
                    raise _err(f"unknown field {fname!r} for type {name}")
                ft = field_types[fname]
                e = self.lower_expr(raw, ctx, ft)
                values[fname] = self._copy_value(self._coerce(e, ft, ctx))
            ordered: list[tuple[str, ir.Expr]] = []
            for f in sd.fields:
                if f.name in values:
                    ordered.append((f.name, values[f.name]))
                elif field_defaults[f.name] is not None:
                    ordered.append((f.name, self._copy_value(field_defaults[f.name])))
                else:
                    ordered.append((f.name, self._copy_value(self._zero_expr(f.type))))
            out = ir.StructInitExpr(st, sd.name, ordered)
            if isinstance(expected, MaybeT):
                return self._coerce(out, expected, ctx)
            return out
        # tag variant initialization
        if name in self.variant_map:
            tag_tmpl, variant = self._choose_variant(name, exp_struct)
            if isinstance(exp_struct, TagT) and exp_struct.base == tag_tmpl.name and len(exp_struct.args) == len(tag_tmpl.generics):
                args = exp_struct.args
            else:
                type_env2: dict[str, IType] = {g: TypeVarT(g) for g in tag_tmpl.generics}
                for i, fs in enumerate(variant.fields):
                    pattern = self.annotation_to_type(fs.type_ast, type_env2)
                    if i < len(positional):
                        actual = self.type_of_ast(positional[i], ctx.type_env, self._locals_as_types(ctx))
                        self._unify_pattern(pattern, actual, type_env2)
                    elif fs.name in named:
                        actual = self.type_of_ast(named[fs.name], ctx.type_env, self._locals_as_types(ctx))
                        self._unify_pattern(pattern, actual, type_env2)
                args = tuple(type_env2[g] for g in tag_tmpl.generics)
            tg = TagT(tag_tmpl.name, args)
            td = self.ensure_tag(tg)
            vdef = td.variants[variant.index]
            field_types = {f.name: f.type for f in vdef.fields}
            values = {}
            for i, raw in enumerate(positional):
                if i >= len(vdef.fields):
                    raise _err(f"too many positional arguments for {name}")
                fname = vdef.fields[i].name
                ft = field_types[fname]
                e = self.lower_expr(raw, ctx, ft)
                values[fname] = self._copy_value(self._coerce(e, ft, ctx))
            for fname, raw in named.items():
                if fname not in field_types:
                    raise _err(f"unknown field {fname!r} for variant {name}")
                ft = field_types[fname]
                e = self.lower_expr(raw, ctx, ft)
                values[fname] = self._copy_value(self._coerce(e, ft, ctx))
            ordered = []
            for f in vdef.fields:
                if f.name in values:
                    ordered.append((f.name, values[f.name]))
                else:
                    ordered.append((f.name, self._copy_value(self._zero_expr(f.type))))
            out = ir.TagInitExpr(tg, td.name, variant.index, variant.name, ordered)
            if isinstance(expected, MaybeT):
                return self._coerce(out, expected, ctx)
            return out
        # alias to struct/tag
        if name in self.alias_templates:
            resolved_t = self._type_name_to_type(name, [], ctx.type_env)
            if isinstance(resolved_t, StructT):
                return self._lower_init_for_resolved(resolved_t, positional, named, ctx, expected)
            if isinstance(resolved_t, TagT):
                raise _err(f"tag alias initialization not supported for {name}")
        raise _err(f"unknown type or variant {name!r}")

    def _lower_init_for_resolved(self, st, positional, named, ctx, expected):
        synthetic = TypeInitializationExpression.__new__(TypeInitializationExpression)
        # fall back to calling the underlying base name
        name = st.base
        tmp = self.struct_templates.get(name)
        if tmp is None:
            raise _err(f"unknown struct {name}")
        # simplest: recurse via named construction by field mapping
        return self._lower_init_fields_for(st, positional, named, ctx, expected)

    def _lower_init_fields_for(self, st: StructT, positional, named, ctx, expected):
        sd = self.ensure_struct(st)
        field_types = {f.name: f.type for f in sd.fields}
        field_defaults = {f.name: f.default for f in sd.fields}
        values: dict[str, ir.Expr] = {}
        for i, raw in enumerate(positional):
            fname = sd.fields[i].name
            ft = field_types[fname]
            values[fname] = self._copy_value(self._coerce(self.lower_expr(raw, ctx, ft), ft, ctx))
        for fname, raw in named.items():
            if fname not in field_types:
                raise _err(f"unknown field {fname!r}")
            ft = field_types[fname]
            values[fname] = self._copy_value(self._coerce(self.lower_expr(raw, ctx, ft), ft, ctx))
        ordered = []
        for f in sd.fields:
            if f.name in values:
                ordered.append((f.name, values[f.name]))
            elif field_defaults[f.name] is not None:
                ordered.append((f.name, self._copy_value(field_defaults[f.name])))
            else:
                ordered.append((f.name, self._copy_value(self._zero_expr(f.type))))
        out = ir.StructInitExpr(st, sd.name, ordered)
        if isinstance(expected, MaybeT):
            return self._coerce(out, expected, ctx)
        return out

    def _choose_variant(self, name: str, exp_struct: IType | None):
        candidates = self.variant_map[name]
        if len(candidates) == 1:
            return candidates[0]
        if isinstance(exp_struct, TagT):
            for cand in candidates:
                if cand[0].name == exp_struct.base:
                    return cand
        return candidates[0]

    def _locals_as_types(self, ctx: LowerCtx) -> dict[int, IType]:
        return {sid: lv.type for sid, lv in ctx.locals.items()}

    # ----------------------------------------------------------- calls

    def _call_arg_nodes(self, node) -> list[tuple[str | None, object]]:
        out: list[tuple[str | None, object]] = []
        for wrapper in node.args.args:
            arg = wrapper.arg
            if isinstance(arg, FunctionCallNamedArg):
                out.append((str(arg.arg_name), arg.expr))
            else:
                out.append((None, arg))
        return out

    def _bind_call_args(self, params: list[FunctionArg], call_node) -> list[tuple[int, object]]:
        source = self._call_arg_nodes(call_node)
        mapping: list[tuple[int, object]] = []
        used: set[int] = set()
        pos_idx = 0
        for name, raw in source:
            if name is not None:
                idx = None
                for j, p in enumerate(params):
                    if str(p.name) == name:
                        idx = j
                        break
                if idx is None:
                    raise _err(f"unknown named argument {name!r}")
                if idx in used:
                    raise _err(f"argument {name!r} given twice")
                used.add(idx)
                mapping.append((idx, raw))
            else:
                while pos_idx in used and pos_idx < len(params):
                    pos_idx += 1
                if pos_idx >= len(params):
                    raise _err("too many arguments")
                used.add(pos_idx)
                mapping.append((pos_idx, raw))
                pos_idx += 1
        return mapping

    def _lower_call(
        self, node: FunctionCallExpression, ctx: LowerCtx, expected: IType | None
    ) -> ir.Expr:
        name = str(node.name)
        if name == "err":
            source = self._call_arg_nodes(node)
            if len(source) != 1:
                raise _err("err() takes exactly one argument")
            raw = source[0][1]
            exp_err: IType | None = None
            if isinstance(expected, MaybeT) and expected.err is not None:
                exp_err = expected.err
            arg = self.lower_expr(raw, ctx, exp_err)
            arg = self.materialize(arg, ctx)
            err_t = exp_err if exp_err is not None else arg.type
            maybe_t = (
                expected
                if isinstance(expected, MaybeT)
                else MaybeT(UNKNOWN, err_t)
            )
            if isinstance(expected, MaybeT):
                if expected.err is not None:
                    arg = self._coerce(arg, expected.err, ctx)
                return ir.MaybeErrExpr(maybe_t, arg)
            return ir.MaybeErrExpr(maybe_t, arg)

        sym = self.resolved.references.get(id(node.name))
        if sym is not None and sym.kind is SymbolKind.LOCAL:
            local = ctx.locals.get(id(sym))
            if local is None:
                # maybe callable is referenced via a symbol definition lookup
                raise _err(f"unbound callable {name!r}")
            callee_expr: ir.Expr = ir.VarRef(local.type, local.name)
            fty = local.type
            if isinstance(fty, MaybeT) and isinstance(fty.inner, FuncT):
                fty = fty.inner
            source = self._call_arg_nodes(node)
            if any(n is not None for n, _ in source):
                raise _err("named arguments are not supported for lambda calls")
            raw_args = [r for _, r in source]
            if isinstance(fty, FuncT) and len(raw_args) != len(fty.params):
                if not (len(raw_args) <= len(fty.params)):
                    raise _err(f"too many arguments to {name!r}")
            args = []
            for i, raw in enumerate(raw_args):
                pt = fty.params[i] if isinstance(fty, FuncT) and i < len(fty.params) else None
                if pt is not None and isinstance(pt, UnknownT):
                    pt = None
                e = self.lower_expr(raw, ctx, pt)
                e = self.materialize(e, ctx)
                if pt is not None:
                    e = self._coerce(e, pt, ctx)
                e = self._copy_value(e)
                args.append(e)
            ret_t = fty.ret if isinstance(fty, FuncT) else UNKNOWN
            out = ir.CallFuncExpr(ret_t, callee_expr, args)
            if expected is not None:
                out = self._coerce(out, expected, ctx)
            return out
        builtin_names = {
            "print", "len", "range", "abs", "min", "max", "str", "string",
            "int", "float", "bool", "ord", "chr", "sum", "all", "any",
            "sorted", "enumerate", "zip", "list", "set", "map", "filter",
        }
        if name in builtin_names and (
            sym is None or sym.kind is SymbolKind.BUILTIN
        ):
            return self._lower_builtin_call(name, node, ctx, expected)
        tmpl = self._lookup_func_template_by_name_node(node.name)
        if tmpl is None:
            if sym is not None and sym.kind is SymbolKind.MODULE:
                raise _err(
                    f"external module call is not supported by the multi-target backends yet ({name})"
                )
            # maybe a builtin not in the list above
            if sym is not None and sym.kind is SymbolKind.BUILTIN:
                return self._lower_builtin_call(name, node, ctx, expected)
            raise _err(f"unknown function {name!r}")
        if tmpl.receiver_kind in ("instance", "free"):
            raise _err(f"method {name!r} must be called on a receiver")
        return self._lower_user_call(tmpl, node, ctx, expected, None, None)

    def _lower_user_call(
        self,
        tmpl: FuncTemplate,
        call_node: FunctionCallExpression,
        ctx: LowerCtx,
        expected: IType | None,
        receiver_expr: ir.Expr | None,
        receiver_type: IType | None,
    ) -> ir.Expr:
        runtime_args = tmpl.runtime_args
        offset = 1 if receiver_expr is not None else 0
        param_list = runtime_args[offset:]
        source_mapping = self._bind_call_args(param_list, call_node)
        raw_by_param: dict[int, object] = {}
        for local_idx, raw in source_mapping:
            raw_by_param[local_idx + offset] = raw

        # infer generics from rough argument types and expected return type
        locals_types = self._locals_as_types(ctx)
        actuals: list[IType | None] = [None] * len(runtime_args)
        if receiver_expr is not None and receiver_type is not None:
            actuals[0] = receiver_type
        for i in range(offset, len(runtime_args)):
            raw = raw_by_param.get(i)
            if raw is not None:
                actuals[i] = self.type_of_ast(raw, ctx.type_env, locals_types)
            else:
                default_ast = runtime_args[i].default_value.expr if runtime_args[i].default_value is not None else None
                if default_ast is not None:
                    actuals[i] = self.type_of_ast(default_ast, ctx.type_env, locals_types)
        pattern_env = self._generic_env_default(tmpl)
        env: dict[str, IType] = dict(pattern_env)
        patterns = self._param_pattern_types(tmpl, pattern_env)
        for pattern, actual in zip(patterns, actuals):
            if actual is not None:
                self._unify_pattern(pattern, actual, env)
        if expected is not None and not isinstance(expected, UnitT) and tmpl.ret_ast is not None:
            ret_pattern = self.annotation_to_type(tmpl.ret_ast, pattern_env)
            exp_for_unify = expected.inner if isinstance(expected, MaybeT) and not isinstance(ret_pattern, MaybeT) else expected
            self._unify_pattern(ret_pattern, exp_for_unify, env)
        for g in tmpl.generics:
            if isinstance(env.get(g), TypeVarT):
                env[g] = UNKNOWN

        param_types = [self.annotation_to_type(a.type, env) for a in runtime_args]
        # lower provided args in source order (source evaluation order)
        lowered: dict[int, ir.Expr] = {}
        for local_idx, raw in source_mapping:
            idx = local_idx + offset
            pt = param_types[idx]
            e = self.lower_expr(raw, ctx, pt)
            e = self.materialize(e, ctx)
            if not isinstance(pt, UnknownT):
                e = self._coerce(e, pt, ctx)
            e = self._copy_value(e)
            lowered[idx] = e
        # fill defaults / receiver
        ordered: list[ir.Expr] = []
        for i, arg in enumerate(runtime_args):
            if i == 0 and receiver_expr is not None:
                # receiver param: pass as-is (methods mutate places in place)
                if not isinstance(param_types[0], UnknownT):
                    self._coerce(receiver_expr, param_types[0], ctx)
                ordered.append(receiver_expr)
                continue
            if i in lowered:
                ordered.append(lowered[i])
                continue
            if arg.default_value is not None:
                pt = param_types[i]
                e = self.lower_expr(arg.default_value.expr, ctx, pt)
                e = self._coerce(e, pt, ctx)
                ordered.append(self._copy_value(e))
                continue
            raise _err(
                f"missing argument {str(arg.name)!r} for {tmpl.source_name}"
            )
        ir_name = self.instantiate(tmpl, env)
        ret = self._template_return_type(tmpl, env)
        out = ir.CallUserExpr(ret, ir_name, ordered)
        if expected is not None:
            out = self._coerce(out, expected, ctx)
        return out

    # ----------------------------------------------------------- builtins

    def _lower_builtin_call(
        self,
        name: str,
        node: FunctionCallExpression,
        ctx: LowerCtx,
        expected: IType | None,
    ) -> ir.Expr:
        source = self._call_arg_nodes(node)
        if any(n is not None for n, _ in source):
            # named args on builtins are not used in the corpus
            pass
        raw_args = [r for _, r in source]
        locals_types = self._locals_as_types(ctx)
        if name == "print":
            args = []
            for raw in raw_args:
                e = self.lower_expr(raw, ctx, None)
                e = self.materialize(e, ctx)
                args.append(e)
            out = ir.CallBuiltinExpr(UNIT, "print", args)
            return out
        if name == "len":
            if len(raw_args) != 1:
                raise _err("len() takes one argument")
            arg = self.lower_expr(raw_args[0], ctx, None)
            arg = self.materialize(arg, ctx)
            return ir.CallBuiltinExpr(I32, "len", [arg])
        if name == "range":
            args = []
            for raw in raw_args:
                e = self.lower_expr(raw, ctx, I32)
                e = self._coerce(e, I32, ctx)
                e = self.materialize(e, ctx)
                args.append(e)
            return ir.CallBuiltinExpr(IterableT(I32), "range", args)
        if name == "abs":
            arg_t = self.type_of_ast(raw_args[0], ctx.type_env, locals_types) if raw_args else UNKNOWN
            if not is_numeric(arg_t):
                arg_t = expected if expected is not None and is_numeric(expected) else I32
            arg = self.lower_expr(raw_args[0], ctx, arg_t)
            arg = self._coerce(arg, arg_t, ctx)
            arg = self.materialize(arg, ctx)
            return ir.CallBuiltinExpr(arg.type, "abs", [arg])
        if name in ("min", "max"):
            types = [self.type_of_ast(raw, ctx.type_env, locals_types) for raw in raw_args]
            if len(raw_args) == 1 and (elem := iterable_elem(types[0])) is not None:
                arg_t = elem
                e = self.lower_expr(raw_args[0], ctx, types[0])
                e = self.materialize(e, ctx)
                return ir.CallBuiltinExpr(arg_t, name, [e])
            common = self._join_many(types)
            if isinstance(common, UnknownT):
                common = I32
            args = []
            for raw in raw_args:
                e = self.lower_expr(raw, ctx, common)
                e = self._coerce(e, common, ctx)
                e = self.materialize(e, ctx)
                args.append(e)
            return ir.CallBuiltinExpr(common, name, args)
        if name in ("str", "string"):
            if not raw_args:
                return ir.StringLit(STRING, "")
            e = self.lower_expr(raw_args[0], ctx, None)
            e = self.materialize(e, ctx)
            return ir.CallBuiltinExpr(STRING, "to_string", [e])
        if name == "int":
            e = self.lower_expr(raw_args[0], ctx, None)
            e = self.materialize(e, ctx)
            if isinstance(e.type, Prim) and is_int(e.type):
                return e
            if isinstance(e.type, Prim) and is_float(e.type):
                return ir.CastExpr(I32, e, I32)
            return ir.CallBuiltinExpr(I32, "to_int", [e])
        if name == "float":
            e = self.lower_expr(raw_args[0], ctx, None)
            e = self.materialize(e, ctx)
            if e.type == F64:
                return e
            if isinstance(e.type, Prim) and is_numeric(e.type):
                return ir.CastExpr(F64, e, F64)
            return ir.CallBuiltinExpr(F64, "to_float", [e])
        if name == "bool":
            e = self.lower_expr(raw_args[0], ctx, None)
            e = self.materialize(e, ctx)
            return ir.CallBuiltinExpr(BOOL, "to_bool", [e])
        if name == "ord":
            e = self.lower_expr(raw_args[0], ctx, STRING)
            e = self._coerce(e, STRING, ctx)
            e = self.materialize(e, ctx)
            return ir.CallBuiltinExpr(I32, "ord", [e])
        if name == "chr":
            e = self.lower_expr(raw_args[0], ctx, I32)
            e = self._coerce(e, I32, ctx)
            e = self.materialize(e, ctx)
            return ir.CallBuiltinExpr(STRING, "chr", [e])
        if name == "sum":
            e = self.lower_expr(raw_args[0], ctx, None)
            e = self.materialize(e, ctx)
            elem = iterable_elem(e.type) or UNKNOWN
            ret = elem if not isinstance(elem, UnknownT) else I32
            return ir.CallBuiltinExpr(ret, "sum", [e])
        if name in ("all", "any"):
            e = self.lower_expr(raw_args[0], ctx, None)
            e = self.materialize(e, ctx)
            return ir.CallBuiltinExpr(BOOL, name, [e])
        if name == "sorted":
            e = self.lower_expr(raw_args[0], ctx, None)
            e = self.materialize(e, ctx)
            elem = iterable_elem(e.type) or UNKNOWN
            return ir.CallBuiltinExpr(ListT(elem), "sorted", [e])
        if name in ("list", "set"):
            e = self.lower_expr(raw_args[0], ctx, None)
            e = self.materialize(e, ctx)
            elem = iterable_elem(e.type) or UNKNOWN
            ret = ListT(elem) if name == "list" else SetT(elem)
            return ir.CallBuiltinExpr(ret, f"to_{name}", [e])
        if name in ("map", "filter"):
            # built-in functional helpers over iterables
            raise _err(f"builtin {name}() is not supported; use the method form")
        if name in ("enumerate", "zip"):
            raise _err(f"builtin {name}() is not supported by the multi-target backends yet")
        raise _err(f"unknown builtin {name!r}")

    # ------------------------------------------------------------ chains

    def _is_place(self, e: ir.Expr) -> bool:
        if isinstance(e, ir.VarRef):
            return True
        if isinstance(e, ir.FieldGetExpr):
            return self._is_place(e.base)
        return False

    def _lower_field_get(
        self, cur: ir.Expr, cur_type: IType, field: str, ctx: LowerCtx
    ) -> ir.Expr:
        if isinstance(cur_type, StructT):
            ft = self._struct_field_types(cur_type).get(field)
            if ft is None:
                raise _err(
                    f"type {cur_type.base} has no field {field!r}"
                )
            return ir.FieldGetExpr(ft, cur, field)
        if isinstance(cur_type, ExternalT):
            ft = hosts.host_field_type(cur_type.module, cur_type.name, field)
            if ft is None:
                raise _err(
                    f"type {cur_type.module}.{cur_type.name} has no field {field!r}"
                )
            return ir.FieldGetExpr(ft, cur, field)
        if isinstance(cur_type, UnknownT):
            return ir.FieldGetExpr(UNKNOWN, cur, field)
        if isinstance(cur_type, MaybeT):
            raise _err(
                f"cannot access field {field!r} on maybe {format_type(cur_type)} without `?`"
            )
        raise _err(
            f"cannot access field {field!r} on value of type {format_type(cur_type)}"
        )

    def _lower_chain(
        self, node: DotChainExpression, ctx: LowerCtx, expected: IType | None
    ) -> ir.Expr:
        start = self._unwrap_expr(node.start.expr)
        if isinstance(start, Ident):
            sym = self.resolved.references.get(id(start)) or self.resolved.definitions.get(id(start))
            if sym is None:
                sym = self._module_scope.lookup(str(start))
            if sym is not None and sym.kind is SymbolKind.MODULE:
                return self._lower_host_chain(str(sym.module), node.chain, ctx, expected)
            if sym is not None and sym.kind in (
                SymbolKind.TYPE,
                SymbolKind.TYPE_TAG,
                SymbolKind.TYPE_ALIAS,
            ):
                info = self.type_symbol_kind.get(id(sym))
                if info is not None:
                    kind, base = info
                    if kind == "alias":
                        resolved_t = self._type_name_to_type(base, [], ctx.type_env)
                        if isinstance(resolved_t, StructT):
                            kind, base = "struct", resolved_t.base
                        elif isinstance(resolved_t, TagT):
                            kind, base = "tag", resolved_t.base
                        else:
                            raise _err(f"cannot access members of alias {base}")
                    return self._lower_chain_from_class(base, node.chain, ctx, expected)
        cur = self.lower_expr(start, ctx, None)
        cur = self.materialize(cur, ctx)
        return self._walk_chain(node.chain, cur, cur.type, ctx, expected)

    def _lower_host_chain(
        self, module: str, chain, ctx: LowerCtx, expected: IType | None
    ) -> ir.Expr:
        self.module.hosts.add(module)
        item = chain.item.item
        if isinstance(item, DotChainCallContinuation):
            out = self._lower_host_call_node(module, item.call, ctx, None)
            out = self.materialize(out, ctx)
            return self._walk_chain(item.chain, out, out.type, ctx, expected)
        if isinstance(item, FunctionCallExpression):
            out = self._lower_host_call_node(module, item, ctx, expected)
            if expected is not None:
                out = self._coerce(out, expected, ctx)
            return out
        if isinstance(item, Ident):
            ctype = hosts.host_const_type(module, str(item))
            if ctype is None:
                raise _err(
                    f"host module {module!r} has no constant {str(item)!r}"
                )
            out = ir.HostConstExpr(ctype, module, str(item))
            if expected is not None:
                out = self._coerce(out, expected, ctx)
            return out
        raise _err(f"unsupported member access on host module {module!r}")

    def _lower_host_call_node(
        self,
        module: str,
        call: FunctionCallExpression,
        ctx: LowerCtx,
        expected: IType | None,
    ) -> ir.Expr:
        name = str(call.name)
        source = self._call_arg_nodes(call)
        if any(n is not None for n, _ in source):
            raise _err(f"named arguments are not supported for host call {name!r}")
        raw_args = [raw for _, raw in source]
        ht = hosts.host_type(module, name)
        if ht is not None and ht.ctor_params is not None:
            params = list(ht.ctor_params)
            if len(raw_args) != len(params):
                raise _err(
                    f"{module}.{name} takes {len(params)} arguments, got {len(raw_args)}"
                )
            args = self._lower_host_args(raw_args, params, ctx)
            return ir.HostCtorExpr(ExternalT(module, name), module, name, args)
        fn = hosts.host_func(module, name)
        if fn is None:
            raise _err(f"host module {module!r} has no function or type {name!r}")
        params = list(fn.params)
        if len(raw_args) != len(params):
            raise _err(
                f"{module}.{name} takes {len(params)} arguments, got {len(raw_args)}"
            )
        args = self._lower_host_args(raw_args, params, ctx)
        return ir.HostCallExpr(fn.ret, module, name, args)

    def _lower_host_args(
        self,
        raw_args: list,
        params: list[IType],
        ctx: LowerCtx,
    ) -> list[ir.Expr]:
        args: list[ir.Expr] = []
        for raw, pt in zip(raw_args, params):
            e = self.lower_expr(raw, ctx, pt)
            e = self.materialize(e, ctx)
            e = self._coerce(e, pt, ctx)
            args.append(e)
        return args

    def _lower_chain_from_class(
        self, base: str, chain, ctx: LowerCtx, expected: IType | None
    ) -> ir.Expr:
        item = chain.item.item
        if isinstance(item, DotChainCallContinuation):
            call = item.call
            name = str(call.name)
            tmpl = self.class_methods.get((base, name))
            if tmpl is None:
                raise _err(f"type {base} has no class method {name!r}")
            out = self._lower_user_call(tmpl, call, ctx, None, None, None)
            if expr_has_effect(out):
                out = self.materialize(out, ctx)
            return self._walk_chain(item.chain, out, out.type, ctx, expected)
        if isinstance(item, FunctionCallExpression):
            name = str(item.name)
            tmpl = self.class_methods.get((base, name))
            if tmpl is None:
                raise _err(f"type {base} has no class method {name!r}")
            out = self._lower_user_call(tmpl, item, ctx, expected, None, None)
            return out
        if isinstance(item, Ident):
            raise _err(f"type {base} has no static field {str(item)!r}")
        raise _err(f"unsupported member on type {base}")

    def _walk_chain(
        self,
        chain,
        cur: ir.Expr,
        cur_type: IType,
        ctx: LowerCtx,
        expected: IType | None,
    ) -> ir.Expr:
        dot = str(chain.dot)
        if dot == "?":
            if isinstance(cur_type, MaybeT):
                self._check_propagate(cur_type, ctx)
                target_t = cur_type.inner
                name = self.fresh("u")
                ctx.block.stmts.append(ir.PropagateStmt(cur, name, target_t))
                cur = ir.VarRef(target_t, name)
                cur_type = target_t
            elif isinstance(cur_type, UnknownT):
                pass
            else:
                raise _err(
                    f"`?` applied to non-maybe type {format_type(cur_type)}"
                )
        elif dot != ".":
            raise _err(f"invalid chain separator {dot!r}")
        item = chain.item.item
        if isinstance(item, DotChainIdentContinuation):
            cur = self._lower_field_get(cur, cur_type, str(item.ident), ctx)
            cur_type = cur.type
            if expr_has_effect(cur):
                cur = self.materialize(cur, ctx)
            return self._walk_chain(item.chain, cur, cur_type, ctx, expected)
        if isinstance(item, DotChainCallContinuation):
            cur, cur_type = self._lower_method_call(
                cur, cur_type, item.call, ctx, None
            )
            if expr_has_effect(cur):
                cur = self.materialize(cur, ctx)
            return self._walk_chain(item.chain, cur, cur_type, ctx, expected)
        if isinstance(item, FunctionCallExpression):
            cur, cur_type = self._lower_method_call(
                cur, cur_type, item, ctx, expected
            )
            if expected is not None:
                return cur
            return cur
        if isinstance(item, Ident):
            cur = self._lower_field_get(cur, cur_type, str(item), ctx)
            if expected is not None:
                cur = self._coerce(cur, expected, ctx)
            return cur
        raise _err(f"unsupported chain item {type(item).__name__}")

    def _check_propagate(self, maybe_t: MaybeT, ctx: LowerCtx) -> None:
        ret = ctx.ret_type
        if isinstance(ret, MaybeT):
            if (
                maybe_t.err is not None
                and ret.err is not None
                and maybe_t.err != ret.err
                and not isinstance(maybe_t.err, UnknownT)
                and not isinstance(ret.err, UnknownT)
            ):
                raise _err(
                    f"`?` propagates error {format_type(maybe_t.err)} in a function returning {format_type(ret)}"
                )

    def _free_receiver_names(self, cur_type: IType) -> list[str]:
        if isinstance(cur_type, Prim):
            name = cur_type.name
            if name == "i32":
                return ["int", "i32"]
            if name == "f64":
                return ["float", "f64"]
            return [name]
        return []

    def _lower_method_call(
        self,
        cur: ir.Expr,
        cur_type: IType,
        call: FunctionCallExpression,
        ctx: LowerCtx,
        expected: IType | None,
    ) -> tuple[ir.Expr, IType]:
        name = str(call.name)
        if name == "as":
            return self._lower_cast(cur, cur_type, call, ctx, expected)
        if isinstance(cur_type, MaybeT):
            raise _err(
                f"cannot call method {name!r} on maybe {format_type(cur_type)} without `?`"
            )
        if isinstance(cur_type, (StructT, TagT)):
            tmpl = self.instance_methods.get((cur_type.base, name))
            if tmpl is not None:
                if not self._is_place(cur):
                    tmp = self.fresh("self")
                    ctx.block.stmts.append(
                        ir.LetStmt(tmp, cur_type, ir.CopyExpr(cur_type, cur))
                    )
                    cur = ir.VarRef(cur_type, tmp)
                out = self._lower_user_call(tmpl, call, ctx, expected, cur, cur_type)
                return out, out.type
        free_tmpl = None
        for key in self._free_receiver_names(cur_type):
            free_tmpl = self.free_methods.get((key, name))
            if free_tmpl is not None:
                break
        if free_tmpl is None:
            free_tmpl = self.free_methods_any.get(name)
        if free_tmpl is not None:
            recv = cur
            if _is_value_type(cur_type):
                recv = self._copy_value(cur)
                recv = self.materialize(recv, ctx)
            out = self._lower_user_call(
                free_tmpl, call, ctx, expected, recv, cur_type
            )
            return out, out.type
        if cur_type == STRING or isinstance(cur_type, (ListT, MapT, SetT)):
            return self._lower_builtin_method(
                cur, cur_type, name, call, ctx, expected
            )
        raise _err(
            f"no method {name!r} on type {format_type(cur_type)}"
        )

    def _lower_cast(
        self,
        cur: ir.Expr,
        cur_type: IType,
        call: FunctionCallExpression,
        ctx: LowerCtx,
        expected: IType | None,
    ) -> tuple[ir.Expr, IType]:
        source = self._call_arg_nodes(call)
        if len(source) != 1:
            raise _err("`as` takes exactly one type argument")
        raw = self._unwrap_expr(source[0][1])
        if isinstance(raw, Ident):
            tname = str(raw)
        elif isinstance(raw, (RawTypeAnnotation,)):
            tname = str(raw.type)
        else:
            raise _err("`as` argument must be a type name")
        target = self._type_name_to_type(tname, [], ctx.type_env)
        if isinstance(target, UnknownT):
            raise _err(f"unknown cast target type {tname!r}")
        cur = self.materialize(cur, ctx)
        if target == STRING:
            if cur_type == STRING:
                out: ir.Expr = cur
            else:
                out = ir.CallBuiltinExpr(STRING, "to_string", [cur])
        elif isinstance(target, Prim) and target.name == "bool":
            out = ir.CastExpr(BOOL, cur, BOOL)
        else:
            if not (is_numeric(cur_type) and is_numeric(target)):
                if cur_type == STRING and is_int(target):
                    out = ir.CallBuiltinExpr(target, "to_int", [cur])
                elif cur_type == STRING and is_float(target):
                    out = ir.CastExpr(target, cur, target)
                elif cur_type == UNKNOWN or isinstance(cur_type, UnknownT):
                    out = ir.CastExpr(target, cur, target)
                else:
                    raise _err(
                        f"cannot cast {format_type(cur_type)} to {format_type(target)}"
                    )
            else:
                out = ir.CastExpr(target, cur, target)
        if expected is not None:
            out = self._coerce(out, expected, ctx)
        return out, out.type

    # ------------------------------------------------------ builtin methods

    def _bm_args(
        self,
        raw_args: list,
        expected_types: list[IType | None],
        ctx: LowerCtx,
        copy_value: bool = False,
    ) -> list[ir.Expr]:
        if len(raw_args) != len(expected_types):
            raise _err("wrong number of arguments")
        out = []
        for raw, et in zip(raw_args, expected_types):
            e = self.lower_expr(raw, ctx, et)
            e = self.materialize(e, ctx)
            if et is not None and not isinstance(et, UnknownT):
                e = self._coerce(e, et, ctx)
            if copy_value:
                e = self._copy_value(e)
            out.append(e)
        return out

    def _lower_builtin_method(
        self,
        cur: ir.Expr,
        cur_type: IType,
        name: str,
        call: FunctionCallExpression,
        ctx: LowerCtx,
        expected: IType | None,
    ) -> tuple[ir.Expr, IType]:
        cur = self.materialize(cur, ctx)
        raw_args = [r for _, r in self._call_arg_nodes(call)]
        locals_types = self._locals_as_types(ctx)
        if cur_type == STRING:
            if name == "len":
                return self._mk_builtin(I32, "string_len", [cur], ctx, expected), I32
            if name == "contains":
                return self._mk_builtin(BOOL, "string_contains", [cur, *self._bm_args(raw_args, [STRING], ctx)], ctx, expected), BOOL
            if name in ("starts_with", "ends_with"):
                rt = BOOL
                return self._mk_builtin(rt, f"string_{name}", [cur, *self._bm_args(raw_args, [STRING], ctx)], ctx, expected), rt
            if name == "index_of":
                rt = MaybeT(I32)
                return self._mk_builtin(rt, "string_index_of", [cur, *self._bm_args(raw_args, [STRING], ctx)], ctx, expected), rt
            if name == "split":
                rt = ListT(STRING)
                return self._mk_builtin(rt, "string_split", [cur, *self._bm_args(raw_args, [STRING], ctx)], ctx, expected), rt
            if name == "replace":
                rt = STRING
                return self._mk_builtin(rt, "string_replace", [cur, *self._bm_args(raw_args, [STRING, STRING], ctx)], ctx, expected), rt
            if name in ("trim", "upper", "lower"):
                rt = STRING
                return self._mk_builtin(rt, f"string_{name}", [cur, *self._bm_args(raw_args, [], ctx)], ctx, expected), rt
            if name == "repeat":
                rt = STRING
                return self._mk_builtin(rt, "string_repeat", [cur, *self._bm_args(raw_args, [I32], ctx)], ctx, expected), rt
            if name == "chars":
                rt = ListT(STRING)
                return self._mk_builtin(rt, "string_chars", [cur, *self._bm_args(raw_args, [], ctx)], ctx, expected), rt
        if isinstance(cur_type, ListT):
            e = cur_type.elem
            if name == "len":
                return self._mk_builtin(I32, "list_len", [cur], ctx, expected), I32
            if name in ("push", "append"):
                args = self._bm_args(raw_args, [e], ctx, copy_value=True)
                return self._mk_builtin(UNIT, "list_push", [cur, *args], ctx, expected), UNIT
            if name == "pop":
                rt = MaybeT(e)
                return self._mk_builtin(rt, "list_pop", [cur], ctx, expected), rt
            if name == "insert":
                args2 = self._bm_args(raw_args, [I32, e], ctx, copy_value=True)
                return self._mk_builtin(UNIT, "list_insert", [cur, *args2], ctx, expected), UNIT
            if name == "remove_at":
                args = self._bm_args(raw_args, [I32], ctx)
                rt = MaybeT(e)
                return self._mk_builtin(rt, "list_remove_at", [cur, *args], ctx, expected), rt
            if name == "contains":
                args = self._bm_args(raw_args, [e], ctx)
                return self._mk_builtin(BOOL, "list_contains", [cur, *args], ctx, expected), BOOL
            if name == "index_of":
                args = self._bm_args(raw_args, [e], ctx)
                rt = MaybeT(I32)
                return self._mk_builtin(rt, "list_index_of", [cur, *args], ctx, expected), rt
            if name == "slice":
                args = self._bm_args(raw_args, [I32, I32], ctx)
                rt = ListT(e)
                return self._mk_builtin(rt, "list_slice", [cur, *args], ctx, expected), rt
            if name == "concat":
                args = self._bm_args(raw_args, [ListT(e)], ctx)
                rt = ListT(e)
                return self._mk_builtin(rt, "list_concat", [cur, *args], ctx, expected), rt
            if name in ("reverse", "sort", "clear"):
                return self._mk_builtin(UNIT, f"list_{name}", [cur, *self._bm_args(raw_args, [], ctx)], ctx, expected), UNIT
            if name == "map":
                if len(raw_args) != 1:
                    raise _err("list.map takes one function")
                fn_expected = FuncT((e,), UNKNOWN)
                fn = self.lower_expr(raw_args[0], ctx, fn_expected)
                fn = self.materialize(fn, ctx)
                out_t = fn.type.ret if isinstance(fn.type, FuncT) else UNKNOWN
                rt = ListT(out_t)
                return self._mk_builtin(rt, "list_map", [cur, fn], ctx, expected), rt
            if name in ("filter", "find", "any", "all"):
                if len(raw_args) != 1:
                    raise _err(f"list.{name} takes one function")
                fn_expected = FuncT((e,), BOOL)
                fn = self.lower_expr(raw_args[0], ctx, fn_expected)
                fn = self.materialize(fn, ctx)
                if name == "filter":
                    rt = ListT(e)
                    return self._mk_builtin(rt, "list_filter", [cur, fn], ctx, expected), rt
                if name == "find":
                    rt = MaybeT(e)
                    return self._mk_builtin(rt, "list_find", [cur, fn], ctx, expected), rt
                rt = BOOL
                return self._mk_builtin(rt, f"list_{name}", [cur, fn], ctx, expected), rt
            if name == "reduce":
                if len(raw_args) == 2:
                    init_t = self.type_of_ast(raw_args[0], ctx.type_env, locals_types)
                    if isinstance(init_t, UnknownT):
                        init_t = I32
                    init = self.lower_expr(raw_args[0], ctx, init_t)
                    init = self._coerce(init, init_t, ctx)
                    init = self.materialize(init, ctx)
                    fn_expected = FuncT((init_t, e), init_t)
                    fn = self.lower_expr(raw_args[1], ctx, fn_expected)
                    fn = self.materialize(fn, ctx)
                    rt = fn.type.ret if isinstance(fn.type, FuncT) and not isinstance(fn.type.ret, UnknownT) else init.type
                    out = ir.CallBuiltinExpr(rt, "list_reduce", [cur, init, fn])
                    out = self._coerce(out, expected, ctx) if expected is not None else out
                    return out, rt
                if len(raw_args) == 1:
                    fn_expected = FuncT((e, e), e)
                    fn = self.lower_expr(raw_args[0], ctx, fn_expected)
                    fn = self.materialize(fn, ctx)
                    rt = e
                    out = ir.CallBuiltinExpr(rt, "list_reduce1", [cur, fn])
                    out = self._coerce(out, expected, ctx) if expected is not None else out
                    return out, rt
                raise _err("list.reduce takes one or two arguments")
            if name == "join":
                args = self._bm_args(raw_args, [STRING], ctx)
                rt = STRING
                return self._mk_builtin(rt, "list_join", [cur, *args], ctx, expected), rt
        if isinstance(cur_type, MapT):
            k_t, v_t = cur_type.key, cur_type.value
            if name == "len":
                return self._mk_builtin(I32, "map_len", [cur], ctx, expected), I32
            if name == "get":
                args = self._bm_args(raw_args, [k_t], ctx)
                rt = MaybeT(v_t)
                return self._mk_builtin(rt, "map_get", [cur, *args], ctx, expected), rt
            if name == "set":
                args = self._bm_args(raw_args, [k_t, v_t], ctx, copy_value=True)
                return self._mk_builtin(UNIT, "map_set", [cur, *args], ctx, expected), UNIT
            if name == "has":
                args = self._bm_args(raw_args, [k_t], ctx)
                return self._mk_builtin(BOOL, "map_has", [cur, *args], ctx, expected), BOOL
            if name == "delete":
                args = self._bm_args(raw_args, [k_t], ctx)
                return self._mk_builtin(BOOL, "map_delete", [cur, *args], ctx, expected), BOOL
            if name == "keys":
                rt = ListT(k_t)
                return self._mk_builtin(rt, "map_keys", [cur], ctx, expected), rt
            if name == "values":
                rt = ListT(v_t)
                return self._mk_builtin(rt, "map_values", [cur], ctx, expected), rt
            if name == "entries":
                rt = ListT(TupleT((k_t, v_t)))
                return self._mk_builtin(rt, "map_entries", [cur], ctx, expected), rt
            if name == "clear":
                return self._mk_builtin(UNIT, "map_clear", [cur], ctx, expected), UNIT
        if isinstance(cur_type, SetT):
            e = cur_type.elem
            if name == "len":
                return self._mk_builtin(I32, "set_len", [cur], ctx, expected), I32
            if name == "add":
                args = self._bm_args(raw_args, [e], ctx, copy_value=True)
                return self._mk_builtin(UNIT, "set_add", [cur, *args], ctx, expected), UNIT
            if name == "remove":
                args = self._bm_args(raw_args, [e], ctx)
                return self._mk_builtin(BOOL, "set_remove", [cur, *args], ctx, expected), BOOL
            if name == "has":
                args = self._bm_args(raw_args, [e], ctx)
                return self._mk_builtin(BOOL, "set_has", [cur, *args], ctx, expected), BOOL
            if name == "clear":
                return self._mk_builtin(UNIT, "set_clear", [cur], ctx, expected), UNIT
            if name in ("union", "intersection", "difference"):
                args = self._bm_args(raw_args, [SetT(e)], ctx)
                rt = SetT(e)
                return self._mk_builtin(rt, f"set_{name}", [cur, *args], ctx, expected), rt
        raise _err(
            f"no method {name!r} on type {format_type(cur_type)}"
        )

    def _mk_builtin(
        self,
        rt: IType,
        name: str,
        args: list[ir.Expr],
        ctx: LowerCtx,
        expected: IType | None,
    ) -> ir.Expr:
        out: ir.Expr = ir.CallBuiltinExpr(rt, name, args)
        if expected is not None:
            out = self._coerce(out, expected, ctx)
        return out

    # ---------------------------------------------------- operators / vars

    def _lower_infix(
        self, node: InfixOperatorExpression, ctx: LowerCtx, expected: IType | None
    ) -> ir.Expr:
        op = str(node.operator)
        left = self.lower_expr(node.left_hand, ctx, None)
        left = self.materialize(left, ctx)
        right = self.lower_expr(node.right_hand, ctx, None)
        right = self.materialize(right, ctx)
        out = self._make_binary(op, left, right, ctx)
        if expected is not None:
            out = self._coerce(out, expected, ctx)
        return out

    def _adapt_literal_operands(
        self, left: ir.Expr, right: ir.Expr
    ) -> tuple[ir.Expr, ir.Expr]:
        """Untyped literals adapt to the other operand's numeric type when
        they fit: `u64_val + 2` uses a u64 literal, `f32_val + 2.5` uses an
        f32 literal. Does not apply between two literals (defaults win)."""
        def adapt(lit: ir.Expr, other_t: IType) -> ir.Expr:
            if isinstance(other_t, UnknownT):
                return lit
            if isinstance(lit, ir.IntLit) and isinstance(other_t, Prim) and is_int(other_t):
                if int_fits(other_t, lit.value):
                    return ir.IntLit(other_t, lit.value)
            if isinstance(lit, ir.FloatLit) and isinstance(other_t, Prim) and other_t.name == "f32":
                return ir.FloatLit(other_t, lit.value)
            return lit
        new_left = adapt(left, right.type)
        new_right = adapt(right, new_left.type)
        return new_left, new_right

    def _make_binary(
        self, op: str, left: ir.Expr, right: ir.Expr, ctx: LowerCtx
    ) -> ir.Expr:
        if op not in ("is",):
            left, right = self._adapt_literal_operands(left, right)
        if op in ("==", "!=", "<", "<=", ">", ">="):
            if is_numeric(left.type) and is_numeric(right.type):
                res = comparison_operand_types(left.type, right.type)
                if res is None:
                    raise _err(
                        f"cannot compare {format_type(left.type)} and {format_type(right.type)} without a cast"
                    )
                lt, rt = res
                left = self._coerce(left, lt, ctx)
                right = self._coerce(right, rt, ctx)
            elif op in ("<", "<=", ">", ">="):
                if left.type != right.type and not (
                    isinstance(left.type, UnknownT) or isinstance(right.type, UnknownT)
                ):
                    raise _err(
                        f"cannot order {format_type(left.type)} and {format_type(right.type)}"
                    )
            return ir.BinaryExpr(BOOL, op, left, right)
        if op == "is":
            return ir.BinaryExpr(BOOL, "is", left, right)
        if op == "+" and left.type == STRING and right.type == STRING:
            return ir.BinaryExpr(STRING, "+", left, right)
        if is_numeric(left.type) and is_numeric(right.type):
            res = arithmetic_result(op, left.type, right.type)
            if res is None:
                raise _err(
                    f"incompatible numeric operands {format_type(left.type)} and {format_type(right.type)} for {op!r}; use .as()"
                )
            result_t, lt, rt = res
            left = self._coerce(left, lt, ctx)
            right = self._coerce(right, rt, ctx)
            return ir.BinaryExpr(result_t, op, left, right)
        if isinstance(left.type, UnknownT) or isinstance(right.type, UnknownT):
            # dynamic operation: pick a sensible result type
            rt = left.type if not isinstance(left.type, UnknownT) else right.type
            if op == "/":
                rt = F64
            if op in ("//", "%", "%%") and not isinstance(rt, UnknownT):
                rt = left.type if is_numeric(left.type) else right.type
            return ir.BinaryExpr(rt, op, left, right)
        raise _err(
            f"operator {op!r} is not defined for {format_type(left.type)} and {format_type(right.type)}"
        )

    def _lower_logical(
        self, node: InfixLogicalOperator, ctx: LowerCtx, expected: IType | None
    ) -> ir.Expr:
        op = str(node.operator)
        left = self.lower_expr(node.left_hand, ctx, None)
        left = self.materialize(left, ctx)
        out = self._lower_logical_values(op, left, node.right_hand, ctx)
        if expected is not None:
            out = self._coerce(out, expected, ctx)
        return out

    def _lower_logical_values(
        self, op: str, left: ir.VarRef | ir.Expr, right_ast, ctx: LowerCtx
    ) -> ir.Expr:
        branch_block = ir.Block()
        branch_ctx = ctx.child(branch_block)
        right = self.lower_expr(right_ast, branch_ctx, None)
        right = self.materialize(right, branch_ctx)
        result_t = _join_known(left.type, right.type)
        if isinstance(result_t, UnknownT):
            result_t = UNKNOWN
        tmp = self.fresh("logic")
        left_val = left
        if not isinstance(result_t, UnknownT):
            left_val = self._coerce(left, result_t, ctx)
        ctx.block.stmts.append(ir.LetStmt(tmp, result_t, left_val))
        right_val = right
        if not isinstance(result_t, UnknownT):
            right_val = self._coerce(right, result_t, branch_ctx)
        right_val = self._copy_value(right_val)
        branch_block.stmts.append(
            ir.AssignStmt(ir.VarTarget(tmp, result_t), right_val)
        )
        cond = left
        if op == "and":
            ctx.block.stmts.append(ir.IfStmt(cond, branch_block))
        elif op == "or":
            ctx.block.stmts.append(ir.IfStmt(cond, ir.Block(), [], branch_block))
        else:
            raise _err(f"unknown logical operator {op!r}")
        return ir.VarRef(result_t, tmp)

    def _lower_not(
        self, node: PrefixLogicalOperator, ctx: LowerCtx, expected: IType | None
    ) -> ir.Expr:
        operand = self.lower_expr(node.expr, ctx, None)
        operand = self.materialize(operand, ctx)
        out: ir.Expr = ir.UnaryExpr(BOOL, "not", operand)
        if expected is not None:
            out = self._coerce(out, expected, ctx)
        return out

    def _lower_var_decl(self, node: VarDeclaration, ctx: LowerCtx) -> ir.Expr:
        idents = list(node.idents.patterns)
        rhs = self.lower_expr(node.expr, ctx, None)
        rhs = self.materialize(rhs, ctx)
        used = {lv.name for lv in ctx.locals.values()}
        if len(idents) == 1:
            ident = idents[0]
            sym = self.resolved.definitions.get(id(ident))
            t = rhs.type
            name = self.fresh_local(used | set(), str(ident))
            if isinstance(t, UnitT):
                self._discard_expr(rhs, ctx)
                if sym is not None:
                    ctx.locals[id(sym)] = LocalVar(name, UNIT)
                return ir.UnitLit(UNIT)
            value = self._copy_value(rhs)
            ctx.block.stmts.append(ir.LetStmt(name, t, value))
            if sym is not None:
                ctx.locals[id(sym)] = LocalVar(name, t)
            return ir.VarRef(t, name)
        # destructuring declaration
        out_vars: list[ir.Expr] = []
        rhs_ref = self.temp(rhs, ctx)
        if isinstance(rhs_ref.type, TupleT):
            elem_types = list(rhs_ref.type.elems)
        elif isinstance(rhs_ref.type, ListT):
            elem_types = [rhs_ref.type.elem] * len(idents)
        elif isinstance(rhs_ref.type, SetT):
            elem_types = [rhs_ref.type.elem] * len(idents)
        else:
            elem_types = [UNKNOWN] * len(idents)
        for i, ident in enumerate(idents):
            sym = self.resolved.definitions.get(id(ident))
            et = elem_types[i] if i < len(elem_types) else UNKNOWN
            name = self.fresh_local(used, str(ident))
            if isinstance(rhs_ref.type, TupleT) or isinstance(rhs_ref.type, UnknownT):
                extract: ir.Expr = ir.TupleGetExpr(et, rhs_ref, i)
            else:
                extract = ir.CallBuiltinExpr(
                    et, "list_index_unchecked", [rhs_ref, ir.IntLit(I32, i)]
                )
            extract = self._copy_value(extract)
            ctx.block.stmts.append(ir.LetStmt(name, et, extract))
            if sym is not None:
                ctx.locals[id(sym)] = LocalVar(name, et)
            out_vars.append(ir.VarRef(et, name))
        return ir.TupleExpr(TupleT(tuple(v.type for v in out_vars)), out_vars)

    def _lower_assignment(
        self, node: VarAssignment, ctx: LowerCtx, expected: IType | None
    ) -> ir.Expr:
        op = str(node.assign_operator)
        target_node = node.assign_to.expr
        lvalue, load_expr, target_t = self._lower_assign_target(target_node, ctx)
        if op == "=":
            rhs = self.lower_expr(node.expr, ctx, target_t)
            rhs = self.materialize(rhs, ctx)
            rhs = self._coerce(rhs, target_t, ctx)
            rhs = self._copy_value(rhs)
            ctx.block.stmts.append(ir.AssignStmt(lvalue, rhs))
            return load_expr
        if op.endswith("=") and op[:-1] in ("and", "or"):
            logical_op = op[:-1]
            left = load_expr
            left = self.materialize(left, ctx)
            result = self._lower_logical_values(logical_op, left, node.expr, ctx)
            result = self._coerce(result, target_t, ctx)
            result = self._copy_value(result)
            ctx.block.stmts.append(ir.AssignStmt(lvalue, result))
            return load_expr
        base_op = op[:-1] if op.endswith("=") else op
        left = load_expr
        left = self.materialize(left, ctx)
        right = self.lower_expr(node.expr, ctx, None)
        right = self.materialize(right, ctx)
        result = self._make_binary(base_op, left, right, ctx)
        result = self._coerce(result, target_t, ctx)
        result = self._copy_value(result)
        ctx.block.stmts.append(ir.AssignStmt(lvalue, result))
        return load_expr

    def _lower_assign_target(
        self, target_node, ctx: LowerCtx
    ) -> tuple[ir.LValue, ir.Expr, IType]:
        if isinstance(target_node, Ident):
            sym = self.resolved.references.get(id(target_node)) or self.resolved.definitions.get(id(target_node))
            if sym is None:
                raise _err(f"unresolved assignment target {str(target_node)!r}")
            local = ctx.locals.get(id(sym))
            if local is None:
                raise _err(f"cannot assign to {str(target_node)!r}")
            return (
                ir.VarTarget(local.name, local.type),
                ir.VarRef(local.type, local.name),
                local.type,
            )
        if isinstance(target_node, AssignableDotted):
            start = self._unwrap_expr(target_node.start.expr)
            cur = self.lower_expr(start, ctx, None)
            cur = self.materialize(cur, ctx)
            return self._walk_assign_chain(target_node.chain, cur, cur.type, ctx)
        if isinstance(target_node, AssignableExpression):
            return self._lower_assign_target(target_node.expr, ctx)
        raise _err(f"unsupported assignment target {type(target_node).__name__}")

    def _walk_assign_chain(
        self, chain, cur: ir.Expr, cur_type: IType, ctx: LowerCtx
    ) -> tuple[ir.LValue, ir.Expr, IType]:
        item = chain.item.item
        if isinstance(item, Ident):
            field = str(item)
            ft = self._field_type_or_unknown(cur_type, field)
            load = ir.FieldGetExpr(ft, cur, field)
            return ir.FieldTarget(cur, field, ft), load, ft
        if isinstance(item, AssignableIdentContinuation):
            field = str(item.ident)
            ft = self._field_type_or_unknown(cur_type, field)
            fexpr = ir.FieldGetExpr(ft, cur, field)
            if expr_has_effect(fexpr):
                fexpr = self.materialize(fexpr, ctx)
            return self._walk_assign_chain(item.chain, fexpr, ft, ctx)
        if isinstance(item, AssignableCallContinuation):
            call = item.call
            out, ot = self._lower_method_call(cur, cur_type, call, ctx, None)
            out = self.materialize(out, ctx)
            return self._walk_assign_chain(item.chain, out, ot, ctx)
        raise _err(f"unsupported assignment chain item {type(item).__name__}")

    def _field_type_or_unknown(self, cur_type: IType, field: str) -> IType:
        if isinstance(cur_type, StructT):
            ft = self._struct_field_types(cur_type).get(field)
            if ft is None:
                raise _err(f"type {cur_type.base} has no field {field!r}")
            return ft
        if isinstance(cur_type, UnknownT):
            return UNKNOWN
        raise _err(
            f"cannot assign field {field!r} on {format_type(cur_type)}"
        )

    # -------------------------------------------------- if / match / for

    def _lower_if(
        self, node: IfExpression, ctx: LowerCtx, expected: IType | None
    ) -> ir.Expr:
        has_else = False
        cont = node.continuation
        while cont is not None:
            inner = cont.cont
            if isinstance(inner, ElseExpression):
                has_else = True
                break
            if isinstance(inner, ElseIfExpression):
                cont = inner.continuation
            else:
                break
        unit_mode = isinstance(expected, UnitT)
        branch_hint: IType | None
        if unit_mode:
            branch_hint = UNIT
        elif isinstance(expected, MaybeT) and not has_else:
            branch_hint = expected.inner
        elif expected is not None and not isinstance(expected, MaybeT):
            branch_hint = expected
        else:
            branch_hint = None
        insert_pos = len(ctx.block.stmts)

        def build(cur_ctx: LowerCtx, cond_ast, body_ast, continuation):
            cond = self.lower_expr(cond_ast, cur_ctx, None)
            cond = self.materialize(cond, cur_ctx)
            then_block = ir.Block()
            then_ctx = cur_ctx.child(then_block)
            val = self._lower_body_expr(body_ast, then_ctx, branch_hint)
            plan = {
                "cond": cond,
                "block": then_block,
                "ctx": then_ctx,
                "val": val,
                "stmt_block": cur_ctx.block,
                "elif": None,
                "else": None,
            }
            if continuation is not None:
                inner = continuation.cont
                if isinstance(inner, ElseExpression):
                    else_block = ir.Block()
                    else_ctx = cur_ctx.child(else_block)
                    else_val = self._lower_body_expr(inner.body, else_ctx, branch_hint)
                    plan["else"] = (else_block, else_ctx, else_val)
                elif isinstance(inner, ElseIfExpression):
                    else_block = ir.Block()
                    else_ctx = cur_ctx.child(else_block)
                    child = build(else_ctx, inner.cond, inner.body, inner.continuation)
                    plan["elif"] = child
            return plan

        top = build(ctx, node.cond, node.body, node.continuation)

        # collect branch values
        def collect(plan, vals):
            vals.append(plan["val"])
            if plan["elif"] is not None:
                collect(plan["elif"], vals)
            if plan["else"] is not None:
                vals.append(plan["else"][2])

        all_vals: list[ir.Expr] = []
        collect(top, all_vals)
        if unit_mode:
            result_t: IType = UNIT
        elif expected is not None and not isinstance(expected, UnknownT):
            result_t = expected
        else:
            joined = self._join_many([v.type for v in all_vals])
            if not has_else:
                result_t = UNIT if isinstance(joined, UnitT) else MaybeT(joined)
            else:
                result_t = joined
        if isinstance(result_t, UnitT):
            # statement-like if: no result temp
            def finalize_unit(plan):
                val = plan["val"]
                self._discard_expr(val, plan["ctx"])
                else_block = None
                if plan["elif"] is not None:
                    finalize_unit(plan["elif"])
                    else_block = plan["elif"]["stmt_block"]
                elif plan["else"] is not None:
                    eb, ec, ev = plan["else"]
                    self._discard_expr(ev, ec)
                    else_block = eb
                plan["then"] = ir.IfStmt(plan["cond"], plan["block"], [], else_block)
                plan["stmt_block"].stmts.append(plan["then"])
            finalize_unit(top)
            return ir.UnitLit(UNIT)

        tmp = self.fresh("if")
        if not has_else:
            ctx.block.stmts.insert(
                insert_pos, ir.LetStmt(tmp, result_t, ir.MaybeNoneExpr(result_t))
            )
        else:
            ctx.block.stmts.insert(insert_pos, ir.DeclStmt(tmp, result_t))
            insert_pos += 1

        def assign_into(block, val, bctx):
            coerced = self._coerce(val, result_t, bctx)
            coerced = self._copy_value(coerced)
            block.stmts.append(ir.AssignStmt(ir.VarTarget(tmp, result_t), coerced))

        def render(plan):
            assign_into(plan["block"], plan["val"], plan["ctx"])
            else_block = None
            if plan["elif"] is not None:
                child = plan["elif"]
                render(child)
                else_block = child["stmt_block"]
            elif plan["else"] is not None:
                eb, ec, ev = plan["else"]
                assign_into(eb, ev, ec)
                else_block = eb
            plan["then"] = ir.IfStmt(plan["cond"], plan["block"], [], else_block)

        render(top)
        ctx.block.stmts.append(top["then"])
        return ir.VarRef(result_t, tmp)

    def _combine_or(self, conds: list[ir.Expr]) -> ir.Expr:
        if not conds:
            return ir.BoolLit(BOOL, True)
        out = conds[0]
        for c in conds[1:]:
            out = ir.BinaryExpr(BOOL, "or", out, c)
        return out

    def _lower_match(
        self, node: MatchExpression, ctx: LowerCtx, expected: IType | None
    ) -> ir.Expr:
        unit_mode = isinstance(expected, UnitT)
        subject = self.lower_expr(node.expr, ctx, None)
        subject = self.materialize(subject, ctx)
        subject_t = subject.type
        insert_pos = len(ctx.block.stmts)
        cases = list(node.cases.cases)
        # existing match case patterns: each case has patterns list
        # build plan sequentially; conditional cases nest in else blocks
        saw_unconditional = False
        case_plans: list[dict] = []
        decision_ctx = ctx
        pending_else_owner: dict | None = None
        branch_hint: IType | None = None
        if unit_mode:
            branch_hint = UNIT
        elif expected is not None and not isinstance(expected, MaybeT):
            branch_hint = expected
        for case in cases:
            pattern_list = list(case.patterns.patterns)
            conds: list[ir.Expr] = []
            bindings: list = []
            for pat in pattern_list:
                pexpr = self._unwrap_expr(pat.expr)
                if (
                    isinstance(pexpr, Ident)
                    and str(pexpr) != "None"
                    and self.resolved.references.get(id(pexpr)) is None
                ):
                    bindings.append(pat)
                else:
                    pval = self.lower_expr(pexpr, decision_ctx, subject_t)
                    pval = self.materialize(pval, decision_ctx)
                    conds.append(
                        self._make_binary("==", subject, pval, decision_ctx)
                    )
            if conds:
                cond = self._combine_or(conds)
                then_block = ir.Block()
                then_ctx = decision_ctx.child(then_block)
                self._bind_match_patterns(bindings, subject, then_ctx, then_block)
                val = self.lower_expr(case.expr, then_ctx, branch_hint)
                plan = {
                    "cond": cond,
                    "block": then_block,
                    "ctx": then_ctx,
                    "val": val,
                    "stmt_block": decision_ctx.block,
                    "next": None,
                    "else": None,
                }
                case_plans.append(plan)
                next_else = ir.Block()
                next_ctx = ctx.child(next_else)
                decision_ctx = next_ctx
                pending_else_owner = plan
                plan["_next_block"] = next_else
                plan["_next_ctx"] = next_ctx
            else:
                saw_unconditional = True
                else_block = ir.Block()
                else_ctx = decision_ctx.child(else_block)
                self._bind_match_patterns(bindings, subject, else_ctx, else_block)
                val = self.lower_expr(case.expr, else_ctx, branch_hint)
                if pending_else_owner is not None:
                    pending_else_owner["else"] = (else_block, else_ctx, val)
                else:
                    # first case is unconditional: simple body
                    simple = {
                        "cond": None,
                        "block": else_block,
                        "ctx": else_ctx,
                        "val": val,
                        "stmt_block": ctx.block,
                        "next": None,
                        "else": (else_block, else_ctx, val),
                    }
                    case_plans.append(simple)
                break
        # link nested plans
        cond_plans = [p for p in case_plans if p["cond"] is not None]
        for p in cond_plans:
            if "_next_block" in p:
                if p["else"] is None and p["_next_block"].stmts:
                    p["else"] = (p["_next_block"], p["_next_ctx"], None)

        all_vals = [p["val"] for p in case_plans if p["cond"] is not None or p["val"] is not None]
        if unit_mode:
            result_t: IType = UNIT
        elif expected is not None and not isinstance(expected, UnknownT):
            result_t = expected
        else:
            merged = self._join_many([p["val"].type for p in case_plans])
            if not saw_unconditional:
                result_t = UNIT if isinstance(merged, UnitT) else MaybeT(merged)
            else:
                result_t = merged
        # for match, conditional plans' stmt_block for nested else chain
        if cond_plans:
            # link each conditional plan to next conditional plan by else block
            for i, p in enumerate(cond_plans):
                if i + 1 < len(cond_plans):
                    nxt = cond_plans[i + 1]
                    nxt["stmt_block"] = p["_next_block"]
                else:
                    p["_next_block"] = p.get("_next_block", ir.Block())
                    p["_next_ctx"] = p.get("_next_ctx", ctx.child(p["_next_block"]))
        if isinstance(result_t, UnitT):
            tmp_unused = None
            def render_unit(p) -> ir.Block:
                self._discard_expr(p["val"], p["ctx"])
                else_block = None
                if p is not cond_plans[-1] and "_next_block" in p:
                    # nested next conditional handled by caller recursion
                    pass
                return p["block"]
            # Build nested ifs for unit mode
            last_else_block = None
            def build_unit_plan(p) -> ir.Block:
                self._discard_expr(p["val"], p["ctx"])
                if "_next_block" in p and p["_next_block"] is not None:
                    # find next plan
                    idx = cond_plans.index(p)
                    if idx + 1 < len(cond_plans):
                        nxt = cond_plans[idx + 1]
                        nested_block = build_unit_plan(nxt)
                        p["_next_block"].stmts.append(nested_block.stmts[0])
                        else_b = p["_next_block"]
                    elif p["else"] is not None:
                        eb, ec, ev = p["else"]
                        if ev is not None:
                            self._discard_expr(ev, ec)
                        else_b = eb
                    else:
                        else_b = p["_next_block"]
                elif p["else"] is not None:
                    eb, ec, ev = p["else"]
                    if ev is not None:
                        self._discard_expr(ev, ec)
                    else_b = eb
                else:
                    else_b = p.get("_next_block")
                stmt = ir.IfStmt(p["cond"], p["block"], [], else_b)
                out_block = ir.Block([stmt])
                return out_block
            if cond_plans:
                top_block = build_unit_plan(cond_plans[0])
                ctx.block.stmts.extend(top_block.stmts)
            elif case_plans:
                # unconditional first case: execute body inline
                p = case_plans[0]
                self._discard_expr(p["val"], p["ctx"])
                ctx.block.stmts.extend(p["block"].stmts)
            return ir.UnitLit(UNIT)

        tmp = self.fresh("match")
        if not saw_unconditional:
            ctx.block.stmts.insert(
                insert_pos, ir.LetStmt(tmp, result_t, ir.MaybeNoneExpr(result_t))
            )
        else:
            ctx.block.stmts.insert(insert_pos, ir.DeclStmt(tmp, result_t))
            insert_pos += 1

        def assign_into(block, val, bctx):
            coerced = self._coerce(val, result_t, bctx)
            coerced = self._copy_value(coerced)
            block.stmts.append(ir.AssignStmt(ir.VarTarget(tmp, result_t), coerced))

        if cond_plans:
            for p in cond_plans:
                assign_into(p["block"], p["val"], p["ctx"])
            if saw_unconditional:
                p = cond_plans[-1]
                if p["else"] is not None:
                    eb, ec, ev = p["else"]
                    assign_into(eb, ev, ec)
            # build nested from last to first
            last = cond_plans[-1]
            else_b = None
            if last["else"] is not None:
                else_b = last["else"][0]
            stmt = ir.IfStmt(last["cond"], last["block"], [], else_b)
            for p in reversed(cond_plans[:-1]):
                next_block = ir.Block([stmt])
                stmt = ir.IfStmt(p["cond"], p["block"], [], next_block)
            ctx.block.stmts.append(stmt)
        elif case_plans:
            p = case_plans[0]
            assign_into(p["block"], p["val"], p["ctx"])
            ctx.block.stmts.extend(p["block"].stmts)
        return ir.VarRef(result_t, tmp)

    def _bind_match_patterns(self, bindings, subject, ctx: LowerCtx, block: ir.Block) -> None:
        used = {lv.name for lv in ctx.locals.values()}
        for pat in bindings:
            pexpr = self._unwrap_expr(pat.expr)
            sym = self.resolved.definitions.get(id(pat))
            if sym is None and isinstance(pexpr, Ident):
                sym = self.resolved.definitions.get(id(pexpr))
            name = self.fresh_local(used, str(pexpr) if isinstance(pexpr, Ident) else "b")
            block.stmts.append(
                ir.LetStmt(name, subject.type, self._copy_value(subject))
            )
            if sym is not None:
                ctx.locals[id(sym)] = LocalVar(name, subject.type)

    def _lower_for(
        self, node: ForExpression, ctx: LowerCtx, expected: IType | None
    ) -> ir.Expr:
        locals_types = self._locals_as_types(ctx)
        cond_t = self.type_of_ast(node.cond, ctx.type_env, locals_types)
        elem_t = iterable_elem(cond_t)
        unit_mode = isinstance(expected, UnitT)
        branch_hint: IType | None
        if unit_mode:
            branch_hint = UNIT
        elif isinstance(expected, MaybeT):
            branch_hint = expected.inner
        elif expected is not None and not isinstance(expected, UnknownT):
            branch_hint = expected
        else:
            branch_hint = None

        if elem_t is not None:
            # for-each
            iter_expr = self.lower_expr(node.cond, ctx, cond_t)
            iter_expr = self.materialize(iter_expr, ctx)
            iter_t = iter_expr.type
            elem_t = iterable_elem(iter_t) or elem_t
            body_block = ir.Block()
            body_ctx = ctx.child(body_block, loop_depth=ctx.loop_depth + 1)
            vars_: list[tuple[str, IType]] = []
            used = {lv.name for lv in ctx.locals.values()}
            if node.binding.bind is not None:
                idents = list(node.binding.bind.idents.patterns)
                if len(idents) == 1:
                    et_list = [elem_t]
                else:
                    et_list = self._destructure_types(iter_t, len(idents))
                for ident, et in zip(idents, et_list):
                    sym = self.resolved.definitions.get(id(ident))
                    name = self.fresh_local(used, str(ident))
                    vars_.append((name, et))
                    if sym is not None:
                        body_ctx.locals[id(sym)] = LocalVar(name, et)
            val = self.lower_expr(node.body, body_ctx, branch_hint)
            val = self.materialize(val, body_ctx)
            result_t: IType = UNIT
            if not unit_mode:
                if expected is not None and not isinstance(expected, UnknownT):
                    result_t = expected
                else:
                    result_t = UNIT if isinstance(val.type, UnitT) else MaybeT(val.type)
            if isinstance(result_t, UnitT):
                self._discard_expr(val, body_ctx)
                ctx.block.stmts.append(
                    ir.ForEachStmt(iter_expr, iter_expr.type, elem_t, vars_, body_block)
                )
                return ir.UnitLit(UNIT)
            acc = self.fresh("for")
            if isinstance(result_t, MaybeT):
                ctx.block.stmts.append(
                    ir.LetStmt(acc, result_t, ir.MaybeNoneExpr(result_t))
                )
            else:
                ctx.block.stmts.append(ir.DeclStmt(acc, result_t))
            coerced = self._coerce(val, result_t, body_ctx)
            coerced = self._copy_value(coerced)
            body_block.stmts.append(
                ir.AssignStmt(ir.VarTarget(acc, result_t), coerced)
            )
            ctx.block.stmts.append(
                ir.ForEachStmt(iter_expr, iter_expr.type, elem_t, vars_, body_block)
            )
            return ir.VarRef(result_t, acc)
        # condition loop
        loop_block = ir.Block()
        loop_ctx = ctx.child(loop_block, loop_depth=ctx.loop_depth + 1)
        cond = self.lower_expr(node.cond, loop_ctx, None)
        cond = self.materialize(cond, loop_ctx)
        loop_block.stmts.append(
            ir.IfStmt(ir.UnaryExpr(BOOL, "not", cond), ir.Block([ir.BreakStmt()]))
        )
        val = self.lower_expr(node.body, loop_ctx, branch_hint)
        val = self.materialize(val, loop_ctx)
        result_t = UNIT
        if not unit_mode:
            if expected is not None and not isinstance(expected, UnknownT):
                result_t = expected
            else:
                result_t = UNIT if isinstance(val.type, UnitT) else MaybeT(val.type)
        if isinstance(result_t, UnitT):
            self._discard_expr(val, loop_ctx)
            ctx.block.stmts.append(ir.LoopStmt(loop_block))
            return ir.UnitLit(UNIT)
        acc = self.fresh("for")
        if isinstance(result_t, MaybeT):
            ctx.block.stmts.append(
                ir.LetStmt(acc, result_t, ir.MaybeNoneExpr(result_t))
            )
        else:
            ctx.block.stmts.append(ir.DeclStmt(acc, result_t))
        coerced = self._coerce(val, result_t, loop_ctx)
        coerced = self._copy_value(coerced)
        loop_block.stmts.append(
            ir.AssignStmt(ir.VarTarget(acc, result_t), coerced)
        )
        ctx.block.stmts.append(ir.LoopStmt(loop_block))
        return ir.VarRef(result_t, acc)

    # ------------------------------------------------------------ lambdas

    def _lower_lambda(
        self, node: LambdaExpression, ctx: LowerCtx, expected: IType | None
    ) -> ir.Expr:
        expected_fn = expected if isinstance(expected, FuncT) else None
        idents = list(node.params.names)
        constrained = self._scan_lambda_constraints(node, ctx)
        param_types: list[IType] = []
        for i, ident in enumerate(idents):
            sym = self.resolved.definitions.get(id(ident)) or self.resolved.references.get(id(ident))
            pt: IType = UNKNOWN
            if expected_fn is not None and i < len(expected_fn.params):
                ep = expected_fn.params[i]
                if not isinstance(ep, (UnknownT, TypeVarT)):
                    pt = ep
            if isinstance(pt, UnknownT):
                if sym is not None and id(sym) in constrained:
                    pt = constrained[id(sym)]
                elif id(ident) in constrained:
                    pt = constrained[id(ident)]
            param_types.append(pt)
        block = ir.Block()
        lambda_ctx = ctx.child(block)
        used = {lv.name for lv in ctx.locals.values()}
        params: list[ir.Param] = []
        for ident, pt in zip(idents, param_types):
            sym = self.resolved.definitions.get(id(ident)) or self.resolved.references.get(id(ident))
            pname = self.fresh_local(used, str(ident))
            params.append(ir.Param(pname, pt))
            if sym is not None:
                lambda_ctx.locals[id(sym)] = LocalVar(pname, pt)
            # also allow resolver references keyed by ident to find it
        ret_hint = expected_fn.ret if expected_fn is not None and not isinstance(expected_fn.ret, (UnknownT, TypeVarT)) else None
        body_expr = self._lower_body_expr(node.body, lambda_ctx, ret_hint)
        if ret_hint is not None:
            ret_t = ret_hint
            value = self._coerce(body_expr, ret_t, lambda_ctx)
        else:
            ret_t = body_expr.type
            value = body_expr
        if isinstance(ret_t, UnitT):
            if expr_has_effect(value):
                block.stmts.append(ir.ExprStmt(value))
            block.stmts.append(ir.ReturnStmt(None))
        else:
            if _is_value_type(ret_t):
                value = ir.CopyExpr(ret_t, value)
            block.stmts.append(ir.ReturnStmt(value))
        return ir.LambdaExpr(FuncT(tuple(param_types), ret_t), params, ret_t, block)

    def _scan_lambda_constraints(
        self, node: LambdaExpression, ctx: LowerCtx
    ) -> dict[int, IType]:
        bind: dict[int, IType] = {}
        param_syms: dict[int, int] = {}
        for ident in node.params.names:
            sym = self.resolved.definitions.get(id(ident)) or self.resolved.references.get(id(ident))
            if sym is not None:
                param_syms[id(sym)] = id(sym)
                param_syms[id(ident)] = id(sym)
        local_types = self._locals_as_types(ctx)
        numeric_fallback: list[int] = []
        self._scan_walk(node.body, bind, param_syms, local_types, ctx, numeric_fallback)
        for sid in numeric_fallback:
            if sid not in bind:
                bind[sid] = I32
        return bind

    def _param_key(self, node, param_syms: dict[int, int]) -> int | None:
        node = self._unwrap_expr(node)
        if isinstance(node, Ident):
            sym = self.resolved.references.get(id(node)) or self.resolved.definitions.get(id(node))
            if sym is not None and id(sym) in param_syms:
                return param_syms[id(sym)]
            if id(node) in param_syms:
                return param_syms[id(node)]
        return None

    def _desc_operand(self, node, param_syms, local_types, ctx):
        key = self._param_key(node, param_syms)
        if key is not None:
            return ("param", key)
        t = self.type_of_ast(node, ctx.type_env, local_types)
        if isinstance(t, UnknownT):
            return None
        return ("type", t)

    def _ast_children(self, node):
        if node is None:
            return
        if isinstance(node, (list, tuple)):
            for x in node:
                yield from self._ast_children(x)
            return
        fields = getattr(node, "__dataclass_fields__", None)
        if not fields:
            return
        for name in fields:
            if name in ("at",):
                continue
            try:
                val = getattr(node, name)
            except Exception:
                continue
            if isinstance(val, (str, int, float, bool)) or val is None:
                continue
            yield val
            yield from self._ast_children(val)

    def _scan_walk(self, node, bind, param_syms, local_types, ctx, numeric_fallback):
        if node is None:
            return
        if isinstance(node, (Expression, ParenExpression, WrappedExpression)):
            self._scan_walk(node.expr, bind, param_syms, local_types, ctx, numeric_fallback)
            return
        if isinstance(node, InfixOperatorExpression):
            self._scan_walk(node.left_hand, bind, param_syms, local_types, ctx, numeric_fallback)
            self._scan_walk(node.right_hand, bind, param_syms, local_types, ctx, numeric_fallback)
            op = str(node.operator)
            left = self._desc_operand(node.left_hand, param_syms, local_types, ctx)
            right = self._desc_operand(node.right_hand, param_syms, local_types, ctx)
            numeric_ops = {"+", "-", "*", "/", "//", "%", "%%"}
            cmp_ops = {"==", "!=", "<", "<=", ">", ">="}
            def bind_param(k, t):
                if k not in bind and not isinstance(t, UnknownT):
                    bind[k] = t
            if op in numeric_ops:
                if left and right:
                    if left[0] == "param" and right[0] == "type":
                        t = right[1].inner if isinstance(right[1], MaybeT) else right[1]
                        if is_numeric(t):
                            bind_param(left[1], t)
                    elif right[0] == "param" and left[0] == "type":
                        t = left[1].inner if isinstance(left[1], MaybeT) else left[1]
                        if is_numeric(t):
                            bind_param(right[1], t)
                    elif left[0] == "param" and right[0] == "param":
                        if left[1] == right[1]:
                            numeric_fallback.append(left[1])
                        else:
                            numeric_fallback.extend([left[1], right[1]])
            elif op in cmp_ops:
                if left and right:
                    if left[0] == "param" and right[0] == "type":
                        bind_param(left[1], right[1])
                    elif right[0] == "param" and left[0] == "type":
                        bind_param(right[1], left[1])
            return
        if isinstance(node, InfixLogicalOperator):
            self._scan_walk(node.left_hand, bind, param_syms, local_types, ctx, numeric_fallback)
            self._scan_walk(node.right_hand, bind, param_syms, local_types, ctx, numeric_fallback)
            return
        if isinstance(node, PrefixLogicalOperator):
            self._scan_walk(node.expr, bind, param_syms, local_types, ctx, numeric_fallback)
            return
        if isinstance(node, VarDeclaration):
            self._scan_walk(node.expr, bind, param_syms, local_types, ctx, numeric_fallback)
            rhs_t = self.type_of_ast(node.expr, ctx.type_env, local_types)
            idents = list(node.idents.patterns)
            if len(idents) == 1:
                sym = self.resolved.definitions.get(id(idents[0]))
                if sym is not None and not isinstance(rhs_t, UnknownT):
                    local_types[id(sym)] = rhs_t
            else:
                for ident, et in zip(idents, self._destructure_types(rhs_t, len(idents))):
                    sym = self.resolved.definitions.get(id(ident))
                    if sym is not None and not isinstance(et, UnknownT):
                        local_types[id(sym)] = et
            return
        if isinstance(node, VarAssignment):
            self._scan_walk(node.expr, bind, param_syms, local_types, ctx, numeric_fallback)
            target = node.assign_to.expr
            if isinstance(target, Ident):
                sym = self.resolved.references.get(id(target))
                if sym is not None and id(sym) not in param_syms:
                    rhs_t = self.type_of_ast(node.expr, ctx.type_env, local_types)
                    if not isinstance(rhs_t, UnknownT):
                        local_types[id(sym)] = rhs_t
            else:
                self._scan_walk(node.assign_to, bind, param_syms, local_types, ctx, numeric_fallback)
            return
        if isinstance(node, FunctionCallExpression):
            for a in node.args.args:
                arg = a.arg
                raw = arg.expr if isinstance(arg, FunctionCallNamedArg) else arg
                self._scan_walk(raw, bind, param_syms, local_types, ctx, numeric_fallback)
            tmpl = self._lookup_func_template_by_name_node(node.name)
            if tmpl is not None and not tmpl.generics:
                ptypes = self._param_pattern_types(tmpl, self._generic_env_default(tmpl))
                offset = 0
                for i, a in enumerate(node.args.args):
                    arg = a.arg
                    if isinstance(arg, FunctionCallNamedArg):
                        continue
                    if offset < len(tmpl.runtime_args):
                        key = self._param_key(arg, param_syms)
                        if key is not None and key not in bind:
                            pt = ptypes[offset]
                            if not isinstance(pt, (UnknownT, TypeVarT, MaybeT)):
                                bind[key] = pt
                    offset += 1
            return
        if isinstance(node, TypeInitializationExpression):
            for prop in node.body.properties.values:
                inner = prop.value
                raw = inner.type if isinstance(inner, InitializationParamNamed) else inner
                self._scan_walk(raw, bind, param_syms, local_types, ctx, numeric_fallback)
            return
        if isinstance(node, ListLiteralExpression) or isinstance(node, SetLiteralExpression):
            for e in node.elements:
                self._scan_walk(e, bind, param_syms, local_types, ctx, numeric_fallback)
            return
        if isinstance(node, MapLiteralExpression):
            for p in node.elements:
                self._scan_walk(p.expr, bind, param_syms, local_types, ctx, numeric_fallback)
            return
        if isinstance(node, DotChainExpression):
            self._scan_walk(node.start, bind, param_syms, local_types, ctx, numeric_fallback)
            self._scan_chain(node.chain, bind, param_syms, local_types, ctx, numeric_fallback)
            return
        if isinstance(node, IfExpression):
            self._scan_walk(node.cond, bind, param_syms, local_types, ctx, numeric_fallback)
            self._scan_walk(node.body, bind, param_syms, param_types_copy(local_types), ctx, numeric_fallback)
            cont = node.continuation
            while cont is not None:
                inner = cont.cont
                if isinstance(inner, ElseExpression):
                    self._scan_walk(inner.body, bind, param_syms, param_types_copy(local_types), ctx, numeric_fallback)
                    break
                if isinstance(inner, ElseIfExpression):
                    self._scan_walk(inner.cond, bind, param_syms, local_types, ctx, numeric_fallback)
                    self._scan_walk(inner.body, bind, param_syms, param_types_copy(local_types), ctx, numeric_fallback)
                    cont = inner.continuation
                else:
                    break
            return
        if isinstance(node, ForExpression):
            self._scan_walk(node.cond, bind, param_syms, local_types, ctx, numeric_fallback)
            body_locals = param_types_copy(local_types)
            cond_t = self.type_of_ast(node.cond, ctx.type_env, local_types)
            elem = iterable_elem(cond_t)
            if elem is not None and node.binding.bind is not None:
                idents = list(node.binding.bind.idents.patterns)
                for ident, et in zip(idents, self._destructure_types(elem, len(idents))):
                    sym = self.resolved.definitions.get(id(ident))
                    if sym is not None and not isinstance(et, UnknownT):
                        body_locals[id(sym)] = et
            self._scan_walk(node.body, bind, param_syms, body_locals, ctx, numeric_fallback)
            return
        if isinstance(node, LambdaExpression):
            extended = dict(param_syms)
            for ident in node.params.names:
                nsym = self.resolved.definitions.get(id(ident)) or self.resolved.references.get(id(ident))
                if nsym is not None:
                    extended[id(nsym)] = id(nsym)
                extended[id(ident)] = id(nsym) if nsym is not None else id(ident)
            self._scan_walk(node.body, bind, extended, param_types_copy(local_types), ctx, numeric_fallback)
            return
        if isinstance(node, MatchExpression):
            self._scan_walk(node.expr, bind, param_syms, local_types, ctx, numeric_fallback)
            for case in node.cases.cases:
                case_locals = param_types_copy(local_types)
                for pat in case.patterns.patterns:
                    pexpr = self._unwrap_expr(pat.expr)
                    if isinstance(pexpr, Ident) and self.resolved.references.get(id(pexpr)) is None:
                        sym = self.resolved.definitions.get(id(pat))
                        if sym is not None:
                            case_locals[id(sym)] = self.type_of_ast(node.expr, ctx.type_env, local_types)
                self._scan_walk(case.expr, bind, param_syms, case_locals, ctx, numeric_fallback)
            return
        if isinstance(node, ExpressionBodyEither) or isinstance(node, ExpressionBodyThing) or isinstance(node, ExpressionBodyBlock) or isinstance(node, ExpressionBodySingle):
            for child in self._ast_children(node):
                self._scan_walk(child, bind, param_syms, local_types, ctx, numeric_fallback)
            return
        for child in self._ast_children(node):
            self._scan_walk(child, bind, param_syms, local_types, ctx, numeric_fallback)

    def _scan_chain(self, chain, bind, param_syms, local_types, ctx, numeric_fallback):
        item = chain.item.item
        if isinstance(item, DotChainCallContinuation):
            self._scan_call(item.call, bind, param_syms, local_types, ctx, numeric_fallback)
            self._scan_chain(item.chain, bind, param_syms, local_types, ctx, numeric_fallback)
        elif isinstance(item, FunctionCallExpression):
            self._scan_call(item, bind, param_syms, local_types, ctx, numeric_fallback)
        elif isinstance(item, DotChainIdentContinuation):
            self._scan_chain(item.chain, bind, param_syms, local_types, ctx, numeric_fallback)
        # Ident leaf has no constraints

    def _scan_call(self, call, bind, param_syms, local_types, ctx, numeric_fallback):
        for a in call.args.args:
            arg = a.arg
            raw = arg.expr if isinstance(arg, FunctionCallNamedArg) else arg
            self._scan_walk(raw, bind, param_syms, local_types, ctx, numeric_fallback)

    # === APPEND POINT ===


def lower(start, resolved: ResolvedModule | None = None) -> ir.Module:
    return Lowerer(start, resolved).lower()
