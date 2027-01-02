"""CLI for compiling/running a mer file with a non-Python target.

Usage:
    src/cli_targets.py <file> <js|go> [compile|run]

``compile`` prints the emitted program to stdout. ``run`` emits into a
temporary directory and executes it with ``node`` (for js) or ``go run``
(for go), forwarding its output and exit code.
"""

from __future__ import annotations

import os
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
        try:
            if target == "js":
                out = tmpdir / "main.mjs"
                out.write_text(code, encoding="utf-8")
                cmd = ["node", str(out)]
                result = subprocess.run(cmd, cwd=tmpdir, check=False)
            else:
                out = tmpdir / "main.go"
                out.write_text(code, encoding="utf-8")
                env = os.environ.copy()
                if "github.com/gen2brain/raylib-go/raylib" in code:
                    (tmpdir / "go.mod").write_text(
                        "module mer_program\n\n"
                        "go 1.23\n\n"
                        "require github.com/gen2brain/raylib-go/raylib v0.60.1\n\n"
                        "require (\n"
                        "\tgithub.com/ebitengine/purego v0.10.0 // indirect\n"
                        "\tgithub.com/jupiterrider/ffi v0.7.0 // indirect\n"
                        "\tgolang.org/x/exp v0.0.0-20240506185415-9bf2ced13842 // indirect\n"
                        ")\n",
                        encoding="utf-8",
                    )
                    # The purego build of raylib-go embeds the native library and
                    # uses dlopen, so no C compiler / cgo is needed.
                    env["CGO_ENABLED"] = "0"
                    subprocess.run(
                        ["go", "mod", "tidy"],
                        cwd=tmpdir,
                        env=env,
                        check=False,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                cmd = ["go", "run", "main.go"]
                result = subprocess.run(cmd, cwd=tmpdir, env=env, check=False)
        except FileNotFoundError:
            tool = "node" if target == "js" else "go"
            print(f"{tool} not found on PATH", file=sys.stderr)
            return 127
        return result.returncode
