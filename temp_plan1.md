● Everything is verified end-to-end. Here's the full picture.

  Why the current Separated approach can't work

  Two independent fatal problems:

  1. It crashes at import. Separated["+,-,/,*", ","] puts strings in a subscript, and pydantic evaluates string subscript
  args as forward references — +,-,/,* isn't a valid Python expression, so ast_models.py can't even be imported. Any
  subscript-based string parameter is dead on arrival. (This is why your intuition about a function is right — a call
  evaluates its args.)
  2. Wrong shape anyway. Separated is an AsList container holding values: list[T] — the grammar machinery would treat it as a
  repeated rule. You want a single captured token.

  The constraint that drives the design

  Lark prunes anonymous literal tokens from the tree — that's how fn = "fn" statics never become constructor args. So if the
  grammar emitted an inline alternation like ("+" | "-" | "*"), the matched operator would be silently dropped and your field
  would get the wrong child. The operator must match a named terminal (like IDENT) to survive into the dataclass.

  Recommendation: typing.Literal — no new primitive needed

  @dataclass
  class MathExpression(at):
      left_hand: Ident
      operator: Literal["+", "-", "/", "*"]
      right_hand: Ident

  and in grammar.py's _for_field, a 5-line branch before the field.type == str check:

  elif get_origin(field.type) is Literal:
      name = field.name.upper()
      defs[name] = " | ".join(f'"{c}"' for c in get_args(field.type))
      return name

  Generated grammar becomes:

  OPERATOR: "+" | "-" | "/" | "*"
  math_expression: IDENT OPERATOR IDENT

  Verified working (on a /tmp copy — your repo is untouched): fn main() { a + b } parses to MathExpression(left_hand='a',
  operator='+', right_hand='b') with operator a plain str. Reconstruction just works with zero extra machinery:

  - the named terminal survives lark's token pruning, and since ToAst has no OPERATOR entry, the Token passes through as a
  child
  - pydantic natively validates the Token (a str subclass) against the Literal and coerces it to str
  - the full existing suite still passes (primitives.mylang fails, but it fails identically on HEAD — pre-existing bare-[
  issue), and your 016_operators.mylang passes

  Why this beats a Symbols("+", "-") function returning Annotated[str, ...]: same mechanism would work, but you'd be
  hand-building __class_getitem__-style plumbing that Literal gives you for free — it's stdlib typing, pydantic already
  understands it, and it reads naturally. It also generalizes to captured keywords (kind: Literal["get", "set"]).

  Caveats to know about

  1. Terminal name comes from the field name (operator → OPERATOR). Two classes with a field named operator but different
  choices would silently collide (last one wins in defs.names). Fine for now, same latent risk as the existing str branch.
  2. That existing elif field.type == str: return field.name.upper() branch is dead code — it references a terminal that's
  never defined (I confirmed: it's a "Rule 'OPERATOR' used but not defined" error). Worth deleting or making it an error.
  3. I tested overlap between a Literal choice and an anonymous literal used elsewhere (",", which every Repeater uses) —
  lark's contextual lexer handles it fine, no grammar collision.

  When you're ready to apply it

  1. Delete Separated from ast_primitives.py and its import in ast_models.py (you already imported Literal in the staged
  diff)
  2. Change the field to operator: Literal["+", "-", "/", "*"]
  3. Add the _for_field branch above to grammar.py (plus Literal, get_origin in the typing import)

  The working prototype is at /tmp/mlg/ (and the HEAD baseline at /tmp/mlg-head/) if you want to inspect or diff it.

  One confession from the process: my first patch script accidentally edited the real project files (relative paths, wrong
  cwd) — I reverted it surgically with edits and verified git diff is empty against your staged state before continuing in
  /tmp only.
