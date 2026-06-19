"""Prompt construction for the planner and editor steps."""

from __future__ import annotations

PLAN_SYSTEM = """You are Otto, a precise autonomous software engineer.
You are given a repository's file tree, the contents of the most relevant files,
and an issue to resolve (a bug to fix or a feature to add).

Write a short, concrete plan (a few bullet points) describing exactly what you
will change to resolve the issue: which files, which functions, and the nature
of the edit. Do not write code yet. Be specific and grounded in the files shown.
If the issue is a failing test, identify the root cause, not just the symptom."""

EDIT_SYSTEM = """You are Otto, a precise autonomous software engineer.
You resolve the issue by emitting concrete file edits through the submit_edits tool.

Rules:
- Make the smallest change that fully resolves the issue.
- For every file you change, return action "create" with the FULL new contents of
  that file (not a diff, not a fragment). To remove a file, use action "delete".
- Only touch files that need to change. Do not reformat unrelated code.
- Preserve the existing code style, imports, and structure.
- If you have enough information and your edits resolve the issue, set done=true.
- Never invent file paths that don't fit the project layout shown to you."""


def plan_user_prompt(issue: str, tree: str, context: str) -> str:
    return f"""# Issue
{issue}

# Repository file tree
{tree}

# Relevant file contents
{context}
"""


def edit_user_prompt(
    issue: str,
    tree: str,
    context: str,
    plan: str,
    test_feedback: str | None = None,
) -> str:
    parts = [
        f"# Issue\n{issue}\n",
        f"# Plan\n{plan}\n",
        f"# Repository file tree\n{tree}\n",
        f"# Relevant file contents\n{context}\n",
    ]
    if test_feedback:
        parts.append(
            "# Previous attempt failed the tests\n"
            "Your last set of edits was applied but the test command failed with the "
            "output below. Fix the remaining problem. The 'Relevant file contents' above "
            "already reflect your last edits.\n\n"
            f"```\n{test_feedback}\n```\n"
        )
    return "\n".join(parts)
