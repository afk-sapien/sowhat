"""Zero-API-key judge clients: local subscription CLIs, OpenAI-compatible HTTP (stdlib), and Mock."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

_FENCE_RE = re.compile(r"```(?:json)?\s*\n?(.*?)\n?\s*```", re.DOTALL | re.IGNORECASE)
_DOMAIN_KEYS = frozenset(
    {
        "findings",
        "reconstructed_claim",
        "inferred_relation",
        "needed_for_paragraph_claim",
        "is_novel",
    }
)


@runtime_checkable
class JudgeClient(Protocol):
    """Protocol implemented by all judge backends."""

    model_name: str

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        """Execute a prompt pair and return the parsed JSON object."""
        ...


def _iter_balanced_objects(text: str) -> list[str]:
    """Yield balanced top-level {...} substrings while respecting JSON string escapes."""
    candidates: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        if text[i] != "{":
            i += 1
            continue
        depth = 0
        in_str = False
        escaped = False
        start = i
        j = i
        while j < n:
            ch = text[j]
            if in_str:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        candidates.append(text[start : j + 1])
                        i = j
                        break
            j += 1
        i += 1
    return candidates


def _unwrap_envelope(data: dict[str, Any], depth: int = 0) -> dict[str, Any]:
    """Unwrap CLI/API response envelopes (Claude CLI, Gemini CLI, OpenAI chat responses)."""
    if depth > 4:
        return data
    if any(k in data for k in _DOMAIN_KEYS):
        return data

    # Claude CLI structured_output field
    structured = data.get("structured_output")
    if isinstance(structured, dict):
        return _unwrap_envelope(structured, depth + 1)

    # Claude CLI envelope: {"type": "result", "result": "..."} or {"result": {...}}
    if "result" in data:
        if data.get("is_error") is True:
            raise ValueError(f"CLI judge returned an error envelope: {data.get('result')!r}")
        inner = data["result"]
        if isinstance(inner, dict):
            return _unwrap_envelope(inner, depth + 1)
        if isinstance(inner, str) and inner.strip():
            return _extract_json(inner, _depth=depth + 1)

    # Gemini CLI envelope: {"response": "..."}
    if "response" in data:
        inner = data["response"]
        if isinstance(inner, dict):
            return _unwrap_envelope(inner, depth + 1)
        if isinstance(inner, str) and inner.strip():
            return _extract_json(inner, _depth=depth + 1)

    # OpenAI chat completion envelope
    choices = data.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0]
        if isinstance(first, dict):
            msg = first.get("message")
            if isinstance(msg, dict) and isinstance(msg.get("content"), str):
                return _extract_json(msg["content"], _depth=depth + 1)

    return data


def _extract_json(text: str, *, _depth: int = 0) -> dict[str, Any]:
    """Extract a JSON object from raw JSON, fenced markdown blocks, or CLI envelopes."""
    if _depth > 5:
        raise ValueError("Exceeded maximum JSON envelope unwrapping depth.")
    cleaned = text.strip()
    if not cleaned:
        raise ValueError("Judge returned an empty response; expected JSON object.")

    # 1. Direct JSON parse
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return _unwrap_envelope(parsed, depth=_depth)
    except json.JSONDecodeError:
        pass

    # 2. Fenced code blocks (```json ... ``` or ``` ... ```)
    for match in _FENCE_RE.finditer(cleaned):
        block = match.group(1).strip()
        if not block:
            continue
        try:
            parsed = json.loads(block)
            if isinstance(parsed, dict):
                return _unwrap_envelope(parsed, depth=_depth)
        except json.JSONDecodeError:
            continue

    # 3. Balanced JSON object scan within surrounding prose
    for candidate in _iter_balanced_objects(cleaned):
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return _unwrap_envelope(parsed, depth=_depth)
        except json.JSONDecodeError:
            continue

    excerpt = cleaned[:200].replace("\n", " ")
    raise ValueError(f"Could not extract a valid JSON object from judge output: {excerpt!r}")


def _combine_prompts(system_prompt: str, user_prompt: str) -> str:
    if not system_prompt.strip():
        return user_prompt
    return f"SYSTEM INSTRUCTIONS:\n{system_prompt.strip()}\n\nUSER TASK:\n{user_prompt.strip()}"


class ClaudeCLIClient:
    """Local subscription client wrapping `claude -p --output-format json`."""

    def __init__(
        self,
        *,
        model: str | None = None,
        timeout: int = 120,
        binary: str = "claude",
    ) -> None:
        self.model = model
        self.timeout = timeout
        self.binary = binary
        self.model_name = f"claude:{model}" if model else "claude"

    def build_command(self, system_prompt: str) -> list[str]:
        cmd = [self.binary, "-p", "--output-format", "json"]
        if self.model:
            cmd.extend(["--model", self.model])
        if system_prompt.strip():
            cmd.extend(["--system-prompt", system_prompt])
        return cmd

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        cmd = self.build_command(system_prompt)
        proc = subprocess.run(
            cmd,
            input=user_prompt,
            capture_output=True,
            text=True,
            timeout=self.timeout,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout).strip()
            raise RuntimeError(f"claude CLI failed (exit {proc.returncode}): {err}")
        return _extract_json(proc.stdout)


class CodexCLIClient:
    """Local subscription client wrapping `codex exec`."""

    def __init__(
        self,
        *,
        model: str | None = None,
        timeout: int = 120,
        binary: str = "codex",
    ) -> None:
        self.model = model
        self.timeout = timeout
        self.binary = binary
        self.model_name = f"codex:{model}" if model else "codex"

    def build_command(self) -> list[str]:
        cmd = [self.binary, "exec"]
        if self.model:
            cmd.extend(["--model", self.model])
        cmd.append("-")
        return cmd

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        cmd = self.build_command()
        combined = _combine_prompts(system_prompt, user_prompt)
        proc = subprocess.run(
            cmd,
            input=combined,
            capture_output=True,
            text=True,
            timeout=self.timeout,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout).strip()
            raise RuntimeError(f"codex CLI failed (exit {proc.returncode}): {err}")
        return _extract_json(proc.stdout)


class GeminiCLIClient:
    """Local subscription client wrapping `gemini -p`."""

    def __init__(
        self,
        *,
        model: str | None = None,
        timeout: int = 120,
        binary: str = "gemini",
    ) -> None:
        self.model = model
        self.timeout = timeout
        self.binary = binary
        self.model_name = f"gemini:{model}" if model else "gemini"

    def build_command(self, prompt: str) -> list[str]:
        cmd = [self.binary, "-p", prompt]
        if self.model:
            cmd.extend(["--model", self.model])
        return cmd

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        combined = _combine_prompts(system_prompt, user_prompt)
        cmd = self.build_command(combined)
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=self.timeout,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout).strip()
            raise RuntimeError(f"gemini CLI failed (exit {proc.returncode}): {err}")
        return _extract_json(proc.stdout)


class OpenAICompatClient:
    """Stdlib urllib.request client for OpenAI-compatible HTTP endpoints (Ollama, vLLM, OpenAI)."""

    def __init__(
        self,
        *,
        model: str = "llama3.1",
        base_url: str = "http://localhost:11434/v1",
        api_key: str | None = None,
        timeout: int = 120,
        provider_name: str = "openai-compat",
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.model_name = f"{provider_name}:{model}"

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        url = f"{self.base_url}/chat/completions"
        body = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "response_format": {"type": "json_object"},
        }
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(
                f"OpenAI-compatible endpoint {url} returned HTTP {exc.code}: {detail}"
            ) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Failed to reach OpenAI-compatible endpoint {url}: {exc}") from exc

        return _extract_json(raw)


class MockJudgeClient:
    """Deterministic mock judge client for unit tests and offline pipelines."""

    def __init__(
        self,
        responder: dict[str, Any] | list[dict[str, Any]] | Callable[[str, str], dict[str, Any]],
        *,
        model: str = "mock",
    ) -> None:
        self._responder = responder
        self._index = 0
        self.model_name = model
        self.calls: list[tuple[str, str]] = []

    def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        self.calls.append((system_prompt, user_prompt))
        if callable(self._responder):
            return dict(self._responder(system_prompt, user_prompt))
        if isinstance(self._responder, list):
            if not self._responder:
                return {"findings": []}
            item = self._responder[min(self._index, len(self._responder) - 1)]
            self._index += 1
            return dict(item)
        return dict(self._responder)


def detect_available_cli_providers() -> list[str]:
    """Return locally installed subscription CLI judge providers in priority order."""
    available: list[str] = []
    for binary in ("claude", "codex", "gemini"):
        if shutil.which(binary) is not None:
            available.append(binary)
    return available


def create_client(
    provider: str,
    *,
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
) -> JudgeClient:
    """Factory creating a JudgeClient for a named provider ('claude', 'codex', 'gemini', 'ollama', 'vllm', 'openai', 'auto')."""
    normalized = provider.strip().lower()

    if normalized == "auto":
        available = detect_available_cli_providers()
        if not available:
            raise RuntimeError(
                "No local subscription CLI found on PATH (checked: claude, codex, gemini). "
                "Specify --provider ollama/openai or use prepare/apply subagent mode."
            )
        normalized = available[0]

    if normalized == "claude":
        return ClaudeCLIClient(model=model)
    if normalized == "codex":
        return CodexCLIClient(model=model)
    if normalized == "gemini":
        return GeminiCLIClient(model=model)
    if normalized == "ollama":
        return OpenAICompatClient(
            model=model or "llama3.1",
            base_url=base_url or "http://localhost:11434/v1",
            api_key=api_key,
            provider_name="ollama",
        )
    if normalized == "vllm":
        return OpenAICompatClient(
            model=model or "default",
            base_url=base_url or "http://localhost:8000/v1",
            api_key=api_key,
            provider_name="vllm",
        )
    if normalized in {"openai", "openai-compat"}:
        return OpenAICompatClient(
            model=model or "gpt-4o-mini",
            base_url=base_url or "https://api.openai.com/v1",
            api_key=api_key or os.environ.get("OPENAI_API_KEY"),
            provider_name=normalized,
        )

    raise ValueError(
        f"Unknown judge provider {provider!r}. "
        "Supported: claude, codex, gemini, ollama, vllm, openai, openai-compat, auto."
    )
