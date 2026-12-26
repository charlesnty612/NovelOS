"""Streaming LLM client tuned for MiniMax-M4 (OpenAI-compatible) + optional Anthropic."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from typing import Any

import httpx
import json_repair

from .config import resolve_api_key

_THINK_OPEN = "<think>"
_THINK_CLOSE = "</think>"
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)


class LLMError(RuntimeError):
    """Raised when an LLM request fails or returns unusable output."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def clamp_temperature(value: float | None, default: float = 0.85) -> float:
    """Clamp temperature to [0.05, 1.0] (MiniMax rejects temperature == 0)."""
    raw = default if value is None else float(value)
    if raw < 0.05:
        return 0.05
    if raw > 1.0:
        return 1.0
    return round(raw, 3)


def strip_think(text: str) -> str:
    """Remove any <think>...</think> blocks and stray unclosed <think> tails."""
    cleaned = _THINK_RE.sub("", text or "")
    idx = cleaned.lower().find(_THINK_OPEN)
    if idx >= 0:
        cleaned = cleaned[:idx]
    return cleaned.strip()


def _trailing_prefix_len(text: str, tag: str) -> int:
    lower = text.lower()
    limit = min(len(lower), len(tag) - 1)
    for n in range(limit, 0, -1):
        if lower.endswith(tag[:n]):
            return n
    return 0


class ThinkStreamFilter:
    """Stateful SSE splitter separating inline <think>...</think> tags across chunk boundaries."""

    def __init__(self) -> None:
        self._in_think = False
        self._buf = ""

    def feed(self, chunk: str) -> list[tuple[str, str]]:
        if not chunk:
            return []
        self._buf += chunk
        events: list[tuple[str, str]] = []
        while self._buf:
            if not self._in_think:
                idx = self._buf.lower().find(_THINK_OPEN)
                if idx >= 0:
                    before = self._buf[:idx]
                    if before:
                        events.append(("delta", before))
                    self._buf = self._buf[idx + len(_THINK_OPEN) :]
                    self._in_think = True
                    continue
                keep = _trailing_prefix_len(self._buf, _THINK_OPEN)
                emit = self._buf[: len(self._buf) - keep] if keep else self._buf
                if emit:
                    events.append(("delta", emit))
                self._buf = self._buf[len(self._buf) - keep :] if keep else ""
                break
            else:
                idx = self._buf.lower().find(_THINK_CLOSE)
                if idx >= 0:
                    thought = self._buf[:idx]
                    if thought:
                        events.append(("thinking", thought))
                    self._buf = self._buf[idx + len(_THINK_CLOSE) :]
                    self._in_think = False
                    continue
                keep = _trailing_prefix_len(self._buf, _THINK_CLOSE)
                emit = self._buf[: len(self._buf) - keep] if keep else self._buf
                if emit:
                    events.append(("thinking", emit))
                self._buf = self._buf[len(self._buf) - keep :] if keep else ""
                break
        return events

    def flush(self) -> list[tuple[str, str]]:
        if not self._buf:
            return []
        kind = "thinking" if self._in_think else "delta"
        out = [(kind, self._buf)]
        self._buf = ""
        return out


def parse_json_payload(raw_text: str) -> dict[str, Any]:
    """Parse JSON from model output: strip think -> strip fences -> json.loads -> json_repair."""
    cleaned = strip_think(raw_text)
    m = _FENCE_RE.match(cleaned)
    if m:
        cleaned = m.group(1).strip()
    try:
        parsed = json.loads(cleaned)
    except ValueError:
        # Try extracting outermost JSON object if surrounded by stray commentary.
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        candidate = cleaned[start : end + 1] if (start >= 0 and end > start) else cleaned
        try:
            parsed = json.loads(candidate)
        except ValueError:
            try:
                parsed = json_repair.loads(candidate)
            except Exception as exc:
                raise LLMError(f"Failed to parse JSON from model output: {exc}") from exc
    if not isinstance(parsed, dict):
        raise LLMError(f"Expected JSON object from model, got {type(parsed).__name__}")
    return parsed


class LLMClient:
    """Minimal streaming LLM client for OpenAI-compatible (MiniMax-M4) & Anthropic APIs."""

    def __init__(
        self,
        *,
        provider: str = "openai_compatible",
        base_url: str = "https://api.minimax.cn/v1",
        model: str = "MiniMax-M4",
        api_key: str = "",
        temperature: float = 0.85,
        max_tokens: int = 16384,
        timeout_s: float = 300.0,
        reasoning_effort: str = "low",
        http_client: httpx.Client | None = None,
    ) -> None:
        self.provider = (provider or "openai_compatible").strip().lower()
        self.base_url = (base_url or "https://api.minimax.cn/v1").rstrip("/")
        self.model = (model or "MiniMax-M4").strip()
        self.api_key = resolve_api_key(api_key, self.provider, vendor_hint=f"{self.base_url} {self.provider}")
        self.temperature = clamp_temperature(temperature)
        self.max_tokens = int(max_tokens or 16384)
        self.timeout_s = float(timeout_s or 300.0)
        self.reasoning_effort = (reasoning_effort or "").strip().lower()
        self._http = http_client

    @classmethod
    def from_settings(cls, settings: dict[str, Any]) -> LLMClient:
        effort = settings.get("reasoning_effort")
        return cls(
            provider=str(settings.get("provider") or "openai_compatible"),
            base_url=str(settings.get("base_url") or "https://api.minimax.cn/v1"),
            model=str(settings.get("model") or "MiniMax-M4"),
            api_key=str(settings.get("api_key") or ""),
            temperature=float(settings.get("temperature") or 0.85),
            max_tokens=int(settings.get("max_tokens") or 16384),
            timeout_s=float(settings.get("timeout_s") or 300),
            reasoning_effort="low" if effort is None else str(effort),
        )

    def _client(self) -> tuple[httpx.Client, bool]:
        if self._http is not None:
            return self._http, False
        return httpx.Client(timeout=httpx.Timeout(self.timeout_s)), True

    def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        if not self.api_key:
            raise LLMError("未配置 API Key。请在设置中填写，或在 secrets.json / 环境变量 MINIMAX_API_KEY 中配置。")
        temp = clamp_temperature(temperature, default=self.temperature)
        max_tok = int(max_tokens or self.max_tokens)
        eff = self.reasoning_effort if reasoning_effort is None else reasoning_effort.strip().lower()
        if self.provider == "anthropic":
            yield from self._stream_anthropic(messages, temp, max_tok)
        else:
            yield from self._stream_openai_compat(messages, temp, max_tok, reasoning_effort=eff)

    def _stream_openai_compat(
        self,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
        *,
        reasoning_effort: str = "low",
    ) -> Iterator[dict[str, Any]]:
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if reasoning_effort in ("low", "medium", "high"):
            body["reasoning_effort"] = reasoning_effort
        t0 = time.monotonic()
        first_output_t: float | None = None
        think_filter = ThinkStreamFilter()
        text_parts: list[str] = []
        think_parts: list[str] = []
        usage = {"prompt": 0, "completion": 0, "reasoning": 0, "total": 0}
        finish_reason: str | None = None

        client, owns = self._client()
        try:
            with client.stream("POST", url, json=body, headers=headers, timeout=httpx.Timeout(self.timeout_s)) as resp:
                if resp.status_code >= 400:
                    err_text = resp.read().decode("utf-8", errors="replace")[:300]
                    raise LLMError(f"HTTP {resp.status_code}: {err_text}", status_code=resp.status_code)
                for line in resp.iter_lines():
                    if time.monotonic() - t0 > self.timeout_s:
                        raise LLMError(f"请求超时（超过 {self.timeout_s:.0f}s）")
                    if not line or line.startswith(":") or not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = json.loads(payload)
                    except ValueError:
                        continue
                    if isinstance(chunk.get("usage"), dict):
                        u = chunk["usage"]
                        usage["prompt"] = int(u.get("prompt_tokens") or usage["prompt"])
                        usage["completion"] = int(u.get("completion_tokens") or usage["completion"])
                        details = u.get("completion_tokens_details") or {}
                        if isinstance(details, dict):
                            usage["reasoning"] = int(details.get("reasoning_tokens") or usage["reasoning"])
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    c0 = choices[0]
                    if c0.get("finish_reason"):
                        finish_reason = str(c0["finish_reason"])
                    delta = c0.get("delta") or {}
                    if not isinstance(delta, dict):
                        continue
                    rc = delta.get("reasoning_content")
                    if isinstance(rc, str) and rc:
                        think_parts.append(rc)
                        yield {"type": "thinking", "text": rc}
                    piece = delta.get("content")
                    if isinstance(piece, str) and piece:
                        for kind, seg in think_filter.feed(piece):
                            if kind == "thinking":
                                think_parts.append(seg)
                                yield {"type": "thinking", "text": seg}
                            else:
                                if first_output_t is None:
                                    first_output_t = time.monotonic()
                                text_parts.append(seg)
                                yield {"type": "delta", "text": seg}
        except LLMError:
            raise
        except httpx.HTTPError as exc:
            raise LLMError(f"网络请求失败: {exc}") from exc
        finally:
            if owns:
                client.close()

        for kind, seg in think_filter.flush():
            if kind == "thinking":
                think_parts.append(seg)
                yield {"type": "thinking", "text": seg}
            else:
                if first_output_t is None:
                    first_output_t = time.monotonic()
                text_parts.append(seg)
                yield {"type": "delta", "text": seg}

        final_text = "".join(text_parts).strip()
        if not final_text:
            raise LLMError(f"模型返回为空（finish_reason={finish_reason or 'unknown'}）")
        now_t = time.monotonic()
        duration_ms = int((now_t - t0) * 1000)
        ttft_ms = int((first_output_t - t0) * 1000) if first_output_t is not None else duration_ms
        usage["total"] = usage["prompt"] + usage["completion"]
        tps = round(usage["completion"] / max(duration_ms / 1000.0, 0.05), 1)
        if first_output_t is not None and usage["completion"] > usage["reasoning"]:
            gen_tps = round(
                (usage["completion"] - usage["reasoning"]) / max(now_t - first_output_t, 0.05), 1
            )
        else:
            gen_tps = tps
        yield {
            "type": "done",
            "text": final_text,
            "thinking": "".join(think_parts).strip(),
            "usage": usage,
            "duration_ms": duration_ms,
            "finish_reason": finish_reason,
            "metrics": {
                "model": self.model,
                "duration_ms": duration_ms,
                "ttft_ms": ttft_ms,
                "tokens_per_sec": tps,
                "gen_tokens_per_sec": gen_tps,
                "prompt_tokens": usage["prompt"],
                "completion_tokens": usage["completion"],
                "reasoning_tokens": usage["reasoning"],
                "total_tokens": usage["total"],
            },
        }

    def _stream_anthropic(
        self,
        messages: list[dict[str, str]],
        temperature: float,
        max_tokens: int,
    ) -> Iterator[dict[str, Any]]:
        url = f"{self.base_url}/messages"
        headers = {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }
        system_parts = [m["content"] for m in messages if m["role"] == "system"]
        user_msgs = [{"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"]
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": user_msgs,
            "stream": True,
        }
        if system_parts:
            body["system"] = "\n\n".join(system_parts)

        t0 = time.monotonic()
        first_output_t: float | None = None
        think_filter = ThinkStreamFilter()
        text_parts: list[str] = []
        think_parts: list[str] = []
        usage = {"prompt": 0, "completion": 0, "reasoning": 0, "total": 0}
        client, owns = self._client()
        try:
            with client.stream("POST", url, json=body, headers=headers, timeout=httpx.Timeout(self.timeout_s)) as resp:
                if resp.status_code >= 400:
                    err_text = resp.read().decode("utf-8", errors="replace")[:300]
                    raise LLMError(f"HTTP {resp.status_code}: {err_text}", status_code=resp.status_code)
                for line in resp.iter_lines():
                    if time.monotonic() - t0 > self.timeout_s:
                        raise LLMError(f"请求超时（超过 {self.timeout_s:.0f}s）")
                    if not line or not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    try:
                        ev = json.loads(payload)
                    except ValueError:
                        continue
                    etype = ev.get("type")
                    if etype == "message_start":
                        u = (ev.get("message") or {}).get("usage") or {}
                        usage["prompt"] = int(u.get("input_tokens") or usage["prompt"])
                    elif etype == "message_delta":
                        u = ev.get("usage") or {}
                        usage["completion"] = int(u.get("output_tokens") or usage["completion"])
                    elif etype == "content_block_delta":
                        delta = ev.get("delta") or {}
                        if delta.get("type") == "thinking_delta":
                            t = delta.get("thinking") or ""
                            if t:
                                think_parts.append(t)
                                yield {"type": "thinking", "text": t}
                        elif delta.get("type") == "text_delta":
                            t = delta.get("text") or ""
                            for kind, seg in think_filter.feed(t):
                                if kind == "thinking":
                                    think_parts.append(seg)
                                    yield {"type": "thinking", "text": seg}
                                else:
                                    if first_output_t is None:
                                        first_output_t = time.monotonic()
                                    text_parts.append(seg)
                                    yield {"type": "delta", "text": seg}
        except LLMError:
            raise
        except httpx.HTTPError as exc:
            raise LLMError(f"网络请求失败: {exc}") from exc
        finally:
            if owns:
                client.close()

        for kind, seg in think_filter.flush():
            if kind == "thinking":
                think_parts.append(seg)
                yield {"type": "thinking", "text": seg}
            else:
                if first_output_t is None:
                    first_output_t = time.monotonic()
                text_parts.append(seg)
                yield {"type": "delta", "text": seg}

        final_text = "".join(text_parts).strip()
        if not final_text:
            raise LLMError("模型返回为空")
        now_t = time.monotonic()
        duration_ms = int((now_t - t0) * 1000)
        ttft_ms = int((first_output_t - t0) * 1000) if first_output_t is not None else duration_ms
        usage["total"] = usage["prompt"] + usage["completion"]
        tps = round(usage["completion"] / max(duration_ms / 1000.0, 0.05), 1)
        gen_tps = (
            round((usage["completion"] - usage["reasoning"]) / max(now_t - first_output_t, 0.05), 1)
            if first_output_t is not None and usage["completion"] > usage["reasoning"]
            else tps
        )
        yield {
            "type": "done",
            "text": final_text,
            "thinking": "".join(think_parts).strip(),
            "usage": usage,
            "duration_ms": duration_ms,
            "metrics": {
                "model": self.model,
                "duration_ms": duration_ms,
                "ttft_ms": ttft_ms,
                "tokens_per_sec": tps,
                "gen_tokens_per_sec": gen_tps,
                "prompt_tokens": usage["prompt"],
                "completion_tokens": usage["completion"],
                "reasoning_tokens": usage["reasoning"],
                "total_tokens": usage["total"],
            },
        }

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        done: dict[str, Any] | None = None
        for ev in self.stream_chat(
            messages, temperature=temperature, max_tokens=max_tokens, reasoning_effort=reasoning_effort
        ):
            if ev["type"] == "done":
                done = ev
        if done is None:
            raise LLMError("模型流意外结束，未收到完整响应")
        return done

    def chat_json(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.35,
        max_tokens: int = 16384,
        reasoning_effort: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        res = self.chat(
            messages, temperature=temperature, max_tokens=max_tokens, reasoning_effort=reasoning_effort
        )
        data = parse_json_payload(res["text"])
        return data, res

    def stream_chat_json(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.35,
        max_tokens: int = 16384,
        reasoning_effort: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        if type(self).chat_json is not LLMClient.chat_json:
            data, res = self.chat_json(
                messages, temperature=temperature, max_tokens=max_tokens, reasoning_effort=reasoning_effort
            )
            yield {"type": "done", "data": data, **res}
            return
        done_ev: dict[str, Any] | None = None
        for ev in self.stream_chat(
            messages, temperature=temperature, max_tokens=max_tokens, reasoning_effort=reasoning_effort
        ):
            if ev["type"] == "done":
                done_ev = ev
            else:
                yield ev
        if done_ev is None:
            raise LLMError("模型流意外结束，未收到完整响应")
        data = parse_json_payload(done_ev["text"])
        yield {"type": "done", "data": data, **{k: v for k, v in done_ev.items() if k != "type"}}

    def test_connection(self) -> dict[str, Any]:
        if not self.api_key:
            return {
                "ok": False,
                "model": self.model,
                "latency_ms": 0,
                "detail": "未检测到 API Key",
                "available_models": [],
            }
        t0 = time.monotonic()
        client, owns = self._client()
        try:
            if self.provider == "openai_compatible":
                resp = client.get(
                    f"{self.base_url}/models",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    timeout=15.0,
                )
                latency_ms = int((time.monotonic() - t0) * 1000)
                if resp.status_code >= 400:
                    return {
                        "ok": False,
                        "model": self.model,
                        "latency_ms": latency_ms,
                        "detail": f"HTTP {resp.status_code}: {resp.text[:200]}",
                        "available_models": [],
                    }
                data = resp.json()
                models = [
                    str(item.get("id"))
                    for item in (data.get("data") or [])
                    if isinstance(item, dict) and item.get("id")
                ]
                return {
                    "ok": True,
                    "model": self.model,
                    "latency_ms": latency_ms,
                    "detail": f"连接成功（{len(models)} 个可用模型）"
                    if self.model in models or not models
                    else f"连接成功，但模型列表未显式包含 {self.model}",
                    "available_models": models,
                }
            res = self.chat([{"role": "user", "content": "Reply OK"}], temperature=0.2, max_tokens=16)
            return {
                "ok": True,
                "model": self.model,
                "latency_ms": res["duration_ms"],
                "detail": "连接成功",
                "available_models": [],
            }
        except Exception as exc:
            return {
                "ok": False,
                "model": self.model,
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "detail": str(exc),
                "available_models": [],
            }
        finally:
            if owns:
                client.close()
