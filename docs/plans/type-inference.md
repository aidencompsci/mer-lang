# Type inference plan

Status: **all milestones implemented** — TI-1 through TI-3
(`src/codegen/types.py`, `src/codegen/infer.py`,
`tests/infer_all_examples.py`, `make test-infer`); TI-4 (the [LSP
plan](lsp.md) — hover/completion/definition/references, all landed);
TI-5 (opt-in diagnostics — [the diagnostics plan](diagnostics.md)).
This document sketches a *semantic*
inference layer — answering "what type is this expression / this local?"
— on top of the existing resolver. It is the engine the LSP needs for
typed hover and member completion. It does **not** touch emission *for
now* (see [decisions register](#decisions-register), #5 — a temporary
stance, expected to change eventually).

## Goal

After `parse → resolve`, a third pass computes a type for every expression
it can and records it, so queries like:

- `let user = User{age: 10}` → `user` has type `User`
- hover on `user` → `user: User`
- completion after `user.` → `age`, plus `User`'s methods (`get_age`, `new`)
- `user.get_age()` → `int` (from `get_age`'s return annotation)

become lookups instead of new analyses. Like the resolver, the pass is
**partial by design**: the corpus freely uses undefined names and
annotation-less functions, so `Unknown` is a first-class result, not an
error (decision #2).

## Design decisions (proposed — see register at the end)

1. **Types are their own small data model**, in `src/codegen/types.py`.
   They are *not* AST nodes and never enter the grammar. Pure dataclasses,
   no behavior beyond equality/format.
2. **Inference is a side-map pass**, the house pattern: one walk over the
   same `Start`, reading `ResolvedModule`, writing into
   `expr_types: Mapping[int, TypeExpr]` keyed by `id(expression node)`.
   Nodes are never mutated (same rule as resolver/desugar).
3. **Symbols gain a type.** `Symbol` already carries resolver-set state
   (`py_name`, `method`); it gains `type_: "TypeExpr | None"` filled by
   the inference pass. Hover, completion, and go-to-def all query by
   symbol, so the type should live on the symbol, not only in the
   expression map. Locals get theirs from their `let`/arg/match-binding
   site; functions/types from their definition.
4. **Pipeline position: parallel to the compile path, not inside it.**

   ```
   LSP:     Start ──resolve──▶ ResolvedModule ──infer──▶ TypedModule
   compile: Start ──resolve──▶ ResolvedModule ──desugar──▶ Start' ──emit──▶ Python
   ```

   Inference consumes `ResolvedModule` and the *pre-desugar* tree. It must
   not run after desugar — desugar builds new nodes, invalidating every
   `id(node)` key (the same constraint that orders compile's stages).
   Compile is unchanged: no call site, no fixture churn, `make test-*`
   untouched.
5. **Inference output is not fed to emit — *for now*.** Emitted Python
   stays untyped in v1 (this keeps the standing "do not do 2/4"
   constraint intact; inference is read-side only). This stance is
   temporary: inference MAY eventually feed emitted code (see the
   decisions register, #5).

## Type model

`src/codegen/types.py` — imports only from `context.py` (it needs `Symbol`
for `TypeRef`), never from `ast_models.py` — same import-direction rule as
`context.py` itself.

```python
@dataclass(frozen=True)
class TypeExpr: ...

@dataclass(frozen=True)
class Unknown(TypeExpr): ...          # inference failed / not attempted

@dataclass(frozen=True)
class Primitive(TypeExpr):
    name: str                         # "int" | "float" | "string" | "bool"

@dataclass(frozen=True)
class TypeRef(TypeExpr):
    symbol: Symbol                    # TYPE / TYPE_TAG / TYPE_ALIAS

@dataclass(frozen=True)
class ModuleType(TypeExpr):
    module: str                       # dotted Python path (`use "pyray"` -> "pyray")

@dataclass(frozen=True)
class ExternalType(TypeExpr):
    module: str                       # imported Python module path
    name: str                         # class/type name (`Vector2`)
    # rendered with the full path (`pyray.Vector2`), since the bare
    # class name is not in mylang scope

@dataclass(frozen=True)
class ListType(TypeExpr):  elem: TypeExpr
class SetType(TypeExpr):   elem: TypeExpr
class MapType(TypeExpr):   key: TypeExpr; value: TypeExpr
class TupleType(TypeExpr): elems: tuple[TypeExpr, ...]

@dataclass(frozen=True)
class FuncType(TypeExpr):
    params: tuple[TypeExpr, ...]
    ret: TypeExpr

@dataclass(frozen=True)
class MaybeType(TypeExpr):
    inner: TypeExpr                   # `int?` / for-loop value `T | None`
    err: TypeExpr | None = None       # `int?ErrType`'s error arm, if named
```

Tag variants are not separate types in v1: a variant's constructor
(`Some{...}` where `Some` is a variant of `type Option tag {...}`) has type
`TypeRef(option_symbol)` — the tag base — matching how match-lowering
discriminates (`isinstance` against the base). Generic type arguments are
parsed but not substituted in v1 (decision #3); a `TypeRef` to a generic
definition is simply that definition.

`Unknown` is a singleton-ish frozen instance; structural types containing
`Unknown` members are fine and join transparently.

## Annotation → type conversion

`annotation_to_type(TypeAnnotation, scope) -> TypeExpr` in `infer.py` —
the bridge from parsed annotations to the model above. The resolver
already walks annotations for shape; this reads the same nodes for
*truth*:

| annotation | type |
|---|---|
| `RawTypeAnnotation` `User` | `TypeRef(User symbol)` if module-defined; a primitive name (`int`, `string`, …) → `Primitive`; anything else → `Unknown` (bare names never reach into imported Python modules — `Vector2` is not in scope after `use "pyray"`) |
| `QualifiedTypeAnnotation` `pyray.Vector2` | leading name must resolve to a `use` module binding in scope (including `use "..." as alias`), and the class to a class exported by that Python module → `ExternalType(module, name)`; otherwise `Unknown` |
| `ListTypeAnnotation` `[T]` | `ListType(annotation_to_type(T))` — same for Set/Map/Tuple |
| `FunctionTypeAnnotation` | `FuncType(...)` |
| `TypeTypeAnnotation` (type-of-type) | `Unknown` in v1 |
| `TypeAnnotationMaybe` `T?` / `T?Err` | `MaybeType(inner)` / `MaybeType(inner, err)` |
| generics on an annotation | recorded on the `TypeRef`'s definition, not substituted (v1) |

Unresolved names inside annotations are `Unknown`, never errors — the
resolver's existing stance (`_walk_type_annotation`: "checked for shape,
not truth").

## The inference walk

`infer(module: Start, resolved: ResolvedModule) -> TypedModule` — one
typed bottom-up walk (expressions type from leaves up; a single
post-order traversal works because every construct's type depends only on
its children, plus *declared* — not inferred — function signatures).

```python
@dataclass(frozen=True)
class TypedModule:
    resolved: ResolvedModule          # carried through; LSP wants both
    expr_types: Mapping[int, TypeExpr]  # id(expr node) -> TypeExpr
    type_errors: Mapping[int, str]      # id(node) -> message; suppressed
                                       # by default (decision #6)
```

### Function signatures first

Module-level pass before the main walk: every `FunctionDefinition` gets
`symbol.type_ = FuncType(param annotation types, return annotation type)`.
Parameter symbols get their annotation types on the spot. This makes
calls decidable without recursion into bodies, and breaks return-type
cycles for free (a self-recursive fn's signature is declared, not
inferred).

### Typing rules per construct

| construct | type |
|---|---|
| `Primitives` `10` / `1.5` / `"s"` / `true` | `Primitive(int / float / string / bool)` |
| `Ident` / `FcallIdent` / `StructInitIdent` | referenced symbol's `type_` (functions → their `FuncType`); a `use` import binding (MODULE symbol) → `ModuleType(module path)` |
| External module member call/property (`pyray.get_mouse_position()`, `pyray.RAYWHITE`) | metadata from `codegen/external_modules.py` (installed `.pyi`/`.py` or runtime fallback); Python annotations convert to `TypeExpr` (`int`/`float`/`str`/`bool`, containers, `Optional`/unions, external class names → `ExternalType(module, name)`); class constructors return `ExternalType`; unannotated/unsupported → `Unknown`. Inferred `ExternalType`s render with the full module path (`pyray.Vector2`) |
| `TypeInitializationExpression` `User{...}` | `TypeRef(User)`; variant init → `TypeRef(tag base)`; alias → its target if representable, else `Unknown` |
| `FunctionCallExpression` `f(args)` | callee `FuncType.ret`; non-function callee / no signature → `Unknown` |
| `VarDeclaration` `let x = e` | type of `e` binds to every bound ident's symbol; destructuring of a `TupleType` binds element-wise, otherwise each ident gets `Unknown` (never the whole-RHS type — `let a, b = pair` must not claim both are the pair) |
| `LambdaExpression` `fn x: e` / `fn x { ... }` | `FuncType` with `Unknown` for every bare parameter (params are untyped in v1; their symbols also get `Unknown`), and the body's last expression type as the return — body forms/walk shared with named functions. Let-bound lambdas flow into calls/arity checks through `VarDeclaration`; no contextual/unification parameter typing (see [the lambdas plan](lambdas.md)) |
| `VarAssignment` | target keeps its existing type; the *expression's* value type is the RHS's |
| `ExpressionBodyBlock` | last expression's type |
| `ParenExpression` / `WrappedExpression` / `Expression` | inner |
| `InfixOperatorExpression` | arithmetic: both `int` → `int`, any `float` → `float`, both `string` with `+` → `string`; comparisons (`==`, `<`, `>`, …) and logical (`and`/`or`) → `bool`; anything else → `Unknown` |
| `PrefixLogicalOperator` `not` | `bool` |
| `ListLiteral` / `SetLiteral` | `ListType(join(elems))`; empty → `ListType(Unknown)` |
| `MapLiteral` | `MapType(join(keys), join(values))` |
| `IfExpression` | branches agree → that type; differ, or `else` missing → `Unknown` (decision #4: no union joins in v1) |
| `ForExpression` | `MaybeType(body type)` — matches settled codegen decision: the loop's value is the last body value, `T \| None` when it never runs |
| `MatchExpression` | `join` of case body types (same rule as `if`) |
| Dot chains: `recv.f` | receiver type via `expr_types` of the chain start, then `f` looked up in the receiver's definition: `TypeDefinition` property → its annotation type; method (INSTANCE/CLASS binding) → its `FuncType.ret`; FREE-method sugar `recv.f(args)` → the FREE fn's `FuncType.ret`. `ModuleType` receivers resolve module members, and `ExternalType` receivers resolve external class fields/methods via the same module metadata. Unresolvable receiver or member → `Unknown` |

`join(a, b)` = `a` if `a == b` else `Unknown`.

Two walk mechanics worth calling out:

- **Dot chains need the receiver's node id**, and the resolver's chain walk
  skips ident links as property accesses. The inference walk mirrors
  `_walk_chain_item`'s structure but keeps the chain-start node id at hand,
  so each link's result can be recorded too (`expr_types` keyed on the
  link's item node — hover on a mid-chain `.get_age()` works).
- **Method calls on primitives** (`5.double()`, the 037 corpus) flow
  through FREE-method sugar: the receiver is `Primitive(int)`, the member
  is the renamed FREE fn, result is its declared return. Nothing new to
  invent.

### What stays untyped in v1

Annotation-less function parameters and returns (`fn add(a, b)` → `Unknown`
on calls), struct fields without annotations (emitted as `Any` today),
generic substitution, and any expression mentioning an unbound name.
This is the same partial-by-design stance the resolver takes; it keeps
the whole corpus inferable without a single new diagnostic.

## Errors (recorded, not published)

Where inference *can* see a probable mistake, record it in
`type_errors` — e.g. "User has no field `nmae`", "call to `get_age` wants
1 argument, got 2". These are **not** LSP diagnostics by default
(decision #6): the corpus's undefined-name habit makes type errors
noisy, and publishing them would light up every example file. The LSP
exposes them behind a configuration flag; the map exists from day one so
the flag is trivial later.

## LSP integration

This is the pay-off milestone, but it depends on the pygls server
(queued for install) and on `positions.py` (codecs plan M7, still a
stub). Queries once all three exist:

- **hover** on a name: `symbol.type_` rendered (`user: User`,
  `add: (int, int) -> int`); on an expression: `expr_types`.
- **member completion** after `.`: receiver type → if `TypeRef`, the
  definition's fields + its methods (INSTANCE and CLASS both apply;
  CLASS gets a `new(...)`-style signature); if `Primitive`, the FREE
  methods bound to that primitive name; if `ModuleType` / `ExternalType`,
  the imported Python module's / class's members plus FREE methods bound
  to that external class name.
- **signature help / call completion**: callee's `FuncType.params`.

None of this compiles, so the LSP pipeline is exactly
`parse → resolve → infer` per document version — cheap enough to redo on
every keystroke for corpus-sized files.

## Tests

`tests/infer_all_examples.py`, same shape as the parse/compile suites:
every example must run the full `parse → resolve → infer` without
crashing, and infer *something* (at least one non-`Unknown` entry per
file that has a typed construct). Spot-check assertions live in the same
file as explicit cases:

```python
CASES = [
    ("let user = User{age: 10}", "user", "User"),
    ("let n = 5.double()", "n", "int"),          # 037-style FREE sugar
    ("fn get(self: User) -> int { self.age }", ...),
]
```

No new example files: `tests/examples/` is the grammar/codegen corpus
with `.py.expected`/`.out.expected` goldens; inference adds no emission
and therefore no goldens.

## Module layout

```
src/codegen/
  types.py           # TypeExpr model (imports context.py only)
  infer.py           # infer(Start, ResolvedModule) -> TypedModule
                     # + annotation_to_type, join
  external_modules.py # installed Python module member metadata for
                     # module/class typing, completion, and hover
tests/
  infer_all_examples.py
```

## Milestones

Each ends with `make test`, `make test-compile`, `make test-golden` green
(inference must not perturb a single existing byte of output — that's the
regression bar for every milestone), plus the new infer suite.

- **TI-1 — Model + locals.** ✅ Done. `types.py`; `Symbol.type_`;
  annotation → type; `let`-bound locals and function args typed. The
  user's exact example (`let user = User{...}` → `user: User`) is the
  acceptance case.
- **TI-2 — Signatures + calls.** ✅ Done (landed with TI-1: the walk's
  module pre-pass computes every fn's declared `FuncType` and arg types
  before any body is walked, breaking return-type cycles). Call
  expressions, struct-init (TYPE / tag-variant / alias). Annotation-less
  returns are refined from the body's last expression after the walk —
  forward calls to not-yet-walked fns see the declared signature only,
  which is the partial-by-design stance.
- **TI-3 — Structure.** ✅ Done. literals, operators table (int/float
  promotion, comparison → bool, string + string), blocks, `if`/`match`
  joins, `for` → `MaybeType` (with the loop variable typed from a typed
  iterable's element), dot-chain member typing (fields via the definition's
  annotations; calls via the callee's declared `FuncType`, which covers
  FREE-method sugar for free).
- **TI-4 — LSP wiring** (blocked on pygls + positions.py): hover,
  member completion. `TypedModule` carried in the document state next to
  `Start` / `PositionMap` / `ResolvedModule`.
- **TI-5 — opt-in diagnostics.** ✅ Done. `type_diagnostics`
  (queries.py) + flag-gated publishing (server.py), behind a
  `workspace/configuration` flag — see [the diagnostics
  plan](diagnostics.md), corpus-audited (3 real errors corpus-wide,
  all in the deliberate torture file 017).

## Decisions register


All eight stances are **approved** — this is the direction to go for now,
not stone: any of them may be revisited as the language or a second
consumer evolves. #5 in particular is expected to be temporary (see its
row).

| # | Question | Decision |
|---|----------|-------------------|
| 1 | Where do types live? | `Symbol.type_` for name-level queries + `expr_types` side-map for expression nodes; `TypedModule` freezes both |
| 2 | What when inference fails? | `Unknown`, never an error — partial by design, mirroring the resolver's unbound-name policy |
| 3 | Generics? | Parsed, recorded, not substituted in v1; `TypeRef` to a generic definition is the definition |
| 4 | Branch joins (`if`/`match`, mixed operands)? | Equal types → that type; otherwise `Unknown`. No union types in v1 (matches the backend's `Any`-everywhere stance) |
| 5 | Does inference feed emission? | **No for now — and expected to change.** Read-side only in v1, so emitted Python is untouched and the standing "do not do 2/4" holds. This is a *temporary* stance, not a permanent one: inference MAY eventually feed the emitted code (e.g. annotations derived from inferred types). When it does, revisit the "do not do 2/4" scope with the user first, and expect goldens to change. |
| 6 | Are type mistakes diagnostics? | Recorded in `type_errors` from day one, **published to LSP only behind a flag** (TI-5) — corpus noise makes on-by-default wrong |
| 7 | When does the pass run? | On the pre-desugar tree, after resolve; LSP re-runs all of parse→resolve→infer per document version; compile never calls it |
| 8 | Destructuring `let a, b = e` | element-wise when `e` is a `TupleType`, else each ident `Unknown` — never the whole-RHS type |
