# Lambdas plan

Status: **implemented** — grammar/AST, resolver scoping, inference,
codegen, LSP queries, and the `043_lambdas` corpus example all landed.
Implements the whiteboard item `everything.mylang:135-136`:

```
fn abc: ... or fn abc { ... }
```

## Goal

First-class anonymous functions with the same body forms as named
functions: a single expression after `:` or a brace-delimited expression
block.

```mylang
let add_one = fn x: x + 1
print(add_one(41))

let multiply = fn x, y { x * y }
print(multiply(6, 7))

let answer = fn: 42
print(answer())
```

Lambdas are ordinary expression values: they can be passed to functions,
returned from functions, stored in `let` bindings, nested, and capture
variables from enclosing scopes.

## Syntax and AST

`src/ast_models.py`:

```python
@dataclass
class LambdaParameters(at, al, EmitsCode):
    names: Repeater[Ident, ","]

@dataclass
class LambdaExpression(at, EmitsCode):
    fn = "fn"
    params: LambdaParameters
    body: ExpressionBodyEither
```

- **Parameters are bare identifiers**, comma-separated: `fn x: ...`,
  `fn x, y: ...`. They are untyped in v1; typed lambdas would need a
  separate parenthesized parameter syntax and are deliberately deferred.
- **Zero parameters** are allowed by an empty parameter list: `fn: 42` /
  `fn { 42 }`. `Repeater[Ident, ","]` makes the rule nullable, which works
  in the LALR grammar because the body always starts with `:` or `{`
  (never an identifier).
- **Bodies reuse `ExpressionBodyEither`**, so single-expression `: expr`
  and block `{ expr... }` forms are identical to named functions. A block
  body's value is its last expression, as everywhere else.
- `LambdaExpression` joins `Expression.expr`; it reaches every expression
  position through the existing wrapper.
- `fn` becomes a reserved identifier in `src/ast_primitives.py`
  (`restricted_ident_set` and `restricted_fcall_set`), so it can never be
  confused with a variable or call name now that it starts a lambda
  expression in expression position.

## Resolution and scoping

`src/codegen/resolver.py` gives each `LambdaExpression` a child scope of
the enclosing scope:

- Each parameter is bound as `SymbolKind.LOCAL` with `defining=ident`
  (so hover/go-to-def/references work on lambda parameters).
- The body is walked inside that scope. Parameters shadow outer names;
  outer locals remain visible through the scope parent, giving lexical
  closures.
- `break` / `continue` do not cross the lambda boundary: codegen resets
  `loop_depth` when hoisting the lambda body into its own Python function,
  so using either inside a lambda raises the same compile-time error as
  outside a loop.

## Type inference

`src/codegen/infer.py` types a lambda as a `FuncType`:

- Every bare parameter has type `Unknown`, recorded on its symbol so hover
  renders `x: ?` honestly.
- The body is walked using the same rules as a named function body; the
  body's last expression type is the lambda's return type.
- Example: `let f = fn x: 42` gives `f: fn(?) int`; `let g = fn: "hi"`
  gives `g: fn() string`.
- Because `VarDeclaration` already binds the RHS type to the local, calls
  to a `let`-bound lambda flow through the existing call/arity inference:
  `let y = f(1)` gets `y: int`, and wrong arity records a type error
  through the existing `_type_of_call` path.
- Contextual parameter typing (inferring `x: int` from how a lambda is
  used at a call site) is out of scope for v1 (the inference model has no
  unification).

## Codegen (Python backend)

Lambdas use the existing hoisting mechanism, with one important
difference from expression-position blocks: the emitted reference is the
**function object name, not a call**.

```python
def __mylang_lambda_1(x):
    return (x + 1)
add_one = __mylang_lambda_1
```

- `context.py` factors the common def-hoisting logic behind
  `hoist_stmt` and a new `hoist_lambda(ctx, params, body)` helper. Both
  share pending-hoist isolation, fresh-name generation (`block_name(base)`
  -> `__mylang_<base>_N`, uniqueness checked against `_used_names`),
  relative context (indent 0, loop depth 0), and nested-hoist collection
  emitted before the body statements that reference them.
- `LambdaExpression.emit_code` emits its parameter list and `hoist_lambda`
  into a nested Python `def` just before the statement in which the lambda
  appears, returning the bare name.
- Hoisted defs are placed before the statements that reference them (so a
  lambda used in a statement's RHS is defined first).
- Class-body interaction: Python private-name-mangles `__`-prefixed names
  inside class bodies. Class *property* defaults are evaluated in
  `__post_init__`, but their hoisted defs are emitted at module level before
  the class, so the default expression is rewritten to a single-underscore
  alias emitted alongside each def (`_alias_hoisted`, which accepts
  parameterized headers such as `def __mylang_lambda_2(x):` and bare
  function-object references as well as call forms).
- Function signature defaults are emitted immediately before their `def`
  (Python evaluates defaults at def time) and isolated from body hoists. At
  method indent that places the hoisted `def` inside the class body before
  the method, where Python's own name mangling applies consistently to the
  definition and the default reference. Condition/for-condition hoists are
  likewise flushed before the statement that uses them.
- Fresh-name uniqueness is checked against `_used_names` (in addition to the
  shared counter) so nested lambdas emitted from a relative context never
  shadow a sibling lambda's hoisted def in an enclosing scope.

## LSP integration

No new query types are needed; existing side-maps make most of it work:

- **Hover**: a lambda parameter shows `x: ?`; a `let`-bound lambda shows
  `f: fn(?) int`; calls through it get the inferred return type.
- **Go to definition / references**: lambda parameter definitions are
  bound through `acc.bind(... defining=ident)`, so jumping/documenting
  references works like any other local.
- **Signature help**: `_param_names` also recovers parameter names from a
  `VarDeclaration` whose RHS is a `LambdaExpression`, so signature help
  renders `f(x) -> int` for a `let`-bound lambda instead of an empty
  parameter tuple.
- Member completion on an `Unknown` lambda parameter returns `[]`, the
  existing partial-by-design behavior.

## Tests

- New `tests/examples/043_lambdas.mylang` plus `.out.expected` and
  `.py.expected`: single-expression body, block body, multiple parameters,
  zero parameters, closure capture, higher-order use, nested lambdas,
  and execution output.
- `tests/infer_all_examples.py`: lambda `FuncType`, zero-parameter lambda,
  call through a `let`-bound lambda, and lambda parameter `?` type.
- `tests/lsp_queries_test.py`: lambda param hover/go-to-definition,
  `let`-bound lambda hover, and signature help for a lambda-bound call.
- All existing suites (`test-grammar`, `test`, `test-infer`,
  `test-positions`, `test-lsp`, `test-compile`, `test-golden`, and
  `test-run` for the new example) must remain green.

## Decisions register

| # | Question | Decision |
|---|----------|----------|
| 1 | Lambda keyword | `fn`, matching function declarations and the whiteboard; reserved in identifier/fcall regexes |
| 2 | Parameter syntax | Bare comma-separated identifiers, zero or more; untyped in v1 |
| 3 | Body forms | Reuse `ExpressionBodyEither`: `: expr` or `{ exprs }` |
| 4 | Codegen mechanism | Hoist a nested Python `def` and return the function object; consistent with the settled block-hoisting mechanism |
| 5 | Parameter typing | `Unknown` in v1; no contextual/unification typing; calls/arity work through `FuncType` |
| 6 | Placeholder syntax | `_`-placeholder lambdas (`_.age`) remain a separate whiteboard idea, not part of this change |
