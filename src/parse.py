from ast_models import Start
from entrypoint import entrypoint
from grammar import get_grammer


def parse_string(string: str) -> Start:
    grammar = get_grammer()
    # "fn main(a, b) { foo bar }"

    result = grammar.parse(string)
    return result


def parse_file(filename: str) -> Start:
    # use whatever makes the most sense, not just filename
    print(f"{filename=}")
    with open(filename, "r") as file:
        contents = file.read()
    print(f"{contents=}")
    result = parse_string(contents)
    return result


@entrypoint
def main(*args: str):
    print(f"{args=}")
    if not args:
        raise Exception("Must include file")  # noqa: TRY002
    filename = args[0]
    parsed = parse_file(filename)
    print(f"{parsed=}")
    return 0
