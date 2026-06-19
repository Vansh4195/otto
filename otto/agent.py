"""The Otto agent loop: plan -> edit -> test -> iterate -> commit/PR."""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import gitpr, prompts, repo
from .editor import AppliedEdit, apply_edits, render_diff
from .llm import LLMError, get_backend
from .testrunner import TestResult, detect_test_command, run_tests

# Truncate test output fed back to the model so we stay well within context.
MAX_FEEDBACK_CHARS = 8000


@dataclass
class AgentConfig:
    repo_path: Path
    issue: str
    provider: str | None = None
    model: str | None = None
    test_cmd: str | None = None
    max_iterations: int = 3
    open_pr: bool = True
    dry_run: bool = False           # plan + edit + test, but no branch/commit/PR
    quiet: bool = False


@dataclass
class AgentOutcome:
    success: bool
    plan: str = ""
    iterations: int = 0
    test_result: TestResult | None = None
    applied: list[AppliedEdit] = field(default_factory=list)
    pr: gitpr.PROutcome | None = None
    message: str = ""


def _log(cfg: AgentConfig, msg: str) -> None:
    if not cfg.quiet:
        print(msg, flush=True)


def _slug(text: str, maxlen: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:maxlen] or "change"


def run(cfg: AgentConfig) -> AgentOutcome:
    def fail(message: str, **kw) -> AgentOutcome:
        # Always surface why we stopped, even on the quiet path's early returns.
        if cfg.quiet:
            print(f"otto: {message}", flush=True)
        else:
            _log(cfg, f"\nError: {message}")
        return AgentOutcome(success=False, message=message, **kw)

    root = cfg.repo_path.resolve()
    if not root.is_dir():
        return fail(f"Not a directory: {root}")
    if not gitpr.is_git_repo(root):
        return fail(f"Not a git repository: {root}")

    try:
        backend = get_backend(provider=cfg.provider, model=cfg.model)
    except LLMError as exc:
        return fail(str(exc))
    _log(cfg, f"Otto using {backend.name}")

    # Detect or accept the test command up front.
    test_cmd = cfg.test_cmd or detect_test_command(root)
    if test_cmd:
        _log(cfg, f"Test command: {test_cmd}")
    else:
        _log(cfg, "No test command detected (will apply edits without running tests).")

    # --- Plan -------------------------------------------------------------
    tree, context, included = _gather(root, cfg.issue)
    _log(cfg, f"Context: {len(included)} files -> {', '.join(included) if included else '(none)'}")
    try:
        plan = backend.plan(
            prompts.PLAN_SYSTEM,
            prompts.plan_user_prompt(cfg.issue, tree, context),
        )
    except Exception as exc:  # noqa: BLE001 - surface any provider error cleanly
        return fail(f"Planning failed: {exc}")
    _log(cfg, "\n--- Plan ---\n" + plan + "\n------------")

    # --- Edit / test loop -------------------------------------------------
    all_applied: list[AppliedEdit] = []
    last_test: TestResult | None = None
    feedback: str | None = None
    iterations = 0

    for i in range(1, cfg.max_iterations + 1):
        iterations = i
        _log(cfg, f"\n=== Iteration {i}/{cfg.max_iterations} ===")

        # Re-read context each iteration so the model sees its own prior edits.
        tree, context, _ = _gather(root, cfg.issue)
        try:
            payload = backend.edits(
                prompts.EDIT_SYSTEM,
                prompts.edit_user_prompt(cfg.issue, tree, context, plan, feedback),
            )
        except Exception as exc:  # noqa: BLE001
            return fail(f"Edit generation failed: {exc}", plan=plan, iterations=i)

        try:
            result = apply_edits(root, payload)
        except Exception as exc:  # noqa: BLE001
            return fail(f"Applying edits failed: {exc}", plan=plan, iterations=i)

        all_applied.extend(result.applied)
        changed = [e.path for e in result.applied]
        _log(cfg, f"Applied {len(result.applied)} edit(s): {', '.join(changed) or '(none)'}")
        if result.summary:
            _log(cfg, f"Summary: {result.summary}")

        if not test_cmd:
            # No way to verify; trust the model's `done` flag.
            if result.done:
                _log(cfg, "No test command; trusting model's done=true.")
                last_test = None
                break
            feedback = None
            continue

        last_test = run_tests(root, test_cmd)
        if last_test.passed:
            _log(cfg, "Tests passed.")
            break
        _log(cfg, f"Tests failed (exit {last_test.returncode}). Feeding output back to the model.")
        feedback = _truncate(last_test.output)
    else:
        # Loop exhausted without a passing run.
        pass

    success = (test_cmd is None) or (last_test is not None and last_test.passed)

    # --- Commit / PR ------------------------------------------------------
    pr: gitpr.PROutcome | None = None
    if success and not cfg.dry_run and all_applied:
        pr = _finalize(cfg, root, plan)

    if cfg.dry_run and all_applied:
        _log(cfg, "\n--- Proposed diff (dry run) ---\n" + render_diff(all_applied))

    msg = _final_message(success, test_cmd, last_test, pr, all_applied)
    _log(cfg, "\n" + msg)
    return AgentOutcome(
        success=success,
        plan=plan,
        iterations=iterations,
        test_result=last_test,
        applied=all_applied,
        pr=pr,
        message=msg,
    )


def _gather(root: Path, issue: str) -> tuple[str, str, list[str]]:
    files = repo.discover_files(root)
    tree = repo.build_tree(files)
    context, included = repo.collect_context(root, issue)
    return tree, context, included


def _truncate(text: str) -> str:
    if len(text) <= MAX_FEEDBACK_CHARS:
        return text
    head = text[: MAX_FEEDBACK_CHARS // 2]
    tail = text[-MAX_FEEDBACK_CHARS // 2 :]
    return f"{head}\n... [output truncated] ...\n{tail}"


def _finalize(cfg: AgentConfig, root: Path, plan: str) -> gitpr.PROutcome | None:
    base = gitpr.current_branch(root)
    branch = f"otto/{_slug(cfg.issue)}-{datetime.datetime.now():%Y%m%d%H%M%S}"
    try:
        gitpr.create_branch(root, branch)
    except gitpr.GitError as exc:
        _log(cfg, f"Could not create branch: {exc}")
        return None

    title = f"Otto: {cfg.issue.strip().splitlines()[0][:60]}"
    body = f"Resolves the following request:\n\n> {cfg.issue.strip()}\n\n## Plan\n{plan}\n"
    committed = gitpr.stage_and_commit(root, title)
    if not committed:
        _log(cfg, "Nothing to commit.")
        return gitpr.PROutcome(branch=branch, committed=False, pr_url=None, diff=None, base_branch=base)

    _log(cfg, f"Committed on branch {branch} (author = target repo's git user).")

    pr_url = None
    diff = None
    if cfg.open_pr:
        pr_url = gitpr.open_pr(root, branch, base, title, body)
    if pr_url:
        _log(cfg, f"Opened PR: {pr_url}")
    else:
        diff = gitpr.working_diff(root)
        _log(cfg, "No PR opened (gh unavailable/unauthenticated or no remote). Diff:")
        _log(cfg, diff)

    return gitpr.PROutcome(branch=branch, committed=True, pr_url=pr_url, diff=diff, base_branch=base)


def _final_message(
    success: bool,
    test_cmd: str | None,
    last_test: TestResult | None,
    pr: gitpr.PROutcome | None,
    applied: list[AppliedEdit],
) -> str:
    if not applied:
        return "No edits were produced."
    if not success:
        detail = ""
        if last_test is not None:
            detail = f" Last test run exited {last_test.returncode}."
        return f"Could not get tests passing within the iteration budget.{detail}"
    head = "Done. "
    if test_cmd:
        head += "Tests pass. "
    else:
        head += "Edits applied (no test command to verify). "
    if pr and pr.pr_url:
        head += f"PR: {pr.pr_url}"
    elif pr and pr.committed:
        head += f"Committed on branch {pr.branch}; printed diff above (no PR)."
    return head
