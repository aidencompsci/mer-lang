"""The pygls server (dev-notes/plans/lsp.md L-3, dev-notes/plans/diagnostics.md TI-5).

Handlers stay one-liners over the query core (queries.py); all logic lives
there so it stays testable without pygls attached. Full sync — every
didChange rebuilds the document whole (decision #2); parse failures yield
the empty document and empty answers, never raise (decision #3).

Diagnostics (TI-5): the inference pass's `type_errors`, published as
`textDocument/publishDiagnostics` **only when the client opts in** via
`workspace/configuration` — section `"mylang"`, key `diagnostics` (bool),
off by default (diagnostics.md decision #1/#2). The flag is read lazily at
the first didOpen and reread on `workspace/didChangeConfiguration`; every
failure mode (timeout, missing key, non-bool) means off — the server never
crashes over a preference.

The flag-reading handlers are *async*: a sync handler in pygls 2.x runs on
the event loop, where a blocking `Future.result()` would deadlock the
server-to-client `workspace/configuration` request — `await` on the async
variant instead (diagnostics.md decision #2's mechanism, corrected from
the plan's draft).

Run over stdio: `python -m src.lsp.server`.
"""

import asyncio

from lsprotocol import types as lsp
from pygls.lsp.server import LanguageServer

from src.lsp.documents import DocumentStore
from src.lsp.queries import (
    definition_location,
    hover_markup,
    member_completions,
    references_of,
    signature_help,
    symbol_at,
    type_diagnostics,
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


# ------------------------------------------------------------- diagnostics

DIAGNOSTICS_FLAG = object()  # sentinel: not yet read from the client
_diagnostics_on: object = DIAGNOSTICS_FLAG  # or True/False once read


async def _read_diagnostics_flag(ls: LanguageServer) -> bool:
    """The opt-in flag, straight from the client — False on every failure
    mode (diagnostics.md decision #2). Async: pygls 2.x runs sync handlers
    on the event loop, where waiting on the response Future would deadlock;
    `workspace_configuration_async` is the awaitable form."""
    try:
        result = await asyncio.wait_for(
            ls.workspace_configuration_async(
                lsp.ConfigurationParams([lsp.ConfigurationItem(section="mylang")])
            ),
            timeout=5.0,
        )
        section = result[0] if result else None
        return section.get("diagnostics") is True if isinstance(section, dict) else False
    except Exception:
        return False


def _diagnostics_for(doc) -> list[lsp.Diagnostic]:
    """The document's current recorded type errors, as wire Diagnostics
    (severity Error, source "mylang" — diagnostics.md decision #5)."""
    return [
        lsp.Diagnostic(
            range=lsp.Range(
                start=lsp.Position(line=span.start.line, character=span.start.column),
                end=lsp.Position(line=span.end.line, character=span.end.column),
            ),
            message=message,
            severity=lsp.DiagnosticSeverity.Error,
            source="mylang",
        )
        for span, message in (type_diagnostics(doc) if doc else [])
    ]


def _publish(
    ls: LanguageServer, uri: str, diagnostics: list[lsp.Diagnostic] | None = None
) -> None:
    """Push the document's current diagnostic set, or an explicit empty list
    (flip-off clearing — decision #4: a client keeps the last published set,
    so clearing must be a deliberate empty publish)."""
    if diagnostics is None:
        diagnostics = _diagnostics_for(STORE.get(uri))
    ls.text_document_publish_diagnostics(
        lsp.PublishDiagnosticsParams(uri=uri, diagnostics=diagnostics)
    )


async def _publish_if_on(ls: LanguageServer, uri: str) -> None:
    """didOpen/didChange tail: read the flag once (lazily — first open),
    then push the rebuilt document's set when it's on."""
    global _diagnostics_on
    if _diagnostics_on is DIAGNOSTICS_FLAG:
        _diagnostics_on = await _read_diagnostics_flag(ls)
    if _diagnostics_on is True:
        _publish(ls, uri)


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
async def did_open(ls, params: lsp.DidOpenTextDocumentParams) -> None:
    STORE.open(params.text_document.uri, params.text_document.text)
    await _publish_if_on(ls, params.text_document.uri)


@server.feature(lsp.TEXT_DOCUMENT_DID_CHANGE)
async def did_change(ls, params: lsp.DidChangeTextDocumentParams) -> None:
    # Full sync: the client sends whole text per change (server
    # capabilities declare this; pygls derives them from these handlers)
    STORE.change(
        params.text_document.uri,
        params.content_changes[0].text,
    )
    if _diagnostics_on is True:  # already read: no per-keystroke round-trip
        _publish(ls, params.text_document.uri)


@server.feature(lsp.WORKSPACE_DID_CHANGE_CONFIGURATION)
async def did_change_configuration(
    ls, params: lsp.DidChangeConfigurationParams
) -> None:
    # re-read the flag; on a flip, republish every open document —
    # flip-off publishes [] (clearing, decision #4), flip-on the current set
    global _diagnostics_on
    was_on = _diagnostics_on is True
    _diagnostics_on = await _read_diagnostics_flag(ls)
    if _diagnostics_on is not was_on:
        for uri in STORE._docs:
            _publish(ls, uri, [] if _diagnostics_on is False else None)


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


@server.feature(lsp.TEXT_DOCUMENT_SIGNATURE_HELP)
def signature(ls, params: lsp.SignatureHelpParams) -> lsp.SignatureHelp | None:
    # the call's declared signature with the active parameter highlighted
    # (SH-2, dev-notes/plans/signature-help.md). A plain sync handler: no
    # server->client request happens here, so the async-only constraint
    # from TI-5's flag read does not apply. No trigger characters in v1 —
    # clients fire signature help off their own keymaps.
    doc = _doc(params)
    if doc is None:
        return None
    hint = signature_help(doc, _pos(params))
    if hint is None:
        return None
    return lsp.SignatureHelp(
        signatures=[
            lsp.SignatureInformation(
                label=hint.label,
                parameters=[lsp.ParameterInformation(label=p) for p in hint.params],
                # on the signature itself, not just the request result:
                # clients that read only the per-signature field (Neovim
                # reads it first at util.lua:signature help, where a JSON
                # null decodes to truthy vim.NIL and suppresses the
                # highlight) need the real value here
                active_parameter=hint.active,
            )
        ],
        active_signature=0,
        active_parameter=hint.active,
    )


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