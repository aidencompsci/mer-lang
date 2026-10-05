from dataclasses import dataclass, is_dataclass
from types import GenericAlias
from typing import Any, cast

from lark import Lark, ast_utils

from py_ast_reflection import PyFieldDefinition, get_class_fields, print_fields
from src import ast_models
from src.ast_models import (
    FunctionDefinition,
    Start,
)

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


def _snake_from_char(index: int, char: str) -> str:
    if not char.isupper():
        return char
    if index == 0:
        return char.lower()
    return f"_{char.lower()}"


def _snake_case_from_camel(camel_case: str) -> str:
    final = "".join(_snake_from_char(i, c) for i, c in enumerate(camel_case))
    return final


def _name_from_type(cls: type) -> str:
    return cls.__name__


type dt = dict[str, str]  # noqa: PYI042


def _for_list(defs: dt, inside: Any):
    return f"[{inside}*]"


def _for_generic_alias(defs: dt, a: GenericAlias) -> str | None:
    if a.__origin__ != list:
        raise Exception("can only handle list origin for now")  # noqa: TRY002
        return None
    first_arg = a.__args__[0]
    return _for_list(defs, first_arg)


def _for_any(defs: dt, a: Any) -> str | None:
    if is_dataclass(a):
        return _for_class(defs, cast(type, a))
    elif isinstance(a, GenericAlias):
        return _for_generic_alias(defs, a)
    elif isinstance(a, list):
        return _for_list(defs, a)
    else:
        print("failed:", type(a), a)
        return None


def _for_field(defs: dt, field: PyFieldDefinition) -> str:
    if field.is_static:
        return f'"{field.default_value}"'
    # handle this with a specific type, not just str
    if field.type == str:
        return field.name.upper()
    other = _for_any(defs, field.type) or "other"
    return other


def _for_class(defs: dt, cls: type):
    fields = get_class_fields(cls)
    name = _snake_case_from_camel(_name_from_type(cls))
    print(name)
    for i in fields:
        thing = _for_field(defs, i)
        print(i.name, thing)


def _get_grammar():
    definitions = dict[str, str]()
    _for_class(definitions, FunctionDefinition)
    # define start
    # define all others
    # add the whitespace/ignore stuff


@dataclass
class Grammar:
    _parser: Lark

    def parse(self, text: str) -> Start:
        return cast(Start, self._parser.parse(text))


def get_grammer() -> Grammar:
    _get_grammar()
    parser = Lark(
        grammar,
        parser="lalr",
        maybe_placeholders=False,  # [] with no match -> no children, not None
        transformer=ast_utils.create_transformer(ast_models, ast_models.ToAst()),
    )
    return Grammar(parser)
