"""Open-document store (dev-notes/plans/lsp.md L-2).

A document is one text buffer plus every pass's side-maps over it,
rebuilt whole on every change notification — the plan's decision #2: no
incremental anything at corpus scale (Full sync). Parse failures yield
the empty document (decision #3: a change handler never raises); the
store keeps serving empty answers until the next change fixes the syntax.
"""

from src.codegen.context import ResolvedModule
from src.codegen.infer import TypedModule
from src.positions import PositionMap


class Document:
    """One open text document and every pass's side-maps over it."""

    __slots__ = ("uri", "text", "module", "positions", "resolved", "typed")

    def __init__(
        self,
        uri: str,
        text: str,
        module,
        positions: PositionMap,
        resolved: ResolvedModule,
        typed: TypedModule,
    ):
        self.uri = uri
        self.text = text
        self.module = module  # Start; None on a parse failure
        self.positions = positions
        self.resolved = resolved
        self.typed = typed


def empty_document(uri: str, text: str) -> Document:
    """The parse-failure placeholder: no module, no spans, empty answers."""
    empty_resolved = ResolvedModule({}, {}, {}, {}, {})
    empty_typed = TypedModule(empty_resolved, {}, {})
    return Document(uri, text, None, PositionMap({}), empty_resolved, empty_typed)


def build_document(uri: str, text: str) -> Document:
    """parse → correlate → resolve → infer, or the empty document on
    parse failure."""
    from src.parsing import parse_string_with_positions
    from src.codegen.resolver import resolve
    from src.codegen.infer import infer

    try:
        module, positions = parse_string_with_positions(text)
    except Exception:
        return empty_document(uri, text)
    resolved = resolve(module)
    typed = infer(module, resolved)
    return Document(uri, text, module, positions, resolved, typed)


class DocumentStore:
    """uri → Document. didOpen/didChange rebuild; didClose drops."""

    def __init__(self) -> None:
        self._docs: dict[str, Document] = {}

    def open(self, uri: str, text: str) -> Document:
        doc = build_document(uri, text)
        self._docs[uri] = doc
        return doc

    def change(self, uri: str, text: str) -> Document:
        return self.open(uri, text)  # Full sync: a change is a rebuild

    def close(self, uri: str) -> None:
        self._docs.pop(uri, None)

    def get(self, uri: str) -> Document | None:
        return self._docs.get(uri)