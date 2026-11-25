import io
import os
from contextlib import redirect_stdout
from pathlib import Path

from src.entrypoint import entrypoint
from src.codegen import compile_file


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


def compile_all_files():
    filenames = get_all_files()
    all_failed: list[tuple[int, Exception]] = []
    for i, filename in enumerate(filenames):
        try:
            code = compile_file(str(filename))
            compile(code, str(filename), "exec")
        except Exception as e:
            status_symbol = "x"
            all_failed.append((i, e))
            print(f"{status_symbol} {filename.stem}")
    total = len(filenames)
    passed = total - len(all_failed)
    pass_fail_percent = int((passed / total) * 100)
    print(f"Compile results: Passing {pass_fail_percent}% ({passed}/{total})")


def run_all_files():
    filenames = get_all_files()
    runnable = 0
    ran = 0
    for filename in filenames:
        expected_path = filename.with_suffix(".out.expected")
        if not expected_path.exists():
            continue
        runnable += 1
        expected = expected_path.read_text()
        code = compile_file(str(filename))
        buffer = io.StringIO()
        try:
            with redirect_stdout(buffer):
                exec(code, {})  # noqa: S102
        except Exception as e:
            print(f"x {filename.stem}: run failed: {type(e).__name__}: {e}")
            continue
        if buffer.getvalue() == expected:
            print(f"✓ {filename.stem}")
            ran += 1
        else:
            print(f"x {filename.stem}: output mismatch")
    print(f"Run results: Passing {int((ran / runnable) * 100) if runnable else 100}% ({ran}/{runnable})")


def golden_all_files():
    """Compare emitted Python against each example's .py.expected golden
    file. Any intentional change to the backend's output is a golden update
    (`update-golden`), which makes this suite the guard against unintended
    emission drift."""
    filenames = get_all_files()
    matched = 0
    gilded = 0
    for filename in filenames:
        expected_path = filename.with_suffix(".py.expected")
        if not expected_path.exists():
            continue
        gilded += 1
        expected = expected_path.read_text()
        code = compile_file(str(filename))
        if code == expected:
            print(f"✓ {filename.stem}")
            matched += 1
        else:
            print(f"x {filename.stem}: emitted Python does not match golden")
    print(f"Golden results: Passing {int((matched / gilded) * 100) if gilded else 100}% ({matched}/{gilded})")


def update_golden_files():
    """(Re)write every example's .py.expected from the current codegen
    output. Run after an intentional backend change, then review the diff."""
    for filename in get_all_files():
        code = compile_file(str(filename))
        filename.with_suffix(".py.expected").write_text(code)
        print(f"wrote {filename.stem}.py.expected ({len(code)} bytes)")


@entrypoint
def main(*args: str) -> int:
    if args and args[0] == "run":
        run_all_files()
    elif args and args[0] == "golden":
        golden_all_files()
    elif args and args[0] == "update-golden":
        update_golden_files()
    else:
        compile_all_files()
    return 0
