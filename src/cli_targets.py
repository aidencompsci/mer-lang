"""CLI for compiling/running a mer file with a non-Python target.

Usage:
    src/cli_targets.py <file> <js|go> [compile|run]

``compile`` prints the emitted program to stdout. ``run`` emits into a
temporary directory and executes it with ``node`` (for js) or ``go run``
(for go), forwarding its output and exit code.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from src.entrypoint import entrypoint
from src.targets import TARGETS, emit_file


@entrypoint
def main(*args: str) -> int:
    if len(args) < 2:
        print("usage: cli_targets.py <file> <js|go> [compile|run]", file=sys.stderr)
        return 2
    filename, target = args[0], args[1]
    mode = args[2] if len(args) > 2 else "compile"
    if target not in TARGETS:
        print(f"unknown target: {target} (expected {', '.join(TARGETS)})", file=sys.stderr)
        return 2
    if mode not in ("compile", "run"):
        print(f"unknown mode: {mode} (expected compile or run)", file=sys.stderr)
        return 2

    code = emit_file(filename, target)
    if mode == "compile":
        print(code, end="" if code.endswith("\n") else "\n")
        return 0

    with tempfile.TemporaryDirectory(prefix="mer_target_") as tmp:
        tmpdir = Path(tmp)
        if target == "js":
            out = tmpdir / "main.mjs"
            out.write_text(code, encoding="utf-8")
            cmd = ["node", str(out)]
        else:
            out = tmpdir / "main.go"
            out.write_text(code, encoding="utf-8")
            cmd = ["go", "run", "main.go"]
        try:
            result = subprocess.run(cmd, cwd=tmpdir, check=False)
        except FileNotFoundError:
            tool = "node" if target == "js" else "go"
            print(f"{tool} not found on PATH", file=sys.stderr)
            return 127
        return result.returncode
