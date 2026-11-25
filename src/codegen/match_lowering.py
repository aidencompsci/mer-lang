"""Statement-level lowering for match expressions.

The plan puts match lowering in desugar as a rewrite to IfExpression, but a
direct statement lowering is equivalent for the Python backend and avoids
rebuilding nodes: patterns compare with `==` (primitives) or bind (unresolved
idents, Rust-style — the resolver already introduced the binding symbol, so
the case body's references point at it), and the case value goes to a temp
accumulator, the same shape as IfExpression.emit_stmt.
"""

from src.ast_models import (
    Expression,
    MatchExpression,
    MatchExpressionCase,
    Primitives,
)
from src.ast_primitives import Ident
from src.codegen.context import EmitContext


def _pattern_cond(ctx: EmitContext, case: MatchExpressionCase, subject: str) -> str | None:
    """Condition comparing the subject against comparison patterns; binding
    patterns contribute no condition (they always match)."""
    conds: list[str] = []
    for pattern in case.patterns.patterns:
        if isinstance(pattern.expr, Ident):
            # binding pattern (resolver decided bind-vs-compare; a bound
            # symbol means it binds, otherwise it compares)
            if ctx.resolved.references.get(id(pattern.expr)) is None:
                conds.append(f"{subject} == {pattern.expr.emit_code(ctx)}")
        else:
            conds.append(f"{subject} == {pattern.expr.emit_code(ctx)}")
    if not conds:
        return None
    return " or ".join(conds)


def _bind_patterns(ctx: EmitContext, case: MatchExpressionCase, subject: str) -> list[str]:
    pad = "    " * ctx.indent
    binds: list[str] = []
    for pattern in case.patterns.patterns:
        if isinstance(pattern.expr, Ident):
            if ctx.resolved.references.get(id(pattern.expr)) is not None:
                binds.append(f"{pad}{pattern.expr.emit_code(ctx)} = {subject}")
    return binds


def lower_match_stmts(match: MatchExpression, ctx: EmitContext) -> tuple[list[str], str | None]:
    pad = "    " * ctx.indent
    acc = ctx.fresh("match")
    lines: list[str] = [f"{pad}{acc} = None"]

    # hoist the scrutinee so guards and bindings evaluate it once
    subject = ctx.fresh("subject")
    body_pad = pad + "    "
    subject_expr = match.expr.emit_code(ctx)
    # any hoisted defs from the scrutinee's emission go right here
    lines = ctx.take_hoisted(ctx.indent) + lines
    lines.append(f"{pad}{subject} = ({subject_expr})")

    first = True
    for case in match.cases.cases:
        cond = _pattern_cond(ctx, case, subject)
        kw = "if" if first else "elif"
        first = False
        if cond is None:
            # unconditional (all-binding) case: bare else
            lines.append(f"{pad}else:")
        else:
            lines.append(f"{pad}{kw} {cond}:")
        case_ctx = ctx.indented()
        lines += _bind_patterns(case_ctx, case, subject)
        stmts, value = case.expr.emit_stmt(case_ctx)
        lines += ctx.take_hoisted(case_ctx.indent) + stmts
        if value is not None:
            lines.append("    " * case_ctx.indent + f"{acc} = {value}")
    return lines, acc
