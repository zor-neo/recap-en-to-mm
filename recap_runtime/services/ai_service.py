"""AI client used by the planner (translation only).

Primary provider: Gemini when a Gemini key exists, otherwise OpenRouter.
OpenRouter is also used as a fallback if Gemini keys are exhausted.
"""
from __future__ import annotations

import os
import socket
from typing import Any

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

_LOCAL_PROXY = "http://127.0.0.1:10808"


def _env(name: str) -> str:
    return str(os.getenv(name) or "").strip()


def gemini_proxy() -> str:
    configured = str(os.getenv("GEMINI_PROXY") or os.getenv("AI_PROXY") or "").strip()
    if configured:
        return "" if configured.lower() in {"none", "off", "direct", "0"} else configured
    try:
        with socket.create_connection(("127.0.0.1", 10808), timeout=0.2):
            return _LOCAL_PROXY
    except OSError:
        return ""


def _gemini_keys() -> list[str]:
    import re
    keys = []
    for name, value in os.environ.items():
        m = re.fullmatch(r"GEMINI_IMAGE_PROJECT_(\d+)_KEY", name)
        if m and value:
            keys.append((int(m.group(1)), value.strip()))
    keys = [v for _, v in sorted(keys)]
    if not keys and _env("GEMINI_API_KEY"):
        keys = [_env("GEMINI_API_KEY")]
    return [k for k in keys if k]


def _openrouter_key() -> str:
    return _env("OPENROUTER_API_KEY") or _env("AI_API_KEY")


class AIService:
    def __init__(self):
        self.gemini_keys = _gemini_keys()
        self.openrouter_key = _openrouter_key()
        if self.gemini_keys:
            self.provider = "gemini"
            self.api_key = self.gemini_keys[0]
            self.api_keys = self.gemini_keys
        elif self.openrouter_key:
            self.provider = "openrouter"
            self.api_key = self.openrouter_key
            self.api_keys = [self.openrouter_key]
        else:
            raise ValueError("AI API key missing: set GEMINI_API_KEY or OPENROUTER_API_KEY in .env")
        self.proxy = gemini_proxy()
        if self.proxy and self.proxy.lower() in {"none", "off", "direct", "0"}:
            self.proxy = ""
        self.base_url = "https://openrouter.ai/api/v1"
        model = os.getenv("AI_MODEL") or os.getenv("GEMINI_TEXT_MODEL") or "gemini-2.5-flash"
        if "/" not in model:
            model = "google/" + model
        self.models = [model] if self.provider == "openrouter" else [os.getenv("GEMINI_TEXT_MODEL", "gemini-3.5-flash")]
        self.text_model = self.models[0]
        self.client = None
        if self.provider == "gemini":
            self._enable_proxy()
            from google import genai
            self.client = genai.Client(api_key=self.api_key)
            self._disable_proxy()
        self._using_openrouter_fallback = False

    def has_openrouter(self) -> bool:
        return bool(self.openrouter_key)

    def switch_to_openrouter(self) -> bool:
        if not self.openrouter_key or self.provider == "openrouter":
            return False
        self.provider = "openrouter"
        self.api_key = self.openrouter_key
        self.api_keys = [self.openrouter_key]
        model = os.getenv("AI_MODEL") or os.getenv("GEMINI_TEXT_MODEL") or "gemini-2.5-flash"
        if "/" not in model:
            model = "google/" + model
        self.models = [model]
        self.text_model = self.models[0]
        self.client = None
        self._using_openrouter_fallback = True
        return True

    def _enable_proxy(self):
        if self.proxy:
            os.environ["HTTPS_PROXY"] = self.proxy
            os.environ["HTTP_PROXY"] = self.proxy

    def _disable_proxy(self):
        if self.proxy:
            os.environ.pop("HTTPS_PROXY", None)
            os.environ.pop("HTTP_PROXY", None)

    def generate_content(self, prompt: str) -> str:
        self._enable_proxy()
        try:
            if self.provider == "gemini":
                from google import genai
                if self.client is None:
                    self.client = genai.Client(api_key=self.api_key)
                response = self.client.models.generate_content(model=self.text_model, contents=prompt)
                return getattr(response, "text", "") or ""
            # OpenRouter (OpenAI-compatible)
            if requests is None:
                raise RuntimeError("requests is required for OpenRouter")
            url = f"{self.base_url}/chat/completions"
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "HTTP-Referer": os.getenv("OPENROUTER_REFERER", "http://localhost"),
                "X-Title": os.getenv("OPENROUTER_TITLE", "Recap"),
            }
            payload = {
                "model": self.text_model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": float(os.getenv("AI_TEMPERATURE", "0.3")),
            }
            proxies = {"http": self.proxy, "https": self.proxy} if self.proxy else None
            r = requests.post(url, json=payload, headers=headers, proxies=proxies, timeout=int(os.getenv("AI_REQUEST_TIMEOUT", "120")))
            r.raise_for_status()
            data = r.json()
            return data["choices"][0]["message"]["content"]
        finally:
            self._disable_proxy()
