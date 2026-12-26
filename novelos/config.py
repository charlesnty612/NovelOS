"""Configuration paths, default MiniMax-M4 & Web Search settings, and safe secret resolution."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = int(os.environ.get("NOVELOS_PORT") or os.environ.get("NOVELOS_API_PORT") or "18081")
DEFAULT_DB_PATH = os.environ.get("NOVELOS_DB_PATH") or str(REPO_ROOT / "data" / "novelos_v2.db")
SECRET_MASK = "***"

DEFAULT_MODEL_SETTINGS: dict[str, Any] = {
    "provider": "openai_compatible",
    "base_url": "https://api.minimax.cn/v1",
    "model": "MiniMax-M4",
    "temperature": 0.85,
    "max_tokens": 16384,
    "timeout_s": 300,
    "reasoning_effort": "low",
}

DEFAULT_MINIMAX_MODELS: list[str] = [
    "MiniMax-M4",
    "MiniMax-M3.1-Flash",
    "MiniMax-M3",
    "MiniMax-M2.7",
    "MiniMax-M2.7-highspeed",
]

DEFAULT_SEARCH_SETTINGS: dict[str, Any] = {
    "enabled": 1,
    "provider": "minimax",
    "base_url": "https://api.minimax.cn/v1/coding_plan/search",
    "max_results": 6,
    "timeout_s": 15,
}

_SECRETS_KEY_ORDER = ("minimax", "MiniMax", "mconn_0253589abe94", "mprof_bae369541c72")


def get_db_path(override: str | None = None) -> str:
    return override or os.environ.get("NOVELOS_DB_PATH") or str(REPO_ROOT / "data" / "novelos_v2.db")


def _read_secrets_file() -> dict[str, str]:
    env_file = os.environ.get("NOVELOS_SECRETS_FILE")
    path = Path(env_file).expanduser().resolve() if env_file else (REPO_ROOT / "secrets.json")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    merged: dict[str, str] = {}
    api_keys = raw.get("api_keys")
    if isinstance(api_keys, dict):
        for k, v in api_keys.items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                merged[k] = v.strip()
    for k, v in raw.items():
        if k != "api_keys" and isinstance(k, str) and isinstance(v, str) and v.strip():
            merged.setdefault(k, v.strip())
    return merged


def resolve_api_key(
    db_api_key: str | None = None,
    provider: str = "openai_compatible",
    *,
    vendor_hint: str = "",
) -> str:
    """Resolve API key safely: DB value -> vendor env vars -> secrets.json (MiniMax/default only)."""
    if isinstance(db_api_key, str):
        cleaned = db_api_key.strip()
        if cleaned and cleaned != SECRET_MASK:
            return cleaned

    hint = f"{vendor_hint} {provider}".lower()
    env_candidates: list[str] = []
    is_non_minimax = False

    if "deepseek" in hint:
        env_candidates.append("DEEPSEEK_API_KEY")
        is_non_minimax = True
    elif "anthropic" in hint or "claude" in hint:
        env_candidates.append("ANTHROPIC_API_KEY")
        is_non_minimax = True
    elif "bocha" in hint:
        env_candidates.append("BOCHA_API_KEY")
        is_non_minimax = True
    elif "tavily" in hint:
        env_candidates.append("TAVILY_API_KEY")
        is_non_minimax = True
    elif "openai.com" in hint or (vendor_hint and "openai" in vendor_hint.lower() and "minimax" not in hint):
        env_candidates.append("OPENAI_API_KEY")
        is_non_minimax = True

    if not is_non_minimax or "minimax" in hint:
        env_candidates.extend(["MINIMAX_API_KEY", "NOVELOS_API_KEY"])

    for env_name in env_candidates:
        val = (os.environ.get(env_name) or "").strip()
        if val:
            return val

    if not is_non_minimax or "minimax" in hint:
        secrets = _read_secrets_file()
        for candidate in (*_SECRETS_KEY_ORDER, provider):
            val = secrets.get(candidate, "")
            if val:
                return val
    return ""


def mask_settings(row: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of settings safe for API/CLI output (never leaks raw api_key)."""
    hint = f"{row.get('base_url') or ''} {row.get('provider') or ''}"
    resolved = resolve_api_key(
        row.get("api_key"),
        str(row.get("provider") or "openai_compatible"),
        vendor_hint=hint,
    )
    out = dict(row)
    out["api_key"] = SECRET_MASK if resolved else ""
    out["has_api_key"] = bool(resolved)
    return out


def mask_profile(row: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of an llm_profiles row with parsed models list and masked api_key."""
    out = dict(row)
    raw_models = out.get("models")
    if not isinstance(raw_models, list):
        try:
            parsed = json.loads(out.get("models_json") or "[]")
            raw_models = [str(m).strip() for m in parsed if str(m).strip()] if isinstance(parsed, list) else []
        except (TypeError, ValueError):
            raw_models = []
    cur_model = str(out.get("model") or "").strip()
    if cur_model and cur_model not in raw_models:
        raw_models = [cur_model, *raw_models]
    out["models"] = raw_models
    hint = f"{out.get('name') or ''} {out.get('base_url') or ''} {out.get('provider') or ''}"
    resolved = resolve_api_key(
        out.get("api_key"),
        str(out.get("provider") or "openai_compatible"),
        vendor_hint=hint,
    )
    out["api_key"] = SECRET_MASK if resolved else ""
    out["has_api_key"] = bool(resolved)
    out["is_active"] = bool(out.get("is_active"))
    return out
