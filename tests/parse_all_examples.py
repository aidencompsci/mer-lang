import os
from pathlib import Path

from src.entrypoint import entrypoint
from src.parsing import parse_file


def is_numbered(filename: str) -> bool:
    if not (parts := filename.split("_")):
        return False
    return parts[0].isnumeric()


def get_all_files(filter_non_number: bool = True) -> list[Path]:
    path = Path(__file__).parent / "examples"
    filenames: list[Path] = []
    for filename in os.listdir(path):
        if not filename.endswith(".mylang"):
            continue
        subpath = path / Path(filename)
        if filter_non_number and is_numbered(filename) or not filter_non_number:
            filenames.append(subpath)
    return sorted(filenames)


def parse_all_files():
    filenames = get_all_files()
    all_failed: list[tuple[int, Exception]] = []
    for i, filename in enumerate(filenames):
        try:
            parse_file(str(filename))
            # status_symbol = "✓"
        except Exception as e:
            status_symbol = "x"
            all_failed.append((i, e))
            print(f"{status_symbol} {filename.stem}")
    total = len(filenames)
    passed = total - len(all_failed)
    pass_fail_percent = int((passed / total) * 100)
    print(f"Results: Passing {pass_fail_percent}% ({passed}/{total})")
    # TODO print % pass/fail


@entrypoint
def main(*args: str) -> int:
    parse_all_files()
    return 0
