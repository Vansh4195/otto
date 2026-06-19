"""Command-line interface for Otto.

Usage:
    otto fix <path-to-git-repo> --issue "describe the bug or feature"

See `otto fix --help` for all options.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .agent import AgentConfig, run


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="otto",
        description="Otto - an autonomous coding agent. Reads a repo, asks an LLM "
        "for a plan and concrete edits, applies them, runs the tests, and iterates.",
    )
    parser.add_argument("--version", action="version", version=f"otto {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    fix = sub.add_parser("fix", help="Fix a bug or implement a feature in a git repo.")
    fix.add_argument("repo", type=Path, help="Path to the target git repository.")
    fix.add_argument(
        "--issue", "-i", required=True,
        help="Describe the bug to fix or the feature to add.",
    )
    fix.add_argument(
        "--provider", choices=["anthropic", "openai", "gemini"], default=None,
        help="LLM provider. 'gemini' is free (https://aistudio.google.com/apikey). "
        "Default: auto-detect from ANTHROPIC_API_KEY / OPENAI_API_KEY / GEMINI_API_KEY.",
    )
    fix.add_argument(
        "--model", default=None,
        help="Model id (e.g. claude-opus-4-8, gpt-4o, or gemini-2.0-flash). "
        "Default: provider's recommended model.",
    )
    fix.add_argument(
        "--test-cmd", default=None,
        help="Override the test command (e.g. 'pytest -q tests/'). Default: auto-detect.",
    )
    fix.add_argument(
        "--max-iterations", type=int, default=3,
        help="Maximum edit/test attempts. Default: 3.",
    )
    fix.add_argument(
        "--no-pr", action="store_true",
        help="Commit on a branch but do not open a PR (always print the diff).",
    )
    fix.add_argument(
        "--dry-run", action="store_true",
        help="Plan, edit, and test, but make no branch/commit/PR; just print the diff.",
    )
    fix.add_argument("--quiet", "-q", action="store_true", help="Suppress progress output.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "fix":
        cfg = AgentConfig(
            repo_path=args.repo,
            issue=args.issue,
            provider=args.provider,
            model=args.model,
            test_cmd=args.test_cmd,
            max_iterations=args.max_iterations,
            open_pr=not args.no_pr,
            dry_run=args.dry_run,
            quiet=args.quiet,
        )
        outcome = run(cfg)
        return 0 if outcome.success else 1

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
