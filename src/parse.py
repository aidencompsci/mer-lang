from src.entrypoint import entrypoint
from src.parsing import parse_file


@entrypoint
def main(*args: str):
    print(f"{args=}")
    if not args:
        raise Exception("Must include file")  # noqa: TRY002
    filename = args[0]
    parsed = parse_file(filename)
    print(f"{parsed=}")
    return 0
