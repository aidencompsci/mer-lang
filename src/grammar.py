from typing import cast

from lark import Lark, ast_utils

import ast_models
from ast_models import Start

grammar = r"""
    start: function_definition | ok

    function_definition: "fn" NAME "(" function_args ")" "{" expression_body "}"
    function_args: [NAME ("," NAME)*]
    expression_body: [NAME*]
    ok: "ok"

    NAME: /[a-zA-Z_][a-zA-Z_0-9]*/

    %import common.NAME
    %import common.WS
    %ignore WS
"""


parser = Lark(
    grammar,
    parser="lalr",
    maybe_placeholders=False,  # [] with no match -> no children, not None
    transformer=ast_utils.create_transformer(ast_models, ast_models.ToAst()),
)


def parse(text: str) -> Start:
    return cast(Start, parser.parse(text))


result = parse("fn main(a, b) { foo bar }")
print(f"{result=}")
