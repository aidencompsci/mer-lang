from dataclasses import dataclass as stddls
from types import GenericAlias
from typing import TYPE_CHECKING, Annotated, Literal, Protocol, runtime_checkable

from lark.ast_utils import AsList as al
from lark.ast_utils import Ast as at
from pydantic.dataclasses import dataclass
from pydantic_core import core_schema

restricted_ident_set = [
    "match",
    "return",
    "if",
    "for",
    "break",
    "continue",
    "not",
    "and",
    "or",
    "as",
    "let",
    "use",
    "fn",
    "true",
    "false",
    "list",
    "set",
    "map",
]

restricted_idents: str = "|".join(restricted_ident_set)
restricted_fcall_set = [
    "as",
    "let",
    "use",
    "fn",
    "true",
    "false",
    "break",
    "continue",
]
restrict_fcall_ident: str = "|".join(restricted_fcall_set)


@runtime_checkable
class Regex(Protocol):
    @staticmethod
    def get_regex() -> str: ...


class EmitsCode:
    """Default so a newly added AST node fails on its first compile,
    never silently emitting nothing."""

    def emit_code(self, ctx: "EmitContext") -> str:  # noqa: ANN101
        raise NotImplementedError(
            f"{type(self).__name__} defines no emit_code"
        )

    def emit_stmt(self, ctx: "EmitContext") -> tuple[list[str], str | None]:
        """Statement-lowering of this node: returns (lines, value_expr).
        Default: the node is a pure expression — no lines, itself as the
        value. Statement-shaped nodes (assignments, if/for, blocks) override
        to return real lines."""
        return [], self.emit_code(ctx)


if TYPE_CHECKING:
    from src.codegen.context import EmitContext


@stddls(init=False, repr=False)
class Ident(str, Regex):
    @staticmethod
    def get_regex() -> str:
        return rf"/(?!(?:{restricted_idents})\b)[a-zA-Z_][a-zA-Z_0-9]*/"

    def emit_code(self, ctx: EmitContext) -> str:
        return ctx.mangled(self)

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        return [], self.emit_code(ctx)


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

    def emit_code(self, ctx: EmitContext) -> str:
        return ctx.mangled(self)

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        return [], self.emit_code(ctx)


@stddls(init=False, repr=False)
class StructInitIdent(str, Regex):
    @staticmethod
    def get_regex() -> str:
        return rf"/(?!(?:{restricted_idents})\b)[a-zA-Z_][a-zA-Z_0-9]*(?=\{{)/"

    @staticmethod
    def get_priority() -> int:
        return 2

    def emit_code(self, ctx: EmitContext) -> str:
        return ctx.mangled(self)

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        return [], self.emit_code(ctx)


@stddls(init=False, repr=False)
class String(str, Regex):
    @staticmethod
    def get_regex() -> str:
        return r"""/"[^"]*"|'[^']*'/"""

    def emit_code(self, ctx: EmitContext) -> str:
        # source strings are mylang-quoted already and the quotes are what
        # Python wants; both quote styles are valid Python
        return str(self)

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        return [], self.emit_code(ctx)


@stddls(init=False, repr=False)
class Int(int, Regex):
    @staticmethod
    def get_regex() -> str:
        return r"/[0-9]+/"

    def emit_code(self, ctx: EmitContext) -> str:
        return str(self)

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        return [], self.emit_code(ctx)


@stddls(init=False, repr=False)
class Float(float, Regex):
    @staticmethod
    def get_regex() -> str:
        return r"/[0-9]+\.[0-9]+/"

    def emit_code(self, ctx: EmitContext) -> str:
        return str(self)

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        return [], self.emit_code(ctx)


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

    def emit_code(self, ctx: EmitContext) -> str:
        return "True" if self.value else "False"

    def emit_stmt(self, ctx: EmitContext) -> tuple[list[str], str | None]:
        return [], self.emit_code(ctx)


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
