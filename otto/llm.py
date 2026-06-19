"""LLM backends for Otto.

Otto talks to one of two providers, picked from the environment:

- Anthropic  (ANTHROPIC_API_KEY)  -> default model: claude-opus-4-8
- OpenAI     (OPENAI_API_KEY)     -> default model: gpt-4o

Both backends expose the same two methods used by the rest of the agent:

    plan(system, user) -> str
        A free-form text plan describing how to address the issue.

    edits(system, user) -> dict
        A structured object: {"summary": str, "edits": [{path, action, contents?}], "done": bool}
        obtained via strict/JSON tool use so the shape is guaranteed.

Keeping both providers behind one interface means planner.py / editor.py never
care which model is in use.
"""

from __future__ import annotations

import json
import os
from typing import Any

# The JSON shape Otto asks the model to return for a set of file edits.
# `action` is one of: "create" (write/overwrite a file), "delete" (remove a file).
# A single "create" with the full new file contents is how we both add and modify
# files -- it keeps the contract simple and unambiguous to apply.
EDIT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {
            "type": "string",
            "description": "One or two sentences describing the change you are making.",
        },
        "edits": {
            "type": "array",
            "description": "The files to write or delete to address the issue.",
            "items": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Repo-relative path of the file, e.g. 'src/app.py'.",
                    },
                    "action": {
                        "type": "string",
                        "enum": ["create", "delete"],
                        "description": "'create' writes the full new file contents; 'delete' removes the file.",
                    },
                    "contents": {
                        "type": "string",
                        "description": "Full new contents of the file. Required for 'create', omit for 'delete'.",
                    },
                },
                "required": ["path", "action"],
                "additionalProperties": False,
            },
        },
        "done": {
            "type": "boolean",
            "description": "True if you believe the issue is fully resolved and no further edits are needed.",
        },
    },
    "required": ["summary", "edits", "done"],
    "additionalProperties": False,
}


class LLMError(RuntimeError):
    """Raised when no provider is configured or a call fails unrecoverably."""


class AnthropicBackend:
    """Backend using Anthropic's Messages API with strict tool use for structured edits."""

    def __init__(self, model: str | None = None, max_tokens: int = 16000) -> None:
        try:
            import anthropic  # noqa: F401
        except ImportError as exc:  # pragma: no cover - import guard
            raise LLMError(
                "The 'anthropic' package is required for the Anthropic backend. "
                "Install it with: pip install anthropic"
            ) from exc
        import anthropic

        self._anthropic = anthropic
        self.client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the env
        self.model = model or os.environ.get("OTTO_MODEL") or "claude-opus-4-8"
        self.max_tokens = max_tokens

    @property
    def name(self) -> str:
        return f"anthropic:{self.model}"

    def plan(self, system: str, user: str) -> str:
        resp = self.client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        return _anthropic_text(resp)

    def edits(self, system: str, user: str) -> dict[str, Any]:
        # A single strict tool forces the model to return exactly EDIT_SCHEMA.
        tool = {
            "name": "submit_edits",
            "description": "Submit the file edits that resolve the issue.",
            "strict": True,
            "input_schema": EDIT_SCHEMA,
        }
        try:
            resp = self.client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=system,
                tools=[tool],
                tool_choice={"type": "tool", "name": "submit_edits"},
                messages=[{"role": "user", "content": user}],
            )
        except self._anthropic.BadRequestError:
            # Older models / SDKs may reject `strict`; retry without it. The
            # forced tool_choice still guarantees a tool_use block.
            tool.pop("strict", None)
            resp = self.client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=system,
                tools=[tool],
                tool_choice={"type": "tool", "name": "submit_edits"},
                messages=[{"role": "user", "content": user}],
            )
        for block in resp.content:
            if getattr(block, "type", None) == "tool_use" and block.name == "submit_edits":
                return dict(block.input)
        raise LLMError("Anthropic response did not contain the expected tool call.")


class OpenAIBackend:
    """Backend using OpenAI's Chat Completions API with JSON-mode for structured edits."""

    def __init__(self, model: str | None = None, max_tokens: int = 16000) -> None:
        try:
            import openai  # noqa: F401
        except ImportError as exc:  # pragma: no cover - import guard
            raise LLMError(
                "The 'openai' package is required for the OpenAI backend. "
                "Install it with: pip install openai"
            ) from exc
        import openai

        self.client = openai.OpenAI()  # reads OPENAI_API_KEY from the env
        self.model = model or os.environ.get("OTTO_MODEL") or "gpt-4o"
        self.max_tokens = max_tokens

    @property
    def name(self) -> str:
        return f"openai:{self.model}"

    def plan(self, system: str, user: str) -> str:
        resp = self.client.chat.completions.create(
            model=self.model,
            max_tokens=self.max_tokens,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        )
        return resp.choices[0].message.content or ""

    def edits(self, system: str, user: str) -> dict[str, Any]:
        guidance = (
            system
            + "\n\nRespond with a single JSON object matching this schema "
            "(no markdown, no prose around it):\n"
            + json.dumps(EDIT_SCHEMA)
        )
        resp = self.client.chat.completions.create(
            model=self.model,
            max_tokens=self.max_tokens,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": guidance},
                {"role": "user", "content": user},
            ],
        )
        raw = resp.choices[0].message.content or "{}"
        return json.loads(raw)


def _anthropic_text(resp: Any) -> str:
    """Concatenate the text blocks of an Anthropic message response."""
    parts = [b.text for b in resp.content if getattr(b, "type", None) == "text"]
    return "\n".join(parts).strip()


def get_backend(
    provider: str | None = None,
    model: str | None = None,
    max_tokens: int = 16000,
) -> AnthropicBackend | OpenAIBackend:
    """Pick a backend.

    Selection order:
      1. explicit `provider` argument ("anthropic" | "openai")
      2. ANTHROPIC_API_KEY present -> Anthropic
      3. OPENAI_API_KEY present    -> OpenAI

    Raises LLMError with a clear message if nothing is configured.
    """
    if provider == "anthropic" or (provider is None and os.environ.get("ANTHROPIC_API_KEY")):
        return AnthropicBackend(model=model, max_tokens=max_tokens)
    if provider == "openai" or (provider is None and os.environ.get("OPENAI_API_KEY")):
        return OpenAIBackend(model=model, max_tokens=max_tokens)
    raise LLMError(
        "No LLM provider configured. Set ANTHROPIC_API_KEY (recommended) or "
        "OPENAI_API_KEY in your environment, or pass --provider explicitly."
    )
