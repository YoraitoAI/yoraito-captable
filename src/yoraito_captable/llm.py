"""LLM client for AI features. Reused pattern from yoraito-model-diff."""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Callable

OLLAMA_URL = "http://localhost:11434"
LOCAL_HOST_HINTS = ("ollama", "localhost", "127.0.0.1")


def _timeout() -> float:
    try:
        return float(os.environ.get("YORAITO_AI_TIMEOUT", "120"))
    except ValueError:
        return 120.0


def _is_local(base_url: str) -> bool:
    return any(hint in base_url.lower() for hint in LOCAL_HOST_HINTS)


def _fetch_json(url: str, timeout: float = 2):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read())


def list_local_models(base_url: str) -> list[str]:
    root = base_url.rstrip("/")
    ollama_root = root[:-3] if root.endswith("/v1") else root
    try:
        return [m["name"] for m in _fetch_json(f"{ollama_root}/api/tags").get("models", [])]
    except Exception:
        pass
    try:
        return [m["id"] for m in _fetch_json(f"{root}/models").get("data", [])]
    except Exception:
        return []


def get_llm_call() -> Callable[[str, str], str] | None:
    provider = os.environ.get("YORAITO_AI_PROVIDER", "auto").lower()
    api_key = os.environ.get("YORAITO_AI_API_KEY", "")
    base_url = os.environ.get("YORAITO_AI_BASE_URL", "")
    model = os.environ.get("YORAITO_AI_MODEL", "")

    if provider == "auto":
        if api_key.startswith("sk-ant-"):
            provider = "anthropic"
        elif base_url and _is_local(base_url):
            provider = "ollama"
        elif api_key:
            provider = "openai"
        elif base_url:
            provider = "openai"
        else:
            try:
                _fetch_json(f"{OLLAMA_URL}/api/tags")
                provider = "ollama"
            except Exception:
                return None

    if provider == "anthropic":
        return _make_anthropic_call(api_key, model or "claude-sonnet-4-20250514")
    elif provider == "ollama":
        base_url = base_url or f"{OLLAMA_URL}/v1"
        model = model or (list_local_models(base_url) or ["llama3.2"])[0]
        return _make_openai_call(api_key or "ollama", base_url, model)
    elif provider == "openai":
        base_url = base_url or "https://api.openai.com/v1"
        model = model or ("gpt-4o-mini" if not _is_local(base_url) else (list_local_models(base_url) or ["gpt-4o-mini"])[0])
        return _make_openai_call(api_key, base_url, model)
    else:
        return None


def _make_openai_call(api_key: str, base_url: str, model: str):
    def llm_call(system_prompt: str, user_prompt: str) -> str:
        try:
            from openai import OpenAI
        except ImportError:
            raise ImportError("openai package required. Install with: pip install openai")
        client = OpenAI(api_key=api_key, base_url=base_url, timeout=_timeout(), max_retries=0)
        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
            temperature=0.3, max_tokens=2000,
        )
        return response.choices[0].message.content or ""
    return llm_call


def _make_anthropic_call(api_key: str, model: str):
    def llm_call(system_prompt: str, user_prompt: str) -> str:
        try:
            from anthropic import Anthropic
        except ImportError:
            raise ImportError("anthropic package required. Install with: pip install anthropic")
        client = Anthropic(api_key=api_key, timeout=_timeout(), max_retries=0)
        response = client.messages.create(
            model=model, max_tokens=2000, system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )
        return response.content[0].text if response.content else ""
    return llm_call


def check_llm_available() -> dict:
    result = {"openai": False, "anthropic": False, "ollama": False, "ollama_models": [], "configured": False}
    try:
        import openai
        result["openai"] = True
    except ImportError:
        pass
    try:
        import anthropic
        result["anthropic"] = True
    except ImportError:
        pass
    models = list_local_models(OLLAMA_URL)
    result["ollama"] = bool(models)
    result["ollama_models"] = models
    result["configured"] = get_llm_call() is not None
    return result
