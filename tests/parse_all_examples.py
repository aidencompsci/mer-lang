import os
from pathlib import Path

from src.entrypoint import entrypoint
from src.parsing import parse_file


def is_numbered(filename: str) -> bool:
    return True


def get_all_files(filter_non_number: bool = True) -> list[Path]:
    path = Path(__file__).parent / "examples"
    filenames: list[Path] = []
    for filename in os.listdir(path):
        subpath = path / Path(filename)
        if filter_non_number and is_numbered(filename):
            filenames.append(subpath)
        else:
            filenames.append(subpath)
    return filenames


def parse_all_files():
    filenames = get_all_files()
    for filename in filenames:
        try:
            parse_file(filename.as_uri())
        except Exception as e:
            print(f"File: {filename} failed with `{e}`")


@entrypoint
def main(*args: str) -> int:
    parse_all_files()
    return 0
