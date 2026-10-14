from src.ast_models import Start
from src.grammar import get_grammer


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
