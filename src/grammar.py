import re

from annotationlib import ForwardRef
from dataclasses import dataclass, is_dataclass
from functools import cache
from types import GenericAlias, NoneType
from typing import Any, Literal, TypeIs, Union, cast, get_args, get_origin

from lark import Lark, Transformer, ast_utils
from typing_extensions import _AnnotatedAlias

from src import ast_models
from src.ast_models import (
    Start,
)
from src.ast_primitives import Ident, NonEmptyRepeater, OneOrMoreOf, Regex, Repeater
from src.py_ast_reflection import PyFieldDefinition, get_class_fields

constants = r"""
    NL: /(\r?\n)+/
    NAME: /[a-zA-Z_][a-zA-Z_0-9]*/
    %import common.NAME
    %import common.WS_INLINE
    %ignore WS_INLINE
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
    # choices of every terminal generated from a Literals[...] field, by terminal
    # name; used to guard cross-terminal prefix collisions (see below)
    literal_terminals: dict[str, list[str]]

    def __getitem__(self, key: str, default: str | None = None) -> str | None:
        return self.names.get(key, default)

    def __setitem__(self, key: str, value: str):
        self.names[key] = value


def _for_list(defs: dt, inside: Any):
    inside_string = _for_any(defs, inside)
    # list[X] fields are statement sequences: items are separated by newlines,
    # with newlines tolerated around the enclosing braces, so that `a` on one
    # line can never merge with a `{` on the next as `a { ... }`
    # (the trailing NL? sits inside the []: flanking optionals expand to two
    # identical empty cases and lark fails with "Rules defined twice")
    return f"NL? [{inside_string} (NL {inside_string})* NL?]"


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
    # newlines are allowed around the separator (and around the whole list) so
    # comma-separated lists can still be written across multiple lines
    one_or_more = (
        f'{origin_string} (NL? "{separator}" NL? {origin_string})*'
        f' (NL? "{separator}")?'
    )
    if repeater_type == Repeater:
        # trailing NL? inside the [] (see _for_list): flanking optionals
        # expand to two identical empty cases and lark rejects the duplicates
        return f"NL? [{one_or_more} NL?]"
    elif repeater_type == NonEmptyRepeater:
        return f"NL? {one_or_more} NL?"

    raise Exception("Only two types of repeaters valid")


def _for_regex(defs: dt, r: Regex) -> str:
    name = r.__name__.upper()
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


literals = 0


def _for_field(defs: dt, field: PyFieldDefinition) -> str:
    global literals
    if field.is_static and isinstance(field.default_value, str):
        return f'"{field.default_value}"'
    elif get_origin(field.type) is Literal:
        literals += 1
        # e.g. operator: Separator["+,-,/,*", ","] -> OPERATOR: "+" | "-" | "/" | "*"
        # (a named terminal, so the token survives into the dataclass, unlike inline literals)
        name = f"{field.name.upper()}{literals}"
        choices = list(get_args(field.type))
        defs.literal_terminals[name] = choices
        defs[name] = " | ".join(f'"{c}"' for c in choices)
        return name
    elif field.type == str:
        return field.name.upper()
    other = _for_any(defs, field.type)
    return other


def _escape_for_regex_terminal(s: str) -> str:
    # escape for embedding inside a lark /.../ terminal pattern: regex
    # metacharacters, and / (which would otherwise end the terminal literal)
    return re.sub(r"([\\^$.|?*+()\[\]{}/])", r"\\\1", s)


def _colliding_continuations(choice: str, terminal: str, all_terminals: dict[str, list[str]]) -> set[str]:
    # every way another terminal's longer choice continues past `choice`, e.g.
    # for choice "/" against a terminal containing "//=", the continuations are
    # "/" and "="
    return {
        other_choice[len(choice):]
        for other_name, other_choices in all_terminals.items()
        if other_name != terminal
        for other_choice in other_choices
        if other_choice != choice and other_choice.startswith(choice)
    }


def _guard_prefix_collisions(defs: dt) -> None:
    """Lark's lexer is first-match-wins across terminals (sorted by max_width),
    not longest-match: a terminal that happens to sort ahead can steal a shorter
    token that a longer choice in another terminal should have matched, e.g.
    an assignment terminal containing "=" lexing the first "=" of "==".
    Within one terminal lark already tries longer choices first; across
    terminals, give any such prefix a negative lookahead for the longer
    choices, so only non-colliding input can match it."""
    for name, choices in defs.literal_terminals.items():
        if not any(_colliding_continuations(c, name, defs.literal_terminals) for c in choices):
            continue
        parts = []
        for choice in choices:
            continuations = _colliding_continuations(choice, name, defs.literal_terminals)
            if continuations:
                lookahead = "|".join(_escape_for_regex_terminal(c) for c in sorted(continuations))
                parts.append(f"/{_escape_for_regex_terminal(choice)}(?!{lookahead})/")
            else:
                parts.append(f'"{choice}"')
        defs.names[name] = " | ".join(parts)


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
    definitions = dt({}, {}, {})
    _for_class(definitions, Start)
    # for k, v in definitions.items():
    #     print(f"{k}: {v}")
    # define start
    # define all others
    # add the whitespace/ignore stuff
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
        # transform after parsing, not inside Lark: only Transformer.transform()
        # filters out tokens whose callback returns Discard (e.g. NL)
        tree = self._parser.parse(text)
        return cast(Start, self._transformer.transform(tree))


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
