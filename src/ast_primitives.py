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


@stddls
class Ident(str, Regex):
    @staticmethod
    def get_regex() -> str:
        return r"/[a-zA-Z_][a-zA-Z_0-9]*/"

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)


@stddls
class Int(int, Regex):
    @staticmethod
    def get_regex() -> str:
        return r"/[0-9]+/"

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)


@stddls
class Float(float, Regex):
    @staticmethod
    def get_regex() -> str:
        return r"/[0-9]+.[0-9]+/"

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)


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
