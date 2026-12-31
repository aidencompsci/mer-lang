# LSP feature support

A running checklist of what `src/lsp/server.py` (`python -m src.lsp.server`,
stdio) answers today. Details and decisions live in [the plan](plans/lsp.md);
this file is the at-a-glance state.

## Currently supported

- [x] **hover** — on a name: `` ```mylang `` fenced `name: Type`
  (`user: User`, `get_age: fn(User) int`); on any other expression: its
  inferred type (`int` on a literal). Falls back to the symbol kind when
  no type is inferred. `Unknown`/untyped → no hover.
- [x] **member completion** — after `.`: the receiver type's fields +
  attached methods (`user.` → `age`, `get_age`); primitive receivers get
  their FREE methods (`5.` → `double`); imported Python modules expose
  their public members (`pyray.`), and external classes expose their
  fields plus FREE methods defined for them with a module-qualified
  annotation (`fn add(self: pyray.Vector2)` → `mouse.` offers `x`, `y`,
  `add`).
  Mid-typing works (`user.|`, `user.|ag`) via the prefix-parse repair (see
  plan). The `.` is a declared trigger character, so the client requests
  the list the moment it's pressed — and always gets the *full* member
  list (the query core drops the partial word before re-parsing, it never
  filters by prefix). Only triggers after `.` — no identifier-list
  completion.
- [x] **go-to-definition** — on a name: the source location of its
  defining symbol. Works from use sites *and* definition sites.
- [x] **find references** — on a name: every location resolving to the
  same symbol, definition site included (LSP convention).
- [x] **document sync** — `Full` sync: the document is re-parsed,
  re-correlated, re-resolved, and re-inferred whole on every
  open/change/close notification. No incremental anything.
- [x] **error tolerance** — a document whose text fails to parse yields
  the empty document; all queries over it return `None`/`[]` without
  raising. The server never crashes on broken text.

## Not yet supported

- [x] **diagnostics (opt-in)** — `type_errors` from inference, published
  as `textDocument/publishDiagnostics` only when the client sets
  `mylang.diagnostics: true` via `workspace/configuration`. Read lazily
  at first `didOpen`, reread on `didChangeConfiguration`; flipping off
  publishes `[]` to clear. Off by default — the corpus's torture file
  (`017`) deliberately contains arity errors. See [the diagnostics
  plan](plans/diagnostics.md) (TI-5).
- [ ] **identifier-list completion** — completing bare names from
  scope symbols. Deferred (plan decision #4).
- [x] **signature help** — inside a call's parentheses: the callee's
  declared signature (`get_age(self: User) -> int`) with the parameter
  the cursor sits in highlighted (`activeParameter`). Chain calls
  (`user.get_age(`) and FREE sugar (`5.double(`) included — the receiver
  occupies the first parameter, so explicit arguments index from one.
  Mid-typing answers through the splice-shut repair (`greet(user,`
  still hints). No trigger characters declared — clients fire their
  own keymaps. See [the signature-help plan](plans/signature-help.md)
  (SH-1/SH-2).
- [ ] **incremental sync / range edits** — whole-text rebuild only;
  fine at corpus scale, revisit if files grow.
- [ ] **Earley editor path** — the error-tolerant grammar-as-data parse
  (codegen.md) for half-written files; broken text currently yields the
  empty document rather than partial answers.

## Testing

The query core (everything except the wire handlers) is exercised by
`make test-lsp` — no pygls import needed. Correlation by
`make test-positions`. Editor smoke: point Neovim
(`vim.lsp.config`/`vim.lsp.enable`, `filetypes = { "mylang" }`) at
`python -m src.lsp.server` over stdio.