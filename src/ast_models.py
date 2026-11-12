from typing import Literal

from lark import Transformer
from lark.ast_utils import AsList as al
from lark.ast_utils import Ast as at
from pydantic.dataclasses import dataclass

from src.ast_primitives import (
    Bool,
    FcallIdent,
    Float,
    Ident,
    Int,
    Literals,
    Repeater,
    String,
    StructInitIdent,
)


@dataclass
class Start(at, al):
    start: list[
        FunctionDefinition | TypeDefinition | TypeDefinitionTag | TypeDefinitionAlias
    ]


@dataclass
class Primitives(at):
    expr: Int | Float | String | Bool


@dataclass
class Expression(at):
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
        | MatchExpression
        | ParenExpression
    )


@dataclass
class ParenExpression(at):
    open = "("
    expr: Expression
    close = ")"


@dataclass
class WrappedExpression(at):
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


@dataclass
class DotChainExpression(at):
    start: WrappedExpression
    chain: DotChain


@dataclass
class DotChain(at):
    dot: Literals[".,?", ","]
    item: DotChainItem


@dataclass
class DotChainItem(at):
    item: (
        Ident
        | FunctionCallExpression
        | DotChainIdentContinuation
        | DotChainCallContinuation
    )


@dataclass
class DotChainIdentContinuation(at):
    ident: Ident
    chain: DotChain


@dataclass
class DotChainCallContinuation(at):
    call: FunctionCallExpression
    chain: DotChain


@dataclass
class FunctionCallNamedArg(at):
    arg_name: Ident
    colon = ":"
    expr: Expression


@dataclass
class FunctionCallArg(at):
    arg: FunctionCallNamedArg | Expression


@dataclass
class FunctionCallArgs(at, al):
    args: Repeater[FunctionCallArg, ","]


@dataclass
class FunctionCallExpression(at):
    name: FcallIdent
    open = "("
    args: FunctionCallArgs
    close = ")"


@dataclass
class ListLiteralExpression(at, al):
    start = "list"
    open = "["
    elements: Repeater[Expression, ","]
    close = "]"


@dataclass
class MapLiteralExpression(at, al):
    start = "map"
    open = "{"
    elements: Repeater[TypeInitializationBodyProperty, ","]
    close = "}"


@dataclass
class SetLiteralExpression(at, al):
    start = "set"
    open = "{"
    elements: Repeater[Expression, ","]
    close = "}"


@dataclass
class DestructuringPattern(at, al):
    patterns: Repeater[Ident, ","]


@dataclass
class VarDeclaration(at):
    let = "let"
    idents: DestructuringPattern
    eq: Literals["=", ","]
    expr: Expression


@dataclass
class AssignableExpression(at):
    expr: Ident | AssignableDotted


@dataclass
class AssignableDotted(at):
    start: WrappedExpression
    chain: AssignableChain


@dataclass
class AssignableChain(at):
    dot: Literals[".", ","]
    item: AssignableChainItem


@dataclass
class AssignableChainItem(at):
    item: Ident | AssignableIdentContinuation | AssignableCallContinuation


@dataclass
class AssignableIdentContinuation(at):
    ident: Ident
    chain: AssignableChain


@dataclass
class AssignableCallContinuation(at):
    call: FunctionCallExpression
    chain: AssignableChain


@dataclass
class VarAssignment(at):
    # Should be 'assignment expression' (handle dots/fcalls/etc)
    assign_to: AssignableExpression
    assign_operator: Literals["=,+=,-=,*=,/=,//=,%=,%%=,and=,or=", ","]
    expr: Expression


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
class GenericsRepeater(at, al):
    open = "["
    generics: Repeater[Ident, ","]
    close = "]"


@dataclass
class GenericsDefinition(at):
    generics: GenericsRepeater | None = None


@dataclass
class TypeDefinitionBody(at, al):
    open = "{"
    properties: Repeater[FunctionArg, ","]
    close = "}"


@dataclass
class TypeDefinition(at):
    type = "type"
    name: Ident
    generics: GenericsDefinition
    body: TypeDefinitionBody


@dataclass
class InitializationParamNamed(at):
    value: Ident
    colon = ":"
    type: Expression


# @dataclass
# class DefaultSpread(at):
#     spread: Literals["..", ","]


@dataclass
class InitializationParamNamedOrExpr(at):
    value: Expression | InitializationParamNamed


@dataclass
class InitializationParamList(at, al):
    values: Repeater[InitializationParamNamedOrExpr, ","]


@dataclass
class TypeAnnotationParamNamed(at):
    value: Ident
    colon = ":"
    type: TypeAnnotation


@dataclass
class TypeAnnotationTypeOrNamed(at):
    value: TypeAnnotation | TypeAnnotationParamNamed


@dataclass
class TagBodyVariantBody(at, al):
    open = "{"
    properties: Repeater[TypeAnnotationTypeOrNamed, ","]
    close = "}"


@dataclass
class TagBodyVariant(at):
    ident: Ident
    tag_body: TagBodyVariantBody | None = None


@dataclass
class TypeDefinitionTagBody(at, al):
    open = "{"
    properties: Repeater[TagBodyVariant, ","]
    close = "}"


@dataclass
class TypeDefinitionTag(at):
    type = "type"
    name: Ident
    generics: GenericsDefinition
    tag = "tag"
    body: TypeDefinitionTagBody


@dataclass
class TypeDefinitionAlias(at):
    type = "type"
    name: Ident
    generics: GenericsDefinition
    aliasing_type: TypeAnnotation


@dataclass
class TypeInitializationBodyProperty(at):
    property: Ident
    colon = ":"
    expr: Expression


@dataclass
class TypeInitializationBody(at):
    open = "{"
    properties: InitializationParamList
    close = "}"


@dataclass
class TypeInitializationExpression(at):
    name: StructInitIdent
    body: TypeInitializationBody


@dataclass
class TypeAnnotationError(at):
    error: TypeAnnotation


@dataclass
class TypeAnnotationMaybe(at):
    may: TypeAnnotationMaybeExpr | None = None


@dataclass
class TypeAnnotationMaybeExpr(at):
    may: Literals["?", ","]
    error: TypeAnnotationError | None = None


@dataclass
class ListTypeAnnotation(at):
    start = "list"
    open = "["
    list_type: TypeAnnotation
    close = "]"


@dataclass
class SetTypeAnnotation(at):
    start = "set"
    open = "{"
    set_type: TypeAnnotation
    close = "}"


@dataclass
class MapTypeAnnotation(at):
    start = "map"
    open = "{"
    key_type: RawTypeAnnotation
    colon = ":"
    value_type: TypeAnnotation
    close = "}"


@dataclass
class FunctionTypeAnnotationArgs(at, al):
    types: Repeater[TypeAnnotation, ","]


@dataclass
class FunctionTypeAnnotation(at):
    fn = "fn"
    open = "("
    types: FunctionTypeAnnotationArgs
    close = ")"
    returns: FunctionReturns


@dataclass
class TypeTypeAnnotationPropField(at):
    field: Ident
    colon = ":"
    type: TypeAnnotation


@dataclass
class TypeTypeAnnotationPropFunc(at):
    fn = "fn"
    name: FcallIdent
    open = "("
    types: FunctionTypeAnnotationArgs
    close = ")"
    returns: FunctionReturns


@dataclass
class TypeTypeAnnotationProp(at):
    prop: TypeTypeAnnotationPropField | TypeTypeAnnotationPropFunc


@dataclass
class TypeTypeAnnotation(at, al):
    type = "type"
    open = "{"
    props: Repeater[TypeTypeAnnotationProp, ","]
    close = "}"


@dataclass
class TypeTagAnnotation(at):
    type = "type"
    tag = "tag"
    props: TypeDefinitionTagBody


@dataclass
class RawTypeAnnotation(at):
    type: Ident


@dataclass
class TupleTypeAnnotation(at, al):
    open = "("
    types: Repeater[TypeAnnotation, ","]
    close = ")"


@dataclass
class TypeAnnotation(at):
    annot: (
        RawTypeAnnotation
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


@dataclass
class FunctionArgDefault(at):
    equals: Literals["=", ","]
    expr: Expression


@dataclass
class FunctionArg(at):
    name: Ident
    colon = ":"
    type: TypeAnnotation
    default_value: FunctionArgDefault | None = None


@dataclass
class FunctionArgs(at, al):
    open = "("
    args: Repeater[FunctionArg, ","]
    close = ")"


@dataclass
class ExpressionBodyBlock(at, al):
    open = "{"
    exprs: list[Expression]
    close = "}"


@dataclass
class ExpressionBodySingle(at):
    colon = ":"
    exprs: Expression


@dataclass
class ExpressionBodyEither(at):
    body: ExpressionBodySingle | ExpressionBodyBlock


@dataclass
class ExpressionBodyThing(at):
    body: Expression


@dataclass
class FunctionReturns(at):
    type: TypeAnnotation | None = None


@dataclass
class FunctionDefinition(at):
    fn = "fn"
    name: Ident
    generics: GenericsDefinition
    args: FunctionArgs
    returns: FunctionReturns
    body: ExpressionBodyEither


@dataclass
class MatchExpression(at):
    match = "match"
    expr: Expression
    open = "{"
    cases: MatchExpressionCases
    close = "}"


@dataclass
class MatchExpressionCases(at, al):
    cases: list[MatchExpressionCase]


@dataclass
class MatchExpressionCasePatternType(at):
    expr: Ident | Primitives


@dataclass
class MatchExpressionCasePattern(at, al):
    patterns: Repeater[MatchExpressionCasePatternType, ","]


@dataclass
class MatchExpressionCase(at):
    case = "case"
    patterns: MatchExpressionCasePattern
    expr: Expression


@dataclass
class ForExpression(at):
    for_ = "for"
    cond: Expression
    binding: ForBinding
    body: Expression


@dataclass
class ForBindingExpression(at):
    let = "let"
    idents: DestructuringPattern


@dataclass
class ForBinding(at):
    bind: ForBindingExpression | None = None


@dataclass
class IfExpression(at):
    if_ = "if"
    cond: Expression
    body: ExpressionBodyThing
    continuation: IfContinuation | None = None


@dataclass
class IfContinuation(at):
    cont: ElseIfExpression | ElseExpression


@dataclass
class ElseIfExpression(at):
    elif_ = "elif"
    cond: Expression
    body: ExpressionBodyThing
    continuation: IfContinuation | None = None


@dataclass
class ElseExpression(at):
    else_ = "else"
    body: ExpressionBodyThing


@dataclass
class InfixOperatorExpression(at):
    # should have an 'ident expression'
    # same for variable assignment, a.b.c() + 10 + a, but disallow arbitrary expressions? or do I allow?
    left_hand: Expression
    operator: Literals["+,-,*,/,//,%,%%,==,!=,<,<=,>,>=", ","]
    right_hand: Expression


@dataclass
class InfixLogicalOperator(at):
    left_hand: Expression
    operator: Literals["and,or", ","]
    right_hand: Expression


@dataclass
class PrefixLogicalOperator(at):
    prefix: Literals["not", ","]
    expr: Expression


# Assignment Operators: = += -= and= or= etc


class ToAst(Transformer):
    IDENT = Ident
    FCALLIDENT = FcallIdent
    STRUCTINITIDENT = StructInitIdent
    FLOAT = Float
    INT = Int
    STRING = String
    BOOL = Bool
