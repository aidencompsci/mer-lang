import ast
import textwrap
import types
from dataclasses import MISSING, dataclass, fields, is_dataclass
from inspect import getsource
from typing import Any

_NON_STATIC = (
    types.FunctionType,
    types.BuiltinFunctionType,
    classmethod,
    staticmethod,
    property,
)


def _default_of(f):
    if f.default is not MISSING:
        return f.default
    if f.default_factory is not MISSING:
        return f.default_factory  # the factory itself, as before
    return None


def _runtime_order(cls: type) -> list[PyFieldDefinition]:
    """Fallback when no source is available (REPL, exec, C types):
    fields first in definition order, then statics in class-dict order."""
    dc = fields(cls)
    names = {f.name for f in dc}
    out: list[PyFieldDefinition] = [
        PyFieldDefinition(f.name, f.type, _default_of(f), False) for f in dc
    ]
    for k in reversed(cls.__mro__):
        anns = getattr(k, "__annotations__", {})
        for name, value in vars(k).items():
            if (name.startswith("__") and name.endswith("__")) or name in names:
                continue
            if isinstance(value, _NON_STATIC):
                continue
            out.append(
                PyFieldDefinition(name, anns.get(name, type(value)), value, True)
            )
    return out


def _find_classdef(tree, cls):
    cands = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.ClassDef) and n.name == cls.__name__
    ]
    first = getattr(
        cls, "__firstlineno__", None
    )  # 3.13+; disambiguates same-name classes
    if first is not None:
        for node in cands:
            start = min((d.lineno for d in node.decorator_list), default=node.lineno)
            if start == first:
                return node
    return cands[0] if cands else None


@dataclass
class PyFieldDefinition:
    name: str
    type: type | str | Any | None
    default_value: Any | None
    is_static: bool


def get_class_fields(cls: type) -> list[PyFieldDefinition]:
    if not is_dataclass(cls):
        raise TypeError(f"{cls!r} is not a dataclass")

    field_by_name = {f.name: f for f in fields(cls)}
    pseudo = {
        n: f
        for n, f in cls.__dataclass_fields__.items()  # ClassVar/InitVar entries
        if n not in field_by_name
    }
    anns = getattr(cls, "__annotations__", {})

    try:
        tree = ast.parse(textwrap.dedent(getsource(cls)))
    except OSError, TypeError, SyntaxError:
        return _runtime_order(cls)

    classdef = _find_classdef(tree, cls)
    if classdef is None:
        return _runtime_order(cls)

    out: list[PyFieldDefinition] = []
    for stmt in classdef.body:  # <-- exact written order
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            name = stmt.target.id
            if name in field_by_name:  # real dataclass field
                f = field_by_name[name]
                out.append(PyFieldDefinition(name, f.type, _default_of(f), False))
            elif name in pseudo and pseudo[name].default is not MISSING:
                out.append(
                    PyFieldDefinition(name, anns.get(name), pseudo[name].default, True)
                )
            elif stmt.value is not None:  # annotated static w/ value
                out.append(
                    PyFieldDefinition(name, anns.get(name), getattr(cls, name), True)
                )
            else:  # annotation only
                out.append(PyFieldDefinition(name, anns.get(name), None, True))
        elif (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
        ):
            value = getattr(cls, stmt.targets[0].id)  # plain static
            out.append(PyFieldDefinition(stmt.targets[0].id, type(value), value, True))
        # docstrings, methods, nested classes, `if` blocks: skipped
    return out


def fmt_field_type(field: PyFieldDefinition) -> str:
    if not field.type or field.is_static:
        return ""
    if (name := getattr(field.type, "__name__", None)) is not None:
        type_string = name
    else:
        type_string = field.type
    return f": {type_string}"


def fmt_field_value(field: PyFieldDefinition) -> str:
    if not field.default_value:
        return ""
    if isinstance(field.default_value, str):
        value_string = f'"{field.default_value}"'
    else:
        value_string = field.default_value
    return f" = {value_string}"


def fmt_field(field: PyFieldDefinition) -> str:
    indent = " " * 4
    field_type = fmt_field_type(field)
    field_value = fmt_field_value(field)
    return f"{indent}{field.name}{field_type}{field_value}"


def print_fields(cls: type):
    fields = get_class_fields(cls)
    print(f"class {cls.__name__}:")
    for i, field in enumerate(fields):
        print(fmt_field(field))
