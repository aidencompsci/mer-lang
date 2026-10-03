from src.ast_models import Start
from src.grammar import get_grammer


def parse_string(string: str) -> Start:
    grammar = get_grammer()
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
