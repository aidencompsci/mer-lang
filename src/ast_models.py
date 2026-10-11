from lark import Transformer
from lark.ast_utils import AsList as al
from lark.ast_utils import Ast as at
from pydantic.dataclasses import dataclass

from src.ast_primitives import (
    Bool,
    Float,
    Ident,
    Int,
    NonEmptyRepeater,
    Repeater,
    String,
)


@dataclass
class Start(at, al):
    start: list[FunctionDefinition | TypeDefinition]


@dataclass
class Expression(at):
    expr: (
        VarDeclaration
        | Ident
        | Int
        | Float
        | String
        | Bool
        | TypeInitializationExpression
        | ListLiteralExpression
        | EmptyMapOrSetLiteralExpression
        | MapLiteralExpression
        | SetLiteralExpression
    )


@dataclass
class ListLiteralExpression(at, al):
    open = "["
    elements: Repeater[Expression, ","]
    close = "]"


@dataclass
class EmptyMapOrSetLiteralExpression(at):
    open = "{"
    close = "}"


@dataclass
class MapLiteralExpression(at, al):
    open = "{"
    elements: NonEmptyRepeater[TypeInitializationBodyProperty, ","]
    close = "}"


@dataclass
class SetLiteralExpression(at, al):
    open = "{"
    elements: NonEmptyRepeater[Expression, ","]
    close = "}"


@dataclass
class VarDeclaration(at):
    let = "let"
    ident: Ident
    eq = "="
    expr: Expression


# @dataclass
# class VarAssignment(at):
#     # Should be 'assignment expression' (handle dots/fcalls/etc)
#     # ident: Ident
#     eq = "="
#     expr: Expression


@dataclass
class TypeDefinitionBody(at, al):
    open = "{"
    properties: Repeater[FunctionArg, ","]
    close = "}"


@dataclass
class TypeDefinition(at):
    type = "type"
    name: Ident
    body: TypeDefinitionBody


@dataclass
class TypeInitializationBodyProperty(at):
    property: Ident
    colon = ":"
    expr: Expression


@dataclass
class TypeInitializationBody(at, al):
    open = "{"
    properties: Repeater[TypeInitializationBodyProperty, ","]
    close = "}"


@dataclass
class TypeInitializationExpression(at):
    name: Ident
    body: TypeInitializationBody


@dataclass
class TypeAnnotationError(at):
    error: TypeAnnotation


@dataclass
class TypeAnnotationMaybe(at):
    may = "?"
    error: TypeAnnotationError | None = None


@dataclass
class TypeAnnotation(at):
    type: Ident
    maybe: TypeAnnotationMaybe | None = None


@dataclass
class FunctionArg(at):
    name: Ident
    colon = ":"
    type: TypeAnnotation


@dataclass
class FunctionArgs(at, al):  # AsList packs repeated children
    open = "("
    args: Repeater[FunctionArg, ","]
    close = ")"


@dataclass
class ExpressionBody(at, al):
    open = "{"
    exprs: list[Expression]
    close = "}"


@dataclass
class FunctionReturns(at, al):
    returns: Repeater[TypeAnnotation, ","]


@dataclass
class FunctionDefinition(at):
    fn = "fn"
    name: Ident  # CST child order: NAME, args, exprs
    args: FunctionArgs
    returns: FunctionReturns
    body: ExpressionBody


class ToAst(Transformer):
    IDENT = Ident
    FLOAT = Float
    INT = Int
    STRING = String
    BOOL = Bool
