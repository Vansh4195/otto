"""Detecting and running the target repo's test suite.

Otto figures out how to test a repo from its files:

  * pyproject.toml / setup.py / pytest.ini / tests dir / test_*.py  -> pytest
  * package.json with a "test" script                              -> npm test
  * go.mod                                                         -> go test ./...
  * Cargo.toml                                                     -> cargo test

The detected command can be overridden with --test-cmd. Running returns the
combined output and exit code; on failure that output is fed back to the model.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class TestResult:
    command: str
    returncode: int
    output: str           # combined stdout + stderr

    @property
    def passed(self) -> bool:
        return self.returncode == 0


def detect_test_command(root: Path) -> str | None:
    """Best-effort detection of the repo's test command. Returns None if unknown."""
    has = lambda name: (root / name).exists()

    # Python: prefer pytest when there's any sign of it.
    py_signals = [
        has("pytest.ini"),
        has("tox.ini"),
        has("setup.py"),
        has("pyproject.toml"),
        has("tests"),
        has("test"),
        any(root.glob("test_*.py")),
        any(root.glob("*_test.py")),
        any(root.rglob("test_*.py")),
    ]
    if any(py_signals):
        return "pytest -q"

    # Node: only if package.json actually defines a test script.
    pkg = root / "package.json"
    if pkg.is_file():
        try:
            data = json.loads(pkg.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data.get("scripts"), dict) and data["scripts"].get("test"):
                return "npm test --silent"
        except (json.JSONDecodeError, OSError):
            pass

    if has("go.mod"):
        return "go test ./..."
    if has("Cargo.toml"):
        return "cargo test"

    return None


def run_tests(root: Path, command: str, timeout: int = 600) -> TestResult:
    """Run `command` in `root`, capturing combined output.

    Uses a shell-free argv split so the command is predictable. The repo's own
    directory is prepended to PYTHONPATH so `pytest` imports the package under test.

    Otto edits files between successive runs, often within the same second. Python
    keys its bytecode cache on the source mtime, so a stale ``.pyc`` from the previous
    iteration can be imported instead of the just-edited ``.py`` -- causing the test
    runner to "see" the old code. We defend against that by clearing ``__pycache__``
    before each run and disabling bytecode writes for the run.
    """
    _clear_pycache(root)
    argv = shlex.split(command)
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(root), env.get("PYTHONPATH", "")]
    ).rstrip(os.pathsep)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.run(
            argv,
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError:
        return TestResult(
            command=command,
            returncode=127,
            output=f"Test command not found: {argv[0]!r}. "
            f"Is it installed and on PATH? You can override with --test-cmd.",
        )
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or "") + (exc.stderr or "")
        return TestResult(
            command=command,
            returncode=124,
            output=f"Test command timed out after {timeout}s.\n{out}",
        )
    output = (proc.stdout or "") + (proc.stderr or "")
    return TestResult(command=command, returncode=proc.returncode, output=output)


def _clear_pycache(root: Path) -> None:
    """Remove __pycache__ dirs and loose .pyc files so edited sources are re-read."""
    for cache in root.rglob("__pycache__"):
        # Skip caches under skipped/vendored trees to keep this cheap.
        if any(part in {".git", "node_modules", ".venv", "venv"} for part in cache.parts):
            continue
        shutil.rmtree(cache, ignore_errors=True)
