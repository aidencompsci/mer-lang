from lark.ast_utils import AsList as al
from lark.ast_utils import Ast as at
from pydantic.dataclasses import dataclass


@dataclass
class Repeater(at, al):
    pass
