"""Desugar: typed rewrites between resolve and emit.

Per dev-notes/plans/codegen.md, desugar rewrites match to if-chains, expands
compound assignment, and flattens dot chains *before* emission. The v1
Python backend inlines these three instead:

- compound assignment expands inside VarAssignment.emit_stmt (`%%=` to the
  irem helper; `and=`/`or=` to plain `=` with a logical operator), with
  the plan-accepted v1 trade-off that chained targets evaluate twice;
- dot chains flatten inside DotChainExpression.emit_code/_emit_chain, which
  collapses the DotChain/DotChainItem/continuation tangle at emit time;
- match lowers to if/elif chains in codegen/match_lowering.py, invoked from
  MatchExpression.emit_stmt, preserving the settled binding semantics
  (unresolved Ident patterns bind; resolved idents and primitives compare).

The rewrites are node-local in all three cases, so the plan's "emission
lives on the nodes" decision wins over a separate whole-tree pass: nothing
here needs the side-maps, and a whole-tree rewrite would rebuild nodes the
resolver's id(node)-keyed maps no longer point at. This module exists so
that when a construct *does* need whole-tree rewriting (e.g. lowering match
for a backend with no if-statement analogue), it lands here as
desugar_module(module) -> module without disturbing the pipeline.

`DesugarCtx` below is the plan's fresh-name context for temporaries; emit
currently shares EmitContext.fresh instead, which is wider but equivalent
for name generation.
"""

from dataclasses import dataclass, field


@dataclass
class DesugarCtx:
    """Fresh-name generation for desugar temporaries (e.g. the match
    scrutinee temp). Deliberately narrower than EmitContext: desugar must
    not depend on emit state."""
    _counter: int = 0
    _used: set[str] = field(default_factory=set)

    def fresh(self, base: str) -> str:
        while True:
            self._counter += 1
            name = f"__mylang_{base}_{self._counter}"
            if name not in self._used:
                self._used.add(name)
                return name
