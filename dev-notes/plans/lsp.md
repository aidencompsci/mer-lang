# LSP plan

Status: **implemented** — L-1/L-2/L-3 all landed (`src/positions.py`
correlation, `src/lsp/{documents,queries,server}.py`,
`tests/positions_test.py`, `tests/lsp_queries_test.py`,
`make test-positions`, `make test-lsp`). This document was the TI-4
milestone of [the type-inference plan](type-inference.md) — its pay-off
layer — plus the `positions.py` correlation it depends on (codegen plan
M7). TI-5 (opt-in diagnostics) has since landed — see [the
diagnostics plan](diagnostics.md), which took this file's `server.py`
through its one post-L-3 change (flag state, publish-on-rebuild,
`didChangeConfiguration`).

## Goal

A language server over `parse → correlate → resolve → infer`, answering:

- **hover** on a name → `name: Type` (`user: User`, `double: fn(int) int`);
  on a member access → the field type (`age: int`) or the external module
  member's signature/type (`init_window(width: int, height: int, title: str) -> None`,
  `RAYWHITE: Color`); on any expression → its inferred type (external
  classes render with their module path, e.g. `mouse: pyray.Vector2`)
- **member completion** after `.` → the receiver type's fields + methods,
  the FREE methods for a primitive or external receiver, the public members
  of an imported Python module (`use "pyray"` → `pyray.`), or an external
  class's fields/methods (`mouse.` after `pyray.get_mouse_position()`)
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

### The correlation mechanism (as landed)

The transformer (`ast_utils.create_transformer`) is what turns raw into
transformed, bottom-up: each `Ast` subclass gets a `snake_case` callback
(`v_args(inline=True)` → `cls(*children)`), each `AsList` subclass packs
children into a list (`cls(children)`), and terminal types (`IDENT`,
`INT`, …) map their `Token` to `Ident`, `Int`, …. The callbacks land as
`_VArgsWrapper` objects carrying a `visit_wrapper` attribute — which is
why `parse_with_positions` builds a *fresh* transformer (the cached one's
callbacks must not be re-wrapped in place per parse; wrapping mutates the
same `_VArgsWrapper` slot).

**The trick:** the transformer callbacks are just attributes on the
`Transformer` object — and `Transformer._call_userfunc` looks them up with
`getattr(self, tree.data)`. A recording pass can *re-wrap* each callback:
call through to the original, then record the constructed value's span
before returning it. Terminal callbacks (`IDENT` → `Ident`, a plain
`str` subclass) wrap the same way with the token's own coordinates.

Concretely, the recorder that landed:

```python
class PositionRecorder:
    def __init__(self) -> None:
        self.spans: dict[int, Span] = {}

    def wrap_terminal(self, callback) -> Callable: ...  # record token span
    def wrap_rule(self, callback, inline: bool) -> Callable: ...  # union of children
```

driven from `grammar.py`'s `_wrap_recorder`, which mirrors
`create_transformer`'s own `getmembers` walk (`camel_to_snake` name per
`Ast` subclass; `inline=not issubclass(cls, AsList)`; terminal callbacks
by their `ToAst` class-attribute names) — no per-node hand-written
wrapper, so a newly added AST node gets positions for free, which is the
same guarantee grammar generation gives. The recorder is *not* a
`ToAst` subclass: it wraps the already-built transformer's callbacks in
place, and `parse_with_positions` builds a fresh transformer per call
(the cached plain `parse` transformer stays untouched).

**The `AsList` wrinkle (flagged, landed as union-of-children):** an `al`
callback receives the children *as a list* — not nodes — so a tree node's
span cannot come from its own token coordinates (LALR `Tree.meta` stays
empty) and is instead the union of its already-recorded children's spans,
computed bottom-up. Rules matching zero tokens get no span (never
cursor-hit); the checkpoint test proves the pairing is right: every
name's span slices out of the source as exactly that name's string.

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

Error tolerance: a document whose text fails to parse yields the *empty*
document (`module=None`, no spans, empty maps) — the store builds it on
open/change of broken text, and every query over it returns `None`/`[]`
without raising. That is the placeholder contract, and the query suite
tests it. (The build catches the parse exception; it does not keep the
previous document — a rebuild is a rebuild.) The generated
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
    # node_at → references[id(node)] *or* definitions[id(node)] — uses and
    # fn-def names live in references; every other definition site (let
    # bindings, type names, args) only in definitions

def definition_location(doc: Document, sym: Symbol) -> Span | None
    # the symbol's defining name node's span — Symbol.node *is* that node

def references_of(doc: Document, sym: Symbol) -> list[Span]
    # every name node whose symbol (references-or-definitions) is sym;
    # definition site included (LSP convention)

def hover_markup(doc: Document, pos: Position) -> str | None
def member_completions(doc: Document, pos: Position) -> list[str]
```

`node_at` is the one real algorithm: spans nest (an `Expression` contains
its `InfixOperatorExpression` contains its `Ident`s), so the innermost
containing span wins, with ties broken toward name nodes. A linear scan
over `positions.spans` is fine at corpus scale — no interval tree in v1,
but the doc should say so explicitly rather than leave it implied.

`member_completions` repairs the text before re-parsing: `user.|` and
`user.|ag` cannot parse, so the partial word after the last `.` before the
cursor is dropped, the line cut at the `.`, and the *repaired* document's
maps answer — member lookup reads `field_types`/`methods` keyed by the
repaired parse's symbol ids, so the members must be read off the repaired
document, not the original.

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
signature help, which `FuncType.params` already supports — signature
help has since landed via [its own plan](signature-help.md);
identifier-list completion stays deferred).

### Per feature, against the maps

| feature | reads | notes |
|---|---|---|
| hover | `references` *or* `definitions` → `symbol.type_` (kind as fallback); dot-chain member → `field_types` (local), `modules.module_member` (external module signature/type/doc), or `modules.module_class_member` (external class field/method); else `expr_types[id(node)]` | `format_type`; `Unknown` renders as kind-only / no hover |
| member completion | repaired prefix-parse; receiver = innermost typed expr ending at the `.` → `typed.field_types` + `resolved.methods` (`INSTANCE` + `CLASS`; FREE for primitive and external receivers) | `TypeRef` → definition's fields + methods; `Primitive` → FREE methods named for that primitive; `ModuleType` → the module's public names (`codegen/external_modules.py`: `.pyi` stub/source AST on `sys.path`, cached; runtime `dir()` only for builtin/frozen/extension modules, output captured); `ExternalType` → external class fields/methods + FREE methods whose receiver annotation was qualified with the matching module path (`pyray.Vector2`); anything else → `[]` |
| go-to-definition | `symbol_at` → its `Symbol` → `Symbol.node`'s span | works from definition sites too (both maps consulted) |
| references | every name node whose `symbol_at` result `is` the symbol | definition site included (LSP convention) |

### Markup

Hover returns `MarkupContent(kind=Markdown, value=f"```mylang\n{src}\n```\n{type}")`
— a fenced block with the source text and the type on the next line,
matching the type-inference doc's rendering (`user: User`). Keep the
language tag `mylang`; unknown-language fences render as plain text
everywhere, no client-side setup needed.

## Module layout

```
src/
  positions.py            # Span/Position/PositionMap + PositionRecorder
  grammar.py              # + Grammar.parse_with_positions + _wrap_recorder
  parsing.py              # + parse_*_with_positions
  lsp/
    __init__.py           # empty (package marker)
    documents.py          # Document, build_document, DocumentStore
    queries.py            # node_at, symbol_at, hover_markup,
                          # definition_location, references_of, member_completions
    modules.py            # re-exports codegen.external_modules for LSP
    server.py             # LanguageServer + @feature handlers, stdio entry
tests/
  positions_test.py       # the L-1 checkpoint suite
  lsp_queries_test.py     # the L-2/L-3 feature suite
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

- **L-1 — Correlation (`positions.py` real).** ✅ Done. `PositionRecorder`
  (`wrap_terminal`/`wrap_rule`, driven from `grammar.py`'s
  `_wrap_recorder` mirroring `create_transformer`'s walk),
  `Grammar.parse_with_positions`, `parsing.parse_*_with_positions`,
  `tests/positions_test.py` green (every name's span slices to its own
  string, corpus-wide; positions path equals plain parse).
- **L-2 — Document store + queries.** ✅ Done. `documents.py` (`Document`,
  `build_document`, `DocumentStore`), `queries.py` (`node_at`,
  `symbol_at` consulting both `references` *and* `definitions` — non-fn
  definition sites aren't references; `hover_markup`,
  `definition_location`, `references_of`, `member_completions` with the
  prefix-parse repair). `TypedModule` grew `def_nodes`/`field_types`
  fields (frozen from infer's `_Acc`) so member lookup doesn't reach into
  infer's privates. `lsp_queries_test.py` green.
- **L-3 — Server.** ✅ Done. `server.py`: pygls 2.x `LanguageServer`,
  lsprotocol types, stdio (`python -m src.lsp.server`), `build_server`.
  Verified with a headless JSON-RPC smoke: initialize capabilities
  advertise hover/definition/references/completion with Full sync
  (`change: 2`), and all four features answer correctly over the wire.
  `test-lsp` is the query suite (no pygls import); the editor smoke is
  the user's.

## Decisions register

| # | Question | Decision |
|---|---|---|
| 1 | Correlate raw→transformed how? | Recording transformer subclassing `ToAst`, built by the same reflection `create_transformer` uses — new AST nodes get positions for free |
| 2 | Incremental updates? | None — full rebuild per change; corpus files are interactive-scale (Full sync) |
| 3 | Parse-failure documents? | Empty answers (`None`/`[]`), never raise; Earley editor path is future work |
| 4 | Completion scope | Member completion only in v1; scope-symbol identifier completion deferred — signature help landed later via [its own plan](signature-help.md) |
| 5 | Diagnostics | Not wired here — TI-5, behind a `workspace/configuration` flag, unchanged from the type-inference plan |
| 6 | Hover markup | Markdown fence (` ```mylang `), source text + type |
| 7 | Tests | Two new suites, zero corpus/golden churn, zero new test dependencies |
| 8 | External-module member completion | `ModuleType` + `ExternalType` (infer) with metadata from `codegen/external_modules.py`: static `.pyi`/`.py` AST lookup, cached; no module execution when a readable file exists. Builtin/frozen/extension fallback imports with stdout/stderr captured; failures yield `[]` |

These follow the register conventions of the two parent plans: settled
for v1, revisitable — #2 and #3 especially are expected to change if
files grow beyond corpus scale.