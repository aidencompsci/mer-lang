# Signature help plan

Status: **planned** — SH-1/SH-2 below, not yet implemented. This is the
first of the two features [the LSP plan](lsp.md) deferred in its decision
#4 ("signature help ... deferred"), alongside identifier-list completion
(which stays deferred). It consumes only things that already exist:
declared `FuncType`s from the inference pre-pass, the `references` map,
and the positions correlation.

## Goal

While the cursor sits inside a call's parentheses, show that call's
signature — parameters with their types and the return type — with the
parameter the cursor is in highlighted:

```
let msg = greet(user, |)
```

pops up

```
greet(self: User, greeting: string) -> string
                 ^^^^^^^^^^^ active
```

through `textDocument/signatureHelp`. No new analysis: the callee's
`FuncType` is declared (annotations only, computed by the signature
pre-pass), never inferred from bodies — the same partial-by-design
stance as everything else. `Unknown`/missing annotations render as
they do in hover.

## Design

### The query core stays pygls-free

`queries.py` gains one function (house rule from L-2):

```python
def signature_help(doc: Document, pos: Position) -> SignatureHint | None
```

where `SignatureHint` is a small pydgs-free record — plain dataclass in
`queries.py`, not lsprotocol (the translation to
`lsp.SignatureHelp` happens in `server.py`, same split as
`type_diagnostics` → `Diagnostic`):

```python
@dataclass(frozen=True)
class SignatureHint:
    label: str                    # "greet(self: User, greeting: string) -> string"
    params: tuple[str, ...]       # labels of each parameter, for highlighting
    active: int | None            # index of the parameter the cursor is in
```

`label` renders with `format_type(FuncType)`'s pieces — parameter
*names* come from the definition's `FunctionArg.name`s (joined with
their annotation types), return from `FuncType.ret`. `format_type`
alone isn't enough: it drops names (`fn(User, string) string`); the
hint wants `greet(self: User, greeting: string) -> string`. So the
label is assembled per-callee from the definition node
(`typed.def_nodes`/`definitions` → `FunctionDefinition.args`), not from
the `FuncType` tuple alone.

### Which call, which callee

A cursor is "in a call" when the innermost enclosing node is a
`FunctionCallExpression` (plain `f(...)` — its `name` is an `FcallIdent`,
`references` → symbol → `type_` is the callee's `FuncType`) **or** a
`DotChainCallContinuation` (chain calls: `user.get_age(...)`,
`5.double(...)`). For chains, the callee is the member function:

- receiver `TypeRef` → `methods`-bound INSTANCE/CLASS fn named by the
  chain's member — same lookup `_methods_of` does, resolved to the fn's
  symbol → `type_`
- receiver `Primitive` → the FREE fn named for that primitive (the
  037 sugar) → `type_`

Callee's `type_` missing or not a `FuncType` (a `let`-bound callable,
annotation-less fn) → `None`, no hint. Same non-answer for
`SymbolKind` mismatches and any lookup miss — every failure mode is
"no hint", never a raise. Empty document → `None` (placeholder
contract).

### The active parameter index

Count **top-level commas** in the original text between the call's
`(` and the cursor, skipping nesting (`(`, `[`, `{`) and string
literals — the same depth discipline the corpus's expressions need.
That count *is* the index (0 = before the first comma). Named args
(`name: expr`) are v1-ignored for index purposes: the comma count
still addresses them positionally, which is wrong only when named args
precede positional ones — acceptable, noted in the register. Index past
the last parameter (trailing-comma or over-arity cases) → `active=None`
(hint still shows, nothing highlighted — over-arity is the diagnostics
flag's business, not signature help's).

### Mid-typing: the repair

`greet(user,` / `greet(` don't parse — the full document fails, the
empty document answers nothing. So signature help needs the
member-completion repair pattern, adapted:

Scan backwards from the cursor tracking depth (strings, brackets) to
find the **innermost unclosed `(`** before it, and the identifier
immediately before that `(`. If the document *does* parse, skip all
this — the span walk above is authoritative. If it doesn't:

1. repair candidate: `text[:open_paren] + ")" + text[cursor:]` —
   splice the partial argument list shut, keep the trailing text
   (later definitions survive, so forward references still resolve)
2. if that also fails to parse: `text[:open_paren] + ")"` — truncate
   at the open paren; the callee's definition is virtually always
   earlier in the file, and a wrong-empty answer is the failure mode,
   never a crash

Then re-run `parse → resolve → infer` on the repaired text (the
`_receiver_doc_at` pattern, factored shared if it stops paying rent as
a closure), find the call whose span contains the cursor, read its
callee — and take the comma count from the **original** text (the
repaired args are gone by construction).

The repaired document is throwaway: it exists only to resolve the
callee symbol. No caching, no store entry.

### The server handler

```python
@server.feature(lsp.TEXT_DOCUMENT_SIGNATURE_HELP)
async def sig_help(ls, params) -> lsp.SignatureHelp | None
```

pygls is the sole lsprotocol touchpoint: `SignatureHint` →
`lsp.SignatureHelp(signatures=[lsp.SignatureInformation(
    label=hint.label,
    parameters=[lsp.ParameterInformation(label=p) for p in hint.params],
)], active_signature=0, active_parameter=hint.active)`.

**No `workspace/configuration` round-trip** — signature help is not
the diagnostics flag's business (decision #2). Plain sync-handler
safety applies: the handler does no server→client requests, so it can
stay sync; only the flag-reading handlers need `async def` (the
diagnostics plan's verified constraint).

No trigger characters registered in v1 — clients fire signature help
on their own keymaps (`(`, `,` for Neovim's builtin), and the LSP
default is client-driven. If testing shows the builtin doesn't fire
without server-declared triggers, adding `["(", ","]` to
`SignatureHelpOptions` is a one-line follow-up, noted in the register.

## Module layout

```
src/lsp/queries.py     # + SignatureHint, signature_help(doc, pos)
src/lsp/server.py      # + TEXT_DOCUMENT_SIGNATURE_HELP handler
docs/lsp-features.md   # checkbox flips when it lands
```

No changes to `infer.py`, `types.py`, `documents.py`, the corpus, or
any golden. Import direction untouched (`queries.py` imports
`positions`/`codegen` only; `server.py` the sole pygls touchpoint).

## Tests

**`tests/lsp_queries_test.py`** (extended, the LSP feature suite):

- plain call, cursor mid-first-arg → hint with full label (names +
  types + return), `active=0`; mid-second-arg → `active=1`
- chain call `user.get_age(|` → the method's signature (receiver-implicit
  `self` included); FREE sugar `5.double(|` → the FREE fn's signature
- over-arity cursor (past the last comma, extra arg) → hint with
  `active=None`
- `Unknown` callee (annotation-less fn) → `None`
- cursor **outside** any call (plain name, `let` rhs end) → `None`
- broken text with a repairable call (`greet(user,` cut) → hint via
  the repaired doc, `active` from the original comma count
- broken text with no enclosing call → `None`; empty document → `None`
- named-arg call: hint shows, `active` counts positionally (the
  documented approximation)

**`.smoke_lsp.py`**: `textDocument/signatureHelp` over the wire —
initialize capabilities advertise it; a request inside a known call
returns the label/params/active-parameter JSON; a request outside any
call returns `null`.

Regression bar, unchanged: `make test`, `test-compile`,
`test-golden`, `test-infer`, `test-positions`, `test-lsp` green and
byte-identical; zero corpus churn.

## Milestones

- **SH-1 — Query core.** `SignatureHint` + `signature_help` in
  `queries.py`: span walk for parseable docs (which call, which callee,
  comma count), chain/FREE callee resolution, the two-step repair for
  mid-typing, all failure modes → `None`. Suite extensions above.
  Shippable alone (pure, server-agnostic).
- **SH-2 — Server wiring.** `TEXT_DOCUMENT_SIGNATURE_HELP` handler,
  `SignatureHint` → lsprotocol translation, smoke round-trip.
  `docs/lsp-features.md` checkbox flips.

## Decisions register

Settled for v1, revisitable — house convention.

| # | Question | Decision |
|---|----------|----------|
| 1 | Label shape | Assembled from the definition's `FunctionArg` names + annotation types + return — `format_type` alone drops names; definitions via `def_nodes` |
| 2 | Behind a flag? | **No** — signature help is noise-free by construction (a hint appears only inside a call you're writing); no `workspace/configuration` read |
| 3 | Named args → active index | Positional comma count, v1 — wrong only when named args precede positional; revisit if the corpus grows one |
| 4 | Over-arity cursor | `active=None` (hint without highlight); arity errors are the diagnostics flag's territory |
| 5 | Mid-typing repair | Splice-shut `text[:paren] + ")" + text[cursor:]`, fall back to truncate-at-paren; repaired doc is throwaway, comma count from the *original* text |
| 6 | Trigger characters | None declared in v1 (client-driven); add `["(", ","]` to `SignatureHelpOptions` only if editor testing shows the builtin doesn't fire |
| 7 | Tests | Extend the LSP suite + the smoke; no new make target, no new dependencies, no corpus/golden churn |