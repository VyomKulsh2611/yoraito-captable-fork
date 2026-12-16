"""LLM client for AI features. Reused pattern from yoraito-model-diff."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Callable
from urllib.parse import urlsplit

from . import ai_config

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


def _is_ollama(base_url: str) -> bool:
    return not base_url or ":11434" in base_url or "ollama" in base_url.lower()


def _resolve() -> dict | None:
    """The configured provider, key, base URL and model, or None when no model is reachable.

    Saved AI settings (chosen in the app's AI settings) take precedence; otherwise
    the YORAITO_AI_* environment variables apply for CLI/MCP use.
    """
    env = ai_config.effective_env()
    if env["provider"] in ("off", "none"):
        return None
    provider = env["provider"]
    api_key = env["api_key"]
    base_url = env["base_url"]
    model = env["model"]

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
        return {"provider": "anthropic", "api_key": api_key, "base_url": "https://api.anthropic.com",
                "model": model or "claude-sonnet-4-20250514", "local": False}
    if provider == "ollama":
        base_url = base_url or f"{OLLAMA_URL}/v1"
        model = model or (list_local_models(base_url) or ["llama3.2"])[0]
        return {"provider": "ollama", "api_key": api_key or "ollama", "base_url": base_url, "model": model, "local": True}
    if provider == "openai":
        base_url = base_url or "https://api.openai.com/v1"
        model = model or ("gpt-4o-mini" if not _is_local(base_url) else (list_local_models(base_url) or ["gpt-4o-mini"])[0])
        return {"provider": "openai", "api_key": api_key, "base_url": base_url, "model": model, "local": _is_local(base_url)}
    return None


def describe_model() -> dict:
    """What the AI features would use: provider, model and whether it runs on this computer. Never the key."""
    config = _resolve()
    if config is None:
        return {"configured": False}
    return {"configured": True, "provider": config["provider"], "model": config["model"], "local": config["local"]}


def get_llm_call() -> Callable[[str, str], str] | None:
    config = _resolve()
    if config is None:
        return None
    if config["provider"] == "anthropic":
        return _make_anthropic_call(config["api_key"], config["model"])
    if config["provider"] == "ollama" and _is_ollama(config["base_url"]):
        # Ollama's own API: no extra package, a context large enough for a cap table, and no thinking pass.
        chat = _make_ollama_chat(config["base_url"], config["model"])
        return lambda system_prompt, user_prompt: chat(
            [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}], [])["content"]
    return _make_openai_call(config["api_key"], config["base_url"], config["model"])


# ---- Chat with tools, for the assistant -------------------------------------------------------------------------
# A chat call takes the conversation and the tools, and returns {"content": str, "tool_calls": [{"id", "name",
# "arguments": dict}]}. Messages use one shape for every provider: {"role": "system" | "user" | "assistant" | "tool",
# "content": str, "tool_calls": [...] (assistant), "tool_call_id" and "name" (tool)}. Tools are
# {"name", "description", "parameters": JSON schema}.

RETRY_WAITS = (2.0, 5.0)  # seconds before the second and third try of a request the model's server failed (5xx)


def _post_json(url: str, body: dict, headers: dict | None = None, sleep: Callable[[float], None] = time.sleep) -> dict:
    """POST and read the JSON reply. A 5xx answer is tried again twice: a local Ollama runner that crashed or was still
    loading the model restarts within seconds, and hosted providers answer 5xx when overloaded. The error that is
    finally raised carries the server's own message, not only the status."""
    data = json.dumps(body).encode("utf-8")
    for attempt in range(len(RETRY_WAITS) + 1):
        request = urllib.request.Request(url, data=data, method="POST",
                                         headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(request, timeout=_timeout()) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            if error.code >= 500 and attempt < len(RETRY_WAITS):
                sleep(RETRY_WAITS[attempt])
                continue
            detail = _error_text(error)
            raise RuntimeError(f"HTTP {error.code}: {detail}" if detail else f"HTTP {error.code}: {error.reason}") from None
    raise RuntimeError("no reply")  # not reached


def _error_text(error: "urllib.error.HTTPError") -> str:
    try:
        raw = error.read().decode("utf-8", "replace")
    except Exception:
        return ""
    try:
        parsed = json.loads(raw)
        found = parsed.get("error") if isinstance(parsed, dict) else None
        if isinstance(found, dict):
            found = found.get("message")
        return str(found or raw)[:300]
    except ValueError:
        return raw.strip()[:300]


def _make_ollama_chat(base_url: str, model: str):
    root = base_url.rstrip("/")
    root = root[:-3] if root.endswith("/v1") else root

    def chat(messages: list[dict], tools: list[dict]) -> dict:
        wire = []
        for m in messages:
            if m["role"] == "tool":
                wire.append({"role": "tool", "content": m["content"], "tool_name": m.get("name", "")})
            elif m.get("tool_calls"):
                wire.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": [
                    {"function": {"name": c["name"], "arguments": c["arguments"]}} for c in m["tool_calls"]]})
            else:
                wire.append({"role": m["role"], "content": m.get("content") or ""})
        body = {"model": model, "messages": wire, "stream": False, "think": False,
                "options": {"num_ctx": int(os.environ.get("YORAITO_AI_CONTEXT", "16384")), "temperature": 0}}
        if tools:
            body["tools"] = [{"type": "function", "function": t} for t in tools]
        message = _post_json(f"{root}/api/chat", body).get("message", {})
        calls = []
        for i, call in enumerate(message.get("tool_calls") or []):
            fn = call.get("function", {})
            args = fn.get("arguments") or {}
            calls.append({"id": call.get("id") or f"call_{i}", "name": fn.get("name", ""),
                          "arguments": json.loads(args) if isinstance(args, str) else args})
        return {"content": message.get("content") or "", "tool_calls": calls}
    return chat


def _make_openai_chat(api_key: str, base_url: str, model: str):
    def chat(messages: list[dict], tools: list[dict]) -> dict:
        wire = []
        for m in messages:
            if m["role"] == "tool":
                wire.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
            elif m.get("tool_calls"):
                wire.append({"role": "assistant", "content": m.get("content") or None, "tool_calls": [
                    {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}}
                    for c in m["tool_calls"]]})
            else:
                wire.append({"role": m["role"], "content": m.get("content") or ""})
        body = {"model": model, "messages": wire, "temperature": 0, "max_tokens": 2000}
        if tools:
            body["tools"] = [{"type": "function", "function": t} for t in tools]
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        message = _post_json(f"{base_url.rstrip('/')}/chat/completions", body, headers)["choices"][0]["message"]
        calls = []
        for call in message.get("tool_calls") or []:
            args = call["function"].get("arguments") or "{}"
            try:
                parsed = json.loads(args) if isinstance(args, str) else args
            except json.JSONDecodeError:
                parsed = {"_unreadable": args}
            calls.append({"id": call.get("id", ""), "name": call["function"]["name"], "arguments": parsed})
        return {"content": message.get("content") or "", "tool_calls": calls}
    return chat


def _make_anthropic_chat(api_key: str, model: str):
    def chat(messages: list[dict], tools: list[dict]) -> dict:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        wire: list[dict] = []
        for m in messages:
            if m["role"] == "system":
                continue
            if m["role"] == "tool":
                block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}
                if wire and wire[-1]["role"] == "user" and isinstance(wire[-1]["content"], list):
                    wire[-1]["content"].append(block)
                else:
                    wire.append({"role": "user", "content": [block]})
            elif m.get("tool_calls"):
                blocks = ([{"type": "text", "text": m["content"]}] if m.get("content") else []) + [
                    {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["arguments"]} for c in m["tool_calls"]]
                wire.append({"role": "assistant", "content": blocks})
            else:
                wire.append({"role": m["role"], "content": m.get("content") or ""})
        body = {"model": model, "max_tokens": 2000, "system": system, "messages": wire}
        if tools:
            body["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools]
        reply = _post_json("https://api.anthropic.com/v1/messages", body,
                           {"x-api-key": api_key, "anthropic-version": "2023-06-01"})
        text = "".join(b.get("text", "") for b in reply.get("content", []) if b.get("type") == "text")
        calls = [{"id": b["id"], "name": b["name"], "arguments": b.get("input") or {}}
                 for b in reply.get("content", []) if b.get("type") == "tool_use"]
        return {"content": text, "tool_calls": calls}
    return chat


def get_chat_call():
    """A chat-with-tools call for the configured model, or None when none is configured."""
    config = _resolve()
    if config is None:
        return None
    if config["provider"] == "anthropic":
        return _make_anthropic_chat(config["api_key"], config["model"])
    if config["provider"] == "ollama" and _is_ollama(config["base_url"]):
        return _make_ollama_chat(config["base_url"], config["model"])
    return _make_openai_chat(config["api_key"], config["base_url"], config["model"])


def _chat_completions_url(base_url: str) -> str:
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        return root + "/chat/completions"
    if not urlsplit(root).path.strip("/"):
        return root + "/v1/chat/completions"
    return root + "/chat/completions"


def _make_openai_call(api_key: str, base_url: str, model: str):
    """One-shot call over plain HTTP, so it works in the packaged app without the OpenAI SDK."""
    url = _chat_completions_url(base_url)
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    def llm_call(system_prompt: str, user_prompt: str) -> str:
        reply = _post_json(url, {
            "model": model,
            "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
            "temperature": 0.3, "max_tokens": 2000,
        }, headers)
        return (((reply.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
    return llm_call


def _make_anthropic_call(api_key: str, model: str):
    """One-shot Anthropic call over plain HTTP, so it works in the packaged app without an SDK."""
    def llm_call(system_prompt: str, user_prompt: str) -> str:
        reply = _post_json("https://api.anthropic.com/v1/messages", {
            "model": model, "max_tokens": 2000, "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }, {"x-api-key": api_key, "anthropic-version": "2023-06-01"})
        return "".join(block.get("text", "") for block in reply.get("content", []) if block.get("type") == "text")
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
