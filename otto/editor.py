"""Applying structured edits to the working tree and rendering diffs.

The model returns a list of edits (see llm.EDIT_SCHEMA). This module validates
each edit stays inside the repo, applies create/delete actions, and can render a
clean unified diff of what changed (used for the no-PR fallback and logging).
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class EditError(ValueError):
    """Raised when an edit is malformed or tries to escape the repo."""


@dataclass
class AppliedEdit:
    path: str
    action: str          # "create" | "delete"
    before: str | None   # prior contents (None if the file didn't exist)
    after: str | None    # new contents (None for delete)


@dataclass
class ApplyResult:
    summary: str
    done: bool
    applied: list[AppliedEdit] = field(default_factory=list)


def _safe_target(root: Path, rel_path: str) -> Path:
    """Resolve `rel_path` under `root`, rejecting traversal and absolute paths."""
    if not rel_path or rel_path.strip() != rel_path:
        raise EditError(f"Invalid path: {rel_path!r}")
    candidate = (root / rel_path)
    # Resolve without requiring existence (the file may be new). Compare against root.
    resolved_root = root.resolve()
    resolved = candidate.resolve()
    if resolved != resolved_root and resolved_root not in resolved.parents:
        raise EditError(f"Path escapes the repository: {rel_path!r}")
    return candidate


def apply_edits(root: Path, payload: dict[str, Any]) -> ApplyResult:
    """Apply the model's edit payload to the working tree under `root`.

    `payload` is the dict from llm.*.edits(): {summary, edits, done}.
    Returns an ApplyResult recording before/after contents for each file so the
    caller can render diffs or, if needed, understand what changed.
    """
    summary = str(payload.get("summary", "")).strip()
    done = bool(payload.get("done", False))
    edits = payload.get("edits") or []
    if not isinstance(edits, list):
        raise EditError("'edits' must be a list.")

    result = ApplyResult(summary=summary, done=done)

    for edit in edits:
        if not isinstance(edit, dict):
            raise EditError(f"Each edit must be an object, got: {type(edit).__name__}")
        path = edit.get("path")
        action = edit.get("action")
        if not isinstance(path, str):
            raise EditError("Edit is missing a string 'path'.")
        if action not in ("create", "delete"):
            raise EditError(f"Unknown edit action {action!r} for {path!r}.")

        target = _safe_target(root, path)
        before = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else None

        if action == "delete":
            if target.is_file():
                target.unlink()
            result.applied.append(AppliedEdit(path=path, action="delete", before=before, after=None))
            continue

        # action == "create": write full contents (creating parent dirs as needed).
        contents = edit.get("contents")
        if contents is None:
            raise EditError(f"'create' edit for {path!r} is missing 'contents'.")
        contents = str(contents)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(contents, encoding="utf-8")
        result.applied.append(AppliedEdit(path=path, action="create", before=before, after=contents))

    return result


def render_diff(applied: list[AppliedEdit]) -> str:
    """Render a unified diff for a list of applied edits."""
    chunks: list[str] = []
    for e in applied:
        before = (e.before or "").splitlines(keepends=True)
        after = (e.after or "").splitlines(keepends=True)
        from_name = f"a/{e.path}" if e.before is not None else "/dev/null"
        to_name = f"b/{e.path}" if e.after is not None else "/dev/null"
        diff = difflib.unified_diff(before, after, fromfile=from_name, tofile=to_name)
        text = "".join(diff)
        if not text and e.action == "create" and e.before == e.after:
            continue  # no-op write
        chunks.append(text if text else f"# {e.action} {e.path} (no textual change)\n")
    return "\n".join(chunks)
