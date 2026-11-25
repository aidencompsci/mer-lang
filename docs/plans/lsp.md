# LSP plan

Status: planned, not implemented. This document is the TI-4 milestone of
[the type-inference plan](type-inference.md) — its pay-off layer — plus the
`positions.py` correlation it depends on (codegen plan M7). Everything
below rides on passes that already exist and are already tested:
`resolve`, `infer`, and the side-map pattern they share.

## Goal

A language server over `parse → correlate → resolve → infer`, answering:

- **hover** on a name → `name: Type` (`user: User`, `double: fn(int) int`);
  on any expression → its inferred type
- **member completion** after `.` → the receiver type's fields + methods
  (or the FREE methods for a primitive receiver)
- **go-to-definition** on a name → the source location of its defining
  symbol
- **find references** on a name → every source location that resolves to
  the same symbol

No compiling, no desugar, no emission. The server is a thin query layer
over the side-maps — the architecture codegen.md promised in "LSP
readiness": *the LSP is a query layer over `ResolvedModule` +
`PositionMap`, it never compiles.*

## Why positions are a prerequisite (and why they're subtle)

Every feature above starts the same way: *cursor position → node*.
Hover needs the node under the cursor; go-to-def needs the name node under
the cursor. But positions live on the **raw Lark tree** — `Token` objects
carry `line/column/end_line/end_column`, `Tree` objects carry
`meta.start_line` etc. — and everything semantic lives on the
**transformed dataclass tree**: `references` and `expr_types` are keyed by
`id()` of the pydantic nodes. Those are different objects; the
transformer *rebuilds* every node from the raw children.

So someone must walk both trees in lockstep and record, for each
transformed node, the raw span it came from — exactly the side-map
`src/positions.py` already declares:

```python
@dataclass(frozen=True)
class PositionMap:
    spans: Mapping[int, Span]   # id(node) -> Span
```

### Lark's position semantics (verified against 1.3.1)

All of Lark's line/column numbers are **1-based**, and `end_column` /
`end_column`-style end positions are **exclusive** — a two-character
token at line 2, column 7 reports `column=7, end_column=9`.
`Position`/`Span` in `positions.py` are 0-based, so correlation is
`line-1, column-1` on both ends. `Tree.meta` can be `empty` (a
nonexistent meta) when a rule matched no tokens — e.g.
`generics_definition` on a non-generic `fn` — those correlate to a span
covering zero tokens and are simply never hit by a cursor inside them.

### The correlation mechanism

The transformer (`ast_utils.create_transformer`) is what turns raw into
transformed, bottom-up: each `Ast` subclass gets a `snake_case` callback
(`v_args(inline=True)` → `cls(*children)`), each `AsList` subclass packs
children into a list, and terminal types (`IDENT`, `INT`, …) map their
`Token` to `Ident`, `Int`, ….

**The trick:** the transformer callbacks are just methods on a plain
`Transformer` object — and `Transformer._call_userfunc` looks them up with
`getattr(self, tree.data)`. A *recording subclass* can wrap each callback:
transform children as usual, then record `spans[id(new_node)] = span_from(raw_tree.meta)`
before returning it. Terminal callbacks (`IDENT` → `Ident`, a plain
`str` subclass) wrap the same way with the token's own coordinates.

Concretely, a `PositionRecorder(ToAst)` subclass:

```python
class PositionRecorder(ToAst):
    """ToAst, but every constructed node also records its raw-tree span
    into `spans` — the correlation LSP needs (codegen plan M7)."""
    def __init__(self):
        self.spans: dict[int, Span] = {}

    # wrap every Ast subclass callback the transformer machinery uses
```

Built generically — the same reflection `create_transformer` uses
(`getmembers` of the module, `issubclass(obj, Ast)`) can *re-wrap* each
callback after `create_transformer(ast_models, PositionRecorder())` has
set it — no per-node hand-written wrapper, so a newly added AST node gets
positions for free, which is the same guarantee grammar generation gives.

**Open risk (flagged, not blocking):** `AsList` subclasses instantiate
with the children *as a list* — a fresh `list` object each time, not a
node — and `at` (single-child) classes may pass a child through
*unchained* (e.g. an `Expression` wrapping one `InfixOperatorExpression`
is a new node, but a rule whose callback *returns* an existing child
keeps that child's identity, not a copy). The recorder must therefore
record the span of the *constructed* object only when construction
happened in the callback, and derive nested spans from the raw tree
walk, not from assumption. The milestone has a checkpoint test (below)
that every `Ident` in a parsed module has a non-empty span — identity
edge cases surface there, not in the LSP.

**`Grammar.parse` gains a sibling:**

```python
@cache
def get_grammer() -> Grammar: ...

class Grammar:
    def parse(self, text: str) -> Start                      # unchanged
    def parse_with_positions(self, text: str) -> tuple[Start, PositionMap]
```

`parsing.py` gains `parse_file_with_positions` /
`parse_string_with_positions` alongside the existing functions. The plain
`parse` path is **byte-for-byte unchanged** — the recording transformer
only wraps, never alters construction — so `make test`, `test-compile`,
`test-golden`, and every fixture are untouched. That is the regression
bar for this whole plan.

## Document state

`src/lsp/documents.py`:

```python
@dataclass(frozen=True)
class Document:
    text: str
    module: Start
    positions: PositionMap
    resolved: ResolvedModule
    typed: TypedModule
```

`Documents` = a `dict[uri, Document]`, rebuilt **whole** on every change
notification (`textDocument/didOpen`, `didChange`, `didClose`):
re-parse, re-correlate, re-resolve, re-infer. No incremental anything.
The corpus files are dozens of lines; the type-inference plan already
priced this ("cheap enough to redo on every keystroke for corpus-sized
files"). Full sync (`TextDocumentSyncKind.Full`) — the client sends whole
text every change; no need for range edits.

Error tolerance: a document whose text fails to parse raises out of
`parse_string`; the document store catches that, keeps the old document
(if any — first open of a broken file yields an *empty* placeholder), and
serves empty answers (`None`/`[]`) from it until the next change fixes
the syntax. Hover/completion/def/references on a placeholder never
raise — that is their contract, and the query suite tests it. The generated
grammar-as-data trick (rebuilding the same grammar string with
`parser="earley"` for the editor path — codegen.md's "grammar-as-data
pays off a second time") is noted as a *future* upgrade, not v1: LALR
corpus parse times are already interactive-scale, and half-written files
simply yield the empty document.

## The query core

`src/lsp/queries.py` — the part worth testing without a server attached
(pygls handlers stay one-liners; all logic lives here, so
`tests/lsp_queries_test.py` exercises it directly):

```python
def node_at(doc: Document, pos: Position) -> Ast | None
    # innermost node whose span contains pos; prefer name nodes
    # (Ident/FcallIdent/StructInitIdent) over their ancestors

def symbol_at(doc: Document, pos: Position) -> Symbol | None
    # node_at → references[id(node)]; None if the node is a
    # definition *name* (definitions aren't in `references`)

def definition_location(doc: Document, sym: Symbol) -> Location | None
    # the symbol's defining node's span — via definitions/def_nodes;
    # a LOCAL's defining node is its let/arg/match-bind site

def references_of(doc: Document, sym: Symbol) -> list[Location]
    # scan references for every name node resolving to sym
```

`node_at` is the one real algorithm: spans nest (an `Expression` contains
its `InfixOperatorExpression` contains its `Ident`s), so the innermost
containing span wins, with ties broken toward name nodes. A linear scan
over `positions.spans` is fine at corpus scale — no interval tree in v1,
but the doc should say so explicitly rather than leave it implied.

## Handlers

`src/lsp/server.py` — pygls 2.x API (`from pygls.lsp.server import
LanguageServer`, lsprotocol types):

```python
server = LanguageServer("mylang-lsp", "0.1.0")

@server.feature(TEXT_DOCUMENT_HOVER)
def hover(ls, params: HoverParams) -> Hover | None: ...

@server.feature(TEXT_DOCUMENT_COMPLETION)
def completion(ls, params: CompletionParams) -> CompletionList | None: ...

@server.feature(TEXT_DOCUMENT_DEFINITION)
def definition(ls, params: DefinitionParams) -> list[Location] | None: ...

@server.feature(TEXT_DOCUMENT_REFERENCES)
def references(ls, params: ReferenceParams) -> list[Location] | None: ...

@server.feature(TEXT_DOCUMENT_DID_OPEN / DID_CHANGE / DID_CLOSE)
def did_open/change/close(ls, params): ...   # documents.py upkeep
```

Handler bodies are mechanical: params → `Position` → query → lsprotocol
type. `didOpen`/`didChange` rebuild the document; `didClose` drops it.
Completion filters by the trigger: after `.` it's member completion;
otherwise (v1) it returns nothing — **identifier-list completion from
scope symbols is explicitly out of scope for v1** (deferred alongside
signature help, which `FuncType.params` already supports if wanted
later).

### Per feature, against the maps

| feature | reads | notes |
|---|---|---|
| hover | `references` → `symbol.type_`; fallback `expr_types[id(node)]` | `format_type`; `?` renders as no type (`None` hover) |
| member completion | receiver = node just before the `.`; its `expr_types` entry → fields via the def's annotations, methods via `methods` (`INSTANCE` + `CLASS`; FREE only for primitive receivers) | `TypeRef` → definition's fields + methods; `Primitive` → FREE methods named for that primitive; anything else → `[]` |
| go-to-definition | `references[id(node)]` → its `Symbol` → defining node span | a definition-site name node resolves in `references` too (name → its own symbol) — verify in the checkpoint test, not assumed |
| references | reverse of `references` | include the definition site itself as a reference (LSP convention) |

### Markup

Hover returns `MarkupContent(kind=Markdown, value=f"```mylang\n{src}\n```\n{type}")`
— a fenced block with the source text and the type on the next line,
matching the type-inference doc's rendering (`user: User`). Keep the
language tag `mylang`; unknown-language fences render as plain text
everywhere, no client-side setup needed.

## Module layout

```
src/
  positions.py            # + PositionRecorder + correlate(); existing types unchanged
  parsing.py              # + parse_*_with_positions
  lsp/
    __init__.py           # exports LanguageServer factory: build_server() -> LanguageServer
    documents.py          # Document, DocumentStore
    queries.py            # node_at, symbol_at, definition_location, references_of
    server.py             # LanguageServer + @feature handlers
tests/
  lsp_queries_test.py     # the checkpoint suite (see Tests)
examples/                 # untouched — LSP adds no corpus files, no goldens
```

Import direction: `src/lsp/` imports from `positions`, `parsing`,
`codegen.{context,resolver,types,infer}` — never the reverse; `lsp` is a
leaf consumer, like `cli_*` before it.

## Server plumbing

- stdio (the default every editor speaks); `build_server()` returns the
  configured `LanguageServer`, `python -m src.lsp.server` runs it via a
  `__main__` guard in `server.py`
- capabilities declared in `initialize` response handling (pygls builds
  this from registered features; nothing hand-rolled)
- `workspace/configuration` read for the diagnostics flag — **not in
  v1**. TI-5 (opt-in diagnostics) stays pending per the type-inference
  plan; this plan wires no `type_errors` publishing. When TI-5 lands,
  the flag reads `workspace/configuration` and flips diagnostics on —
  the *only* planned change to `server.py` after this plan.
- no logging policy beyond pygls defaults in v1

## Tests

No corpus files change — `tests/examples/` and its goldens are untouched.
Two new suites:

**`tests/positions_test.py`** (the M7 checkpoint):
- parse a fixture with `parse_string_with_positions`; assert **every**
  `Ident`/`FcallIdent`/`StructInitIdent` reachable from the `Start` has a
  span in the map, and that each such span, sliced out of the source
  text, equals the name's string (the strongest identity check: it
  proves the correlation paired the right raw token with the right
  transformed node)
- assert the span of a known top-level `fn` name is exactly
  `line 0, col 3..7`-style precise (hand-computed on a small string)
- assert `Grammar.parse` (plain) output on the same string equals the
  tuple path's `Start` (equality — pydantic dataclasses compare by
  value) — the recording transformer perturbed nothing

**`tests/lsp_queries_test.py`** (the feature suite — pygls not required
to import it, keeping the test dependency surface at zero):
- hover: `let user = User{age: 10}` in a probe fn; cursor on `user` →
  `User`; cursor on `User` (the type position) → the definition-site
  rendering; cursor on `10` → `int`
- member completion: `user.` + cursor → contains `age`, plus `User`'s
  INSTANCE/CLASS methods; `5.` → the `int` FREE methods (`double`, …)
- go-to-definition: cursor on `double` in `5.double()` → the location of
  `fn double`'s name
- references: cursor on `User` in `User{age: 10}` → includes the
  `type User` name and every other `User` occurrence
- empty document (parse failure) → all queries return `None`/`[]`
  without raising

`make test-positions`, `make test-lsp` targets mirror the house pattern;
`make test` / `test-compile` / `test-golden` / `test-infer` must stay
green and byte-identical throughout — **that is the regression bar**,
same as every prior milestone.

## Milestones

- **L-1 — Correlation (`positions.py` real).** `PositionRecorder`,
  `parse_*_with_positions`, `positions_test.py` green, plain `parse`
  byte-identical (`make grammar-print`, `make test`, `test-compile`,
  `test-golden` unchanged). *This is codegen plan M7, landing here.*
- **L-2 — Document store + queries.** `documents.py`, `queries.py`,
  `lsp_queries_test.py` green. No server yet — queries testable bare.
- **L-3 — Server.** `server.py` handlers over `queries`, `build_server`,
  stdio entrypoint. Manual smoke: point an editor at
  `python -m src.lsp.server` (or a headless client script in the test
  suite if pygls's testing utilities make it cheap) and hover on a corpus
  file. CI-style verification is the query suite; editor smoke is the
  user's.

## Decisions register

| # | Question | Decision |
|---|---|---|
| 1 | Correlate raw→transformed how? | Recording transformer subclassing `ToAst`, built by the same reflection `create_transformer` uses — new AST nodes get positions for free |
| 2 | Incremental updates? | None — full rebuild per change; corpus files are interactive-scale (Full sync) |
| 3 | Parse-failure documents? | Empty answers (`None`/`[]`), never raise; Earley editor path is future work |
| 4 | Completion scope | Member completion only in v1; scope-symbol identifier completion + signature help deferred |
| 5 | Diagnostics | Not wired here — TI-5, behind a `workspace/configuration` flag, unchanged from the type-inference plan |
| 6 | Hover markup | Markdown fence (` ```mylang `), source text + type |
| 7 | Tests | Two new suites, zero corpus/golden churn, zero new test dependencies |

These follow the register conventions of the two parent plans: settled
for v1, revisitable — #2 and #3 especially are expected to change if
files grow beyond corpus scale.