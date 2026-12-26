"""Configurable Web Search providers (MiniMax, DeepSeek, Bocha, Tavily, Bing News RSS)."""

from __future__ import annotations

import html
import re
import time
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote

import httpx

from .db import get_conn, resolve_search_credentials

SEARCH_PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "minimax": {
        "label": "MiniMax WebSearch",
        "base_url": "https://api.minimax.cn/v1/coding_plan/search",
        "needs_key": True,
        "description": "MiniMax 官方联网搜索（可自动复用 MiniMax 模型密钥）",
    },
    "deepseek": {
        "label": "DeepSeek WebSearch",
        "base_url": "https://api.deepseek.com/v1/tools/search",
        "needs_key": True,
        "description": "DeepSeek 官方搜索接口（可自动复用 DeepSeek 厂商密钥或 DEEPSEEK_API_KEY）",
    },
    "bocha": {
        "label": "博查 Bocha",
        "base_url": "https://api.bochaai.com/v1/web-search",
        "needs_key": True,
        "description": "中文网文/资讯检索表现稳定，需填写博查 API Key",
    },
    "tavily": {
        "label": "Tavily",
        "base_url": "https://api.tavily.com/search",
        "needs_key": True,
        "description": "AI 搜索聚合接口，需填写 Tavily API Key",
    },
    "bing_rss": {
        "label": "Bing 新闻 RSS（免 Key）",
        "base_url": "https://www.bing.com/news/search",
        "needs_key": False,
        "description": "零密钥公开新闻 RSS 兜底（覆盖面不如专用 WebSearch）",
    },
}


def _strip_html(raw: str) -> str:
    text = html.unescape(raw or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _normalize_date(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    m = re.match(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    try:
        dt = parsedate_to_datetime(s)
        return dt.strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return s[:10]


def _check_http(resp: httpx.Response, provider: str) -> None:
    if resp.status_code >= 400:
        detail = resp.text[:200].replace("\n", " ")
        raise ValueError(f"{provider} 搜索返回 HTTP {resp.status_code}: {detail}")


def run_web_search(
    settings: dict[str, Any],
    api_key: str,
    query: str,
    *,
    max_results: int | None = None,
    client: httpx.Client | None = None,
) -> list[dict[str, Any]]:
    """Execute a live Web Search query using the configured provider."""
    q = (query or "").strip()
    if not q:
        raise ValueError("搜索关键词不能为空")

    provider = str(settings.get("provider") or "minimax").strip().lower()
    preset = SEARCH_PROVIDER_PRESETS.get(provider)
    if preset is None:
        raise ValueError(f"不支持的搜索服务商: {provider}")
    base_url = str(settings.get("base_url") or preset["base_url"]).strip().rstrip("/")
    limit = max(1, min(12, int(max_results or settings.get("max_results") or 6)))
    timeout_s = float(settings.get("timeout_s") or 15)

    if preset["needs_key"] and not (api_key or "").strip():
        raise ValueError(f"{preset['label']} 需要配置 API Key")

    owns = client is None
    http = client or httpx.Client(timeout=timeout_s, follow_redirects=True)
    try:
        if provider == "minimax":
            resp = http.post(
                base_url,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={"q": q},
                timeout=timeout_s,
            )
            _check_http(resp, "MiniMax WebSearch")
            data = resp.json()
            base_resp = data.get("base_resp") or {}
            if isinstance(base_resp, dict) and base_resp.get("status_code") not in (None, 0):
                msg = base_resp.get("status_msg") or base_resp.get("status_code")
                raise ValueError(f"MiniMax WebSearch 错误: {msg}")
            items = data.get("organic") or []
            return [
                {
                    "title": _strip_html(str(it.get("title") or ""))[:120],
                    "url": str(it.get("link") or "").strip(),
                    "snippet": _strip_html(str(it.get("snippet") or ""))[:320],
                    "published_at": _normalize_date(str(it.get("date") or "")),
                    "provider": "minimax",
                }
                for it in items[:limit]
                if isinstance(it, dict) and str(it.get("title") or "").strip()
            ]

        if provider == "deepseek":
            resp = http.post(
                base_url,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={"query": q, "type": "text", "count": limit, "need_content": False},
                timeout=timeout_s,
            )
            _check_http(resp, "DeepSeek WebSearch")
            data = resp.json()
            items = data.get("results") or []
            return [
                {
                    "title": _strip_html(str(it.get("title") or ""))[:120],
                    "url": str(it.get("url") or "").strip(),
                    "snippet": _strip_html(str(it.get("summary") or it.get("snippet") or ""))[:320],
                    "published_at": _normalize_date(str(it.get("published_at") or "")),
                    "provider": "deepseek",
                }
                for it in items[:limit]
                if isinstance(it, dict) and str(it.get("title") or "").strip()
            ]

        if provider == "bocha":
            resp = http.post(
                base_url,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={"query": q, "count": limit, "summary": True},
                timeout=timeout_s,
            )
            _check_http(resp, "博查 Bocha")
            data = resp.json()
            items = ((data.get("data") or {}).get("webPages") or {}).get("value") or []
            return [
                {
                    "title": _strip_html(str(it.get("name") or ""))[:120],
                    "url": str(it.get("url") or "").strip(),
                    "snippet": _strip_html(str(it.get("summary") or it.get("snippet") or ""))[:320],
                    "published_at": _normalize_date(str(it.get("dateLastCrawled") or it.get("datePublished") or "")),
                    "provider": "bocha",
                }
                for it in items[:limit]
                if isinstance(it, dict) and str(it.get("name") or "").strip()
            ]

        if provider == "tavily":
            resp = http.post(
                base_url,
                headers={"Content-Type": "application/json"},
                json={"api_key": api_key, "query": q, "max_results": limit},
                timeout=timeout_s,
            )
            _check_http(resp, "Tavily")
            data = resp.json()
            items = data.get("results") or []
            return [
                {
                    "title": _strip_html(str(it.get("title") or ""))[:120],
                    "url": str(it.get("url") or "").strip(),
                    "snippet": _strip_html(str(it.get("content") or ""))[:320],
                    "published_at": _normalize_date(str(it.get("published_date") or "")),
                    "provider": "tavily",
                }
                for it in items[:limit]
                if isinstance(it, dict) and str(it.get("title") or "").strip()
            ]

        # bing_rss
        rss_url = f"{base_url}?q={quote(q)}&format=rss&setlang=zh-hans"
        resp = http.get(
            rss_url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            timeout=timeout_s,
        )
        _check_http(resp, "Bing RSS")
        root = ET.fromstring(resp.text)
        out: list[dict[str, Any]] = []
        for it in root.findall(".//item")[:limit]:
            title = _strip_html(it.findtext("title") or "")
            if not title:
                continue
            out.append(
                {
                    "title": title[:120],
                    "url": (it.findtext("link") or "").strip(),
                    "snippet": _strip_html(it.findtext("description") or "")[:320],
                    "published_at": _normalize_date(it.findtext("pubDate") or ""),
                    "provider": "bing_rss",
                }
            )
        return out
    finally:
        if owns:
            http.close()


def test_web_search(
    db_path: str,
    *,
    query: str = "2026 男频网文 爆款题材",
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    conn = get_conn(db_path)
    try:
        settings, api_key, key_source = resolve_search_credentials(conn)
    finally:
        conn.close()
    provider = str(settings.get("provider") or "minimax")
    t0 = time.monotonic()
    try:
        results = run_web_search(settings, api_key, query, max_results=3, client=client)
        latency_ms = int((time.monotonic() - t0) * 1000)
        return {
            "ok": True,
            "provider": provider,
            "key_source": key_source,
            "latency_ms": latency_ms,
            "count": len(results),
            "sample_titles": [r["title"] for r in results[:3]],
            "detail": f"搜索成功，返回 {len(results)} 条结果",
        }
    except Exception as exc:
        return {
            "ok": False,
            "provider": provider,
            "key_source": key_source,
            "latency_ms": int((time.monotonic() - t0) * 1000),
            "count": 0,
            "sample_titles": [],
            "detail": str(exc),
        }
