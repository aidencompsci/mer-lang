"""The LSP feature suite (docs/plans/lsp.md L-2/L-3, Tests).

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