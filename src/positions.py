"""LSP groundwork: Span / PositionMap.

Positions correlate the raw Lark tree's token locations with the transformed
dataclass nodes. They must NOT be dataclass fields on the nodes — fields are
grammar symbols, and get_class_fields would reflect them into the grammar —
so they live in a side-map keyed by id(node), the house pattern.

This module is types only for now (M1 of docs/plans/codegen.md); the real
correlation lands in M7. Import direction constraint: no imports from
ast_models or ast_primitives here.
"""

from dataclasses import dataclass
from collections.abc import Mapping
from lark.ast_utils import Ast


@dataclass(frozen=True)
class Position:
    line: int   # 0-based
    column: int  # 0-based


@dataclass(frozen=True)
class Span:
    start: Position
    end: Position


@dataclass(frozen=True)
class PositionMap:
    spans: Mapping[int, Span]  # id(node) -> Span

    def span_for(self, node: Ast) -> Span | None:
        return self.spans.get(id(node))
