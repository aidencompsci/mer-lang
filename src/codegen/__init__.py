"""Public API: parse -> resolve -> desugar -> emit -> exec.

compile_module runs all stages over one Start instance. Because the
resolver's side-maps are keyed by id(node), resolution output is valid only
for the exact tree it walked — one parse, one resolve, one desugar, one
emit, in that order, on the same objects.

Import note: ast_models imports src.codegen.context (for EmitContext), and
importing any submodule of this package runs this __init__ first — so a
top-level import of src.ast_models or src.parsing here would be circular.
Everything is imported lazily inside the functions instead.
"""

from pathlib import Path
from typing import Any


def compile_module(module: Any) -> str:
    from src.codegen.context import EmitContext
    from src.codegen.preamble import OPERATOR_TABLE
    from src.codegen.resolver import resolve

    resolved = resolve(module)
    ctx = EmitContext(resolved=resolved, operator_table=OPERATOR_TABLE)
    return module.emit_code(ctx)


def compile_string(source: str) -> str:
    from src.parsing import parse_string

    return compile_module(parse_string(source))


def compile_file(path: str | Path) -> str:
    from src.parsing import parse_file

    return compile_module(parse_file(str(path)))


def run_module(module: Any) -> Any:
    code = compile_module(module)
    namespace: dict[str, Any] = {}
    exec(code, namespace)  # noqa: S102
    return namespace
