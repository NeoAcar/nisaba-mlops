"""LLM backends for the assistant.

DeepSeekClient calls DeepSeek's own chat completions API (OpenAI-style
messages and function tools). ScriptedLLM replays canned responses so the
agent loop can be tested without network access or an API key.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from ..errors import Unavailable
from ..settings import get_settings

RETRY_STATUS = {429, 500, 502, 503, 504}
OUTAGE = ("Asistan şu an yanıt veremiyor. Tarla haritası, tahminler, günlük ve fotoğraf analizi çalışmaya devam "
          "ediyor; kayıtlarını Field diary sayfasından girebilirsin.")

log = logging.getLogger("nisaba.llm")


@dataclass
class LLMResult:
    message: dict  # {"role": "assistant", "content", "reasoning_content"?, "tool_calls"?}
    finish_reason: str | None
    model: str
    usage: dict = field(default_factory=dict)
    latency_ms: float = 0.0


class LLM(Protocol):
    model: str

    def complete(self, messages: list[dict], tools: list[dict]) -> LLMResult: ...


class DeepSeekClient:
    def __init__(self, api_key: str | None = None, model: str | None = None,
                 base_url: str | None = None, effort: str | None = None) -> None:
        s = get_settings()
        self.api_key = api_key or s.llm_api_key
        if not self.api_key:
            raise Unavailable("DEEPSEEK_API_KEY is not set; add it to .env to use the assistant")
        self.model = model or s.llm_model
        self.effort = effort or s.llm_effort
        self.max_tokens = s.llm_max_tokens
        self.http = httpx.Client(base_url=base_url or s.llm_base_url, timeout=s.llm_timeout_seconds,
                                 headers={"Authorization": f"Bearer {self.api_key}"})

    def complete(self, messages: list[dict], tools: list[dict]) -> LLMResult:
        body = {"model": self.model, "messages": messages, "tools": tools, "max_tokens": self.max_tokens,
                "reasoning_effort": self.effort}
        started = time.perf_counter()
        last_error = None
        for attempt in range(3):
            try:
                response = self.http.post("/chat/completions", json=body)
            except httpx.HTTPError as exc:
                last_error = f"network error: {exc}"
            else:
                if response.status_code == 200:
                    data = response.json()
                    choice = data["choices"][0]
                    return LLMResult(message=choice["message"], finish_reason=choice.get("finish_reason"),
                                     model=data.get("model", self.model), usage=data.get("usage") or {},
                                     latency_ms=round((time.perf_counter() - started) * 1000, 1))
                last_error = f"HTTP {response.status_code}: {response.text[:300]}"
                if response.status_code not in RETRY_STATUS:
                    break
            time.sleep(min(8, 2 ** attempt))
        log.error("LLM request failed: %s", last_error)  # e.g. 402 = the provider account has no balance left
        raise Unavailable(OUTAGE, detail=last_error)


class ScriptedLLM:
    """Returns pre-written assistant messages in order (tests and offline demos)."""

    model = "scripted"

    def __init__(self, messages: list[dict]) -> None:
        self.messages = list(messages)
        self.requests: list[list[dict]] = []

    def complete(self, messages: list[dict], tools: list[dict]) -> LLMResult:
        self.requests.append(messages)
        if not self.messages:
            raise Unavailable("Scripted LLM has no more responses")
        message = {"role": "assistant", "content": "", **self.messages.pop(0)}
        return LLMResult(message=message, finish_reason="tool_calls" if message.get("tool_calls") else "stop",
                         model=self.model, usage={"prompt_tokens": 0, "completion_tokens": 0})
