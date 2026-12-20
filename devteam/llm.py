"""OpenAI-compatible chat client with disk cache, call budget, retries and logging.

Works with Ollama, Gemini (OpenAI-compat endpoint), Groq, OpenRouter, ... :
everything is configured by three values: base_url, api_key, model.
Only the standard library is used.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

PRESETS = {
    # name: (base_url, default_model, env var holding the key)
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "gemini-3.5-flash-lite", "GEMINI_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1", "llama-3.3-70b-versatile", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "qwen/qwen-2.5-coder-32b-instruct:free", "OPENROUTER_API_KEY"),
    "ollama": ("http://localhost:11434/v1", "qwen2.5-coder:7b", ""),
}


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Usage:
    calls: int = 0          # logical calls (cache hits included, so budgets are comparable)
    network_calls: int = 0  # calls that actually hit the API
    prompt_tokens: int = 0
    completion_tokens: int = 0

    def as_dict(self):
        return dict(self.__dict__)


_NET = [0]      # network requests made by this process
MAX_REQUESTS = [None]   # stop cleanly after this many (daily free-tier cap); set by evaluate.py
_LAST = [0.0]   # time of the last network request, shared by every per-run copy of the client


@dataclass
class LLM:
    base_url: str
    model: str
    api_key: str = ""
    temperature: float = 0.2
    max_calls: int | None = None  # per-run budget, enforced here
    cache_dir: Path | None = Path(".cache/llm")
    log_path: Path | None = None
    timeout: int = 180
    retries: int = 6
    backoff: float = 4.0          # first retry delay in seconds, doubled per attempt (max 60)
    seed: int | None = None       # repeat id: part of the cache key, so repeats never reuse each other's replies
    min_interval: float = 0.0     # seconds between network requests (pace a free tier's per-minute limit)
    send_seed: bool = True        # also send it to the server as `seed` (False for APIs that reject/ignore it)
    usage: Usage = field(default_factory=Usage)

    # -- construction -------------------------------------------------------
    @classmethod
    def from_preset(cls, preset: str, model: str | None = None, **kw) -> "LLM":
        base, default_model, key_env = PRESETS[preset]
        return cls(base_url=base, model=model or default_model,
                   api_key=os.environ.get(key_env, "") if key_env else "", **kw)

    def fresh(self, **kw) -> "LLM":
        """Same endpoint, new usage counter / budget / log (one per run)."""
        d = dict(self.__dict__)
        d.update(usage=Usage(), **kw)
        return LLM(**d)

    # -- main entry ---------------------------------------------------------
    def chat(self, messages: list[dict], role: str = "", temperature: float | None = None) -> str:
        if self.max_calls is not None and self.usage.calls >= self.max_calls:
            raise BudgetExceeded(f"call budget of {self.max_calls} exhausted")
        temp = self.temperature if temperature is None else temperature
        self.usage.calls += 1
        key = hashlib.sha256(json.dumps([self.model, temp, self.seed, messages], sort_keys=True).encode()).hexdigest()
        cached = self._cache_get(key)
        if cached is not None:
            text, usage = cached, {}
        else:
            text, usage = self._request(messages, temp)
            self._cache_put(key, text)
            self.usage.network_calls += 1
        self.usage.prompt_tokens += usage.get("prompt_tokens", 0)
        self.usage.completion_tokens += usage.get("completion_tokens", 0)
        self._log(role, messages, text, cached is not None)
        return text

    # -- internals ----------------------------------------------------------
    def _request(self, messages, temp):
        wait = _LAST[0] + self.min_interval - time.time()
        if wait > 0:
            time.sleep(wait)
        try:
            return self._request_once(messages, temp)
        finally:
            _LAST[0] = time.time()

    def _request_once(self, messages, temp):
        if MAX_REQUESTS[0] is not None and _NET[0] >= MAX_REQUESTS[0]:
            raise RuntimeError(f"REQUEST CAP of {MAX_REQUESTS[0]} API requests reached for this session")
        _NET[0] += 1
        payload = {"model": self.model, "messages": messages, "temperature": temp}
        if self.seed is not None and self.send_seed:
            payload["seed"] = self.seed
        body = json.dumps(payload).encode()
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        url = self.base_url.rstrip("/") + "/chat/completions"
        delay = self.backoff
        last = None
        for attempt in range(self.retries):
            try:
                req = urllib.request.Request(url, data=body, headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    data = json.loads(r.read())
                return data["choices"][0]["message"]["content"] or "", data.get("usage", {})
            except urllib.error.HTTPError as e:
                last = f"HTTP {e.code}: {e.read()[:300]!r}"
                if e.code not in (408, 429, 500, 502, 503, 504):
                    raise RuntimeError(last) from e
            except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError) as e:
                last = repr(e)
            time.sleep(delay)
            delay = min(delay * 2, 60)  # exponential backoff; free tiers rate-limit hard
        raise RuntimeError(f"LLM request failed after {self.retries} attempts: {last}")

    def _cache_get(self, key):
        if not self.cache_dir:
            return None
        p = Path(self.cache_dir) / f"{key}.txt"
        return p.read_text() if p.exists() else None

    def _cache_put(self, key, text):
        if self.cache_dir:
            Path(self.cache_dir).mkdir(parents=True, exist_ok=True)
            (Path(self.cache_dir) / f"{key}.txt").write_text(text)

    def _log(self, role, messages, reply, cached):
        if not self.log_path:
            return
        Path(self.log_path).parent.mkdir(parents=True, exist_ok=True)
        with open(self.log_path, "a") as f:
            f.write(json.dumps({"t": time.time(), "call": self.usage.calls, "role": role,
                                "cached": cached, "messages": messages, "reply": reply}) + "\n")
