"""LSP groundwork: Span / PositionMap + the raw→transformed correlation.

Positions correlate the raw Lark tree's token locations with the transformed
dataclass nodes. They must NOT be dataclass fields on the nodes — fields are
grammar symbols, and get_class_fields would reflect them into the grammar —
so they live in a side-map keyed by id(node), the house pattern.

The correlation (dev-notes/plans/lsp.md L-1): Lark does not populate `Tree.meta`
for LALR parses (the Meta object stays `empty` unless the parser is built
with `propagate_positions=True`), so spans are derived bottom-up instead: a
terminal's span is its own token coordinates, and a tree node's span is the
union of its children's spans. `PositionRecorder` wraps the transformer
callbacks `create_transformer` installs (the wrapping itself is driven from
grammar.py, which mirrors that same reflection) so each constructed node
records its span before being returned. Construction is untouched — the
wrapped callback calls through to the original — so the plain parse path
stays byte-identical.

Import direction constraint: no imports from ast_models or ast_primitives
here. The recorder is generic over any transformer; grammar.py supplies the
ast_models awareness.

Lark's positions are 1-based with exclusive ends; Position/Span are 0-based,
so conversion subtracts 1 from every component.
"""

from dataclasses import dataclass
from collections.abc import Callable, Mapping

from lark import Token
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


def _token_span(token: Token) -> Span:
    return Span(
        Position(token.line - 1, token.column - 1),
        Position(token.end_line - 1, token.end_column - 1),
    )


def _tree_span(spans: Mapping[int, Span], children) -> Span | None:
    """Union of the children's spans; None when no child recorded one (a
    rule that matched no tokens — e.g. generics on a non-generic fn never
    lands a cursor inside it). Children are already transformed and recorded:
    the transformer recurses before calling the parent's callback."""
    child_spans = [s for s in (spans.get(id(c)) for c in children) if s is not None]
    if not child_spans:
        return None
    return Span(
        min((s.start for s in child_spans), key=lambda p: (p.line, p.column)),
        max((s.end for s in child_spans), key=lambda p: (p.line, p.column)),
    )


class PositionRecorder:
    """Fills `spans` as the wrapped transformer constructs nodes.

    wrap_terminal / wrap_rule return drop-in replacements for the
    transformer callbacks: call through to the original, record the
    constructed value's span, return it unchanged.
    """

    def __init__(self) -> None:
        self.spans: dict[int, Span] = {}

    def wrap_terminal(self, callback: Callable) -> Callable:
        """A terminal callback takes the Token and returns the leaf value
        (Ident/Int/... — or plain str/int/float); its span is the token's."""

        def wrapped(token: Token):
            result = callback(token)
            self.spans[id(result)] = _token_span(token)
            return result

        return wrapped

    def wrap_rule(self, callback: Callable, inline: bool) -> Callable:
        """A rule callback takes the already-transformed children. `inline`
        mirrors create_transformer's `v_args(inline=not issubclass(cls,
        AsList))`: Ast (`at`) classes unpack (`cls(*children)`), AsList
        (`al`) classes take the list whole (`cls(children)`). The node's
        span is the union of the children's spans."""

        def wrapped(children):
            result = callback(*children) if inline else callback(children)
            if (span := _tree_span(self.spans, children)) is not None:
                self.spans[id(result)] = span
            return result

        return wrapped