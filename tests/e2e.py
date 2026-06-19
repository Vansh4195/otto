#!/usr/bin/env python3
"""Free end-to-end smoke test for Otto against Google Gemini.

Otto's OpenAI/Gemini backends speak the OpenAI Chat Completions wire format
(see otto/llm.py -> OpenAIBackend / GeminiBackend). This script fires ONE minimal
real request in that exact shape at Google's OpenAI-compatible endpoint and checks
the response parses with non-empty text -- proving the request/parse path works
against a real model, for free.

Why a standalone script (not a pytest case): it makes a live network call and
needs a key, so it must never run as part of the no-key `pytest` suite. Run it
directly:

    export GEMINI_API_KEY=...        # free key: https://aistudio.google.com/apikey
    python tests/e2e.py

Behavior:
  - GEMINI_API_KEY unset  -> prints "SKIP ..." and exits 0 (nothing to test).
  - call succeeds + text  -> prints "PASS" and exits 0.
  - anything else         -> prints "FAIL: <reason>" and exits 1.

There is no browser here, so there is no CORS issue -- this is the reliable free
path to verify Otto's LLM plumbing end to end.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

# Same OpenAI-compatible endpoint and tiny request the Gemini backend uses.
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
MODEL = "gemini-2.0-flash"


def main() -> int:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        print("SKIP: GEMINI_API_KEY not set. Get a free key at "
              "https://aistudio.google.com/apikey and re-run.")
        return 0

    body = json.dumps({
        "model": MODEL,
        "messages": [{"role": "user", "content": "Reply with the single word: OK"}],
        "max_tokens": 20,  # tiny -> costs ~nothing on the free tier
    }).encode("utf-8")

    req = urllib.request.Request(
        ENDPOINT,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        print(f"FAIL: HTTP {exc.code} from Gemini endpoint: {detail}")
        return 1
    except Exception as exc:  # noqa: BLE001 - network/DNS/timeout etc.
        print(f"FAIL: request error: {exc}")
        return 1

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"FAIL: response was not valid JSON: {exc}")
        return 1

    if "error" in data:
        print(f"FAIL: API error: {data['error']}")
        return 1

    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        print(f"FAIL: unexpected response shape ({exc}): {raw[:300]}")
        return 1

    if not text or not text.strip():
        print("FAIL: model returned empty text.")
        return 1

    print(f"PASS (model replied: {text.strip()!r})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
