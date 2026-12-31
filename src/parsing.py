from src.ast_models import Start
from src.grammar import get_grammer
from src.positions import PositionMap


def parse_string(string: str) -> Start:
    try:
        grammar = get_grammer()
    except Exception as e:
        print("Grammar failed to generate, exiting now")
        print(e)
        raise SystemExit(0)
    # "fn main(a, b) { foo bar }"

    result = grammar.parse(string)
    return result


def parse_file(filename: str) -> Start:
    # use whatever makes the most sense, not just filename
    # print(f"{filename=}")
    with open(filename, "r") as file:
        contents = file.read()
    # print(f"{contents=}")
    result = parse_string(contents)
    return result


def parse_string_with_positions(string: str) -> tuple[Start, PositionMap]:
    """The LSP path (dev-notes/plans/lsp.md L-1): same parse as parse_string,
    plus the id(node) -> Span side-map for every constructed node."""
    return get_grammer().parse_with_positions(string)


def parse_file_with_positions(filename: str) -> tuple[Start, PositionMap]:
    with open(filename, "r") as file:
        contents = file.read()
    return parse_string_with_positions(contents)
