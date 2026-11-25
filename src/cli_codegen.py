from src.entrypoint import entrypoint
from src.codegen import compile_file, run_module


@entrypoint
def main(*args: str):
    if not args:
        raise Exception("Must include file")  # noqa: TRY002
    filename = args[0]
    mode = args[1] if len(args) > 1 else "compile"
    if mode == "compile":
        print(compile_file(filename))
        return 0
    if mode == "run":
        from src.parsing import parse_file

        run_module(parse_file(filename))
        return 0
    raise Exception(f"Unknown mode: {mode}")  # noqa: TRY002
