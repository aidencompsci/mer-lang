from dataclasses import dataclass as stddls
from types import GenericAlias
from typing import Annotated, Literal, Protocol, runtime_checkable

from lark.ast_utils import AsList as al
from lark.ast_utils import Ast as at
from pydantic.dataclasses import dataclass
from pydantic_core import core_schema

restricted_ident_set = [
    "match",
    "return",
    "if",
    "for",
    "not",
    "and",
    "or",
    "let",
    "true",
    "false",
    "list",
    "set",
    "map",
]

restricted_idents: str = "|".join(restricted_ident_set)
restricted_fcall_set = [
    "let",
    "true",
    "false",
]
restrict_fcall_ident: str = "|".join(restricted_fcall_set)


@runtime_checkable
class Regex(Protocol):
    @staticmethod
    def get_regex() -> str: ...


@stddls(init=False, repr=False)
class Ident(str, Regex):
    @staticmethod
    def get_regex() -> str:
        return rf"/(?!(?:{restricted_idents})\b)[a-zA-Z_][a-zA-Z_0-9]*/"


@stddls(init=False, repr=False)
class FcallIdent(str, Regex):
    @staticmethod
    def get_regex() -> str:
        return rf"/(?!(?:{restrict_fcall_ident})\b)[a-zA-Z_][a-zA-Z_0-9]*(?=\()/"

    @staticmethod
    def get_priority() -> int:
        # must win the equal-length tie against plain IDENT on "foo(":
        # lark breaks lexer ties by terminal priority
        return 2


@stddls(init=False, repr=False)
class StructInitIdent(str, Regex):
    @staticmethod
    def get_regex() -> str:
        return rf"/(?!(?:{restricted_idents})\b)[a-zA-Z_][a-zA-Z_0-9]*(?=\{{)/"

    @staticmethod
    def get_priority() -> int:
        return 2


@stddls(init=False, repr=False)
class String(str, Regex):
    @staticmethod
    def get_regex() -> str:
        return r"""/"[^"]*"|'[^']*'/"""


@stddls(init=False, repr=False)
class Int(int, Regex):
    @staticmethod
    def get_regex() -> str:
        return r"/[0-9]+/"


@stddls(init=False, repr=False)
class Float(float, Regex):
    @staticmethod
    def get_regex() -> str:
        return r"/[0-9]+\.[0-9]+/"


@stddls(init=False, repr=False)
class Bool(Regex):
    value: bool

    def __init__(self, value: bool | str):
        self.value = value if isinstance(value, bool) else str(value) == "true"

    @staticmethod
    def get_regex() -> str:
        return r"/true|false/"

    def __repr__(self) -> str:
        return repr(self.value)


@dataclass
class Repeater[T](at, al):
    values: list[T]

    @classmethod
    def __get_pydantic_core_schema__(cls, source, handler):
        def coerce_list(value, next_validator):
            return (
                cls(values=value) if isinstance(value, list) else next_validator(value)
            )

        return core_schema.no_info_wrap_validator_function(coerce_list, handler(source))

    @classmethod
    def __class_getitem__(cls, item):
        if not isinstance(item, tuple):
            item = (item,)
        T, *meta = item
        base = GenericAlias(cls, T)
        return Annotated[base, *meta] if meta else base

    def __iter__(self):
        return iter(self.values)


@dataclass
class OneOrMoreOf[T](at, al):
    values: list[T]

    @classmethod
    def __get_pydantic_core_schema__(cls, source, handler):
        def coerce_list(value, next_validator):
            return (
                cls(values=value) if isinstance(value, list) else next_validator(value)
            )

        return core_schema.no_info_wrap_validator_function(coerce_list, handler(source))

    @classmethod
    def __class_getitem__(cls, item):
        if not isinstance(item, tuple):
            item = (item,)
        T, *meta = item
        base = GenericAlias(cls, T)
        return Annotated[base, *meta] if meta else base

    def __iter__(self):
        return iter(self.values)


@dataclass
class NonEmptyRepeater[T](at, al):
    values: list[T]

    @classmethod
    def __get_pydantic_core_schema__(cls, source, handler):
        def coerce_list(value, next_validator):
            return (
                cls(values=value) if isinstance(value, list) else next_validator(value)
            )

        return core_schema.no_info_wrap_validator_function(coerce_list, handler(source))

    @classmethod
    def __class_getitem__(cls, item):
        if not isinstance(item, tuple):
            item = (item,)
        T, *meta = item
        base = GenericAlias(cls, T)
        return Annotated[base, *meta] if meta else base

    def __iter__(self):
        return iter(self.values)


class Literals:
    """Alias for a set of literal symbols: Separator["+,-,/", ","] or Separator["+", "-", "/"]

    Evaluates to Literal[...], which grammar generation turns into a named terminal
    (named after the field) with one choice per symbol, e.g. OPERATOR: "+" | "-" | "/"
    """

    def __class_getitem__(cls, item):
        if not isinstance(item, tuple):
            item = (item,)
        if len(item) == 2 and isinstance(item[0], str) and isinstance(item[1], str):
            # joined-string form: Separator["+,-,/", ","]
            choices = tuple(item[0].split(item[1]))
        else:
            # one-symbol-per-arg form: Separator["+", "-", "/"]
            choices = tuple(item)
        return Literal[choices]
