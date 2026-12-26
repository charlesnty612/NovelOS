"""LLM settings, multi-provider profiles, web search settings, and usage logs."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

from .config import resolve_api_key

SEARCH_PROVIDERS = ("minimax", "deepseek", "bocha", "tavily", "bing_rss")


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Settings & Usage Logs
# ---------------------------------------------------------------------------


def get_llm_settings(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM llm_settings WHERE id = 'default'").fetchone()
    if row is None:
        raise LookupError("llm_settings default row missing; call init_db first")
    return dict(row)


def update_llm_settings(conn: sqlite3.Connection, patch: dict[str, Any]) -> dict[str, Any]:
    current = get_llm_settings(conn)
    provider = str(patch.get("provider") or current["provider"]).strip() or "openai_compatible"
    base_url = str(patch.get("base_url") or current["base_url"]).strip().rstrip("/")
    model = str(patch.get("model") or current["model"]).strip()
    if "api_key" in patch and patch["api_key"] is not None:
        raw_key = str(patch["api_key"]).strip()
        api_key = current["api_key"] if raw_key == "***" else raw_key
    else:
        api_key = current["api_key"]
    temperature = float(patch["temperature"]) if patch.get("temperature") is not None else current["temperature"]
    max_tokens = int(patch["max_tokens"]) if patch.get("max_tokens") is not None else current["max_tokens"]
    timeout_s = int(patch["timeout_s"]) if patch.get("timeout_s") is not None else current["timeout_s"]
    if "reasoning_effort" in patch and patch["reasoning_effort"] is not None:
        raw_effort = str(patch["reasoning_effort"]).strip().lower()
        if raw_effort not in ("", "low", "medium", "high"):
            raise ValueError("reasoning_effort must be '', 'low', 'medium', or 'high'")
        reasoning_effort = raw_effort
    else:
        reasoning_effort = str(current.get("reasoning_effort") or "low")
    ts = _now_iso()
    conn.execute(
        """
        UPDATE llm_settings
        SET provider = ?, base_url = ?, model = ?, api_key = ?,
            temperature = ?, max_tokens = ?, timeout_s = ?, reasoning_effort = ?, updated_at = ?
        WHERE id = 'default'
        """,
        (provider, base_url, model, api_key, temperature, max_tokens, timeout_s, reasoning_effort, ts),
    )
    active_prof = conn.execute("SELECT id, models_json FROM llm_profiles WHERE is_active = 1 LIMIT 1").fetchone()
    if active_prof is not None:
        try:
            models = json.loads(active_prof["models_json"] or "[]")
            if not isinstance(models, list):
                models = []
        except (TypeError, ValueError):
            models = []
        if model and model not in models:
            models.insert(0, model)
        conn.execute(
            """
            UPDATE llm_profiles
            SET provider = ?, base_url = ?, api_key = ?, model = ?, models_json = ?,
                temperature = ?, max_tokens = ?, timeout_s = ?, reasoning_effort = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                provider,
                base_url,
                api_key,
                model,
                json.dumps(models, ensure_ascii=False),
                temperature,
                max_tokens,
                timeout_s,
                reasoning_effort,
                ts,
                active_prof["id"],
            ),
        )
    conn.commit()
    return get_llm_settings(conn)


# ---------------------------------------------------------------------------
# Multi-Provider LLM Profiles & Web Search Settings
# ---------------------------------------------------------------------------


def _normalize_models_list(raw: Any, fallback_model: str = "") -> list[str]:
    items: list[str] = []
    if isinstance(raw, list):
        items = [str(x).strip() for x in raw if str(x).strip()]
    elif isinstance(raw, str):
        stripped = raw.strip()
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
                if isinstance(parsed, list):
                    items = [str(x).strip() for x in parsed if str(x).strip()]
            except (TypeError, ValueError):
                items = []
        else:
            items = [x.strip() for x in stripped.replace("，", ",").replace("\n", ",").split(",") if x.strip()]
    seen: set[str] = set()
    out: list[str] = []
    for m in ([fallback_model] if fallback_model else []) + items:
        if m and m not in seen:
            seen.add(m)
            out.append(m)
    return out


def _sync_llm_settings_from_profile(conn: sqlite3.Connection, prof: dict[str, Any]) -> None:
    conn.execute(
        """
        UPDATE llm_settings
        SET provider = ?, base_url = ?, model = ?, api_key = ?,
            temperature = ?, max_tokens = ?, timeout_s = ?, reasoning_effort = ?, updated_at = ?
        WHERE id = 'default'
        """,
        (
            prof["provider"],
            prof["base_url"],
            prof["model"],
            prof["api_key"],
            prof["temperature"],
            prof["max_tokens"],
            prof["timeout_s"],
            prof["reasoning_effort"],
            _now_iso(),
        ),
    )


def _deserialize_profile(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["models"] = _normalize_models_list(d.get("models_json"), str(d.get("model") or ""))
    return d


def list_llm_profiles(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM llm_profiles ORDER BY is_active DESC, created_at ASC"
    ).fetchall()
    return [_deserialize_profile(r) for r in rows]


def get_llm_profile(conn: sqlite3.Connection, profile_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM llm_profiles WHERE id = ?", (profile_id,)).fetchone()
    if row is None:
        raise KeyError(f"LLM profile not found: {profile_id}")
    return _deserialize_profile(row)


def create_llm_profile(conn: sqlite3.Connection, data: dict[str, Any]) -> dict[str, Any]:
    name = str(data.get("name") or "").strip()
    base_url = str(data.get("base_url") or "").strip().rstrip("/")
    model = str(data.get("model") or "").strip()
    if not name:
        raise ValueError("厂商名称不能为空")
    if not base_url:
        raise ValueError("API Base URL 不能为空")
    if not model:
        raise ValueError("默认模型不能为空")
    provider = str(data.get("provider") or "openai_compatible").strip() or "openai_compatible"
    raw_key = str(data.get("api_key") or "").strip()
    api_key = "" if raw_key == "***" else raw_key
    models = _normalize_models_list(data.get("models"), model)
    temperature = float(data["temperature"]) if data.get("temperature") is not None else 0.85
    max_tokens = int(data["max_tokens"]) if data.get("max_tokens") is not None else 16384
    timeout_s = int(data["timeout_s"]) if data.get("timeout_s") is not None else 300
    effort = str(data.get("reasoning_effort") if data.get("reasoning_effort") is not None else "low").strip().lower()
    if effort not in ("", "low", "medium", "high"):
        raise ValueError("reasoning_effort must be '', 'low', 'medium', or 'high'")
    is_active = 1 if data.get("is_active") else 0
    pid = str(data.get("id") or "").strip() or _new_id("prof")
    ts = _now_iso()
    if is_active:
        conn.execute("UPDATE llm_profiles SET is_active = 0")
    conn.execute(
        """
        INSERT INTO llm_profiles
            (id, name, provider, base_url, api_key, model, models_json,
             temperature, max_tokens, timeout_s, reasoning_effort, is_active, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            pid, name, provider, base_url, api_key, model,
            json.dumps(models, ensure_ascii=False),
            temperature, max_tokens, timeout_s, effort, is_active, ts, ts,
        ),
    )
    prof = get_llm_profile(conn, pid)
    if is_active:
        _sync_llm_settings_from_profile(conn, prof)
    conn.commit()
    return prof


def update_llm_profile(conn: sqlite3.Connection, profile_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    cur = get_llm_profile(conn, profile_id)
    name = str(patch["name"]).strip() if patch.get("name") is not None else cur["name"]
    if not name:
        raise ValueError("厂商名称不能为空")
    provider = str(patch["provider"]).strip() if patch.get("provider") is not None else cur["provider"]
    base_url = str(patch["base_url"]).strip().rstrip("/") if patch.get("base_url") is not None else cur["base_url"]
    model = str(patch["model"]).strip() if patch.get("model") is not None else cur["model"]
    if "api_key" in patch and patch["api_key"] is not None:
        raw_key = str(patch["api_key"]).strip()
        api_key = cur["api_key"] if raw_key == "***" else raw_key
    else:
        api_key = cur["api_key"]
    raw_models = patch.get("models") if "models" in patch and patch["models"] is not None else cur["models"]
    models = _normalize_models_list(raw_models, model)
    temperature = float(patch["temperature"]) if patch.get("temperature") is not None else cur["temperature"]
    max_tokens = int(patch["max_tokens"]) if patch.get("max_tokens") is not None else cur["max_tokens"]
    timeout_s = int(patch["timeout_s"]) if patch.get("timeout_s") is not None else cur["timeout_s"]
    if "reasoning_effort" in patch and patch["reasoning_effort"] is not None:
        effort = str(patch["reasoning_effort"]).strip().lower()
        if effort not in ("", "low", "medium", "high"):
            raise ValueError("reasoning_effort must be '', 'low', 'medium', or 'high'")
    else:
        effort = str(cur.get("reasoning_effort") or "low")
    conn.execute(
        """
        UPDATE llm_profiles
        SET name = ?, provider = ?, base_url = ?, api_key = ?, model = ?, models_json = ?,
            temperature = ?, max_tokens = ?, timeout_s = ?, reasoning_effort = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            name, provider, base_url, api_key, model,
            json.dumps(models, ensure_ascii=False),
            temperature, max_tokens, timeout_s, effort, _now_iso(), profile_id,
        ),
    )
    updated = get_llm_profile(conn, profile_id)
    if updated["is_active"]:
        _sync_llm_settings_from_profile(conn, updated)
    conn.commit()
    return updated


def activate_llm_profile(
    conn: sqlite3.Connection,
    profile_id: str,
    *,
    model: str | None = None,
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    prof = get_llm_profile(conn, profile_id)
    new_model = (model or "").strip() or prof["model"]
    models = _normalize_models_list(prof["models"], new_model)
    if reasoning_effort is not None:
        new_effort = str(reasoning_effort).strip().lower()
        if new_effort not in ("", "low", "medium", "high"):
            raise ValueError("reasoning_effort must be '', 'low', 'medium', or 'high'")
    else:
        new_effort = str(prof.get("reasoning_effort") or "low")
    conn.execute("UPDATE llm_profiles SET is_active = 0")
    conn.execute(
        """
        UPDATE llm_profiles
        SET is_active = 1, model = ?, models_json = ?, reasoning_effort = ?, updated_at = ?
        WHERE id = ?
        """,
        (new_model, json.dumps(models, ensure_ascii=False), new_effort, _now_iso(), profile_id),
    )
    updated = get_llm_profile(conn, profile_id)
    _sync_llm_settings_from_profile(conn, updated)
    conn.commit()
    return updated


def delete_llm_profile(conn: sqlite3.Connection, profile_id: str) -> None:
    prof = get_llm_profile(conn, profile_id)
    total = int(conn.execute("SELECT COUNT(*) FROM llm_profiles").fetchone()[0])
    if total <= 1:
        raise ValueError("至少保留一个模型厂商配置")
    conn.execute("DELETE FROM llm_profiles WHERE id = ?", (profile_id,))
    if prof["is_active"]:
        fallback = conn.execute("SELECT id FROM llm_profiles ORDER BY created_at ASC LIMIT 1").fetchone()
        if fallback is not None:
            conn.execute("UPDATE llm_profiles SET is_active = 1 WHERE id = ?", (fallback["id"],))
            _sync_llm_settings_from_profile(conn, get_llm_profile(conn, fallback["id"]))
    conn.commit()


def get_search_settings(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM search_settings WHERE id = 'default'").fetchone()
    if row is None:
        raise LookupError("search_settings default row missing; call init_db first")
    d = dict(row)
    d["enabled"] = bool(d.get("enabled"))
    return d


def update_search_settings(conn: sqlite3.Connection, patch: dict[str, Any]) -> dict[str, Any]:
    cur = get_search_settings(conn)
    provider = str(patch.get("provider") or cur["provider"]).strip().lower()
    if provider not in SEARCH_PROVIDERS:
        raise ValueError(f"provider must be one of {SEARCH_PROVIDERS}")
    enabled = 1 if (patch["enabled"] if "enabled" in patch and patch["enabled"] is not None else cur["enabled"]) else 0
    base_url = str(patch.get("base_url") if patch.get("base_url") is not None else cur["base_url"]).strip().rstrip("/")
    if "api_key" in patch and patch["api_key"] is not None:
        raw_key = str(patch["api_key"]).strip()
        api_key = cur["api_key"] if raw_key == "***" else raw_key
    else:
        api_key = cur["api_key"]
    max_results = max(1, min(12, int(patch.get("max_results") or cur["max_results"])))
    timeout_s = max(3, min(60, int(patch.get("timeout_s") or cur["timeout_s"])))
    conn.execute(
        """
        UPDATE search_settings
        SET enabled = ?, provider = ?, base_url = ?, api_key = ?, max_results = ?, timeout_s = ?, updated_at = ?
        WHERE id = 'default'
        """,
        (enabled, provider, base_url, api_key, max_results, timeout_s, _now_iso()),
    )
    conn.commit()
    return get_search_settings(conn)


def resolve_search_credentials(conn: sqlite3.Connection) -> tuple[dict[str, Any], str, str]:
    """Return (search_settings, resolved_api_key, key_source: 'own'|'inherited'|'none')."""
    s = get_search_settings(conn)
    provider = str(s["provider"]).lower()
    if provider == "bing_rss":
        return s, "", "none"

    own = str(s.get("api_key") or "").strip()
    if own and own != "***":
        return s, own, "own"

    if provider in ("minimax", "deepseek"):
        for prof in list_llm_profiles(conn):
            blob = f"{prof['name']} {prof['base_url']} {prof['provider']}".lower()
            if provider in blob:
                key = resolve_api_key(prof.get("api_key"), prof["provider"], vendor_hint=blob)
                if key:
                    return s, key, "inherited"

    env_key = resolve_api_key("", provider, vendor_hint=provider)
    if env_key:
        return s, env_key, "inherited"
    return s, "", "none"


def log_usage(
    conn: sqlite3.Connection,
    book_id: str | None,
    chapter_id: str | None,
    task: str,
    model: str,
    usage: dict[str, Any] | None,
    duration_ms: int,
    metrics: dict[str, Any] | None = None,
) -> None:
    u = usage or {}
    m = metrics or {}
    prompt_tok = int(u.get("prompt") or m.get("prompt_tokens") or 0)
    comp_tok = int(u.get("completion") or m.get("completion_tokens") or 0)
    reas_tok = int(u.get("reasoning") or m.get("reasoning_tokens") or 0)
    dur = int(duration_ms or m.get("duration_ms") or 0)
    ttft = int(m.get("ttft_ms") or 0)
    tps = float(m.get("tokens_per_sec") or (round(comp_tok / max(dur / 1000.0, 0.05), 1) if comp_tok else 0.0))
    conn.execute(
        """
        INSERT INTO usage_logs
            (id, book_id, chapter_id, task, model, prompt_tokens, completion_tokens,
             reasoning_tokens, duration_ms, ttft_ms, tokens_per_sec, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (_new_id("use"), book_id, chapter_id, task, model, prompt_tok, comp_tok, reas_tok, dur, ttft, tps, _now_iso()),
    )


def get_book_usage_summary(conn: sqlite3.Connection, book_id: str) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT COUNT(*) AS calls,
               COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
               COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
               COALESCE(SUM(reasoning_tokens), 0) AS reasoning_tokens,
               COALESCE(SUM(duration_ms), 0) AS total_duration_ms
        FROM usage_logs WHERE book_id = ?
        """,
        (book_id,),
    ).fetchone()
    base = dict(row) if row else {
        "calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0, "total_duration_ms": 0
    }
    total_tokens = int(base["prompt_tokens"]) + int(base["completion_tokens"])
    avg_tps = (
        round(int(base["completion_tokens"]) / max(int(base["total_duration_ms"]) / 1000.0, 0.05), 1)
        if int(base["completion_tokens"]) > 0
        else 0.0
    )
    recent = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM usage_logs WHERE book_id = ? ORDER BY created_at DESC LIMIT 20",
            (book_id,),
        ).fetchall()
    ]
    return {**base, "total_tokens": total_tokens, "avg_tokens_per_sec": avg_tps, "recent": recent}


def get_global_usage_summary(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT COUNT(*) AS calls,
               COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
               COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
               COALESCE(SUM(reasoning_tokens), 0) AS reasoning_tokens,
               COALESCE(SUM(duration_ms), 0) AS total_duration_ms
        FROM usage_logs
        """
    ).fetchone()
    base = dict(row) if row else {
        "calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0, "total_duration_ms": 0
    }
    total_tokens = int(base["prompt_tokens"]) + int(base["completion_tokens"])
    avg_tps = (
        round(int(base["completion_tokens"]) / max(int(base["total_duration_ms"]) / 1000.0, 0.05), 1)
        if int(base["completion_tokens"]) > 0
        else 0.0
    )
    recent = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM usage_logs ORDER BY created_at DESC LIMIT 25"
        ).fetchall()
    ]
    return {**base, "total_tokens": total_tokens, "avg_tokens_per_sec": avg_tps, "recent": recent}
