"""External Python module member lookup for inference, completion, and hover.

`use "pyray"` binds a module symbol in the language, but the module's
members live in Python, not in the mylang source. Look them up without
executing the module whenever a stub or source file is available: find
the installed `.pyi` / `.py` on `sys.path` and collect its public
top-level declarations with `ast`. Stubs prefer the stub; imports are
skipped except explicit `X as X` re-exports (PEP 484), while in source
files imports count because `import` binds a name.

Each member also carries the Python annotation needed by inference:
function return annotations, value/constant annotations, and class field
annotations. The annotation stays as source text here; `infer` converts
it into the mylang `TypeExpr` model.

Only when no file exists (builtin, frozen, or extension modules such as
`math`) do we import the module to read `dir()` — with stdout/stderr
captured so a package banner cannot corrupt the LSP stdio stream. Results
are cached; every failure yields {} rather than raising (LSP queries
never raise on a bad document or a missing module).
"""

import ast
import contextlib
import importlib
import importlib.machinery
import importlib.util
import inspect
import io
import sys
from dataclasses import dataclass
from functools import cache
from pathlib import Path


@dataclass(frozen=True)
class ModuleMember:
    """One public member of an external Python module: its hover label
    (function signature, `name: Type`, or `name: class`), docstring,
    kind, Python annotation source, and (for classes) instance/class
    members."""

    name: str
    label: str
    doc: str | None = None
    kind: str = "unknown"  # function | class | value | module | unknown
    annotation: str | None = None  # return annotation / value or field type
    members: tuple["ModuleMember", ...] = ()


@cache
def module_members(module: str) -> tuple[str, ...]:
    """Public top-level names of a Python module, sorted, or () when the
    module cannot be found or inspected. Never raises."""
    return tuple(sorted(_members(module)))


def module_member(module: str, name: str) -> ModuleMember | None:
    """Hover/signature/type detail for one member; None when unknown."""
    return _members(module).get(name)


def module_class_members(module: str, class_name: str) -> tuple[ModuleMember, ...]:
    """Members of an external class (fields and non-dunder methods)."""
    member = module_member(module, class_name)
    if member is None or member.kind != "class":
        return ()
    return member.members


def module_class_member(
    module: str, class_name: str, member_name: str
) -> ModuleMember | None:
    """One member of an external class, or None."""
    for member in module_class_members(module, class_name):
        if member.name == member_name:
            return member
    return None


@cache
def _members(module: str) -> dict[str, ModuleMember]:
    try:
        found = _find_source(module)
        if found is not None:
            path, is_stub = found
            members = _members_from_source(path, is_stub)
            return members if members is not None else {}
        return _runtime_members(module)
    except Exception:
        return {}


def _find_source(module: str) -> tuple[Path, bool] | None:
    """The module's stub or source file on sys.path, as (path, is_stub).
    Dotted paths (`core:fmt` -> `core.fmt`) descend directories; a package's
    `__init__.pyi` wins over `__init__.py`, and a `.pyi` next to a `.py`
    wins over the source (same preference a type checker uses)."""
    parts = module.split(".")
    if not parts or any(not p.isidentifier() for p in parts):
        return None
    for entry in sys.path:
        root = Path(entry) if entry else Path.cwd()
        package = root.joinpath(*parts)
        stem = root.joinpath(*parts[:-1], parts[-1])
        for path, is_stub in (
            (package / "__init__.pyi", True),
            (package / "__init__.py", False),
            (stem.with_suffix(".pyi"), True),
            (stem.with_suffix(".py"), False),
        ):
            if path.is_file():
                return path, is_stub
    return None


def _members_from_source(path: Path, is_stub: bool) -> dict[str, ModuleMember] | None:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError, ValueError):
        return None
    members: dict[str, ModuleMember] = {}
    _collect(tree.body, members, is_stub)
    explicit = _dunder_all(tree)
    if explicit is not None:
        # respect __all__ literally; names the static walk could not
        # describe still complete, with a bare label
        return {
            name: members.get(name, ModuleMember(name, f"{name}: ?"))
            for name in explicit
        }
    return {name: m for name, m in members.items() if not name.startswith("_")}


def _dunder_all(tree: ast.Module) -> list[str] | None:
    """A literal `__all__ = [...]` (or `+=`), when the module declares
    one — it is the module's own answer to what is public."""
    names: list[str] = []
    found = False
    for node in tree.body:
        value = None
        if isinstance(node, ast.Assign):
            if any(
                isinstance(t, ast.Name) and t.id == "__all__" for t in node.targets
            ):
                value = node.value
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id == "__all__":
                value = node.value
        elif isinstance(node, ast.AugAssign):
            if (
                isinstance(node.target, ast.Name)
                and node.target.id == "__all__"
                and isinstance(node.op, ast.Add)
            ):
                value = node.value
        if value is None:
            continue
        literal = _string_list(value)
        if literal is None:
            continue
        found = True
        names.extend(literal)
    return names if found else None


def _string_list(node: ast.AST) -> list[str] | None:
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        out: list[str] = []
        for elt in node.elts:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                out.append(elt.value)
            else:
                return None
        return out
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _string_list(node.left)
        right = _string_list(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _collect(
    body: list[ast.stmt], members: dict[str, ModuleMember], is_stub: bool
) -> None:
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            members[node.name] = ModuleMember(
                node.name,
                _signature_label(node),
                ast.get_docstring(node),
                kind="function",
                annotation=_annotation_text(node.returns),
            )
        elif isinstance(node, ast.ClassDef):
            members[node.name] = ModuleMember(
                node.name,
                f"{node.name}: class",
                ast.get_docstring(node),
                kind="class",
                members=_class_members(node),
            )
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                for name in _target_names(target):
                    annotation = _value_annotation(node.value)
                    members[name] = ModuleMember(
                        name,
                        _assign_label(name, node.value),
                        kind="value",
                        annotation=annotation,
                    )
        elif isinstance(node, ast.AnnAssign):
            for name in _target_names(node.target):
                annotation = _annotation_text(node.annotation)
                label = (
                    f"{name}: {annotation}"
                    if annotation is not None
                    else _assign_label(name, node.value)
                    if node.value is not None
                    else f"{name}: ?"
                )
                members[name] = ModuleMember(
                    name,
                    label,
                    kind="value",
                    annotation=annotation
                    if annotation is not None
                    else _value_annotation(node.value)
                    if node.value is not None
                    else None,
                )
        elif isinstance(node, ast.TypeAlias):
            members[node.name.id] = ModuleMember(
                node.name.id, f"{node.name.id}: type"
            )
        elif isinstance(node, ast.Import):
            if not is_stub:
                for alias in node.names:
                    name = alias.asname or alias.name.split(".")[0]
                    members[name] = ModuleMember(name, f"{name}: module", kind="module")
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*":
                    continue
                if is_stub and alias.asname != alias.name:
                    continue  # stub-only helper import, not an export
                name = alias.asname or alias.name
                members[name] = ModuleMember(name, f"{name}: ?")
        elif isinstance(node, ast.If):
            _collect(node.body, members, is_stub)
            _collect(node.orelse, members, is_stub)
        elif isinstance(node, (ast.Try, ast.TryStar)):
            _collect(node.body, members, is_stub)
            _collect(node.orelse, members, is_stub)
            _collect(node.finalbody, members, is_stub)
            for handler in node.handlers:
                _collect(handler.body, members, is_stub)


def _class_members(node: ast.ClassDef) -> tuple[ModuleMember, ...]:
    """Fields and non-dunder methods of a class body. Instance fields are
    collected from `__init__` assignments (`self.x: float = x`), with the
    parameter annotation as fallback when the assignment is unannotated."""
    members: dict[str, ModuleMember] = {}
    init_params: dict[str, str] = {}
    for stmt in node.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if stmt.name == "__init__":
                args = [*stmt.args.posonlyargs, *stmt.args.args]
                for arg in args[1:]:
                    if arg.annotation is not None:
                        init_params[arg.arg] = ast.unparse(arg.annotation)
                _collect_instance_fields(stmt.body, members, init_params)
                continue
            if stmt.name.startswith("__") and stmt.name.endswith("__"):
                continue
            members[stmt.name] = ModuleMember(
                stmt.name,
                _signature_label(stmt),
                ast.get_docstring(stmt),
                kind="function",
                annotation=_annotation_text(stmt.returns),
            )
        elif isinstance(stmt, ast.AnnAssign):
            for name in _target_names(stmt.target):
                annotation = _annotation_text(stmt.annotation)
                members[name] = ModuleMember(
                    name,
                    f"{name}: {annotation}" if annotation else f"{name}: ?",
                    kind="value",
                    annotation=annotation,
                )
        elif isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                for name in _target_names(target):
                    annotation = _value_annotation(stmt.value)
                    members[name] = ModuleMember(
                        name,
                        f"{name}: {annotation}"
                        if annotation
                        else _assign_label(name, stmt.value),
                        kind="value",
                        annotation=annotation,
                    )
    return tuple(members.values())


def _collect_instance_fields(
    body: list[ast.stmt],
    members: dict[str, ModuleMember],
    init_params: dict[str, str],
) -> None:
    for stmt in body:
        if isinstance(stmt, ast.AnnAssign):
            attr = _self_attr_name(stmt.target)
            if attr is not None:
                annotation = (
                    _annotation_text(stmt.annotation)
                    or init_params.get(attr)
                    or _value_annotation(stmt.value, init_params)
                )
                members[attr] = ModuleMember(
                    attr,
                    f"{attr}: {annotation}" if annotation else f"{attr}: ?",
                    kind="value",
                    annotation=annotation,
                )
        elif isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                attr = _self_attr_name(target)
                if attr is None:
                    continue
                annotation = _value_annotation(stmt.value, init_params)
                members[attr] = ModuleMember(
                    attr,
                    f"{attr}: {annotation}" if annotation else f"{attr}: ?",
                    kind="value",
                    annotation=annotation,
                )
        elif isinstance(stmt, ast.If):
            _collect_instance_fields(stmt.body, members, init_params)
            _collect_instance_fields(stmt.orelse, members, init_params)
        elif isinstance(stmt, (ast.Try, ast.TryStar)):
            _collect_instance_fields(stmt.body, members, init_params)
            _collect_instance_fields(stmt.orelse, members, init_params)
            _collect_instance_fields(stmt.finalbody, members, init_params)
            for handler in stmt.handlers:
                _collect_instance_fields(handler.body, members, init_params)


def _self_attr_name(target: ast.AST) -> str | None:
    if (
        isinstance(target, ast.Attribute)
        and isinstance(target.value, ast.Name)
        and target.value.id == "self"
    ):
        return target.attr
    return None


def _target_names(target: ast.AST) -> list[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        return [name for elt in target.elts for name in _target_names(elt)]
    if isinstance(target, ast.Starred):
        return _target_names(target.value)
    return []


def _annotation_text(node: ast.expr | None) -> str | None:
    if node is None:
        return None
    return ast.unparse(node)


def _value_annotation(
    value: ast.expr | None, names: dict[str, str] | None = None
) -> str | None:
    if isinstance(value, ast.Constant):
        if isinstance(value.value, bool):
            return "bool"
        if isinstance(value.value, int):
            return "int"
        if isinstance(value.value, float):
            return "float"
        if isinstance(value.value, str):
            return "str"
        return None
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
        return value.func.id
    if isinstance(value, ast.Name) and names is not None:
        return names.get(value.id)
    return None


def _signature_label(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    args = node.args
    parts: list[str] = []
    positional = [*args.posonlyargs, *args.args]
    defaults: list[ast.expr | None] = [None] * (
        len(positional) - len(args.defaults)
    ) + list(args.defaults)
    for i, (arg, default) in enumerate(zip(positional, defaults)):
        parts.append(_arg_label(arg, default))
        if args.posonlyargs and i == len(args.posonlyargs) - 1:
            parts.append("/")
    if args.vararg is not None:
        parts.append("*" + _arg_label(args.vararg, None))
    elif args.kwonlyargs:
        parts.append("*")
    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        parts.append(_arg_label(arg, default))
    if args.kwarg is not None:
        parts.append("**" + _arg_label(args.kwarg, None))
    ret = f" -> {ast.unparse(node.returns)}" if node.returns is not None else ""
    return f"{node.name}({', '.join(parts)}){ret}"


def _arg_label(arg: ast.arg, default: ast.expr | None) -> str:
    out = arg.arg
    if arg.annotation is not None:
        out += f": {ast.unparse(arg.annotation)}"
    if default is not None:
        out += f" = {ast.unparse(default)}"
    return out


def _assign_label(name: str, value: ast.expr) -> str:
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
        return f"{name}: {value.func.id}"
    text = ast.unparse(value)
    if "\n" in text or len(text) > 60:
        return f"{name}: ?"
    return f"{name} = {text}"


def _runtime_members(module: str) -> dict[str, ModuleMember]:
    """Fallback for modules with no readable source: already-imported
    modules are inspected live; builtin/frozen/extension modules are
    imported with output captured. Arbitrary source modules are never
    executed here — their static file is the answer."""
    loaded = sys.modules.get(module)
    if loaded is None:
        spec = importlib.util.find_spec(module)
        if spec is None:
            return {}
        origin = spec.origin or ""
        importable = (
            module in sys.builtin_module_names
            or origin in ("built-in", "frozen")
            or origin.endswith(tuple(importlib.machinery.EXTENSION_SUFFIXES))
        )
        if not importable:
            return {}
        sink = io.StringIO()
        try:
            with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                loaded = importlib.import_module(module)
        except Exception:
            return {}
    out: dict[str, ModuleMember] = {}
    for name in dir(loaded):
        if name.startswith("_"):
            continue
        try:
            value = getattr(loaded, name)
        except Exception:
            continue
        out[name] = _runtime_member(name, value)
    return out


def _runtime_member(name: str, value: object) -> ModuleMember:
    if inspect.isclass(value):
        return ModuleMember(
            name,
            f"{name}: class",
            inspect.getdoc(value),
            kind="class",
            members=_runtime_class_members(value),
        )
    if inspect.isroutine(value) or inspect.isbuiltin(value):
        doc = inspect.getdoc(value)
        try:
            sig = inspect.signature(value)
        except (TypeError, ValueError):
            return ModuleMember(name, f"{name}: function", doc, kind="function")
        annotation = (
            None
            if sig.return_annotation is inspect.Signature.empty
            else _annotation_object_text(sig.return_annotation)
        )
        sig_text = str(sig)
        if sig_text.startswith("("):
            return ModuleMember(
                name,
                f"{name}{sig_text}",
                doc,
                kind="function",
                annotation=annotation,
            )
        return ModuleMember(
            name, f"{name}: function", doc, kind="function", annotation=annotation
        )
    if inspect.ismodule(value):
        return ModuleMember(name, f"{name}: module", kind="module")
    return ModuleMember(
        name,
        f"{name}: {type(value).__name__}",
        kind="value",
        annotation=type(value).__name__,
    )


def _runtime_class_members(cls: type) -> tuple[ModuleMember, ...]:
    annotations = getattr(cls, "__annotations__", None)
    if not isinstance(annotations, dict):
        return ()
    out: list[ModuleMember] = []
    for name, annotation in annotations.items():
        if name.startswith("_"):
            continue
        text = _annotation_object_text(annotation)
        out.append(
            ModuleMember(
                name,
                f"{name}: {text}" if text else f"{name}: ?",
                kind="value",
                annotation=text,
            )
        )
    return tuple(out)


def _annotation_object_text(annotation: object) -> str | None:
    if isinstance(annotation, str):
        return annotation
    if annotation is type(None):
        return "None"
    if inspect.isclass(annotation):
        return annotation.__name__
    text = str(annotation)
    return None if text.startswith("<class '") else text
