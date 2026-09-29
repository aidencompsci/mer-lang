from entrypoint import entrypoint


@entrypoint
def main(*args: str):
    print(f"{args=}")
    return 0
