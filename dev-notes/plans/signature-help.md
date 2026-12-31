# Signature help plan

Status: **implemented** — SH-1 (query core: `SignatureHint` +
`signature_help` in `src/lsp/queries.py`, suite extensions in
`tests/lsp_queries_test.py`) and SH-2 (`TEXT_DOCUMENT_SIGNATURE_HELP` in
`src/lsp/server.py`, `.smoke_lsp.py` round-trip) all landed; the six
suites green and byte-identical, zero corpus churn. This is the first of
the two features [the LSP plan](lsp.md) deferred in its decision #4,
alongside identifier-list completion (which stays deferred). It consumes
only things that already exist: declared `FuncType`s from the inference
pre-pass, the `references` map, and the positions correlation.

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
(`definitions[id(fn.name)] is symbol` → `FunctionDefinition.args`; the
types-only `def_nodes` map doesn't cover functions), not from the
`FuncType` tuple alone. For a `let`-bound lambda
(`definitions[id(ident)] is symbol` → `VarDeclaration.expr` →
`LambdaExpression.params`), parameter names come from the lambda's bare
parameter list.

### Which call, which callee

A cursor is "in a call" when it sits inside a call's parentheses.
Spans can't answer containment alone: the literal `(` `)` tokens record
no spans (an empty-args call's span *is* its name's), so as landed each
`FunctionCallExpression`'s argument region is bounded **textually** —
the `(` after the callee name's span, and its matching `)`. The
innermost such region around the cursor is the call.

The callee lookup is uniform across call forms: a chain call's
`call.name` is the same `FcallIdent` the resolver records in
`references`, so `references[id(call.name)] → symbol → type_` covers
plain calls (`f(...)`), method calls (`user.get_age(...)`, the
INSTANCE/CLASS binding's fn), and FREE sugar (`5.double(...)`, the
renamed fn) — one lookup, no per-form walks.

Callee's `type_` missing or not a `FuncType` (an unannotated
non-function binding, annotation-less fn with no signature) → `None`, no
hint. A `let`-bound lambda does have an inferred `FuncType` (bare params
`Unknown`) and gets a hint with its parameter names. Same non-answer for
`SymbolKind` mismatches and any lookup miss — every failure mode is "no
hint", never a raise. Empty document → `None` (placeholder contract).

### The active parameter index

On a *parseable* document (as landed): the index is the count of the
call's argument **spans entirely at-or-before the cursor** — the AST
answers what comma-counting would, without text-scan fragility. Named
args (`name: expr`) are approximated positionally (decision #3) — an
empty trailing argument records no span, so it is never counted.
Index past the last parameter (over-arity) → `active=None` (hint still
shows, nothing highlighted — over-arity is the diagnostics flag's
business, not signature help's).

**Receiver-implicit calls** (as landed, register #8): a chain call
(`recv.f(args)` / `recv?f(args)`) passes its receiver as the callee's
first parameter (`self: T` / `type: T` / FREE sugar), so the caller's
explicit arguments start one parameter later — the active index is
offset by one, detected textually off the `.`/`?` before the callee
name. `user.get_age()` with nothing explicit left → `active=None`,
label still shown.

### Mid-typing: the repair

`greet(user,` / `greet(` don't parse — the full document fails, the
empty document answers nothing. So signature help needs the
member-completion repair pattern, adapted:

Scan the text tracking depth (strings, brackets) to find the
**innermost call-paren region around the cursor** — unclosed *or*
closed-but-unparseable (the trailing-comma case is grammar-legal for
empty args, so the closed variant exists) — and the identifier
immediately before its `(`. If the document *does* parse, skip all
this — the call walk above is authoritative.

1. repair candidate: `text[:open_paren] + "()" + text[cursor:]` —
   splice the partial argument list shut (the plan's draft wrote
   `")"` here, dropping the `(` — corrected on implementation), keep
   the trailing text (later definitions survive, so forward
   references still resolve)
2. if that also fails to parse: `text[:open_paren] + "()"` — truncate
   at the call; the callee's definition is virtually always earlier
   in the file, and a wrong-empty answer is the failure mode, never a
   crash

Then re-run `parse → resolve → infer` on the repaired text (the
`_receiver_doc_at` pattern), find the call at the splice point, read
its callee — and take the **top-level comma count** (nesting- and
string-aware) from the *original* text between the `(` and the cursor,
the repaired args being gone by construction.

The repaired document is throwaway: it exists only to resolve the
callee symbol. No caching, no store entry.

### The server handler

```python
@server.feature(lsp.TEXT_DOCUMENT_SIGNATURE_HELP)
def signature(ls, params) -> lsp.SignatureHelp | None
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
dev-notes/lsp-features.md   # checkbox flips when it lands
```

No changes to `infer.py`, `types.py`, `documents.py`, the corpus, or
any golden. Import direction untouched (`queries.py` imports
`positions`/`codegen` only; `server.py` the sole pygls touchpoint).

## Tests

**`tests/lsp_queries_test.py`** (extended, the LSP feature suite — all
landed):

- plain call, cursor mid-first-arg → hint with full label (names +
  types + return), `active=0`; mid-second-arg → `active=1`
- chain call `user.get_age(|` → the method's signature, `active=None`
  (receiver-implicit: nothing explicit left); FREE sugar `5.double(|`
  → the FREE fn's signature, same rule
- over-arity cursor (past the last comma, extra arg) → hint with
  `active=None`
- `Unknown` parameter types → bare name in the label, `?` never shown
- cursor **outside** any call (the let binding's name, a struct-init
  region) → `None`
- broken text with a repairable call (`greet(user,` cut) → hint via
  the repaired doc, `active` from the original comma count; the
  multiline-remainder splice and the truncate fallback both covered;
  a trailing empty arg (`greet(user, )`) is grammar-legal and answers
  through the normal path
- broken text with no enclosing call → `None`; empty document → `None`
- named-arg call: hint shows, `active` counts positionally (the
  documented approximation)

**`.smoke_lsp.py`** (landed): `signatureHelpProvider` advertised in
initialize; a request inside `user.get_age()` returns the
label/params/active-parameter JSON (`activeParameter: null`); a
request outside any call returns `null`; a didChange to unparseable
mid-typing text (`let m = 5.double(`) still answers through the
repair.

Regression bar, unchanged: `make test`, `test-compile`,
`test-golden`, `test-infer`, `test-positions`, `test-lsp` green and
byte-identical; zero corpus churn.

## Milestones

- **SH-1 — Query core.** ✅ Done. `SignatureHint` +
  `signature_help`/`_call_at`/`_hint_for`/the repair helpers in
  `queries.py`: textual call bounds (literal parens record no spans),
  argument-span index on parseable docs, receiver-implicit offset,
  uniform callee lookup, the splice-shut repair. Suite extensions
  above.
- **SH-2 — Server wiring.** ✅ Done. `TEXT_DOCUMENT_SIGNATURE_HELP`
  handler (plain sync — no server→client request), `SignatureHint` →
  lsprotocol translation, smoke round-trip. `dev-notes/lsp-features.md`
  checkbox flips with it.

## Decisions register

Settled for v1, revisitable — house convention.

| # | Question | Decision |
|---|----------|----------|
| 1 | Label shape | Assembled from the definition's `FunctionArg` names + annotation types + return — `format_type` alone drops names; the definition is found by matching the definition-site symbol (`definitions[id(fn.name)] is sym`) |
| 2 | Behind a flag? | **No** — signature help is noise-free by construction (a hint appears only inside a call you're writing); no `workspace/configuration` read |
| 3 | Named args → active index | Positional (argument spans at-or-before the cursor), v1 — wrong only when named args precede positional; revisit if the corpus grows one |
| 4 | Over-arity cursor | `active=None` (hint without highlight); arity errors are the diagnostics flag's territory |
| 5 | Mid-typing repair | Splice-shut `text[:paren] + "()" + text[cursor:]` (the draft's `")"` dropped the `(` — corrected), fall back to truncate-at-paren; repaired doc is throwaway, comma count from the *original* text |
| 6 | Trigger characters | None declared in v1 (client-driven); add `["(", ","]` to `SignatureHelpOptions` only if editor testing shows the builtin doesn't fire |
| 7 | Tests | Extend the LSP suite + the smoke; no new make target, no new dependencies, no corpus/golden churn |
| 8 | Receiver-implicit chains | `recv.f(args)` occupies param 0 — active index offset by one, detected textually off the `.`/`?` before the callee name; label keeps the full declared signature |