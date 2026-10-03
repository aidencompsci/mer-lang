from dataclasses import dataclass
from typing import cast

from lark import Lark, ast_utils

from src import ast_models
from src.ast_models import Start

grammar = r"""
    start: [(function_definition | type_definition)*]

    function_definition: "fn" NAME "(" function_args ")" "{" expression_body "}"
    function_args: [NAME ("," NAME)*]
    expression_body: [NAME*]
    type_definition: "type" NAME "{" "}"


    NAME: /[a-zA-Z_][a-zA-Z_0-9]*/
    %import common.NAME
    %import common.WS
    %ignore WS
"""


@dataclass
class Grammar:
    _parser: Lark

    def parse(self, text: str) -> Start:
        return cast(Start, self._parser.parse(text))


def get_grammer() -> Grammar:
    parser = Lark(
        grammar,
        parser="lalr",
        maybe_placeholders=False,  # [] with no match -> no children, not None
        transformer=ast_utils.create_transformer(ast_models, ast_models.ToAst()),
    )
    return Grammar(parser)
