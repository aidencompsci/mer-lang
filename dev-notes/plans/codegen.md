# Codegen plan

Status: **implemented** — M1–M7 all landed (`src/codegen/{context,resolver,
desugar,match_lowering,preamble}.py`, `emit_code` on the nodes, all 37 corpus
files compile with byte-identical goldens; M7 positions landed via the
[LSP plan](lsp.md)). Only match lowering deviates from this document's
sketch: it lives in `match_lowering.py` as statement-level lowering, not a
desugar rewrite to `IfExpression` (see that module's docstring for why).
All design questions from the first draft are settled (see the
[Decisions register](#decisions-register) at the end).

## Goal

Turn a parsed `Start` into runnable code. First (and for now only) backend:
**Python source**, compiled and `exec`'d in-process. The pipeline must also
leave the door open for LSP support (see [LSP](#lsp-readiness)) without
building any of it yet.

## Design decisions already made

1. **Emission lives on the nodes.** Every AST dataclass gets an
   `emit_code(self, ctx: EmitContext) -> str` method, written directly under
   its fields. Grammar and emission change in the same edit — codegen's twin
   of the "grammar is generated, never hand-written" guarantee.
2. **Resolver and desugar are external passes.** Scoping and rewriting are
   whole-tree operations; they structurally cannot be node-local. They key
   their output off `id(node)` into side-maps, the house pattern.
3. **Nodes are never mutated.** Parse output is shared with the future LSP
   path (parse → positions → resolve). Desugar produces *new* nodes where it
   rewrites.
4. **Escape hatch (agreed, not urgent):** if a second backend ever appears,
   `emit_code` method bodies transfer almost verbatim into reflected
   `visit_<snake>` visitors, mirroring how `grammar.py` reflects over the
   models. Method-per-node is a staging decision, not a lock-in.

## Pipeline

```
Start ──resolve──▶ ResolvedModule ──desugar──▶ Start' ──emit_code──▶ Python source
        resolver.py                   desugar.py          ast_models.py
                                                     + ast_primitives.py

Python source ──exec──▶ run          (src/codegen/__init__.py)
```

`compile_module` runs all four stages over one `Start` instance. Because the
side-maps are keyed by `id(node)`, resolution output is valid only for the
exact tree it walked — one parse, one resolve, one desugar, one emit, in that
order, on the same objects.

## Module layout

```
src/
  ast_models.py            # unchanged role; + EmitsCode base + emit_code per node
  ast_primitives.py        # + emit_code on terminal classes
  codegen/
    __init__.py            # public API: compile_module, compile_string, compile_file, run_module
    context.py             # EmitContext, Scope, Symbol, SymbolKind, ResolvedModule
    resolver.py            # resolve(Start) -> ResolvedModule
    desugar.py             # typed rewrite passes
    preamble.py            # OPERATOR_TABLE, OPERATOR_HELPERS, PREAMBLE
  positions.py             # Span, PositionMap  (LSP groundwork; see below)
  cli_codegen.py           # mirrors cli_parsing.py
tests/
  compile_all_examples.py  # mirrors parse_all_examples.py
  examples/*.mylang        # existing corpus
  examples/*.expected       # expected stdout; absent ⇒ compile-only, don't run
```

**Import direction constraint:** `context.py` and `positions.py` must not
import from `ast_models.py` or `ast_primitives.py`. The nodes need
`EmitContext`/`Span` for their method signatures, so the context types cannot
need the nodes back — this is what makes methods-on-nodes possible without
circular imports. `context.py` types nodes only as `lark.ast_utils.Ast`.

## Stage 1: resolver

`resolve(module: Start) -> ResolvedModule`

One typed top-down walk that answers, for every name in the tree: *what is
this and where did it come from?* This is the semantic core, and it is the
same engine a future LSP needs (go-to-definition, references, completion) —
build it clean, because it outlives the Python backend.

What it must handle, concretely, against the current AST:

- **Name-class unification.** `Ident`, `FcallIdent`, and `StructInitIdent`
  are three lexer-level classes for one semantic thing (a name); all three
  resolve through the same `Scope.lookup`.
- **Scope introduction.** Module top level; `FunctionDefinition` (args + body);
  `LambdaExpression` (bare params + body, lexically capturing outer locals);
  `ExpressionBodyBlock`; `DestructuringPattern` via `VarDeclaration` /
  `ForBindingExpression`; each `MatchExpressionCase` body gets its own child
  scope (patterns bind — settled).
- **Definition sites.** `FunctionDefinition`, `TypeDefinition`,
  `TypeDefinitionTag`, `TypeDefinitionAlias` populate module scope;
  `FunctionArg`s and `let`-bound idents populate local scopes.
- **Failure mode.** An `Ident` with no binding is a resolver error carrying
  the node, not an emit-time crash. The LSP path will render these as
  diagnostics later.

Output (all in `context.py`, fully typed):

```python
class SymbolKind(Enum): FUNCTION | TYPE | TYPE_TAG | TYPE_ALIAS | LOCAL

@dataclass
class Symbol:
    name: str          # source-level name
    kind: SymbolKind
    scope: Scope
    node: Ast          # the defining node
    py_name: str       # emitted (mangled) name

@dataclass
class Scope:
    parent: Scope | None
    symbols: dict[str, Symbol]
    def declare(self, sym: Symbol) -> None
    def lookup(self, name: str) -> Symbol | None      # walks parents
    def is_visible(self, name: str) -> bool

@dataclass(frozen=True)
class ResolvedModule:
    scopes: Mapping[int, Scope]        # id(node introducing a scope) -> Scope
    references: Mapping[int, Symbol]   # id(Ident/FcallIdent/StructInitIdent) -> Symbol
    definitions: Mapping[int, Symbol]  # id(defining node) -> Symbol
```

Internally the walk fills a private mutable accumulator that is frozen into
`ResolvedModule` at the end. Note there is **no mangling logic in the
resolver**: `py_name` defaults to the source name; collision handling happens
at emit (see `EmitContext.mangled`).

**Match-case bindings (settled):** patterns *bind* variables, Rust-style. A
`MatchExpressionCase` whose pattern is an `Ident` that does not resolve to an
existing binding introduces that variable in a fresh scope for the case body;
a pattern that *does* resolve (or is a `Primitives` literal) is a comparison.
The resolver must therefore give each case body its own child scope, and
`lower_match` must emit both the comparison guard and the binding.

## Stage 2: desugar

Typed pure rewrites, one function per construct, in `desugar.py`:
`desugar_module(module: Start) -> Start`. Each rewrite takes and returns nodes
and never mutates inputs.

- **Compound assignment** — `expand_compound_assign(VarAssignment) -> VarAssignment`:
  `+=`, `-=`, `and=`, `or=`, … become plain `=` with an explicit
  `InfixOperatorExpression` / `InfixLogicalOperator` on the right. **Settled
  (v1):** chained targets (`a.b.c += 1`) re-evaluate the chain twice under
  this expansion; accept and document — no temp lowering in v1.
- **match lowering** — `lower_match(MatchExpression, ctx: DesugarCtx) -> IfExpression`:
  tag variants branch on discriminant (`isinstance` against the variant
  classes the backend emits); `Primitives` patterns become `==` comparisons;
  multi-pattern cases (`patterns` is a comma-repeater) become `or`-joined
  conditions. Unresolved `Ident` patterns *bind* (settled): the lowered
  branch both guards on the tag discriminant and binds the case's fresh scope
  variable to the scrutinee (a `ctx.fresh` temp hoists the subject so the
  guard and the binding evaluate it once).
- **Dot chains** — `flatten_dot_chain(DotChainExpression) -> Expression`:
  the `DotChain` / `DotChainItem` / continuation-class tangle (including the
  `.,?` optional-call form) rewrites into ordinary
  `FunctionCallExpression`/attribute expressions. This collapses five node
  types before emit ever sees them.
- **If/elif chains** stay as-is: `IfContinuation` maps to Python directly.
- **`?` annotations are NOT desugared.** The maybe-annotation syntax is a
  union type, not error-propagation sugar: `int?` means "maybe an int, maybe
  nothing"; `int?ErrType` means "maybe an int, otherwise a value of type
  `ErrType`" (written with no `!` — the error arm is part of the annotation
  itself, parsed by `TypeAnnotationError`). What does *not* exist yet is the
  value-level story: no way to construct absence or an error value, and no
  elimination rule. V1 therefore splits by what is decidable now:
  the resolver **checks annotation shape** (a `?`-annotation is well-formed;
  a named `ErrType` resolves to a type definition) so typos are caught and
  the future LSP can be honest; the backend **ignores `?` at emit**
  (`-> int?ErrType` compiles as `-> int`); and the gap is **documented**:
  programs may *declare* maybe-types but not *use* them, and no emitted
  program can produce absence or an error value. The deferred decision is
  the value representation (Python `None`? a wrapper? an exception class per
  `ErrType`?) and its elimination rule — `match` is the natural eliminator,
  which is one reason match-pattern binding semantics are settled now.

`DesugarCtx` carries only fresh-name generation for temporaries (lowering
`match` on complex scrutinees needs a temp for the subject expression) —
deliberately narrower than `EmitContext` so desugar and emit cannot depend on
each other's state.

## Stage 3: emit — `emit_code` on the nodes

### Base contract

```python
# ast_models.py
class EmitsCode:
    """Default so a newly added AST node fails on its first compile,
    never silently emitting nothing."""
    def emit_code(self, ctx: EmitContext) -> str:
        raise NotImplementedError(f"{type(self).__name__} defines no emit_code")
```

Every dataclass gains `EmitsCode` in its bases and an `emit_code` method under
its fields. Methods are pure: indentation, scope queries, mangled names all
come from `ctx`; nodes stay stateless (the Lark transformer constructs them,
and pydantic nodes are hostile to ad-hoc attributes anyway).

Because `EmitsCode` is a plain (non-dataclass) base and static-literal fields
(`open = "{"`) are class attributes, not dataclass fields, **grammar
generation is untouched**: `get_class_fields` and the reflection in
`grammar.py` see exactly what they see today. Verify with `make grammar-print`
diffing identical after the base is added — that's the first implementation
checkpoint.

### Terminals

Terminal classes in `ast_primitives.py` get `emit_code` the ordinary way:
`Ident` → `ctx.mangled(self)`; `Int`/`Float` → `repr`; `String` → quoted;
`Bool` → `"True"`/`"False"`; `FcallIdent`/`StructInitIdent` → same as `Ident`
(the resolver already unified them).

### `EmitContext`

```python
# src/codegen/context.py
@dataclass
class EmitContext:
    resolved: ResolvedModule
    operator_table: Mapping[str, str]
    indent: int = 0
    def indented(self) -> EmitContext        # indent + 1, shares resolved/tables
    def mangled(self, name: str) -> str      # def-site py_name, or collision-avoided local
    def symbol_for(self, node: Ast) -> Symbol  # raises KeyError with node repr
    def fresh(self, base: str) -> str        # unique temp name
```

Mutable per-compilation state (indent, fresh-name counter) lives here, not in
the frozen `ResolvedModule`.

### Backend fingerprint: `preamble.py`

The parts of Python that don't map operator-for-operator:

```python
OPERATOR_TABLE: Final[Mapping[str, str]] = {
    "+": "+", ..., "and": "and", "or": "or",
    "%%": "__mylang_irem",          # Nim-style irem: no Python operator
}
OPERATOR_HELPERS: Final[str] = "def __mylang_irem(a, b): ..."
PREAMBLE: Final[str] = OPERATOR_HELPERS  # grows: variant base classes, etc.
```

Everything in `OPERATOR_TABLE` that isn't a Python operator routes to a helper
call: `a %% b` → `__mylang_irem(a, b)`.

### Emission mapping per construct

| mylang | Python |
|---|---|
| `Start` | PREAMBLE + definitions in source order |
| `FunctionDefinition` | `def name(args):` + body |
| `TypeDefinition` | class with `__init__` |
| `TypeDefinitionTag` | base class + one variant class per `TagBodyVariant` |
| `TypeDefinitionAlias` | class alias / `TypeAlias`-style assignment |
| `UseStatement` | Python imports: `use "pyray"` → `import pyray` (`:` in the path maps to `.`, the last segment is the bound name: `"core:fmt"` → `import core.fmt as fmt`); `use "pyray" as alias` → `import pyray as alias`; binds a module symbol (`SymbolKind.MODULE`) in module scope. `extern` blocks from `everything.mylang` are not implemented — the Python backend imports Python packages (e.g. `use "pyray"` from the `raylib` PyPI package) directly |
| `ExpressionBodyBlock` | expression sequence: last expr is the value |
| `IfExpression` / continuations | conditional expression / `if`-`elif` |
| `ForExpression` | loop over an iterable, or while a `bool` condition is truthy (runtime dispatch in `__mylang_each`: the condition is passed as a thunk so a bool condition is re-evaluated each round, while an iterable is evaluated once and iterated directly); the expression's value is the last value of the body across all iterations, typed `T \| None` because the loop may run zero times (**settled**). Emission: temp accumulator initialized to `None`, body result assigned each iteration, temp is the value. `for` is the only loop keyword — there is no `while` keyword and none will be added (decisions register #7) |
| `BreakExpression` / `ContinueExpression` | Python `break` / `continue` statements; compile-time error when used outside a `for` body or in expression position |
| `MatchExpression` | (post-desugar) `IfExpression` chain — never emitted directly. Case-body bindings emit as assignments to the case scope's variables |
| `ListLiteralExpression` / `Set` / `Map` | list/set/dict literals |
| `TypeInitializationExpression` | constructor call, kwargs from `TypeInitializationBodyProperty` |
| `InfixOperatorExpression` | via `OPERATOR_TABLE` |
| `VarDeclaration` (destructuring) | 1 ident: plain assignment; N: tuple-unpack |
| `VarAssignment` | (post-desugar) plain `=` assignment |
| `LambdaExpression` | hoisted nested `def __mylang_lambda_N(params):` just before the use site, emitting the function-object name (not a call); bare params are comma-separated and untyped in v1, body forms shared with named functions (see [lambdas.md](lambdas.md)) |

**Block-as-expression is the hardest single mapping** and the main thing to
prototype first: mylang bodies are `{ a; b; c }` expressions; Python has no
statement-block-as-expression. **Settled: hoisting, always.** When a block is
needed in expression position, emit a named function just before the use site
and call it in that position:

```python
def __mylang_block_1():
    x = 1
    return x + 1
# ...the expression position then contains:
__mylang_block_1()
```

One mechanism for all blocks — including the top-level function bodies, which
can emit as plain `def`s directly (the hoisted block *is* the body). Lambdas
reuse the same def-hoisting helper (`hoist_lambda` vs `hoist_stmt`), differing
only in that the expression position gets the hoisted def's name rather than a
call and in taking the bare parameter list. Anything
statement-shaped works inside (which matters now that `for` is value-carrying
and emits Python `for` statements); the cost is verbosity and `ctx.fresh`
bookkeeping. Consistency over cleverness: no inline-thunk fast path, so every
block in the generated Python looks the same way.

## Stage 4: run + public API

```python
# src/codegen/__init__.py
def compile_module(module: Start) -> str: ...
def compile_string(source: str) -> str: ...
def compile_file(path: str | Path) -> str: ...
def run_module(module: Start) -> Any: ...   # compile + exec in a fresh namespace
```

## CLI + Makefile

`src/cli_codegen.py` mirrors `cli_parsing.py` (`@entrypoint`, argv strings).
Makefile targets, same `PYTHONPATH=. uv run` shape:

```makefile
compile:
	PYTHONPATH=. uv run src/cli_codegen.py $(filter-out $@,$(MAKECMDGOALS))
```

`make compile file.mylang` prints generated Python. A `make run` variant
(compile + exec) once basic programs work.

## Tests

`tests/compile_all_examples.py`, same shape as `parse_all_examples.py`:
iterate `tests/examples/`, and per file:

- compile must succeed (parse → resolve → desugar → emit);
- if a sibling `.expected` file exists (e.g. `025_more_real_example.expected`),
  also `exec` the output with captured stdout and compare — **the scoreboard**;
- no `.expected` ⇒ compile-only. An example "becomes runnable" by adding its
  `.expected`, so the corpus grows with the language, and `.expected` files
  double as the semantic regression suite the LSP will eventually lean on.

`everything.mylang` (repo root) is the natural first full .expected target
once coverage is broad.

## LSP readiness

Not built now, but this plan owes it three things, which is why
`src/positions.py` and the resolver design are shaped as they are:

1. **`src/positions.py`** — `Span` / `PositionMap`
   (`spans: Mapping[int, Span]`, `id(node)` → 0-based line/col range), built
   by correlating the raw Lark tree's token positions with the transformed
   dataclasses. Built soon because hover/go-to-def/rename all need it and
   retrofitting after emit exists means re-deriving the correlation anyway.
   Positions must **not** be dataclass fields — fields are grammar symbols;
   `get_class_fields` would reflect them into the grammar. Side-map, always.
2. **Resolver as semantic engine** — `definitions` → go-to-definition,
   `references` → find-references/rename, `scopes` → completion. The LSP is a
   thin query layer over `ResolvedModule` + `PositionMap`; it never compiles,
   so `emit_code` is irrelevant to it.
3. **Server structure (future)** — `src/lsp/` with `documents.py`
   (uri → text + `Start` + `PositionMap` + `ResolvedModule`, all invalidated
   together per edit), `server.py`, `handlers.py`. Error tolerance later via
   rebuilding the same generated grammar string with `parser="earley"` for the
   editor path — grammar-as-data pays off a second time.

## Milestones

Each milestone ends with `make test` (parse suite) and `make test-grammar`
green, plus the new compile suite where noted.

- **M1 — Context + resolver.** `context.py`, `resolver.py`; `positions.py`
  stub with types. Resolver runs over the whole example corpus and reports
  unbound names. No output yet. Checkpoint: `make grammar-print` unchanged.
- **M2 — Emit skeleton.** `EmitsCode` base; `emit_code` on `Start`,
  `FunctionDefinition` (empty/`Primitives` bodies), and all terminal classes.
  `compile_all_examples.py` compile-only; example `001` compiles.
  Checkpoint: grammar string byte-identical to pre-M1.
- **M3 — Expressions.** Block-as-expression via hoisting (settled mechanism,
  first real use here), infix operators via `OPERATOR_TABLE`, `VarDeclaration` /
  `VarAssignment`, literals, calls. First `.expected` files: `001`, `005`.
- **M4 — Desugar passes.** compound assignment, dot chains. Examples `018`,
  `019` get `.expected`.
- **M5 — Types + tags.** `TypeDefinition` / `Tag` / `Alias`, struct init,
  `match` lowering with case-scope bindings. Examples `010`, `011`,
  `027`–`030`. Also lands the resolver's reserved-name rule (definitions
  starting `__mylang_` are rejected) so the first helper can't collide.
- **M6 — Control flow + collections.** `if`/`elif`, `for`, list/set/map
  literals and annotations. Remaining examples; `everything.mylang.expected`.
- **M7 — positions.py real implementation** (LSP groundwork, can land any
  time after M2; correlation work is independent of emit coverage).

## Decisions register

## Decisions register

All six questions from the first draft are now **settled** (v1 semantics
unless noted), plus #7 on loop keywords:

| # | Question | Decision |
|---|----------|----------|
| 1 | Do match patterns bind variables? | **Yes** — Rust-style: unresolved `Ident` patterns bind a fresh case-scope variable; resolved idents and `Primitives` compare |
| 2 | Compound-assign double evaluation on chains (`a.b += 1`) | **Accepted for v1** — the chain evaluates twice; documented, no temp lowering |
| 3 | Maybe-annotations (`int?` / `int?ErrType`) | V1: resolver checks annotation shape (and that a named `ErrType` resolves); backend drops `?` at emit; maybe-values are unconstructible in v1 — deferred: value representation + elimination via `match` |
| 4 | `for`-expression value | The last body value across iterations, `T \| None` for the zero-iteration case |
| 5 | Block-as-expression mechanism | **Hoisting, always** — every block in expression position emits a named `def __mylang_block_<n>()` just before the use site and a call to it in that position; one mechanism, no inline-thunk fast path |
| 6 | Mangled-name collisions with PREAMBLE helpers | Helpers own the `__mylang_` prefix; the resolver rejects user definitions starting with `__mylang_` (loud error, readable output preserved). Module-level in Python, so no dunder-mangling side effects |
| 7 | `while` keyword | **Will not be added** — explicitly rejected. `for` is the language's only loop keyword: a `bool` condition loops while truthy and an iterable is a for-each (runtime dispatch in `__mylang_each`), so a `while` keyword would duplicate `for <bool cond>`. Loop control is `break` and `continue` (statements inside a `for` body; compile-time error outside a loop or in expression position) |
| 8 | Comments | `#` line comments are lexer-ignored (`%ignore COMMENT`), so they never enter the AST or emitted code — no comment nodes in codegen. If preservation is wanted later, it needs an explicit AST/trivia redesign |

**Still open** (deferred with v1 stances, revisit when a second consumer
arrives): the maybe-value representation (#3's deferred half), and the
backends question itself — visitor extraction per the escape hatch in
decisions §4.
