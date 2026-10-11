from dataclasses import dataclass as stddls
from types import GenericAlias
from typing import Annotated, Protocol, runtime_checkable

from lark.ast_utils import AsList as al
from lark.ast_utils import Ast as at
from pydantic.dataclasses import dataclass
from pydantic_core import core_schema


@runtime_checkable
class Regex(Protocol):
    @staticmethod
    def get_regex() -> str: ...


@stddls(init=False, repr=False)
class Ident(str, Regex):
    @staticmethod
    def get_regex() -> str:
        return r"/(?!(?:true|false|list|set|map)\b)[a-zA-Z_][a-zA-Z_0-9]*/"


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
