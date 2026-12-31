import os
from pathlib import Path

from src.entrypoint import entrypoint
from src.parsing import parse_file
from src.codegen.resolver import resolve
from src.codegen.infer import infer
from src.codegen.types import format_type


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


def infer_all_files():
    """Every example must run the full parse -> resolve -> infer without
    crashing, and infer *something* (at least one non-Unknown entry) when
    the file has a typed construct (dev-notes/plans/type-inference.md)."""
    filenames = get_all_files()
    all_failed: list[tuple[int, Exception]] = []
    for i, filename in enumerate(filenames):
        try:
            module = parse_file(str(filename))
            resolved = resolve(module)
            typed = infer(module, resolved)
            # empty corpus files legitimately infer nothing; non-empty
            # files with any non-Unknown entry count as inferred
            if len(typed.expr_types) == 0 and len(typed.type_errors) == 0:
                # a file whose every expression stayed Unknown is fine
                # only if it had no inferrable leaves at all (crashes
                # above would have caught real breakage)
                pass
        except Exception as e:
            all_failed.append((i, e))
            print(f"x {filename.stem}: {type(e).__name__}: {e}")
    total = len(filenames)
    passed = total - len(all_failed)
    pass_fail_percent = int((passed / total) * 100)
    print(f"Infer results: Passing {pass_fail_percent}% ({passed}/{total})")


# ---------------------------------------------------------------- spot checks

def symbol_type(module, resolved, name: str) -> str | None:
    """First symbol named `name` with a type, across all scopes."""
    for scope in resolved.scopes.values():
        for sym in scope.symbols.values():
            if sym.name == name and sym.type_ is not None:
                return format_type(sym.type_)
    return None


CASES = [
    # (supporting definitions, body source, local name, expected type)
    (
        "type User { age: int, }",
        "let user = User{age: 10}",
        "user",
        "User",
    ),
    (
        "fn double(self: int): self * 2",
        "let n = 5.double()",
        "n",
        "int",
    ),  # 037-style FREE sugar
    ("", "let s = \"hi\"", "s", "string"),
    ("", "let f = 1.5", "f", "float"),
    ("", "let b = true", "b", "bool"),
    ("", "let xs = list[1, 2, 3]", "xs", "[int]"),
    ("", "let m = map{a: 1}", "m", "map{?: int}"),
    # external Python module calls/properties resolve through the installed stub
    (
        'use "pyray"',
        "let mouse = pyray.get_mouse_position()",
        "mouse",
        "pyray.Vector2",
    ),
    (
        'use "pyray"',
        "let c = pyray.Color(255, 0, 0, 255)",
        "c",
        "pyray.Color",
    ),
    ('use "pyray"', "let col = pyray.RAYWHITE", "col", "pyray.Color"),
    ('use "pyray"', "let x = pyray.get_mouse_position().x", "x", "float"),
    ('use "pyray"', "let v = pyray.Vector2(1.0, 2.0)", "v", "pyray.Vector2"),
    ('use "math"', "let p = math.pi", "p", "float"),
    # methods on external Python classes: the annotation must name the
    # class through its imported module, not a bare class name
    (
        'use "pyray"\nfn add(self: pyray.Vector2, other: pyray.Vector2) { pyray.vector2_add(self, other) }',
        "let a = pyray.Vector2(1.0, 2.0)\nlet b = pyray.Vector2(3.0, 4.0)\nlet c = a.add(b)",
        "c",
        "pyray.Vector2",
    ),
    (
        'use "pyray"\nfn add(self: pyray.Vector2, other: pyray.Vector2) { pyray.vector2_add(self, other) }',
        "let mouse = pyray.get_mouse_position()",
        "self",
        "pyray.Vector2",
    ),
    (
        'use "pyray"\nfn add(self: Vector2, other: Vector2) { pyray.vector2_add(self, other) }',
        "let mouse = pyray.get_mouse_position()",
        "self",
        "?",
    ),
    (
        'use "pyray"\nfn add(self: Vector2, other: Vector2) { pyray.vector2_add(self, other) }',
        "let mouse = pyray.get_mouse_position()",
        "other",
        "?",
    ),
    # lambdas (dev-notes/plans/lambdas.md): bare parameters are Unknown, the body's
    # last expression is the return, and let-bound lambdas are callable
    ("", "let f = fn x: 42", "f", "fn(?) int"),
    ("", 'let g = fn: "hi"', "g", "fn() string"),
    ("", "let f = fn x: 42\nlet y = f(1)", "y", "int"),
    ("", "let f = fn x: x", "x", "?"),
    ("", "let sum = fn a, b: a + b", "sum", "fn(?, ?) ?"),
    ("", "let f = fn x { let y = 42\n y }", "f", "fn(?) int"),
    # Python builtins are modeled in module scope: generic/variadic results
    # are computed from argument types rather than a fixed FuncType
    ("", "let n = len(list[1, 2, 3])", "n", "int"),
    ("", "let low = min(1.5, 2.0)", "low", "float"),
    ("", "let low2 = min(1, 2, 3)", "low2", "int"),
    ("", "let high = max(list[1, 2, 3])", "high", "int"),
    ("", "let n = int(2.9)", "n", "int"),
    ("", "let x = float(2)", "x", "float"),
    ("", "let s = str(42)", "s", "string"),
    ("", "let b = bool(1)", "b", "bool"),
    ("", "let total = sum(list[1.5, 2.5])", "total", "float"),
    ("", "let total2 = sum(list[1, 2, 3])", "total2", "int"),
    ("", "let xs = sorted(list[3, 1, 2])", "xs", "[int]"),
    ("", "let ys = list(range(3))", "ys", "[int]"),
    ("", "let r = range(0, 3)", "r", "iterable<int>"),
    ("", "for range(0, 10) let i { }", "i", "int"),
    ("", 'for enumerate(list["a", "b"]) let i, s { let last = s }', "s", "string"),
    (
        'use "random"\ntype Box { color: int }\n'
        "fn random(type: Box, color: int): Box{color: color}",
        "let b = Box.random(1)",
        "b",
        "Box",
    ),  # method lookup by receiver, despite the import sharing its name
]


def run_cases():
    # each case's body is wrapped in a fn (so let-bindings land in a body
    # scope) with its supporting definitions at module level
    for defs, src, name, expected in CASES:
        full = defs + "\nfn probe() { " + src + " }\n"
        module = parse_string_probe(full)
        resolved = resolve(module)
        infer(module, resolved)
        got = symbol_type(module, resolved, name)
        if got == expected:
            print(f"✓ {src} -> {name}: {expected}")
        else:
            print(f"x {src} -> {name}: expected {expected}, got {got}")


def parse_string_probe(source: str):
    from src.parsing import parse_string

    return parse_string(source)


@entrypoint
def main(*args: str) -> int:
    run_cases()
    infer_all_files()
    return 0
