"""End-to-end test of the agent loop with a fake LLM backend.

No API key required: we monkeypatch otto.agent.get_backend to return a scripted
backend, then run the full plan -> edit -> test -> commit pipeline against a real
temporary git repo containing the buggy calculator.
"""

import subprocess
from pathlib import Path

import pytest

from otto.agent import AgentConfig, run


class FakeBackend:
    """A scripted backend.

    On the first edits() call it returns the wrong fix (still buggy) to force a
    second iteration; on the second call it returns the correct fix. This proves
    the feedback/iterate loop works without touching a real model.
    """

    name = "fake:test"

    def __init__(self):
        self.edit_calls = 0

    def plan(self, system, user):
        return "Fix multiply in calc/calculator.py to use * instead of +."

    def edits(self, system, user):
        self.edit_calls += 1
        if self.edit_calls == 1:
            # First attempt: still wrong (uses subtraction) -> tests fail.
            new = "def multiply(a, b):\n    return a - b\n"
        else:
            # Second attempt: correct.
            new = "def multiply(a, b):\n    return a * b\n"
        contents = (
            "\"\"\"A tiny calculator.\"\"\"\n\n\n"
            "def add(a, b):\n    return a + b\n\n\n"
            "def subtract(a, b):\n    return a - b\n\n\n"
            + new + "\n\n"
            "def divide(a, b):\n"
            "    if b == 0:\n"
            "        raise ZeroDivisionError(\"cannot divide by zero\")\n"
            "    return a / b\n"
        )
        return {
            "summary": "Fix multiply.",
            "done": True,
            "edits": [{"path": "calc/calculator.py", "action": "create", "contents": contents}],
        }


def _init_repo_from_example(tmp_path: Path) -> Path:
    """Copy the buggy_calculator example into a fresh git repo."""
    import shutil

    example = Path(__file__).resolve().parents[1] / "examples" / "buggy_calculator"
    dest = tmp_path / "repo"
    shutil.copytree(example, dest)
    subprocess.run(["git", "init", "-q"], cwd=dest, check=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=dest, check=True)
    subprocess.run(["git", "config", "user.name", "Dev User"], cwd=dest, check=True)
    subprocess.run(["git", "add", "-A"], cwd=dest, check=True)
    subprocess.run(["git", "commit", "-qm", "initial"], cwd=dest, check=True)
    return dest


def test_agent_fixes_bug_and_iterates(tmp_path, monkeypatch):
    pytest.importorskip("pytest")  # the sample repo's tests need pytest available
    if subprocess.run(["pytest", "--version"], capture_output=True).returncode != 0:
        pytest.skip("pytest CLI not available to run the sample repo's tests")

    repo = _init_repo_from_example(tmp_path)
    fake = FakeBackend()
    monkeypatch.setattr("otto.agent.get_backend", lambda **kw: fake)

    cfg = AgentConfig(
        repo_path=repo,
        issue="test_multiply fails: multiply returns the sum instead of the product",
        max_iterations=3,
        open_pr=False,  # no remote in a temp repo; will print diff instead
        quiet=True,
    )
    outcome = run(cfg)

    assert outcome.success, outcome.message
    assert fake.edit_calls == 2, "should have needed a second iteration after the first failed"
    # The fix landed on disk.
    assert "return a * b" in (repo / "calc" / "calculator.py").read_text()
    # A commit was made on an otto/ branch, authored by the repo's git user.
    branch = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo, capture_output=True, text=True
    ).stdout.strip()
    assert branch.startswith("otto/")
    author = subprocess.run(
        ["git", "log", "-1", "--format=%an <%ae>"], cwd=repo, capture_output=True, text=True
    ).stdout.strip()
    assert author == "Dev User <dev@example.com>"


def test_agent_dry_run_makes_no_commit(tmp_path, monkeypatch):
    if subprocess.run(["pytest", "--version"], capture_output=True).returncode != 0:
        pytest.skip("pytest CLI not available")

    repo = _init_repo_from_example(tmp_path)
    monkeypatch.setattr("otto.agent.get_backend", lambda **kw: FakeBackend())

    head_before = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True
    ).stdout.strip()

    cfg = AgentConfig(repo_path=repo, issue="fix multiply", dry_run=True, quiet=True)
    outcome = run(cfg)

    assert outcome.success
    head_after = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True
    ).stdout.strip()
    assert head_before == head_after, "dry run must not create a commit"


def test_agent_rejects_non_git_dir(tmp_path, monkeypatch):
    monkeypatch.setattr("otto.agent.get_backend", lambda **kw: FakeBackend())
    plain = tmp_path / "plain"
    plain.mkdir()
    outcome = run(AgentConfig(repo_path=plain, issue="x", quiet=True))
    assert not outcome.success
    assert "git" in outcome.message.lower()
