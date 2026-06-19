"""Reading the target repository: file tree + relevant file contents.

Otto needs to give the model enough context to make a good edit without
dumping the entire repo into the prompt. This module:

  * lists tracked-ish files (skipping vendored / build / VCS dirs),
  * builds a compact tree string,
  * ranks files by relevance to the issue text (keyword overlap + path hints),
  * returns the top files' contents up to a byte budget.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

# Directories we never descend into. These are noise for code context.
SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".venv", "venv", "env", "dist", "build",
    ".idea", ".vscode", "target", ".tox", ".eggs", "coverage", ".next",
    ".cache", "vendor",
}

# Extensions worth reading as source/text. Everything else is treated as binary/asset.
TEXT_EXTS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".rs", ".rb",
    ".java", ".kt", ".c", ".h", ".cpp", ".hpp", ".cs", ".php", ".swift",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".md", ".txt", ".sh",
    ".html", ".css", ".sql", ".env", ".lock",
}

# Files always worth surfacing (config / metadata that hints at the test command).
ALWAYS_INTERESTING = {
    "package.json", "pyproject.toml", "setup.py", "setup.cfg", "tox.ini",
    "pytest.ini", "requirements.txt", "Makefile", "go.mod", "Cargo.toml",
    "README.md", "readme.md",
}

MAX_FILE_BYTES = 60_000  # don't read individual files larger than this


@dataclass
class RepoFile:
    path: str          # repo-relative, forward slashes
    abspath: Path
    size: int


def discover_files(root: Path) -> list[RepoFile]:
    """Walk `root`, skipping noise dirs, returning text files as RepoFile records."""
    files: list[RepoFile] = []
    for dirpath, dirnames, filenames in os.walk(root):
        # Prune skip dirs in place so os.walk doesn't descend.
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
        for fn in filenames:
            ext = Path(fn).suffix.lower()
            if ext not in TEXT_EXTS and fn not in ALWAYS_INTERESTING:
                continue
            ab = Path(dirpath) / fn
            try:
                size = ab.stat().st_size
            except OSError:
                continue
            if size > MAX_FILE_BYTES:
                continue
            rel = ab.relative_to(root).as_posix()
            files.append(RepoFile(path=rel, abspath=ab, size=size))
    files.sort(key=lambda f: f.path)
    return files


def build_tree(files: list[RepoFile], limit: int = 400) -> str:
    """A compact newline-separated list of repo-relative paths (capped)."""
    paths = [f.path for f in files[:limit]]
    extra = len(files) - len(paths)
    tree = "\n".join(paths)
    if extra > 0:
        tree += f"\n... and {extra} more files"
    return tree


_WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]+")


def _keywords(text: str) -> set[str]:
    """Lowercased identifier-ish tokens, length >= 3, from arbitrary text."""
    return {w.lower() for w in _WORD_RE.findall(text) if len(w) >= 3}


def rank_files(files: list[RepoFile], issue: str) -> list[RepoFile]:
    """Order files by relevance to the issue text.

    Scoring blends:
      - keyword overlap between the issue and the file's path,
      - keyword overlap between the issue and the file's contents,
      - a bump for source files (we prefer code over docs/config when scores tie),
      - a bump for ALWAYS_INTERESTING config files so the test command is visible.
    """
    issue_kw = _keywords(issue)
    scored: list[tuple[float, RepoFile]] = []
    for f in files:
        score = 0.0
        path_kw = _keywords(f.path)
        score += 4.0 * len(issue_kw & path_kw)

        try:
            content = f.abspath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            content = ""
        content_kw = _keywords(content)
        score += 2.0 * len(issue_kw & content_kw)

        name = Path(f.path).name
        # Config/metadata files that reveal the test command are worth surfacing,
        # but only modestly -- they should never outrank a real code match. READMEs
        # are excluded from this bump (they rarely hold the answer to a bug).
        if name in ALWAYS_INTERESTING and name.lower() != "readme.md":
            score += 1.5
        if Path(f.path).suffix.lower() in {".py", ".js", ".ts", ".go", ".rs", ".rb", ".java"}:
            score += 1.0

        scored.append((score, f))

    scored.sort(key=lambda t: (-t[0], t[1].path))
    return [f for _, f in scored]


def collect_context(
    root: Path,
    issue: str,
    max_files: int = 12,
    byte_budget: int = 80_000,
) -> tuple[str, list[str]]:
    """Build the file-context blob for the prompt.

    Returns (context_string, included_paths). The context string is a series of
    fenced sections, one per file, ordered by relevance, stopping when either
    max_files or byte_budget is hit.
    """
    files = discover_files(root)
    ranked = rank_files(files, issue)

    sections: list[str] = []
    included: list[str] = []
    used = 0
    for f in ranked:
        if len(included) >= max_files:
            break
        try:
            content = f.abspath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        block = f"### FILE: {f.path}\n```\n{content}\n```\n"
        if used + len(block) > byte_budget and included:
            break
        sections.append(block)
        included.append(f.path)
        used += len(block)

    return "\n".join(sections), included


def read_file(root: Path, rel_path: str) -> str | None:
    """Read a repo-relative file, or None if missing/unreadable."""
    p = (root / rel_path)
    if not p.is_file():
        return None
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
