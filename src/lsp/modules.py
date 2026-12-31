"""External-module member lookup for completion.

`use "pyray"` binds a module symbol in the language, but the module's
members live in Python, not in the mylang source. Look them up without
executing the module whenever a stub or source file is available: find
the installed `.pyi` / `.py` on `sys.path` and collect its public
top-level declarations with `ast`. Stubs prefer the stub; imports are
skipped except explicit `X as X` re-exports (PEP 484), while in source
files imports count because `import` binds a name.

Only when no file exists (builtin, frozen, or extension modules such as
`math`) do we import the module to read `dir()` — with stdout/stderr
captured so a package banner cannot corrupt the LSP stdio stream. Results
are cached; every failure yields () rather than raising (LSP queries
never raise on a bad document or a missing module).
"""

import ast
import contextlib
import importlib
import importlib.machinery
import importlib.util
import io
import sys
from functools import cache
from pathlib import Path


@cache
def module_members(module: str) -> tuple[str, ...]:
    """Public top-level names of a Python module, sorted, or () when the
    module cannot be found or inspected. Never raises."""
    try:
        found = _find_source(module)
        if found is not None:
            path, is_stub = found
            names = _names_from_source(path, is_stub)
            if names is None:
                return ()
            return tuple(sorted(names))
        return tuple(sorted(_runtime_names(module)))
    except Exception:
        return ()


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


def _names_from_source(path: Path, is_stub: bool) -> set[str] | None:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError, ValueError):
        return None
    explicit = _dunder_all(tree)
    if explicit is not None:
        return set(explicit)
    names: set[str] = set()
    _collect(tree.body, names, is_stub)
    return {name for name in names if not name.startswith("_")}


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


def _collect(body: list[ast.stmt], names: set[str], is_stub: bool) -> None:
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                _target_names(target, names)
        elif isinstance(node, ast.AnnAssign):
            _target_names(node.target, names)
        elif isinstance(node, ast.TypeAlias):
            names.add(node.name.id)
        elif isinstance(node, ast.Import):
            if not is_stub:
                for alias in node.names:
                    names.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*":
                    continue
                if is_stub and alias.asname != alias.name:
                    continue  # stub-only helper import, not an export
                names.add(alias.asname or alias.name)
        elif isinstance(node, ast.If):
            _collect(node.body, names, is_stub)
            _collect(node.orelse, names, is_stub)
        elif isinstance(node, (ast.Try, ast.TryStar)):
            _collect(node.body, names, is_stub)
            _collect(node.orelse, names, is_stub)
            _collect(node.finalbody, names, is_stub)
            for handler in node.handlers:
                _collect(handler.body, names, is_stub)


def _target_names(target: ast.AST, names: set[str]) -> None:
    if isinstance(target, ast.Name):
        names.add(target.id)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            _target_names(elt, names)
    elif isinstance(target, ast.Starred):
        _target_names(target.value, names)


def _runtime_names(module: str) -> set[str]:
    """Fallback for modules with no readable source: already-imported
    modules are inspected live; builtin/frozen/extension modules are
    imported with output captured. Arbitrary source modules are never
    executed here — their static file is the answer."""
    if (live := sys.modules.get(module)) is not None:
        return {name for name in dir(live) if not name.startswith("_")}
    spec = importlib.util.find_spec(module)
    if spec is None:
        return set()
    origin = spec.origin or ""
    importable = (
        module in sys.builtin_module_names
        or origin in ("built-in", "frozen")
        or origin.endswith(tuple(importlib.machinery.EXTENSION_SUFFIXES))
    )
    if not importable:
        return set()
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
        loaded = importlib.import_module(module)
    return {name for name in dir(loaded) if not name.startswith("_")}
