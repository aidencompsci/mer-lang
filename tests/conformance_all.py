"""Cross-target conformance suite: one .mer program, same stdout on JS and Go.

Each tests/conformance/*.mer has a sibling *.out.expected. The program is
parsed once, lowered once, emitted for each requested target, and run with
Node (ES module) or ``go run``; both outputs must equal the expected file.

Concurrency cases (none yet; language syntax is still pending) run the Go
side under the race detector when the source contains a ``# go-race``
comment or the filename contains ``concurrency``.

Usage: conformance_all.py [js|go] [name-substring]
"""

from __future__ import annotations

import difflib
import subprocess
import tempfile
from pathlib import Path

from src.entrypoint import entrypoint
from src.targets import TARGETS, emit_module, lower_file

CONFORMANCE_DIR = Path(__file__).parent / "conformance"
TIMEOUT_SECONDS = 180


def get_all_files() -> list[Path]:
    return sorted(CONFORMANCE_DIR.glob("*.mer"))


def run_program(cmd: list[str], cwd: Path) -> tuple[int, str, str, str | None]:
    try:
        result = subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
    except FileNotFoundError:
        return 127, "", "", f"{cmd[0]} not found on PATH"
    except subprocess.TimeoutExpired:
        return 124, "", "", f"timed out after {TIMEOUT_SECONDS}s"
    return result.returncode, result.stdout, result.stderr, None


def emit_and_run(module, target: str, source: str, stem: str, tmpdir: Path) -> tuple[int, str, str, str | None]:
    code = emit_module(module, target)
    work = tmpdir / target
    work.mkdir(parents=True, exist_ok=True)
    if target == "js":
        (work / "main.mjs").write_text(code, encoding="utf-8")
        cmd = ["node", "main.mjs"]
    else:
        (work / "main.go").write_text(code, encoding="utf-8")
        use_race = "go-race" in source or "concurrency" in stem
        cmd = ["go", "run"] + (["-race"] if use_race else []) + ["main.go"]
    return run_program(cmd, work)


def run_conformance(targets: list[str], pattern: str | None) -> int:
    filenames = get_all_files()
    if pattern:
        filenames = [f for f in filenames if pattern in f.stem]
    total = len(filenames)
    passed = 0
    for filename in filenames:
        expected_path = filename.with_suffix(".out.expected")
        if not expected_path.exists():
            print(f"x {filename.stem}: missing {expected_path.name}")
            continue
        expected = expected_path.read_text(encoding="utf-8")
        source = filename.read_text(encoding="utf-8")
        try:
            module = lower_file(filename)
        except Exception as e:  # noqa: BLE001
            print(f"x {filename.stem}: lower failed: {type(e).__name__}: {e}")
            continue
        ok = True
        outputs: dict[str, str] = {}
        with tempfile.TemporaryDirectory(prefix="mer_conf_") as tmp:
            for target in targets:
                try:
                    rc, stdout, stderr, err = emit_and_run(
                        module, target, source, filename.stem, Path(tmp)
                    )
                except Exception as e:  # noqa: BLE001
                    print(f"x {filename.stem} [{target}]: emit failed: {type(e).__name__}: {e}")
                    ok = False
                    continue
                outputs[target] = stdout
                if err is not None:
                    print(f"x {filename.stem} [{target}]: {err}")
                    ok = False
                    continue
                if rc != 0:
                    print(f"x {filename.stem} [{target}]: exited {rc}")
                    if stderr.strip():
                        print(stderr.rstrip())
                    ok = False
                    continue
                if stdout != expected:
                    print(f"x {filename.stem} [{target}]: stdout mismatch")
                    diff = difflib.unified_diff(
                        expected.splitlines(keepends=True),
                        stdout.splitlines(keepends=True),
                        fromfile="expected",
                        tofile=target,
                    )
                    print("".join(diff).rstrip())
                    ok = False
        if len(outputs) > 1 and len(set(outputs.values())) > 1:
            print(f"x {filename.stem}: targets disagree: {', '.join(targets)}")
            ok = False
        if ok:
            print(f"✓ {filename.stem} ({', '.join(targets)})")
            passed += 1
    pct = int((passed / total) * 100) if total else 100
    print(f"Conformance: Passing {pct}% ({passed}/{total})")
    return 0 if passed == total else 1


@entrypoint
def main(*args: str) -> int:
    targets = list(TARGETS)
    rest = list(args)
    if rest and rest[0] in TARGETS:
        targets = [rest.pop(0)]
        rest = [t for t in rest if t != "all"] if rest and rest[0] == "all" else rest
    pattern = rest[0] if rest else None
    return run_conformance(targets, pattern)
