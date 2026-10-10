from lark import Transformer
from lark.ast_utils import AsList as al
from lark.ast_utils import Ast as at
from pydantic.dataclasses import dataclass

from src.ast_primitives import Repeater


@dataclass
class Start(at, al):
    start: list[FunctionDefinition | TypeDefinition]


@dataclass
class TypeDefinition(at):
    type = "type"
    name: str
    open = "{"
    close = "}"


@dataclass
class FunctionArgs(at, al):  # AsList packs repeated children
    open = "("
    args: Repeater[str, ","]
    close = ")"


@dataclass
class ExpressionBody(at, al):
    open = "{"
    exprs: list[str]
    close = "}"


@dataclass
class FunctionDefinition(at):
    fn = "fn"
    name: str  # CST child order: NAME, args, exprs
    args: FunctionArgs
    body: ExpressionBody


class ToAst(Transformer):
    NAME = str  # Token -> plain str
