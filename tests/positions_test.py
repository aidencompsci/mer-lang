import os
from pathlib import Path

from src.ast_primitives import FcallIdent, Ident, String, StructInitIdent
from src.entrypoint import entrypoint
from src.grammar import get_grammer
from src.parsing import parse_string
from src.positions import Position, PositionMap, Span


def is_numbered(filename: str) -> bool:
    if not (parts := filename.split("_")):
        return False
    return parts[0].isnumeric()


def get_all_files(filter_non_number: bool = True) -> list[Path]:
    path = Path(__file__).parent / "examples"
    filenames: list[Path] = []
    for filename in os.listdir(path):
        if not filename.endswith(".mylang"):
            continue
        subpath = path / Path(filename)
        if filter_non_number and is_numbered(filename) or not filter_non_number:
            filenames.append(subpath)
    return sorted(filenames)


NAME_CLASSES = (Ident, FcallIdent, StructInitIdent)


def iter_nodes(node):
    """Every reachable AST node / terminal value, depth-first."""
    yield node
    if isinstance(node, NAME_CLASSES + (String,)) or not hasattr(
        node, "__dataclass_fields__"
    ):
        return
    for field in node.__dataclass_fields__.values():
        value = getattr(node, field.name)
        if isinstance(value, (list, tuple)) or (
            hasattr(value, "__iter__") and not isinstance(value, (str, bytes))
        ):
            try:
                values = list(value)
            except TypeError:
                values = []
        else:
            values = [value] if value is not None else []
        for child in values:
            yield from iter_nodes(child)


def check_names(module, source: str, pm: PositionMap) -> list[str]:
    """The strongest identity check (dev-notes/plans/lsp.md, tests): every name
    node's span, sliced out of the source, equals the name's own string —
    it proves the correlation paired the right raw token with the right
    transformed node."""
    lines = source.split("\n")
    problems: list[str] = []
    for node in iter_nodes(module):
        if not isinstance(node, NAME_CLASSES):
            continue
        span = pm.span_for(node)
        if span is None:
            problems.append(f"no span for name {node!r}")
            continue
        if span.start.line != span.end.line:
            problems.append(f"name {node!r} spans multiple lines: {span}")
            continue
        sliced = lines[span.start.line][span.start.column : span.end.column]
        if sliced != str(node):
            problems.append(
                f"name {node!r} sliced to {sliced!r} at "
                f"{span.start.line}:{span.start.column}"
            )
    return problems


def run_corpus() -> bool:
    """Every corpus file: (1) name spans slice exactly, (2) the positions
    path reconstructs a Start equal to the plain parse."""
    all_ok = True
    for filename in get_all_files():
        source = filename.read_text()
        plain = parse_string(source)
        module, pm = get_grammer().parse_with_positions(source)
        if plain != module:
            print(f"x {filename.stem}: positions path != plain parse")
            all_ok = False
        problems = check_names(module, source, pm)
        for p in problems[:10]:
            print(f"x {filename.stem}: {p}")
        if problems:
            all_ok = False
    return all_ok


def run_hand_checks() -> bool:
    """Hand-computed spans on a small string (Lark is 1-based, end-exclusive;
    Position/Span are 0-based)."""
    source = "fn double(self: int): self * 2"
    module, pm = get_grammer().parse_with_positions(source)
    fn_name = module.start[0].name
    ok = True
    if (span := pm.span_for(fn_name)) != Span(Position(0, 3), Position(0, 9)):
        print(f"x fn name span: expected 0:3..0:9, got {span}")
        ok = False
    self_arg = next(iter(module.start[0].args.args)).name
    if (span := pm.span_for(self_arg)) != Span(Position(0, 10), Position(0, 14)):
        print(f"x arg name span: expected 0:10..0:14, got {span}")
        ok = False
    if ok:
        print("✓ hand-computed spans")
    return ok


@entrypoint
def main(*args: str) -> int:
    hand_ok = run_hand_checks()
    corpus_ok = run_corpus()
    return 0 if hand_ok and corpus_ok else 1