# TI-5 diagnostics plan (opt-in type diagnostics)

Status: **implemented** — TI-5a (query core:
`type_diagnostics` in `src/lsp/queries.py`, suite extensions in
`tests/lsp_queries_test.py`) and TI-5b (server wiring: flag state +
`_read_diagnostics_flag`/`_publish` in `src/lsp/server.py`,
`WORKSPACE_DID_CHANGE_CONFIGURATION`, `.smoke_lsp.py` round-trip) all
landed; `make test`/`test-compile`/`test-golden`/`test-infer`/
`test-positions`/`test-lsp` green and byte-identical, zero corpus churn.
The TI-5 milestone of
[the type-inference plan](type-inference.md) (its decision #6), the only
planned change to `server.py` after L-3 per [the LSP plan](lsp.md).
Everything this plan consumes already existed: `type_errors` is recorded
from day one (`src/codegen/infer.py`), positions correlate nodes to
spans, and the document store rebuilds per change.

## Goal

Publish the inference pass's `type_errors` as LSP diagnostics
(`textDocument/publishDiagnostics`) — **only when the client opts in**
via `workspace/configuration`. Off by default. No new analysis: the
diagnostic set *is* `type_errors`, translated node → span → `Diagnostic`.

What that set contains today, exactly two error sites:

- arity mismatch — `_type_of_call`: "call to `other` wants 0
  argument(s), got 1"
- unknown field — `_member_type`: "`User` has no field `nmae`"

## The corpus audit (why the flag is load-bearing)

Audited 2026-12-05: the entire corpus (`tests/examples/*.mylang`)
through `parse → resolve → infer` fires **3 type errors, all in
`017_function_calls.mylang`** — `other()` called with 1 and 15
arguments. These are *deliberate*: 017 is the syntax-torture file, and
the errors are true (the calls really are arity-wrong).

So decision #6's premise holds, sharpened: the flag is not suppressing
false positives — inference is honest corpus-wide — it is a UX choice
that a torture file (and any future corpus file written for coverage,
not correctness) should not light up in the editor unless asked. Off by
default stands.

## Design

### The query core stays pygls-free

The house rule from L-2 — all feature logic in `queries.py`, testable
without pygls — extends here. `queries.py` gains one pure function:

```python
def type_diagnostics(doc: Document) -> list[tuple[Span, str]]
    # (span, message) per type_errors entry, sorted by (line, column)
```

`type_errors` is keyed by `id(node)`, so walk `iter_nodes(doc.module)`
(a function that already exists) and keep the nodes whose id is in the
map; the span comes from `doc.positions.span_for(node)`. Both current
`err()` call sites pass **name terminals** (`node.name`, the `Ident`),
which always carry token spans — but a defensive skip on a missing span
(costs nothing, prevents a `Span | None` leak) keeps a future `err()`
site on a no-token rule from breaking the server. The empty document
(parse failure) has empty `type_errors`, so it answers `[]` without
special-casing — the placeholder contract covers it.

`server.py` owns the translation to `lsp.Diagnostic`: range from the
span (already 0-based — `_location` maps span→`lsp.Range` verbatim;
diagnostics reuse exactly that mapping), `severity=Error`,
`source="mylang"`, no `code` (the message set is small and
human-readable; codes are future decoration).

### The flag

Configuration shape: section `"mylang"`, key `diagnostics` (bool),
default **off** — e.g. in the client's settings,
`{"mylang": {"diagnostics": true}}`.

Read points, both going through the same helper:

- **lazily, at the first `didOpen`** (not `initialize` — the client
  must be ready to answer server→client requests, and lazy-read means
  the server works unchanged for clients that never configure it).
  **Async await, not a sync `Future.result()`** — verified against the
  pygls 2.x source: plain sync handlers run *on* the event loop
  (`JsonRPCProtocol._execute_handler`'s `else` branch calls the handler
  in-line), so a sync handler blocking on the response Future would
  deadlock the server→client `workspace/configuration` round-trip. The
  flag-reading handlers (`did_open`, `did_change_configuration`) are
  `async def` and `await ls.workspace_configuration_async(...)` under
  `asyncio.wait_for(timeout=5.0)`. A timeout, exception, missing key,
  or non-bool → off. Never a crash: the flag defaults closed on every
  failure mode. (`didChange` re-publishes without re-reading — no
  per-keystroke round-trip; the flag is only reread on
  `didChangeConfiguration`.)
- **on `workspace/didChangeConfiguration`** — re-read, and if the flag
  *flipped*, republish every open document (below) so the editor
  updates without a text change.

### Publishing

Unsolicited `textDocument/publishDiagnostics` (pull diagnostics are
out of scope — v1 is push-only, matching Full-sync's simplicity):

- `didOpen` / `didChange` → after the rebuild, publish — **but only
  when the flag is on**. When off: publish nothing. (Not an empty
  list — that would clear diagnostics the server never sent.)
- flag **flips off** → publish `[]` for every open document, once:
  clients keep the last published set until told otherwise, and the
  user turning the setting off should clear squiggles immediately.
- flag **flips on** → publish the current set for every open document.
- `didClose` → nothing (the client drops the document's decorations
  with it).

Diagnostics are computed from the *rebuilt* document, so they're always
in sync with the latest text — no invalidation bookkeeping exists to
get wrong, which is the point of the whole-document rebuild stance.

## Module layout

```
src/lsp/queries.py     # + type_diagnostics(doc) -> list[tuple[Span, str]]
src/lsp/server.py      # + flag state, _read_diagnostics_flag(ls),
                       #   _publish(ls, uri), WORKSPACE_DID_CHANGE_CONFIGURATION
dev-notes/lsp-features.md   # checkbox flips when it lands
```

No changes to `infer.py`, `documents.py`, the corpus, or any golden.
The import direction rule is untouched: `queries.py` imports
`positions`/`codegen` only, `server.py` is the sole pygls touchpoint.

## Tests

**`tests/lsp_queries_test.py`** (the LSP feature suite — extended, not
a new file, since this is the same layer and `make test-lsp` already
covers it):

- `type_diagnostics` on the PROBE → `[]` (clean text, clean answer)
- on a bad probe (`fn probe() { other(1) }` style arity error, and
  `user.nmae` field error) → exactly the right count, messages, and
  spans — each span slices out of the source (the positions-suite
  identity check, reused)
- broken document → `[]` without raising
- ordering is deterministic (sorted), given a probe with two errors

**`.smoke_lsp.py`** (the headless wire smoke) gains the server-side of
the contract:

- the fake client answers the `workspace/configuration` request with
  `diagnostics: true`
- `didOpen` of an arity-wrong probe → a `publishDiagnostics`
  notification arrives with the `Diagnostic` (range, severity,
  message) over the wire
- `didChangeConfiguration` flipping to `false` → a follow-up publish
  with an empty list

Regression bar, unchanged from every prior milestone: `make test`,
`test-compile`, `test-golden`, `test-infer`, `test-positions`,
`test-lsp` all green and byte-identical; zero corpus churn.

## Milestones

- **TI-5a — Query core.** ✅ Done. `type_diagnostics` in `queries.py` +
  the suite extensions above (clean probe → `[]`; bad probe → both
  error kinds, spans slicing to the error names, sorted; broken doc →
  `[]`). Shippable alone (pure, flag-agnostic).
- **TI-5b — Server wiring.** ✅ Done. Flag state + `_read_diagnostics_flag`
  (async await — see The flag above), `_publish`/`_diagnostics_for`,
  publish on open/change when on, `WORKSPACE_DID_CHANGE_CONFIGURATION`
  republish on flip (off → explicit `[]`), `.smoke_lsp.py` round-trip
  (flag read over the wire, diagnostic published, flip-off clear).
  This closes TI-5 and, with it, the pending items of the
  type-inference plan.

## Decisions register

Settled for v1, revisitable — house convention.

| # | Question | Decision |
|---|----------|-------------------|
| 1 | On by default? | **No.** Corpus audit: 3 real errors, all in the deliberate torture file 017 — the flag is UX, not noise suppression (type-inference #6 stands) |
| 2 | Config shape | Section `"mylang"`, key `diagnostics` (bool); read via `workspace/configuration` — **async await** (`workspace_configuration_async`), lazily at first `didOpen`, reread on `didChangeConfiguration` (sync `Future.result()` would deadlock on the event loop); every failure mode → off |
| 3 | Push or pull? | Push (`publishDiagnostics`) only; pull (`textDocument/diagnostic`) is out of scope for v1 |
| 4 | When off, publish empty? | Never on open/change (nothing to clear); **empty publish on flip-off and full publish on flip-on** — clients keep the last set otherwise |
| 5 | Diagnostic shape | `severity=Error`, `source="mylang"`, no `code`; message = the recorded string, verbatim |
| 6 | Parse failures | No diagnostics — the empty document has empty `type_errors`; syntax diagnostics are a different (unplanned) feature |
| 7 | Which errors? | All of `type_errors`, unfiltered — the audit found no false positives to warrant a suppression list; add filtering only if a real one appears |
| 8 | Tests | Extend the LSP suite + the smoke; no new make target, no new dependencies, no corpus/golden churn |