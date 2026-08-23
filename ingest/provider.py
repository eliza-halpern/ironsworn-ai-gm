"""
ingest.provider — the LLM backend for extraction.

Kept behind a small interface for two reasons. Extraction quality is a variable
the project needs to measure, so swapping models must be trivial; and the rest
of the pipeline should be testable with a stub that makes no network call.

Ollama is the default because it runs locally: extraction gets re-run hundreds
of times while the prompts are tuned, and a per-token cost would quietly shape
those decisions.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol

__all__ = ["Completion", "Provider", "OllamaProvider", "StubProvider", "ProviderError"]


class ProviderError(RuntimeError):
    pass


@dataclass
class Completion:
    data: Dict[str, Any]
    raw: str = ""
    model: str = ""
    tokens: int = 0
    seconds: float = 0.0


class Provider(Protocol):
    def complete(self, prompt: str, schema: Dict[str, Any],
                 system: Optional[str] = None) -> Completion: ...


class OllamaProvider:
    """
    Local Ollama, using its JSON-schema constrained decoding.

    Constrained decoding matters more than model size here: it removes the
    entire class of "model returned prose instead of JSON" failures, so what
    remains to measure is whether the *content* is right.
    """

    def __init__(self, model: str = "qwen3.8:27b",
                 host: str = "http://localhost:11434",
                 temperature: float = 0.0, timeout: int = 300,
                 think: bool = False):
        self.model = model
        self.host = host.rstrip("/")
        self.temperature = temperature
        self.timeout = timeout
        self.think = think

    def complete(self, prompt: str, schema: Dict[str, Any],
                 system: Optional[str] = None) -> Completion:
        messages: List[Dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "think": self.think,
            "format": schema,
            "options": {"temperature": self.temperature},
        }
        request = urllib.request.Request(
            f"{self.host}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        started = time.time()
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise ProviderError(f"ollama unreachable at {self.host}: {exc}") from exc
        except TimeoutError as exc:
            raise ProviderError(f"ollama timed out after {self.timeout}s") from exc

        content = body.get("message", {}).get("content", "")
        try:
            data = json.loads(content)
        except json.JSONDecodeError as exc:
            raise ProviderError(f"model returned non-JSON despite a schema: {content[:200]}") from exc

        return Completion(data=data, raw=content, model=self.model,
                          tokens=body.get("eval_count", 0),
                          seconds=round(time.time() - started, 2))


class StubProvider:
    """Returns canned responses. Lets the pipeline be tested offline."""

    def __init__(self, responses: Optional[List[Dict[str, Any]]] = None):
        self.responses = list(responses or [])
        self.prompts: List[str] = []

    def complete(self, prompt: str, schema: Dict[str, Any],
                 system: Optional[str] = None) -> Completion:
        self.prompts.append(prompt)
        data = self.responses.pop(0) if self.responses else {}
        return Completion(data=data, raw=json.dumps(data), model="stub")
