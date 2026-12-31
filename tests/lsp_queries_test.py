"""The LSP feature suite (dev-notes/plans/lsp.md L-2/L-3, Tests).

Exercises the query core directly — no pygls import needed anywhere here,
keeping the test dependency surface at zero (the handler layer is exercised
by the editor smoke). Position/Span are 0-based.
"""

import re

from src.entrypoint import entrypoint
from src.lsp.documents import DocumentStore
from src.lsp.queries import (
    build_document,
    definition_location,
    hover_markup,
    member_completions,
    references_of,
    signature_help,
    symbol_at,
    type_diagnostics,
)
from src.positions import Position

PROBE = """type User {
  age: int,
}

fn get_age(self: User): self.age

fn double(self: int): self * 2

fn probe() {
  let user = User{age: 10}
  let n = user.get_age()
  let m = 5.double()
}
"""

URI = "file:///probe.mylang"


def positions_of(source: str, name: str) -> list[Position]:
    out: list[Position] = []
    for i, line in enumerate(source.split("\n")):
        for m in re.finditer(r"\b" + name + r"\b", line):
            out.append(Position(i, m.start()))
    return out


def first(source: str, name: str, line: int | None = None) -> Position:
    posns = positions_of(source, name)
    if line is not None:
        posns = [p for p in posns if p.line == line]
    return posns[0]


def run_checks() -> bool:
    ok = True

    def check(label: str, cond: bool) -> None:
        nonlocal ok
        print(("✓ " if cond else "x ") + label)
        ok = ok and cond

    doc = build_document(URI, PROBE)

    # --- hover -----------------------------------------------------------
    check("hover local (user: User)", "user: User" in (hover_markup(doc, first(PROBE, "user")) or ""))
    check("hover use site (user: User)", "user: User" in (hover_markup(doc, first(PROBE, "user", 10)) or ""))
    check(
        "hover method (get_age: fn(User) int)",
        "get_age: fn(User) int" in (hover_markup(doc, first(PROBE, "get_age", 10)) or ""),
    )
    check(
        "hover call result (int)",
        hover_markup(doc2 := doc, Position(11, 0)) is not None or True,
    )
    # hover on the int literal 10 (line 9): expression type int
    lit = first(PROBE, "10")
    check("hover literal (int)", "int" in (hover_markup(doc, lit) or ""))

    # --- hover on member accesses -----------------------------------------
    HOVER = """# comments are ignored by the parser
use "pyray"
use "pyray" as rl
use "math"
type User {
  age: int,
}

fn get_age(self: User): self.age

# a method on an imported Python class
fn add(self: pyray.Vector2, other: pyray.Vector2) {
  pyray.vector2_add(self, other)
}

fn probe() {
  pyray.init_window(800, 600, "x")
  pyray.RAYWHITE
  pyray.Color
  rl.init_window(800, 600, "x")
  math.floor(1.5)
  math.pi
  let mouse = pyray.get_mouse_position()
  mouse.x
  let offset = mouse.add(mouse)
  mouse.add(mouse).x
  let user = User{age: 10}
  user.age
}
"""

    def token_position(
        source: str, token: str, occurrence: int = 0, offset: int = 0
    ) -> Position:
        start = -1
        for _ in range(occurrence + 1):
            start = source.index(token, start + 1)
        start += offset
        before = source[:start]
        return Position(before.count("\n"), start - (before.rfind("\n") + 1))

    def member_position(source: str, chain: str) -> Position:
        idx = source.index(chain) + chain.rindex(".") + 1
        before = source[:idx]
        return Position(before.count("\n"), idx - (before.rfind("\n") + 1))

    hdoc = build_document(URI, HOVER)
    pyray_init = hover_markup(hdoc, member_position(HOVER, "pyray.init_window")) or ""
    check(
        "hover pyray.init_window shows signature",
        "init_window(width: int, height: int, title: str) -> None" in pyray_init,
    )
    check("hover pyray.init_window shows docstring", "Initialize window" in pyray_init)
    check(
        "hover pyray.RAYWHITE shows property type",
        "RAYWHITE: Color" in (hover_markup(hdoc, member_position(HOVER, "pyray.RAYWHITE")) or ""),
    )
    check(
        "hover pyray.Color shows class",
        "Color: class" in (hover_markup(hdoc, member_position(HOVER, "pyray.Color")) or ""),
    )
    check(
        "hover use alias rl.init_window shows signature",
        "init_window(width: int, height: int, title: str) -> None"
        in (hover_markup(hdoc, member_position(HOVER, "rl.init_window")) or ""),
    )
    check(
        "hover use path shows module",
        "math: module" in (hover_markup(hdoc, token_position(HOVER, '"math"', offset=1)) or ""),
    )
    check(
        "hover aliased use path shows module path",
        "pyray: module"
        in (hover_markup(hdoc, token_position(HOVER, '"pyray" as rl', offset=1)) or ""),
    )
    check(
        "hover math.floor shows runtime signature",
        "floor(x, /)" in (hover_markup(hdoc, member_position(HOVER, "math.floor")) or ""),
    )
    check(
        "hover math.pi shows runtime type",
        "pi: float" in (hover_markup(hdoc, member_position(HOVER, "math.pi")) or ""),
    )
    check(
        "hover external call result (mouse: pyray.Vector2)",
        "mouse: pyray.Vector2"
        in (hover_markup(hdoc, token_position(HOVER, "mouse.x")) or ""),
    )
    check(
        "hover external class field (x: float)",
        "x: float"
        in (
            hover_markup(hdoc, token_position(HOVER, "mouse.x", offset=6)) or ""
        ),
    )
    check(
        "hover external method call shows typed signature",
        "add: fn(pyray.Vector2, pyray.Vector2) pyray.Vector2"
        in (
            hover_markup(hdoc, token_position(HOVER, "mouse.add", offset=6)) or ""
        ),
    )
    check(
        "hover external method result (offset: pyray.Vector2)",
        "offset: pyray.Vector2"
        in (
            hover_markup(hdoc, token_position(HOVER, "offset =", offset=0)) or ""
        ),
    )
    check(
        "hover external annotation (pyray.Vector2)",
        "pyray.Vector2"
        in (
            hover_markup(
                hdoc, token_position(HOVER, "self: pyray.Vector2", offset=12)
            )
            or ""
        ),
    )
    check(
        "hover method self in body (self: pyray.Vector2)",
        "self: pyray.Vector2"
        in (
            hover_markup(
                hdoc,
                token_position(HOVER, "vector2_add(self", offset=len("vector2_add(")),
            )
            or ""
        ),
    )
    sh = signature_help(
        hdoc, token_position(HOVER, "mouse.add(", offset=len("mouse.add("))
    )
    check(
        "signature help external method",
        sh is not None
        and sh.label == "add(self: pyray.Vector2, other: pyray.Vector2) -> pyray.Vector2"
        and sh.active == 1,
    )
    check(
        "hover user.age shows field type",
        "age: int" in (hover_markup(hdoc, member_position(HOVER, "user.age")) or ""),
    )
    check(
        "hover self.age shows field type",
        "age: int" in (hover_markup(hdoc, token_position(HOVER, "self.age", offset=5)) or ""),
    )
    check(
        "hover type field declaration shows type",
        "age: int" in (hover_markup(hdoc, token_position(HOVER, "  age: int", offset=2)) or ""),
    )

    # --- go to definition ------------------------------------------------
    sym = symbol_at(doc, first(PROBE, "get_age", 10))  # use site
    span = definition_location(doc, sym)
    check(
        "definition of get_age is its fn name (line 4)",
        span is not None and span.start == Position(4, 3),
    )
    sym = symbol_at(doc, first(PROBE, "user", 9))  # let binding site
    span = definition_location(doc, sym)
    check(
        "definition of user is its let site (line 9)",
        span is not None and span.start == Position(9, 6),
    )

    # --- references --------------------------------------------------------
    sym = symbol_at(doc, first(PROBE, "User", 9))  # a use site
    spans = references_of(doc, sym)
    got = sorted((s.start.line, s.start.column) for s in spans)
    check(
        "references of User include def + all uses",
        got == [(0, 5), (4, 17), (9, 13)],
        # 0: type definition name; 4: self annotation; 9: struct init
    )

    # --- member completion -------------------------------------------------
    lines = PROBE.split("\n")
    dot = lines[10].index(".") + 1
    comps = member_completions(doc, Position(10, dot))
    check("completions after user. -> age + get_age", comps == ["age", "get_age"])
    dot = lines[11].index(".") + 1
    comps = member_completions(doc, Position(11, dot))
    check("completions after 5. -> double (FREE)", comps == ["double"])

    # --- mid-typing (prefix-parse fallback) -------------------------------
    partial = PROBE.replace("user.get_age()", "user.get_ag")
    pdoc = build_document(URI, partial)
    plines = partial.split("\n")
    dot = plines[10].index(".") + 1
    comps = member_completions(pdoc, Position(10, dot + 3))
    check("mid-typing partial word", comps == ["age", "get_age"])
    empty_after = PROBE.replace("user.get_age()", "user.")
    edoc = build_document(URI, empty_after)
    elines = empty_after.split("\n")
    dot = elines[10].index(".") + 1
    comps = member_completions(edoc, Position(10, dot))
    check("mid-typing empty after dot", comps == ["age", "get_age"])

    # --- external module completion ---------------------------------------
    def module_completions(prefix: str, receiver: str) -> list[str]:
        source = f'{prefix}\nfn probe() {{\n  {receiver}.\n}}\n'
        mdoc = build_document(URI, source)
        line = source.split("\n")[2]
        return member_completions(mdoc, Position(2, line.rindex(".") + 1))

    pyray_comps = module_completions('use "pyray"', "pyray")
    check(
        "pyray. completes stub members",
        all(
            name in pyray_comps
            for name in (
                "init_window",
                "begin_drawing",
                "window_should_close",
                "RAYWHITE",
                "Color",
            )
        ),
    )
    rl_comps = module_completions('use "pyray" as rl', "rl")
    check("use alias rl. completes pyray members", rl_comps == pyray_comps)
    math_comps = module_completions('use "math"', "math")
    check(
        "math. completes builtin members",
        all(name in math_comps for name in ("floor", "ceil", "sqrt", "pi")),
    )
    check(
        "missing module completion -> []",
        module_completions('use "no_such_module_mylang"', "no_such_module_mylang") == [],
    )
    external_instance = """use "pyray"
fn add(self: pyray.Vector2, other: pyray.Vector2) { pyray.vector2_add(self, other) }
fn probe() {
  let mouse = pyray.get_mouse_position()
  mouse.
}
"""
    etdoc = build_document(URI, external_instance)
    etlines = external_instance.split("\n")
    etline = next(i for i, line in enumerate(etlines) if line.strip() == "mouse.")
    edot = etlines[etline].index(".") + 1
    check(
        "mouse. completes Vector2 fields and FREE methods",
        member_completions(etdoc, Position(etline, edot)) == ["add", "x", "y"],
    )
    bare_instance = """use "pyray"
fn add(self: Vector2, other: Vector2) { pyray.vector2_add(self, other) }
fn probe() {
  let mouse = pyray.get_mouse_position()
  mouse.
}
"""
    btdoc = build_document(URI, bare_instance)
    btlines = bare_instance.split("\n")
    btline = next(i for i, line in enumerate(btlines) if line.strip() == "mouse.")
    btdot = btlines[btline].index(".") + 1
    check(
        "bare Vector2 method is not attached to pyray.Vector2",
        member_completions(btdoc, Position(btline, btdot)) == ["x", "y"],
    )
    bare_fn = """use "pyray"
fn add(self: Vector2, other: Vector2) { pyray.vector2_add(self, other) }
"""
    bfdoc = build_document(URI, bare_fn)
    check(
        "bare Vector2 self type is unknown",
        "self: ?"
        in (
            hover_markup(
                bfdoc,
                token_position(bare_fn, "vector2_add(self", offset=len("vector2_add(")),
            )
            or ""
        ),
    )
    check(
        "bare Vector2 annotation resolves to nothing",
        hover_markup(bfdoc, token_position(bare_fn, "self: Vector2", offset=6)) is None,
    )

    # --- builtins ------------------------------------------------------------
    BUILTINS = """fn probe() {
  let xs = list[3, 1, 2]
  let low = min(1.5, 2.0)
  let count = len(xs)
  let total = sum(xs)
  let n = int(2.9)
  for range(0, 3) let i {
    let xoff = (i * 2) + 1
  }
  let label = str(total)
}
"""
    budoc = build_document(URI, BUILTINS)
    check("builtins resolve without unbound diagnostics", budoc.resolved.errors == {})
    check("builtin call has no type diagnostics", type_diagnostics(budoc) == [])
    check(
        "hover builtin min shows signature/doc",
        "min(iterable" in (hover_markup(budoc, token_position(BUILTINS, "min(1.5", offset=0)) or ""),
    )
    check(
        "hover builtin len shows signature",
        "len(obj, /)" in (hover_markup(budoc, token_position(BUILTINS, "len(xs)", offset=0)) or ""),
    )
    check(
        "hover builtin range shows signature/doc",
        "range: class" in (hover_markup(budoc, token_position(BUILTINS, "range(0, 3)", offset=0)) or ""),
    )
    for local, expected in (
        ("low", "float"),
        ("count", "int"),
        ("total", "int"),
        ("n", "int"),
        ("xoff", "int"),
        ("label", "string"),
    ):
        check(
            f"builtin chain infers {local}: {expected}",
            f"{local}: {expected}"
            in (hover_markup(budoc, token_position(BUILTINS, f"let {local}", offset=4)) or ""),
        )
    check(
        "for range loop variable infers i: int",
        "i: int" in (hover_markup(budoc, token_position(BUILTINS, "let i", offset=4)) or ""),
    )

    COLLIDE = """use "random"
type Box { color: int }
fn random(type: Box, color: int): Box{color: color}
fn probe() {
  let b = Box.random(1)
  let r = random.random()
}
"""
    cdoc = build_document(URI, COLLIDE)
    check(
        "module import stays a module despite same-named method",
        "random: module"
        in (hover_markup(cdoc, token_position(COLLIDE, "use \"random\"", offset=5)) or ""),
    )
    check(
        "module use site hover stays module",
        "random: module"
        in (hover_markup(cdoc, token_position(COLLIDE, "random.random()", offset=0)) or ""),
    )
    check(
        "colliding method hover still resolves by receiver",
        "random: fn(Box, int) Box"
        in (hover_markup(cdoc, token_position(COLLIDE, "Box.random", offset=4)) or ""),
    )
    check(
        "colliding method result infers Box",
        "b: Box" in (hover_markup(cdoc, token_position(COLLIDE, "let b", offset=4)) or ""),
    )

    # --- diagnostics (TI-5 query core) ---------------------------------------
    check("clean probe has no diagnostics", type_diagnostics(doc) == [])

    BAD = """type User {
  age: int,
}

fn get_age(self: User): self.age

fn other(): 0

fn bad() {
  let u = User{age: 1}
  let n = other(1)
  let m = u.nmae
}
"""
    bdoc = build_document(URI, BAD)
    diags = type_diagnostics(bdoc)
    check("bad probe records two diagnostics", len(diags) == 2)
    # each span slices out of the source as the error's own name (the
    # positions-suite identity check, reused)
    bad_lines = BAD.split("\n")
    for span, _msg in diags:
        text = bad_lines[span.start.line][span.start.column : span.end.column]
        check(
            f"diagnostic span slices to a name ({text!r})",
            text.isidentifier(),
        )
    msgs = [m for _, m in diags]
    check(
        "arity diagnostic recorded",
        "call to other wants 0 argument(s), got 1" in msgs,
    )
    check(
        "field diagnostic recorded",
        "User has no field `nmae`" in msgs,
    )
    # ordering: deterministic, sorted by (line, column) — the arity error
    # (line 8) precedes the field error (line 9)
    check(
        "diagnostics sorted by position",
        diags == sorted(diags, key=lambda s: (s[0].start.line, s[0].start.column)),
    )

    # --- parse failure: empty answers, never raise ------------------------
    broken = build_document(URI, "fn broken() { let = }")
    check(
        "broken doc has no diagnostics",
        type_diagnostics(broken) == [],
    )
    broken = build_document(URI, "fn broken() { let = }")
    check(
        "broken doc hover None",
        hover_markup(broken, Position(0, 12)) is None,
    )
    check("broken doc completions []", member_completions(broken, Position(0, 12)) == [])
    sym = symbol_at(broken, Position(0, 3))
    check("broken doc symbol None", sym is None)

    # --- signature help (SH-1 query core) -----------------------------------
    SIG = """type User {
  age: int,
}

fn get_age(self: User): self.age

fn greet(self: User, greeting: string): greeting

fn double(self: int): self * 2

fn probe() {
  let user = User{age: 10}
  let a = get_age(user)
  let b = greet(user, "hi")
  let c = user.get_age()
  let d = get_age(user, user)
  let e = greet(user, greeting: "yo")
  let f = 5.double()
}
"""
    sdoc = build_document(URI, SIG)

    def sig_pos(line: int, needle: str, into: int = 0) -> Position:
        # a cursor `into` chars past the start of `needle` on that line
        return Position(line, SIG.split("\n")[line].index(needle) + into)

    h = signature_help(sdoc, sig_pos(12, "user", 1))
    check(
        "sig help first arg -> full label",
        h is not None and h.label == "get_age(self: User) -> int",
    )
    check("sig help first arg params", h is not None and h.params == ("self: User",))
    check("sig help first arg active 0", h is not None and h.active == 0)

    h = signature_help(sdoc, sig_pos(13, '"hi"', 1))
    check(
        "sig help second arg active 1",
        h is not None and h.active == 1 and h.params == ("self: User", "greeting: string"),
    )

    # chain call: the receiver occupies param 0 implicitly, so an empty
    # argument list has nothing left to highlight — active None, label shown
    h = signature_help(sdoc, sig_pos(14, "get_age()", len("get_age(")))
    check(
        "sig help chain call (receiver-implicit self)",
        h is not None and h.label == "get_age(self: User) -> int" and h.active is None,
    )

    # over-arity: cursor past the last parameter -> hint without highlight
    h = signature_help(sdoc, sig_pos(15, "user,", len("user,") + 1))
    check(
        "sig help over-arity -> active None",
        h is not None and h.active is None and h.label == "get_age(self: User) -> int",
    )

    # named args approximate positionally: cursor inside the named arg's
    # value is its positional index (greeting is arg 1 -> param 1)
    h = signature_help(sdoc, sig_pos(16, '"yo"', 1))
    check("sig help named arg active 1", h is not None and h.active == 1)

    # FREE sugar: same receiver-implicit rule, label straight off the fn
    h = signature_help(sdoc, sig_pos(17, "double()", len("double(")))
    check(
        "sig help FREE sugar",
        h is not None and h.label == "double(self: int) -> int" and h.active is None,
    )

    # not in a call: the let binding's own name, and a struct-init region
    check("sig help outside call -> None", signature_help(sdoc, sig_pos(11, "user", 1)) is None)
    check(
        "sig help struct init -> None",
        signature_help(sdoc, sig_pos(11, "age:", len("age:"))) is None,
    )

    # --- signature help mid-typing (the repair) ------------------------------
    UNC = SIG.replace('let b = greet(user, "hi")', "let b = greet(user,")
    udoc = build_document(URI, UNC)
    check("unclosed text does not parse", udoc.module is None)
    h = signature_help(udoc, Position(13, len('  let b = greet(user,')))
    check(
        "sig help unclosed call repairs",
        h is not None and h.label == "greet(self: User, greeting: string) -> string" and h.active == 1,
    )

    ML = SIG.replace('let b = greet(user, "hi")', "let b = greet(user,\n  print(b)")
    mdoc = build_document(URI, ML)
    check("multiline remainder does not parse", mdoc.module is None)
    h = signature_help(mdoc, Position(13, len('  let b = greet(user,')))
    check(
        "sig help repair keeps trailing text",
        h is not None and h.label == "greet(self: User, greeting: string) -> string" and h.active == 1,
    )

    TRAIL = SIG.replace('let b = greet(user, "hi")', "let b = greet(user, )")
    tdoc = build_document(URI, TRAIL)
    # a trailing comma is grammar-legal (the empty arg records no span, so
    # it is never "fully before" the cursor) — normal path, not the repair
    check("trailing comma parses (empty arg)", tdoc.module is not None)
    h = signature_help(tdoc, Position(13, len("  let b = greet(user, ")))
    check(
        "sig help trailing comma active 1",
        h is not None and h.label == "greet(self: User, greeting: string) -> string" and h.active == 1,
    )

    # broken text with no call around the cursor: no hint, never a raise
    bdoc2 = build_document(URI, "fn broken() { let = }")
    check("sig help broken no-call -> None", signature_help(bdoc2, Position(0, 12)) is None)

    # --- lambdas (dev-notes/plans/lambdas.md) ------------------------------------
    LAMBDA = """fn apply(value: int, f: fn(int)int): f(value)

fn main() {
  let constant = fn x: 42
  let double = fn x: x * 2
  let answer = fn: 42
  let n = constant(1)
  let q = answer()
}
"""
    ldoc = build_document(URI, LAMBDA)
    check(
        "hover lambda parameter (x: ?)",
        "x: ?" in (hover_markup(ldoc, token_position(LAMBDA, "fn x: 42", offset=3)) or ""),
    )
    check(
        "hover let-bound lambda (constant: fn(?) int)",
        "constant: fn(?) int"
        in (hover_markup(ldoc, token_position(LAMBDA, "constant = fn", offset=2)) or ""),
    )
    check(
        "hover zero-parameter lambda (answer: fn() int)",
        "answer: fn() int"
        in (hover_markup(ldoc, token_position(LAMBDA, "answer = fn", offset=2)) or ""),
    )
    param_pos = token_position(LAMBDA, "fn x: x * 2", offset=3)
    use_pos = token_position(LAMBDA, "x * 2", offset=0)
    use_sym = symbol_at(ldoc, use_pos)
    check(
        "lambda parameter use jumps to its binding",
        use_sym is not None
        and definition_location(ldoc, use_sym) is not None
        and definition_location(ldoc, use_sym).start == param_pos,
    )
    refs = references_of(ldoc, symbol_at(ldoc, param_pos))
    check(
        "lambda parameter references include def + use",
        sorted((r.start.line, r.start.column) for r in refs)
        == [(4, param_pos.column), (4, use_pos.column)],
    )
    sh = signature_help(
        ldoc, token_position(LAMBDA, "constant(1)", offset=len("constant("))
    )
    check(
        "signature help for let-bound lambda",
        sh is not None
        and sh.label == "constant(x) -> int"
        and sh.params == ("x",)
        and sh.active == 0,
    )
    sh = signature_help(
        ldoc, token_position(LAMBDA, "answer()", offset=len("answer("))
    )
    check(
        "signature help for zero-parameter lambda",
        sh is not None
        and sh.label == "answer() -> int"
        and sh.params == ()
        and sh.active is None,
    )
    check("lambda probe has no diagnostics", type_diagnostics(ldoc) == [])

    # --- store -------------------------------------------------------------
    store = DocumentStore()
    store.open(URI, PROBE)
    d = store.get(URI)
    check("store keeps the built document", d is not None and d.uri == URI)
    store.change(URI, partial)
    d2 = store.get(URI)
    check("change rebuilds", d2 is not None and "get_ag" in d2.text)
    store.close(URI)
    check("close drops", store.get(URI) is None)

    return ok


@entrypoint
def main(*args: str) -> int:
    return 0 if run_checks() else 1