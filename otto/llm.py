"""LLM backends for Otto.

Otto talks to one of three providers, picked from the environment:

- Anthropic  (ANTHROPIC_API_KEY)  -> default model: claude-opus-4-8
- OpenAI     (OPENAI_API_KEY)      -> default model: gpt-4o
- Gemini     (GEMINI_API_KEY)      -> default model: gemini-2.0-flash  (free tier)

The Gemini backend talks to Google's OpenAI-compatible endpoint, so it reuses the
exact same Chat Completions request shape as the OpenAI backend -- it just points
the SDK at a different base URL and reads a different key. That keeps Gemini a
zero-cost way to try Otto (get a free key at https://aistudio.google.com/apikey).

All backends expose the same two methods used by the rest of the agent:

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
    """Backend using OpenAI's Chat Completions API with JSON-mode for structured edits.

    Subclasses can point the same request shape at any OpenAI-compatible endpoint
    by overriding the class attributes below -- that is exactly how the Gemini
    backend reuses this logic without duplicating it.
    """

    # Overridden by OpenAI-compatible providers (e.g. Gemini).
    provider_label = "openai"
    default_model = "gpt-4o"
    api_key_env = "OPENAI_API_KEY"
    base_url: str | None = None  # None -> the openai SDK's default (api.openai.com)

    def __init__(self, model: str | None = None, max_tokens: int = 16000) -> None:
        try:
            import openai  # noqa: F401
        except ImportError as exc:  # pragma: no cover - import guard
            raise LLMError(
                f"The 'openai' package is required for the {self.provider_label} backend. "
                "Install it with: pip install openai"
            ) from exc
        import openai

        kwargs: dict[str, Any] = {}
        if self.base_url:
            kwargs["base_url"] = self.base_url
            # For non-OpenAI endpoints the SDK won't find OPENAI_API_KEY; pass the
            # provider's own key explicitly (and fail with a clear message if unset).
            api_key = os.environ.get(self.api_key_env)
            if not api_key:
                raise LLMError(
                    f"{self.api_key_env} is not set. The {self.provider_label} backend "
                    f"reads its key from {self.api_key_env}."
                )
            kwargs["api_key"] = api_key
        self.client = openai.OpenAI(**kwargs)  # reads OPENAI_API_KEY from env by default
        self.model = model or os.environ.get("OTTO_MODEL") or self.default_model
        self.max_tokens = max_tokens

    @property
    def name(self) -> str:
        return f"{self.provider_label}:{self.model}"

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


# Google's OpenAI-compatible base URL. Same Chat Completions request/response shape
# as OpenAI, so GeminiBackend is just OpenAIBackend pointed here with a free model.
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


class GeminiBackend(OpenAIBackend):
    """Free-tier backend via Google Gemini's OpenAI-compatible endpoint.

    Inherits OpenAIBackend's plan()/edits() verbatim -- only the endpoint, key,
    and default model change. Get a free key at https://aistudio.google.com/apikey
    and export it as GEMINI_API_KEY.
    """

    provider_label = "gemini"
    default_model = "gemini-2.0-flash"
    api_key_env = "GEMINI_API_KEY"
    base_url = GEMINI_BASE_URL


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
      1. explicit `provider` argument ("anthropic" | "openai" | "gemini")
      2. ANTHROPIC_API_KEY present -> Anthropic
      3. OPENAI_API_KEY present    -> OpenAI
      4. GEMINI_API_KEY present    -> Gemini (free tier)

    Raises LLMError with a clear message if nothing is configured.
    """
    if provider == "anthropic" or (provider is None and os.environ.get("ANTHROPIC_API_KEY")):
        return AnthropicBackend(model=model, max_tokens=max_tokens)
    if provider == "openai" or (provider is None and os.environ.get("OPENAI_API_KEY")):
        return OpenAIBackend(model=model, max_tokens=max_tokens)
    if provider == "gemini" or (provider is None and os.environ.get("GEMINI_API_KEY")):
        return GeminiBackend(model=model, max_tokens=max_tokens)
    raise LLMError(
        "No LLM provider configured. Set ANTHROPIC_API_KEY (recommended), "
        "OPENAI_API_KEY, or GEMINI_API_KEY (free: https://aistudio.google.com/apikey) "
        "in your environment, or pass --provider explicitly."
    )
