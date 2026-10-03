from typing import Literal

from lark import Transformer, ast_utils
from pydantic.dataclasses import dataclass


@dataclass
class Start(ast_utils.Ast, ast_utils.AsList):
    start: list[FunctionDefinition | Ok]


@dataclass
class Ok(ast_utils.Ast):
    ok: Literal["ok"] = "ok"  # tag filled by default, not from the tree


@dataclass
class FunctionArgs(ast_utils.Ast, ast_utils.AsList):  # AsList packs repeated children
    args: list[str]


@dataclass
class ExpressionBody(ast_utils.Ast, ast_utils.AsList):
    open = "{"
    exprs: list[str]
    close = "}"


@dataclass
class FunctionDefinition(ast_utils.Ast):
    fn = "fn"
    name: str  # CST child order: NAME, args, exprs
    args: FunctionArgs
    body: ExpressionBody


class ToAst(Transformer):
    NAME = str  # Token -> plain str
