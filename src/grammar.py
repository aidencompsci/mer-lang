import inspect
import re

from annotationlib import ForwardRef
from dataclasses import dataclass, is_dataclass
from functools import cache
from types import GenericAlias, NoneType
from typing import Any, Literal, TypeIs, Union, cast, get_args, get_origin

from lark import Lark, Transformer, ast_utils
from lark.ast_utils import Ast
from lark.ast_utils import camel_to_snake
from typing_extensions import _AnnotatedAlias

from src import ast_models
from src.ast_models import (
    Start,
)
from src.ast_primitives import Ident, NonEmptyRepeater, OneOrMoreOf, Regex, Repeater
from src.positions import PositionMap, PositionRecorder
from src.py_ast_reflection import PyFieldDefinition, get_class_fields

constants = r"""
    NAME: /[a-zA-Z_][a-zA-Z_0-9]*/
    COMMENT: /#[^\n]*/
    %import common.NAME
    %import common.WS
    %ignore WS
    %ignore COMMENT
"""


def _get_module(name: str):
    src_module = __import__(name)
    module_name = name.split(".")[-1]
    module = getattr(src_module, module_name)
    return module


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


def _get_args_from_union(union: Union) -> list[type]:
    return list(union.__args__)


@dataclass
class dt:
    names: dict[str, str]
    types_done: dict[type, str]
    # interned terminal name for every distinct symbol used in a Literals[...]
    # field, by symbol text (see _intern_symbol); used to guard cross-terminal
    # prefix collisions
    symbol_terminals: dict[str, str]
    # every static string-literal field ("x = ".""), by symbol text; checked
    # against symbol_terminals after the walk (see _check_static_literals)
    static_literals: dict[str, str]

    def __getitem__(self, key: str, default: str | None = None) -> str | None:
        return self.names.get(key, default)

    def __setitem__(self, key: str, value: str):
        self.names[key] = value


def _for_list(defs: dt, inside: Any):
    inside_string = _for_any(defs, inside)
    return f"[{inside_string}*]"


def _for_generic_alias(defs: dt, a: GenericAlias) -> str:
    if a.__origin__ == OneOrMoreOf:
        return f"{_for_any(defs, a.__args__[0])}+"
    if a.__origin__ != list:
        raise Exception("can only handle list origin for now")  # noqa: TRY002
        return None
    first_arg = a.__args__[0]
    return _for_list(defs, first_arg)


def _for_typing_union(defs: dt, uni: Union) -> str:
    args = _get_args_from_union(uni)

    non_none_args = list(filter(lambda x: x != NoneType, args))
    maybe_string = "?" if NoneType in args else ""

    things = f"({'|'.join(_for_any(defs, arg) for arg in non_none_args)}){maybe_string}"
    return things
    # return ""


def _for_forward_ref(defs: dt, ref: ForwardRef) -> str:
    ref_module_string = ref.__owner__.__module__
    ref_module = _get_module(ref_module_string)
    evaluated_ref = ref.evaluate(globals=ref.__globals__, locals=ref_module.__dict__)
    return _for_any(defs, evaluated_ref)


def _get_repeater_info[T](
    a: Repeater[type[T]] | NonEmptyRepeater[type[T]],
) -> tuple[Repeater | NonEmptyRepeater, type[T], str]:
    args = get_args(a)
    origin = get_args(args[0])[0]
    separator = args[1]
    repeater_type = args[0].__origin__
    return repeater_type, origin, separator


def _isinstance_repeater[T, R](a: Any) -> TypeIs[Repeater[T] | NonEmptyRepeater[T]]:
    if not isinstance(a, _AnnotatedAlias):
        return False
    args = get_args(a)
    if len(args) != 2:
        return False
    if not (origin_args := get_args(args[0])) or not (origin := origin_args[0]):  # noqa: SIM103
        return False
    # TODO check origin against repeater and non empty repeater

    return True


def _for_repeater[T](defs: dt, r: Repeater[type[T]] | NonEmptyRepeater[type[T]]) -> str:
    repeater_type, origin, separator = _get_repeater_info(r)
    origin_string = _for_any(defs, origin)
    # with newlines ignored by the lexer, comma-separated lists can freely
    # span lines
    inner_repeater = (
        f'{origin_string} ("{separator}" {origin_string})* ("{separator}")?'
    )
    if repeater_type == Repeater:
        return f"[{inner_repeater}]"
    elif repeater_type == NonEmptyRepeater:
        return inner_repeater

    raise Exception("Only two types of repeaters valid")


def _for_regex(defs: dt, r: Regex) -> str:
    name = r.__name__.upper()
    if name in defs.symbol_terminals.values():
        raise Exception(f"regex terminal {name} collides with an interned symbol terminal")
    get_priority = getattr(r, "get_priority", None)
    priority = get_priority() if get_priority else 0
    # the priority suffix only belongs on the terminal's own definition
    # ("FCALLIDENT.2: ..."); references use the bare name, and the suffix is
    # stripped from the token type, so transformer callbacks stay "FCALLIDENT"
    defs[f"{name}.{priority}" if priority else name] = r.get_regex()
    return name


def _for_any(defs: dt, a: Any) -> str:
    if (done := defs.types_done.get(a, None)) is not None:
        return done
    else:
        match = _for_any_inner(defs, a)
        defs.types_done[a] = match
        return match


def _for_any_inner(defs: dt, a: Any) -> str:
    if isinstance(a, Regex):
        return _for_regex(defs, a)
    elif is_dataclass(a):
        return _for_class(defs, cast(type, a))
    elif isinstance(a, GenericAlias):
        return _for_generic_alias(defs, a)
    elif isinstance(a, Union):
        return _for_typing_union(defs, a)
    elif isinstance(a, ForwardRef):
        return _for_forward_ref(defs, a)
    elif _isinstance_repeater(a):
        return _for_repeater(defs, a)
    elif a == Ident:
        return "IDENT"
    else:
        raise Exception(f"failed: {type(a)}, {a}")


# how each non-alphanumeric symbol character is spelled inside a terminal name,
# e.g. "=" -> "EQ", "." -> "DOT"
_SYMBOL_CHAR_NAMES = {
    ".": "DOT",
    "?": "QMARK",
    "=": "EQ",
    "+": "PLUS",
    "-": "MINUS",
    "*": "STAR",
    "/": "SLASH",
    "%": "PCT",
    "!": "EXCL",
    "<": "LT",
    ">": "GT",
}


def _symbol_terminal_name(symbol: str) -> str:
    parts = []
    for char in symbol:
        if char.isalnum():
            parts.append(char.upper())
        elif char in _SYMBOL_CHAR_NAMES:
            parts.append(_SYMBOL_CHAR_NAMES[char])
        else:
            raise Exception(f"no terminal-name mapping for {char!r} in symbol {symbol!r}; add it to _SYMBOL_CHAR_NAMES")
    return "".join(parts)


def _intern_symbol(defs: dt, symbol: str) -> str:
    # Every rule that uses a symbol must reference the same terminal: lark
    # retypes a terminal's token into any anonymous literal that exactly
    # matches it (its "unless" machinery), and is first-match-wins across
    # terminals, so two terminals for one symbol can never coexist.
    if (name := defs.symbol_terminals.get(symbol)) is not None:
        return name
    name = _symbol_terminal_name(symbol)
    if name in defs.names or name in defs.symbol_terminals.values():
        raise Exception(f"terminal name {name} for symbol {symbol!r} collides with an existing rule")
    defs.symbol_terminals[symbol] = name
    defs[name] = f'"{symbol}"'
    return name


def _for_field(defs: dt, field: PyFieldDefinition) -> str:
    if field.is_static and isinstance(field.default_value, str):
        defs.static_literals.setdefault(field.default_value, field.name)
        return f'"{field.default_value}"'
    elif get_origin(field.type) is Literal:
        # e.g. operator: Separator["+,-,/,*", ","] -> (PLUS | MINUS | STAR | SLASH)
        # inline in the rule, where each name is the one terminal for that
        # symbol across the whole grammar (see _intern_symbol). Named
        # terminals keep the token in the tree so it survives into the
        # dataclass, unlike the anonymous inline literals above
        choices = list(get_args(field.type))
        terminals = [_intern_symbol(defs, choice) for choice in choices]
        if len(terminals) == 1:
            return terminals[0]
        return f"({' | '.join(terminals)})"
    elif field.type == str:
        return field.name.upper()
    other = _for_any(defs, field.type)
    return other


def _escape_for_regex_terminal(s: str) -> str:
    # escape for embedding inside a lark /.../ terminal pattern: regex
    # metacharacters, and / (which would otherwise end the terminal literal)
    return re.sub(r"([\\^$.|?*+()\[\]{}/])", r"\\\1", s)


def _colliding_continuations(symbol: str, symbols: list[str]) -> set[str]:
    # every way another symbol's terminal continues past `symbol`, e.g. for
    # "/" against "//=", the continuation is "="
    return {
        other[len(symbol):]
        for other in symbols
        if other != symbol and other.startswith(symbol)
    }


def _check_static_literals(defs: dt) -> None:
    """A bare `x = "."` static literal cannot coexist with the interned
    terminal for the same symbol: lark retypes the terminal's token into the
    anonymous literal whenever both are lexable in one parser state (its
    "unless" machinery), silently handing the token to the wrong rule. This
    is what broke dot chains when "?" was added as an alternative to ".":
    "." lexed into assignable_chain's anonymous literal and the dot-chain
    rule never saw its own token."""
    for symbol, field_name in defs.static_literals.items():
        if symbol in defs.symbol_terminals:
            raise Exception(
                f'static literal {field_name} = "{symbol}" also appears in a '
                f'Literals[...] field; annotate it as {field_name}: '
                f'Literals["{symbol}", ","] so the symbol has one shared terminal'
            )


def _guard_prefix_collisions(defs: dt) -> None:
    """Lark's lexer is first-match-wins across terminals (sorted by max_width),
    not longest-match: a terminal that happens to sort ahead can steal a shorter
    token that a longer symbol's terminal should have matched, e.g. EQ ("=")
    lexing the first "=" of "==". Give any symbol that is a proper prefix of
    another symbol a negative lookahead for the longer symbols' continuations,
    so only non-colliding input can match it."""
    symbols = list(defs.symbol_terminals)
    for symbol, name in defs.symbol_terminals.items():
        if not (continuations := _colliding_continuations(symbol, symbols)):
            continue
        lookahead = "|".join(_escape_for_regex_terminal(c) for c in sorted(continuations))
        defs.names[name] = f"/{_escape_for_regex_terminal(symbol)}(?!{lookahead})/"


def _is_repeated_field(field: PyFieldDefinition) -> bool:
    t = field.type
    if isinstance(t, GenericAlias) and t.__origin__ in (list, OneOrMoreOf):
        return True
    return _isinstance_repeater(t)


def _validate_repeated_class(cls: type, fields: list[PyFieldDefinition]):
    inherits_as_list = issubclass(cls, ast_utils.AsList)
    fields_have_repeater = any(_is_repeated_field(field) for field in fields)
    if fields_have_repeater and not inherits_as_list:
        raise Exception(
            f"{cls} does not inherit `AsList` but uses a repeater/list as a field"
        )
    if inherits_as_list and not fields_have_repeater:
        raise Exception(f"{cls} inherits `AsList` but does not use a repeater/list")


def _for_class(defs: dt, cls: type):
    fields = get_class_fields(cls)
    _validate_repeated_class(cls, fields)
    name = _snake_case_from_camel(_name_from_type(cls))
    # reserve the rule name before expanding fields so recursive types
    # (e.g. Expression -> Assignment -> Expression) resolve to it instead of recursing forever
    defs.types_done[cls] = name
    field_strings = " ".join(_for_field(defs, i) for i in fields)
    # thing = f"{name}: {field_strings}"
    # print(thing)
    defs[name] = field_strings
    return name


def _get_grammar():
    definitions = dt({}, {}, {}, {})
    _for_class(definitions, Start)
    # for k, v in definitions.items():
    #     print(f"{k}: {v}")
    # define start
    # define all others
    # add the whitespace/ignore stuff
    _check_static_literals(definitions)
    _guard_prefix_collisions(definitions)
    def_strings = "\n".join(f"{k}: {v}" for k, v in definitions.names.items())
    final_grammar = f"{def_strings}\n\n{constants}"
    return final_grammar


@dataclass
class Grammar:
    _parser: Lark
    _transformer: Transformer
    _string: str

    def parse(self, text: str) -> Start:
        tree = self._parser.parse(text)
        return cast(Start, self._transformer.transform(tree))

    def parse_with_positions(self, text: str) -> tuple[Start, PositionMap]:
        """Parse and correlate: same nodes as `parse` (the recording
        transformer wraps the same ToAst callbacks; construction is
        untouched), plus a PositionMap for every constructed node."""
        tree = self._parser.parse(text)
        transformer = ast_utils.create_transformer(
            ast_models, ast_models.ToAst()
        )
        recorder = PositionRecorder()
        _wrap_recorder(recorder, transformer)
        module = cast(Start, transformer.transform(tree))
        return module, PositionMap(recorder.spans)


def _wrap_recorder(recorder: PositionRecorder, transformer: Transformer) -> None:
    """Re-wrap every callback create_transformer installed (dev-notes/plans/lsp.md
    L-1): one rule callback per Ast subclass of ast_models (camel_to_snake
    name; `at` classes inline-unpacked, `al` classes list-fed) plus the
    terminal callbacks from ToAst's class attributes (IDENT, INT, ...).
    Mirrors create_transformer's own getmembers walk so a newly added AST
    node records spans for free."""
    from lark.ast_utils import AsList

    for name, obj in inspect.getmembers(ast_models, lambda o: inspect.isclass(o)):
        if name.startswith("_") or not issubclass(obj, Ast):
            continue
        cb_name = camel_to_snake(name)
        cb = getattr(transformer, cb_name, None)
        if cb is None or not callable(cb):
            continue
        setattr(transformer, cb_name, recorder.wrap_rule(cb, inline=not issubclass(obj, AsList)))
    for ttype in ("IDENT", "FCALLIDENT", "STRUCTINITIDENT", "INT", "FLOAT", "STRING", "BOOL"):
        cb = getattr(transformer, ttype, None)
        if cb is None or not callable(cb):
            continue
        setattr(transformer, ttype, recorder.wrap_terminal(cb))


@cache
def get_grammer() -> Grammar:
    grammar_string = _get_grammar()
    parser = Lark(
        grammar_string,
        parser="lalr",
        maybe_placeholders=False,  # [] with no match -> no children, not None
    )
    transformer = ast_utils.create_transformer(ast_models, ast_models.ToAst())
    return Grammar(parser, transformer, grammar_string)
