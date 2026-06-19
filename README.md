# Otto

Otto is an autonomous coding agent that lives in your terminal. Point it at a
git repository, describe a bug or a feature in plain English, and Otto will:

1. **Read** the repo — build a file tree and pull in the files most relevant to your issue.
2. **Plan** the change with an LLM.
3. **Edit** the files, returning a validated, structured patch (not a free-text blob).
4. **Test** — auto-detect and run the repo's test command (`pytest`, `npm test`, `go test`, …).
5. **Iterate** — if the tests fail, feed the failure back to the model and try again (up to 3 times).
6. **Ship** — on success, create a branch, commit the change *as you* (the repo's
   own git user), and open a pull request with `gh` — or, if `gh` isn't available,
   print a clean unified diff.

It works today on small Python and JavaScript repos. There's a sample project and a
recorded walkthrough below.

## Install

```bash
git clone https://github.com/Vansh4195/otto.git
cd otto
pip install -e .            # installs the `otto` command
pip install anthropic        # for the Anthropic backend (recommended)
# or: pip install openai      # for the OpenAI backend
```

Otto has **no required dependencies of its own** — it only needs the SDK for the
provider you choose.

## Bring your own API key

Otto reads your key from the environment and talks to the provider directly. Nothing
is hardcoded and nothing is sent anywhere except the LLM provider you select.

```bash
export ANTHROPIC_API_KEY=sk-ant-...     # default provider, uses claude-opus-4-8
# or
export OPENAI_API_KEY=sk-...            # uses gpt-4o
```

If both are set, Anthropic wins; override with `--provider`.

## Usage

```bash
otto fix <path-to-git-repo> --issue "describe the bug or feature"
```

| Flag | Meaning |
|------|---------|
| `--issue`, `-i` | The bug to fix or feature to add (required). |
| `--provider` | `anthropic` or `openai`. Default: auto-detect from your env keys. |
| `--model` | Model id, e.g. `claude-opus-4-8` or `gpt-4o`. Default: the provider's recommended model. |
| `--test-cmd` | Override the test command (e.g. `pytest -q tests/unit`). Default: auto-detected. |
| `--max-iterations` | Max edit/test attempts. Default: 3. |
| `--no-pr` | Commit on a branch but don't open a PR (always print the diff). |
| `--dry-run` | Plan, edit, and test, but make no branch/commit/PR — just print the diff. |
| `--quiet`, `-q` | Suppress progress output. |

Exit code is `0` if the change succeeded (tests pass, or edits applied when no test
command exists) and `1` otherwise — handy in scripts and CI.

## Walkthrough

The repo ships with a deliberately broken sample project under
[`examples/buggy_calculator/`](examples/buggy_calculator/). Its `multiply()` adds
instead of multiplies, so one test fails:

```console
$ cd examples/buggy_calculator
$ pytest -q
..F.                                                                     [100%]
=================================== FAILURES ===================================
________________________________ test_multiply _________________________________
    def test_multiply():
>       assert multiply(3, 4) == 12
E       assert 7 == 12
E        +  where 7 = multiply(3, 4)
1 failed, 3 passed
```

Let Otto fix it:

```console
$ otto fix examples/buggy_calculator \
    --issue "test_multiply fails: multiply() returns the sum instead of the product" --no-pr

Otto using anthropic:claude-opus-4-8
Test command: pytest -q
Context: 5 files -> README.md, calc/calculator.py, tests/test_calculator.py, calc/__init__.py, pyproject.toml

--- Plan ---
- The failing test `test_multiply` expects multiply(3, 4) == 12.
- In `calc/calculator.py`, `multiply` returns `a + b` (addition) instead of the product.
- Fix: change the body of `multiply` to `return a * b`.
------------

=== Iteration 1/3 ===
Applied 1 edit(s): calc/calculator.py
Summary: Fix multiply to return the product (a * b) instead of the sum.
Tests passed.
Committed on branch otto/test-multiply-fails-... (author = target repo's git user).
No PR opened (gh unavailable/unauthenticated or no remote). Diff:
diff --git a/calc/calculator.py b/calc/calculator.py
@@ -10,8 +10,7 @@ def subtract(a, b):
 def multiply(a, b):
-    # BUG: uses addition instead of multiplication.
-    return a + b
+    return a * b

Done. Tests pass. Committed on branch otto/test-multiply-fails-...; printed diff above (no PR).
```

The fix landed on a new `otto/...` branch, committed under the *sample repo's* git
identity — not Otto's. With `gh` installed and the repo pushed to GitHub, Otto opens
a PR instead of printing the diff.

When the model's first attempt doesn't pass, Otto feeds the test output back and tries
again (up to `--max-iterations`), so it self-corrects on harder fixes rather than
stopping at the first failure.

## How it works

Otto is small and modular — each stage is one focused file:

| Module | Responsibility |
|--------|----------------|
| `otto/repo.py` | Walk the repo, skip vendored/build dirs, rank files by relevance to the issue, build the prompt context within a byte budget. |
| `otto/llm.py` | Provider backends (Anthropic, OpenAI) behind one interface. Structured edits come back via **strict tool use** (Anthropic) / **JSON mode** (OpenAI), so the patch shape is guaranteed. |
| `otto/editor.py` | Validate each edit stays inside the repo (no path traversal), apply create/delete actions, render unified diffs. |
| `otto/testrunner.py` | Detect the test command, run it, capture combined output. Clears stale `__pycache__` between runs so freshly-edited code is actually re-tested. |
| `otto/gitpr.py` | Branch, commit *as the target repo's user*, push, and open a PR via `gh` — or fall back to a printed diff. |
| `otto/agent.py` | The orchestration loop that ties plan → edit → test → iterate → ship together. |
| `otto/cli.py` | Argument parsing and the `otto fix` command. |

A few deliberate design choices:

- **Edits are full-file rewrites, validated before they touch disk.** The model returns
  the complete new contents of each changed file; Otto applies it atomically and refuses
  any path that escapes the repository root.
- **The commit is attributed to you, not the tool.** Otto never injects its own author —
  it commits under whatever `git config user.name`/`user.email` the target repo resolves to.
- **Tests are the ground truth.** Otto trusts a passing test command over the model's own
  "I'm done" claim, and iterates on real failure output.

## Development

```bash
pip install -e ".[dev]"
pytest -q          # 23 tests, no API key required
```

The test suite includes an end-to-end run of the full agent loop against a real
temporary git repo using a scripted backend (no network, no key) — including the
case where the first attempt fails and Otto iterates to a passing fix.

## License

MIT
