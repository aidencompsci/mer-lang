import os
from pathlib import Path

from src.entrypoint import entrypoint
from src.parse import parse_file


def is_numbered(filename: str) -> bool:
    return True


def get_all_files(filter_non_number: bool = True) -> list[str]:
    path = Path(__file__).parent / "examples"
    filenames: list[str] = []
    for filename in os.listdir(path):
        if filter_non_number and is_numbered(filename):
            filenames.append(filename)
        else:
            filenames.append(filename)
    return filenames


def parse_all_files():
    filenames = get_all_files()
    for filename in filenames:
        try:
            parse_file(filename)
        except Exception as e:
            print(f"File: {filename} failed with `{e}`")


@entrypoint
def main(*args: str) -> int:
    parse_all_files()
    return 0
