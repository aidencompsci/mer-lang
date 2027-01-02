# Targets and cross-target semantics

Status: **first pass implemented** (2027-01-01, branch
`feature/multiplatform-targets`). The legacy Python backend in `src/codegen`
is still untouched; the JS and Go targets live in `src/ir` + `src/backends`
with the entry points in `src/targets.py` and `src/cli_targets.py`. This
document remains the source of truth for the decisions and the language
semantics that keep mer portable across targets.

## Targets

| Platform | Target | Notes |
| --- | --- | --- |
| Browser | JavaScript (ES modules) | No WASM. |
| Desktop apps | Go + Gio | Gio chosen over Fyne for efficiency (GPU-rendered, immediate mode, lighter). |
| Desktop games | Go + raylib-go | 3D-capable. Uses raylib-go's `purego` backend (no cgo on desktop). |
| Mobile | JavaScript via Capacitor | Long-term choice; Go/Gio possible later but not driving decisions. |

Guiding principle: **ease of codegen and Go-level performance, not maximum
performance.** There is no systems (C++/Zig/Rust) backend and no manual memory
model; mer stays GC-managed everywhere.

Rejected along the way: WASM (browser is JS only), Dart/Flutter as a single
target, Ebitengine for games (2D-first — raylib is the 3D-capable library),
Fyne for desktop UI (heavier than Gio).

### Codegen architecture

- Two backends only: JS and Go. Both are GC'd, both are easy to emit.
- Lower the AST to a typed, desugared IR; each backend walks the IR. Emission
  moves off the AST nodes (the escape hatch in the codegen plan).
  Implemented in `src/ir` (`types.py`, `nodes.py`, `lower.py`) with backends in
  `src/backends/js.py` (+ `js_runtime.js`) and `src/backends/go.py` (+
  `go_runtime.txt`).
- **Monomorphize generics in the IR.** Go's generics are constrained, JS
  erases anyway, and games can't afford boxing in hot loops.
- A portable stdlib: one API, per-target implementations. Implement the
  surface in mer itself over a tiny set of host-bound primitives (`len`,
  get-at, set-at, append, slice, iterate); bind the host only where native
  behavior matters (sort, unicode case mapping, math, JSON; regex as a
  separate package).

### Packages, FFI, and platform support

- FFI works like today's Python external modules: `use` statements bind
  modules whose members live in the host language (looked up from stubs or
  source for inference/LSP).
- Mer code never imports an npm or Go package directly.
- A **mer package** wraps any number of host packages, declares the platforms
  it supports (e.g. `[web, pc]`), and provides a per-platform implementation
  that interfaces with the real npm/Go packages. Compiling for a platform a
  package doesn't support is a compile error.
- **No target conditionals in mer code** — no `if target == js`-style
  branching.

## Language semantics across targets

### Numbers

- Default `int` is **signed 32-bit, wrapping** (two's complement) — Haxe
  precedent: cheap on JS (`| 0`), `int32` on Go, deterministic overflow.
- Explicit `i64`/`u64` (JS `BigInt`) and sized ints (`i8`/`i16`/`u8`/`u16`/
  `u32`) where range/FFI needs them.
- `float` = f64. `f32` exists (raylib-go is float32 throughout); JS emulates
  it with `Math.fround`.
- Go's `math` is float64-only: `f32` math compiles as float64 op wrapped back
  to float32 (same computation JS does with `Math.fround`).
- Untyped literals adapt to context (error if they don't fit); with no
  context, integer literals are `int`, float literals are `float`.
- Mixing: no implicit narrowing. Same-kind promotion (`i32 + i64 → i64`,
  `f32 + f64 → f64`). If either operand is a float, the result is float
  (`int + float → float`, `int + f32 → f32`, `float + f32 → f64`).
  Signed/unsigned mixing requires an explicit cast.
- `/` always produces float. `//` truncates toward zero. `%%` has the sign of
  the dividend. Integral `//`/`%%` by zero yields `0`; float `/` by zero is
  IEEE `Inf`/`NaN`.
- Casts use method syntax: `x.as(T)`. Floats to ints truncate toward zero,
  `NaN → 0`, and wrap to the target width (Go needs a NaN guard; JS does
  `Math.trunc` + mask).

### Truthiness

Python-style falsy empties: `false`, `0`, `0.0`, `""`, `[]`, `{}`
(map and set), `None` are falsy; everything else (including `NaN`) is truthy.
Emission is type-directed where the static type is known (`x != 0`,
`len(x) != 0`); a runtime helper covers dynamic values. Applies to `if`,
`and`/`or`, and the `for <cond>` loop.

### Strings

- Unicode **code points**. `len(s)` and `s[i]` (a 1-char string) count code
  points; iteration yields code points.
- Random indexing is O(n) on Go (UTF-8 scan) and JS (UTF-16 scan); sequential
  iteration is O(n) total.
- Conformance cases must include astral-plane characters (e.g. `"😀"`) —
  exactly where JS UTF-16 and Go UTF-8 diverge from Python's code-point model.
- `bytes` will be a separate type later; never overload strings with it.

### Collections, indexing, slicing

- Lists, maps, sets are reference types; iteration order is **unspecified**
  for maps and sets (Go native maps; Python/JS ordered by accident — must not
  be relied on).
- Map lookup: `m[k]` returns `V?`; `m.has(k)` is explicit.
- Indexing out of bounds returns a maybe (`T?`), not an abort.
- Negative indices: **parked** (not now; revisit later).
- Slicing never fails: bounds clamp to `[0, len]`, end-exclusive; fully out
  of range → empty, partially out of range → clamped portion; always returns
  the iterable type. Negative slice bounds clamp to 0 (revisit with negative
  indexing).
- Method surface (implemented in mer over host primitives):
  - list: `len`, `push`, `pop`, `insert`, `remove_at`, `contains`, `index_of`,
    `slice`, `concat`, `reverse`, `sort`, `map`, `filter`, `reduce`, `find`,
    `any`, `all`, `join`, `clear`
  - map: `len`, `get`, `set`, `has`, `delete`, `keys`, `values`, `entries`,
    `clear`
  - set: `len`, `add`, `remove`, `has`, `clear`, `union`, `intersection`,
    `difference`
  - string: `len`, `contains`, `starts_with`, `ends_with`, `index_of`,
    `split`, `replace`, `trim`, `upper`, `lower`, `repeat`, `chars`
- Map/set keys are restricted to immutable scalar types (int, float, bool,
  string, char/tags) for now.

### Maybe and errors

Mer's existing annotation syntax carries the model: `T?` is "a `T` or
nothing"; `T?E` is "a `T` or an error of type `E`". Errors are values; there
are no exceptions in the core.

- Absence is `None`. Success is implicit from the declared return type.
  `err(e)` is the explicit error-arm constructor.
- Consume with `match` (value arm / error arm) and postfix `?` propagation
  (early-return if absent or error).
- `?` propagation requires the same error type `E` or the built-in `Error`
  implicitly; otherwise an explicit conversion.
- Built-in `Error { message: string, cause: Error?, stack: string? }`;
  user-defined `ErrType`s are allowed and carry their own fields.
- FFI: host errors become mer error values at the import boundary and are
  returned, never thrown through mer frames. Go: `message = err.Error()`,
  `cause = errors.Unwrap` recursively, no stack. JS: `Error` gets its
  `message` (name prefixed when not plain `Error`), recursive `cause`, and
  `stack`; a thrown non-`Error` becomes `message = String(value)`. Going the
  other way: `errors.New` / `new Error`.
- Codegen, chosen for efficiency:
  - Go: direct returns use `(T, bool)` for `T?` and `(T, *E)` with nil pointer
    = ok for `T?E` (no interface boxing, no allocation on success). When a
    maybe value is reified (variable, field, element, parameter), box it in a
    monomorphized struct.
  - JS: success carries the raw value; absence is `undefined` (reserved;
    mer's `None` maps to `null`, never `undefined`); an error is a boxed,
    branded object that mer code cannot construct. Zero allocation on
    success; one brand check per `?`.

### Value vs reference, equality

- Structs (`type`) are **value types**: shallow copy on assignment and
  argument passing (copies share any list/map/set fields). Methods mutate the
  receiver in place when called on a place (variable/field), and operate on a
  copy when called on a temporary.
- Lists, maps, sets are **reference types**: aliasing is visible. On Go,
  lists need a `*List[T]` wrapper so `push` aliases (a bare slice header
  wouldn't).
- Strings and primitives are immutable values.
- `==` is **structural** for all values: structs field-wise, lists
  element-wise in order, maps/sets order-insensitive. Identity is checked
  first (same reference ⇒ equal without recursing); comparing distinct
  cyclic references is a runtime error.
- `is` is the identity operator ("same reference").
- Map/set keys are immutable scalars (see above).

### Concurrency

Go's model, uncolored: no `async`/`await` in mer source; functions are never
colored; `spawn`/`go` and channels manage concurrency.

- `chan[T]` is a core type: send, receive, `close`, `select`, and
  `for v in ch` until closed.
- Go target: goroutines/channels/select map directly; real parallelism.
- JS target: whole-module may-block analysis; blocking-capable functions are
  transformed internally into resumable generators driven by a scheduler,
  non-blocking functions stay plain sync JS. Cooperative, single-threaded,
  no parallelism. Blocking operations are only legal inside a spawned
  goroutine, never in a host callback. Host promises/events bridge into
  channels at the boundary; exported functions are async from the host's
  side.
- Data races are undefined (Go conformance tests run under `-race`).
  Channels-first discipline.

## Deferred and parked

- Negative indices and negative slice bounds (revisit together).
- `bytes` type; extra sized ints beyond the core set; sync primitives
  (`Mutex`, `WaitGroup`); hot reload; Go on mobile; manual-memory features;
  string-index caching; map ordering (unspecified now; making it ordered
  later is backward-compatible).

## Conformance harness

Implemented in `tests/conformance_all.py`, with programs and golden stdout in
`tests/conformance/*.mer` / `*.out.expected`. Each program is lowered once,
emitted for JS and Go, run under Node and `go run`, and both outputs must
match the expected file and each other (`make test-targets`). The suite
includes astral-plane string cases (`"😀"`) and numeric/cast edge cases. Go
runs under `-race` when a program contains a `# go-race` comment or the
filename contains `concurrency` (for the future concurrency cases). Node is
the chosen JS runtime.

Compiler commands: `make target <file> <js|go>` prints emitted code;
`make target-run <file> <js|go>` runs it.

## First-pass implementation notes and remaining gaps

- Monomorphized generic functions/structs/tags, struct value-copy semantics,
  structural equality/`is`, maybe/error propagation with postfix `?`, truthiness,
  strings as Unicode code points, and the portable list/map/set/string method
  surface are implemented on both targets.
- Go maybe/error values are currently boxed (`__merMaybe[T]` /
  `__merMaybeE[T,E]`) everywhere; the direct-return `(T, bool)` / `(T, *E)`
  optimization from the codegen decision is still to do.
- Go map/set runtime uses linear insertion-ordered tables rather than native
  maps; map/set iteration order remains unspecified, so this is an internal
  implementation detail for now.
- Tags are represented by a runtime `__merTag` value on Go rather than
  per-tag monomorphized structs.
- Not implemented yet: concurrency/`chan` syntax and JS scheduler transform,
  mer packages/platform lists, FFI bindings, Gio host bindings,
  standalone postfix `?` not attached to a chain, and indexing/slicing syntax
  (portable methods such as `.slice`/`.get` work).

### Game host bindings (pyray / random)

The portable game surface is `use "pyray"` (raylib subset) and
`use "random"`. Signatures and external types live in `src/ir/hosts.py`; mer
code sees `rl.Vector2`, `rl.Rectangle`, `rl.Color`, and the portable
functions/constants (all typed in mer widths, with backend conversions at the
boundary).

- **Go**: maps directly to raylib-go (`rl.*`) with its purego backend
  (`CGO_ENABLED=0`, no cgo). `target-run` writes a temporary `go.mod` pinning
  `github.com/gen2brain/raylib-go/raylib v0.60.1` and runs `go mod tidy` before
  `go run`.
- **JS**: `src/backends/js_pyray.js` implements the same surface on WebGL
  (solid triangles for rectangles/circles, cached 2D-canvas text textures),
  with asynchronous frame yielding via `requestAnimationFrame` (Node/headless
  falls back to no-op drawing and `setTimeout`, `MER_HEADLESS_FRAMES` controls
  frame count).
- `games/ninjaboard2.mer` runs on both targets. It was updated to the target
  value semantics (box survivors rebuilt into a typed list per frame, methods
  taking `self: Game`).
