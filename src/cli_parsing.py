from pprint import pprint

from src.entrypoint import entrypoint
from src.parsing import parse_file


@entrypoint
def main(*args: str):
    if not args:
        raise Exception("Must include file")  # noqa: TRY002
    filename = args[0]
    parsed = parse_file(filename)
    print("Parsed:")
    pprint(parsed, compact=True, indent=1, sort_dicts=False)
    return 0
