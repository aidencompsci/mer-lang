"""The pygls server (docs/plans/lsp.md L-3).

Handlers stay one-liners over the query core (queries.py); all logic lives
there so it stays testable without pygls attached. Full sync — every
didChange rebuilds the document whole (decision #2); parse failures yield
the empty document and empty answers, never raise (decision #3).

Run over stdio: `python -m src.lsp.server`.
"""

from lsprotocol import types as lsp
from pygls.lsp.server import LanguageServer

from src.lsp.documents import DocumentStore
from src.lsp.queries import (
    definition_location,
    hover_markup,
    member_completions,
    references_of,
    symbol_at,
)
from src.positions import Position, Span

STORE = DocumentStore()
# Full sync (not pygls' Incremental default): the client must send whole
# text per change — the change handler below reads it as the full document
server = LanguageServer(
    "mylang-lsp", "0.1.0",
    text_document_sync_kind=lsp.TextDocumentSyncKind.Full,
)


def _doc(params) -> object | None:
    return STORE.get(params.text_document.uri)


def _pos(params) -> Position:
    return Position(params.position.line, params.position.character)


def _location(uri: str, span: Span) -> lsp.Location:
    return lsp.Location(
        uri=uri,
        range=lsp.Range(
            start=lsp.Position(line=span.start.line, character=span.start.column),
            end=lsp.Position(line=span.end.line, character=span.end.column),
        ),
    )


@server.feature(lsp.TEXT_DOCUMENT_DID_OPEN)
def did_open(ls, params: lsp.DidOpenTextDocumentParams) -> None:
    STORE.open(params.text_document.uri, params.text_document.text)


@server.feature(lsp.TEXT_DOCUMENT_DID_CHANGE)
def did_change(ls, params: lsp.DidChangeTextDocumentParams) -> None:
    # Full sync: the client sends whole text per change (server
    # capabilities declare this; pygls derives them from these handlers)
    STORE.change(
        params.text_document.uri,
        params.content_changes[0].text,
    )


@server.feature(lsp.TEXT_DOCUMENT_DID_CLOSE)
def did_close(ls, params: lsp.DidCloseTextDocumentParams) -> None:
    STORE.close(params.text_document.uri)


@server.feature(lsp.TEXT_DOCUMENT_HOVER)
def hover(ls, params: lsp.HoverParams) -> lsp.Hover | None:
    doc = _doc(params)
    if doc is None:
        return None
    markup = hover_markup(doc, _pos(params))
    if markup is None:
        return None
    node_span = None
    return lsp.Hover(
        contents=lsp.MarkupContent(kind=lsp.MarkupKind.Markdown, value=markup),
    )


@server.feature(
    lsp.TEXT_DOCUMENT_COMPLETION,
    # the `.` trigger is what makes the client request completions the
    # moment `.` is pressed — otherwise it only asks on identifier chars,
    # so the full member list never pops at the dot
    lsp.CompletionOptions(trigger_characters=["."]),
)
def completion(ls, params: lsp.CompletionParams) -> lsp.CompletionList | None:
    doc = _doc(params)
    if doc is None:
        return None
    if not _after_dot(doc, _pos(params)):
        return None  # decision #4: member completion only in v1
    members = member_completions(doc, _pos(params))
    if not members:
        return None
    return lsp.CompletionList(
        is_incomplete=False,
        items=[
            lsp.CompletionItem(label=m, kind=lsp.CompletionItemKind.Field)
            for m in members
        ],
    )


def _after_dot(doc, pos: Position) -> bool:
    """Is the cursor on a member-completion position — after a `.` (possibly
    mid-word: `user.|ag`)? The query core's repair handles the mid-word
    case; don't gate it out here."""
    line = doc.text.split("\n")[pos.line] if doc.text else ""
    before = line[: pos.column]
    dot = before.rfind(".")
    if dot < 0:
        return False
    remainder = before[dot + 1 :]
    return remainder == "" or all(ch.isalnum() or ch == "_" for ch in remainder)


@server.feature(lsp.TEXT_DOCUMENT_DEFINITION)
def definition(ls, params: lsp.DefinitionParams) -> list[lsp.Location] | None:
    doc = _doc(params)
    if doc is None:
        return None
    sym = symbol_at(doc, _pos(params))
    if sym is None:
        return None
    span = definition_location(doc, sym)
    if span is None:
        return None
    return [_location(doc.uri, span)]


@server.feature(lsp.TEXT_DOCUMENT_REFERENCES)
def references(ls, params: lsp.ReferenceParams) -> list[lsp.Location] | None:
    doc = _doc(params)
    if doc is None:
        return None
    sym = symbol_at(doc, _pos(params))
    if sym is None:
        return None
    return [_location(doc.uri, s) for s in references_of(doc, sym)]


def build_server() -> LanguageServer:
    """The configured server; tests/editor smoke use this entry."""
    return server


if __name__ == "__main__":
    server.start_io()