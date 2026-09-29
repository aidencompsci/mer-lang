import inspect
import sys
from collections.abc import Callable


def entrypoint(func: Callable[[*tuple[str, ...]], int]) -> int:
    caller_frame = inspect.stack()[1].frame
    caller_name = inspect.getmodule(caller_frame).__name__  # pyright: ignore[reportOptionalMemberAccess]
    if caller_name != "__main__":
        raise Exception("Entrypoints may only exist at the top level")  # noqa: TRY002
    return func(*sys.argv[1:])
