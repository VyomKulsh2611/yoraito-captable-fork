"""AI provider settings saved on this computer.

The downloaded cap table app has no terminal to set environment variables, so the
web UI stores one provider configuration in the app data folder. The API key is
write-only through the UI: status responses say whether a key is saved but never
return it. AI stays off unless a provider is selected in AI settings or configured
through the YORAITO_AI_* environment variables (CLI/MCP).
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from yoraito_core.paths import app_dir

PROVIDERS = ("auto", "ollama", "openai", "anthropic", "off")
_DEFAULT_BASE = {
    "ollama": "http://localhost:11434/v1",
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
}
_DEFAULT_MODEL = {
    "ollama": "",
    "openai": "gpt-4o-mini",
    "anthropic": "claude-sonnet-4-20250514",
}
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}


def is_local_url(url: str) -> bool:
    try:
        host = (urlsplit(url.strip()).hostname or "").lower()
    except ValueError:
        return False
    return host in _LOCAL_HOSTS or host.startswith("127.")


def settings_path() -> Path:
    override = os.environ.get("YORAITO_AI_SETTINGS_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    return app_dir("captable") / "ai-settings.json"


def _read_raw() -> dict | None:
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {"provider": "off"}
    return data if isinstance(data, dict) else {"provider": "off"}


def _read_saved() -> dict | None:
    raw = _read_raw()
    if raw is None:
        return None
    provider = str(raw.get("provider") or "auto").strip().lower()
    if provider == "openai-compatible":
        provider = "openai"
    if provider not in PROVIDERS:
        provider = "off"
    return {
        "provider": provider,
        "model": str(raw.get("model") or "").strip(),
        "base_url": str(raw.get("base_url") or "").strip(),
        "api_key": str(raw.get("api_key") or "").strip(),
    }


def effective_env() -> dict:
    """Provider settings in force: saved AI settings first, else YORAITO_AI_* environment."""
    saved = _read_saved()
    if saved is not None:
        provider = saved["provider"]
        if provider in ("off", "none"):
            return {"provider": "off", "api_key": "", "base_url": "", "model": "", "source": "saved"}
        return {
            "provider": provider,
            "api_key": saved["api_key"] or os.environ.get("YORAITO_AI_API_KEY", "").strip(),
            "base_url": saved["base_url"],
            "model": saved["model"],
            "source": "saved",
        }
    provider = os.environ.get("YORAITO_AI_PROVIDER", "auto").strip().lower()
    if provider in ("off", "none"):
        return {"provider": "off", "api_key": "", "base_url": "", "model": "", "source": "environment"}
    return {
        "provider": provider or "auto",
        "api_key": os.environ.get("YORAITO_AI_API_KEY", "").strip(),
        "base_url": os.environ.get("YORAITO_AI_BASE_URL", "").strip(),
        "model": os.environ.get("YORAITO_AI_MODEL", "").strip(),
        "source": "environment",
    }


def public_status() -> dict:
    from .llm import describe_model
    described = describe_model()
    env = effective_env()
    saved = _read_saved()
    selected = _read_raw()
    selection = (str(selected.get("provider") or "").strip().lower() if selected is not None else "")
    if selection == "openai-compatible":
        selection = "openai"
    if selection not in PROVIDERS:
        selection = env["provider"] if env["provider"] in PROVIDERS else "auto"
    base_url = ""
    if selection in ("openai", "ollama"):
        base_url = env["base_url"] or _DEFAULT_BASE.get(selection, "")
    return {
        "configured": bool(described.get("configured")),
        "provider": selection,
        "active_provider": described.get("provider"),
        "model": described.get("model") or "",
        "local": described.get("local"),
        "base_url": base_url,
        "api_key_saved": bool(env["api_key"] and env["api_key"] != "ollama" and not (
            selection == "openai" and is_local_url(env["base_url"] or _DEFAULT_BASE["openai"]))),
        "saved": saved is not None,
        "hint": None if described.get("configured") else "AI is off. Open AI settings to choose a model.",
        "providers": list(PROVIDERS),
    }


def save_settings(provider: str, model: str = "", base_url: str = "", api_key: str = "",
                  clear_api_key: bool = False) -> dict:
    """Validate and store the selected provider for this computer."""
    provider = (provider or "auto").strip().lower()
    if provider == "openai-compatible":
        provider = "openai"
    if provider not in PROVIDERS:
        raise ValueError("Provider must be auto, ollama, openai, anthropic or off.")
    if provider == "off":
        _write({"provider": "off"})
        return public_status()
    model = (model or "").strip()
    base_url = (base_url or "").strip()
    if base_url:
        parts = urlsplit(base_url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError("Base URL must start with http:// or https:// and include a host.")
    if provider == "anthropic":
        base_url = ""
    existing = _read_saved() or {}
    if clear_api_key:
        key = ""
    elif (api_key or "").strip():
        key = api_key.strip()
    elif existing.get("provider") == provider:
        key = existing.get("api_key", "")
    else:
        key = ""
    if provider == "ollama":
        key = ""
    if provider == "anthropic" and not key:
        raise ValueError("Anthropic needs an API key.")
    if provider == "openai" and not key and not is_local_url(base_url or _DEFAULT_BASE["openai"]):
        raise ValueError("OpenAI needs an API key unless the base URL is on this computer.")
    _write({"provider": provider, "model": model, "base_url": base_url, "api_key": key,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    return public_status()


def _write(payload: dict) -> None:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
