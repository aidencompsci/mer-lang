import os
from pathlib import Path

from src.entrypoint import entrypoint


def is_numbered(filename: str) -> bool:
    return True


def get_all_files(filter_non_number: bool = True) -> list[str]:
    path = Path(__file__).joinpath("examples")
    filenames: list[str] = []
    for filename in os.listdir(path):
        if filter_non_number and is_numbered(filename):
            filenames.append(filename)
        else:
            filenames.append(filename)
    return filenames


def parse_all_files():
    pass


@entrypoint
def main(*args: str) -> int:
    print("this")
    filenames = get_all_files()
    print(f"{filenames=}")
    return 0
