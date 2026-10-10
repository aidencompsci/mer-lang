from types import GenericAlias
from typing import Annotated

from lark.ast_utils import AsList as al
from lark.ast_utils import Ast as at
from pydantic.dataclasses import dataclass


@dataclass
class Repeater[T](at, al):
    values: list[T]

    @classmethod
    def __class_getitem__(cls, item):
        if not isinstance(item, tuple):
            item = (item,)
        T, *meta = item
        base = GenericAlias(cls, T)
        return Annotated[base, *meta] if meta else base

    def __iter__(self):
        return iter(self.values)
