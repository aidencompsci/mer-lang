from entrypoint import entrypoint
from ast_models import Start


def parse_file(filename: str) -> Start:
    # use whatever makes the most sense, not just filename
    pass


@entrypoint
def main(*args: str):
    print(f"{args=}")
    if not args:
        raise Exception("Must include file")  # noqa: TRY002
    filename = args[0]
    _parsed = parse_file(filename)
    return 0
