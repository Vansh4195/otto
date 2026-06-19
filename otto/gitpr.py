"""Git operations and pull-request creation for Otto.

After tests pass, Otto:
  * creates a new branch,
  * commits the change *as the target repo's configured user* (not Otto, not
    whoever ran the agent globally),
  * opens a PR with `gh` if it's installed and the repo is authenticated,
  * otherwise prints a clean unified diff for the user to apply by hand.

All git calls go through _git() which runs inside the target repo.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


class GitError(RuntimeError):
    pass


@dataclass
class PROutcome:
    branch: str
    committed: bool
    pr_url: str | None      # set if a PR was opened
    diff: str | None        # set if we fell back to printing a diff
    base_branch: str | None


def _git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(root),
        capture_output=True,
        text=True,
    )
    if check and proc.returncode != 0:
        raise GitError(
            f"git {' '.join(args)} failed ({proc.returncode}):\n{proc.stderr.strip()}"
        )
    return proc


def is_git_repo(root: Path) -> bool:
    proc = _git(root, "rev-parse", "--is-inside-work-tree", check=False)
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def current_branch(root: Path) -> str:
    return _git(root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()


def has_changes(root: Path) -> bool:
    """True if there are staged/unstaged changes in the working tree."""
    return bool(_git(root, "status", "--porcelain").stdout.strip())


def create_branch(root: Path, name: str) -> None:
    _git(root, "checkout", "-b", name)


def stage_and_commit(root: Path, message: str) -> bool:
    """Stage all changes and commit as the repo's configured author.

    We deliberately do NOT inject an author here: the commit is attributed to
    whatever `git config user.name`/`user.email` the *target* repo resolves to,
    i.e. the end user running Otto on their own project.
    Returns True if a commit was made, False if there was nothing to commit.
    """
    _git(root, "add", "-A")
    if not _git(root, "diff", "--cached", "--quiet", check=False).returncode:
        return False  # nothing staged
    _git(root, "commit", "-m", message)
    return True


def _gh_available(root: Path) -> bool:
    """gh installed AND authenticated for this repo's host."""
    if shutil.which("gh") is None:
        return False
    proc = subprocess.run(
        ["gh", "auth", "status"], cwd=str(root), capture_output=True, text=True
    )
    return proc.returncode == 0


def _has_remote(root: Path) -> bool:
    return bool(_git(root, "remote", check=False).stdout.strip())


def open_pr(
    root: Path,
    branch: str,
    base: str,
    title: str,
    body: str,
) -> str | None:
    """Push the branch and open a PR with gh. Returns the PR URL, or None on failure."""
    if not _gh_available(root) or not _has_remote(root):
        return None
    push = _git(root, "push", "-u", "origin", branch, check=False)
    if push.returncode != 0:
        return None
    proc = subprocess.run(
        [
            "gh", "pr", "create",
            "--base", base,
            "--head", branch,
            "--title", title,
            "--body", body,
        ],
        cwd=str(root),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return None
    # gh prints the PR URL on stdout.
    url = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else None
    return url


def working_diff(root: Path) -> str:
    """Unified diff of everything since the base (staged + unstaged + untracked-ish)."""
    # Show committed-vs-base if we just committed on a branch, else working diff.
    return _git(root, "diff", "HEAD~1..HEAD", check=False).stdout or _git(root, "diff").stdout
