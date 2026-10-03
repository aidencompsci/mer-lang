import sys
from typing import Literal
from pydantic import TypeAdapter
from pydantic.dataclasses import dataclass
from lark import Lark, ast_utils, Transformer

grammar = r"""
    ?start: function_definition | ok

    function_definition: "fn" NAME "(" args ")" "{" exprs "}"
    args: [NAME ("," NAME)*]
    exprs: [NAME*]
    ok: "ok"

    NAME: /[a-zA-Z_][a-zA-Z_0-9]*/

    %import common.NAME
    %import common.WS
    %ignore WS
"""


@dataclass
class Ok(ast_utils.Ast):
    ok: Literal["ok"] = "ok"  # tag filled by default, not from the tree


@dataclass
class FunctionArgs(ast_utils.Ast, ast_utils.AsList):  # AsList packs repeated children
    args: list[str]


@dataclass
class ExpressionBody(ast_utils.Ast, ast_utils.AsList):
    exprs: list[str]


@dataclass
class FunctionDefinition(ast_utils.Ast):
    name: str  # CST child order: NAME, args, exprs
    args: FunctionArgs
    body: ExpressionBody


class ToAst(Transformer):
    CNAME = str  # Token -> plain str


parser = Lark(
    grammar,
    parser="lalr",
    maybe_placeholders=False,  # [] with no match -> no children, not None
    transformer=ast_utils.create_transformer(sys.modules[__name__], ToAst()),
)

result = parser.parse("fn main(a, b) { foo bar }")
print(result)
# FunctionDefinition(name='main', args=FunctionArgs(args=['a', 'b']), body=ExpressionBody(exprs=['foo', 'bar']))

adapter = TypeAdapter(FunctionDefinition | Ok)
print(adapter.dump_json(result, indent=2))  # JSON bytes
print(adapter.validate_json(adapter.dump_json(result)))  # round-trip
