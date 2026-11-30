"""Single entry point for every LLM call (Gemini primary, Groq fallback, caches, guardrails).

Business modules never talk to an SDK directly: they call ``AIProvider.generate_json``
with a prompt, a JSON schema and a Pydantic model, and get a validated object back or
an ``AIUnavailable`` exception that means "continue without AI".
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Optional, Type, TypeVar

import httpx
from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, ValidationError

from ecostream.ai.config import DEMO_CACHE_DIR, AIConfig, get_config
from ecostream.ai.rate_limit import AIQuotaExceeded, QuotaContext, rate_limiter

logger = logging.getLogger("ecostream.ai")

T = TypeVar("T", bound=BaseModel)

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
CACHE_VERSION = "v1"


class AIUnavailable(Exception):
    """AI cannot serve this request; the caller must fall back to the manual workflow."""


class BackendError(Exception):
    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class Attachment:
    data: bytes
    mime_type: str


@dataclass
class CallMeta:
    provider: str
    model: str
    source: str  # "network" | "cache" | "demo_cache"
    input_hash: str
    timestamp: float = field(default_factory=time.time)

    def as_dict(self) -> dict:
        return {"provider": self.provider, "model": self.model, "source": self.source,
                "input_hash": self.input_hash,
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.timestamp))}


class CircuitBreaker:
    """After ``threshold`` consecutive failures, skip a provider for ``cooldown`` seconds."""

    def __init__(self, threshold: int = 3, cooldown: float = 60.0):
        self.threshold, self.cooldown = threshold, cooldown
        self._failures: dict[str, int] = {}
        self._open_until: dict[str, float] = {}
        self._lock = threading.Lock()

    def is_open(self, provider: str) -> bool:
        with self._lock:
            return self._open_until.get(provider, 0.0) > time.time()

    def success(self, provider: str) -> None:
        with self._lock:
            self._failures[provider] = 0

    def failure(self, provider: str) -> None:
        with self._lock:
            count = self._failures.get(provider, 0) + 1
            self._failures[provider] = count
            if count >= self.threshold:
                self._open_until[provider] = time.time() + self.cooldown
                self._failures[provider] = 0

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()
            self._open_until.clear()


def to_gemini_schema(schema: dict) -> dict:
    """Convert the small JSON-schema dialect used in schemas.py to Gemini's OpenAPI subset."""
    out: dict = {}
    for key, value in schema.items():
        if key == "type":
            out["type"] = str(value).upper()
        elif key == "properties":
            out["properties"] = {name: to_gemini_schema(sub) for name, sub in value.items()}
        elif key == "items":
            out["items"] = to_gemini_schema(value)
        elif key in ("required", "enum", "nullable", "description"):
            out[key] = value
    return out


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class AIProvider:
    def __init__(self):
        self.breaker = CircuitBreaker()
        self._throttle_lock = threading.Lock()
        self._last_call = 0.0

    # ── caches ──────────────────────────────────────────────────────────────
    @staticmethod
    def _fernet() -> Optional[Fernet]:
        key = os.environ.get("ECOSTREAM_ENCRYPTION_KEY")
        if not key:
            return None
        from ecostream.privacy.encryption import StorageEncryption
        return Fernet(StorageEncryption.get_or_create_key("ai-cache"))

    def _cache_path(self, cfg: AIConfig, task: str, input_hash: str) -> str:
        return os.path.join(cfg.cache_dir, f"{CACHE_VERSION}_{task}_{input_hash}.json")

    def _read_cache(self, cfg: AIConfig, task: str, input_hash: str, demo_key: Optional[str] = None) -> Optional[dict]:
        if cfg.demo_cache:
            demo = DEMO_CACHE_DIR / f"{task}_{demo_key or input_hash}.json"
            if demo.is_file():
                try:
                    return {"payload": json.loads(demo.read_text(encoding="utf-8")), "source": "demo_cache",
                            "provider": "demo", "model": "demo-cache"}
                except (OSError, json.JSONDecodeError):
                    pass
        path = self._cache_path(cfg, task, input_hash)
        if not os.path.isfile(path):
            return None
        try:
            with open(path, "rb") as stream:
                raw = stream.read()
            fernet = self._fernet()
            if fernet is not None:
                raw = fernet.decrypt(raw)
            entry = json.loads(raw.decode("utf-8"))
            entry["source"] = "cache"
            return entry
        except (OSError, InvalidToken, json.JSONDecodeError, UnicodeDecodeError):
            return None

    def _write_cache(self, cfg: AIConfig, task: str, input_hash: str, entry: dict) -> None:
        try:
            os.makedirs(cfg.cache_dir, exist_ok=True)
            raw = json.dumps(entry, ensure_ascii=False).encode("utf-8")
            fernet = self._fernet()
            if fernet is not None:
                raw = fernet.encrypt(raw)
            path = self._cache_path(cfg, task, input_hash)
            tmp = path + ".tmp"
            with open(tmp, "wb") as stream:
                stream.write(raw)
            os.replace(tmp, path)
        except OSError as exc:  # cache is an optimisation only
            logger.warning("AI cache write failed: %s", exc)

    # ── throttling ─────────────────────────────────────────────────────────
    def _throttle(self, cfg: AIConfig) -> None:
        with self._throttle_lock:
            wait = self._last_call + cfg.min_interval_seconds - time.time()
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.time()

    # ── backends ───────────────────────────────────────────────────────────
    def _call_backend(self, provider: str, model: str, system: str, prompt: str, schema: dict,
                      attachments: list[Attachment], cfg: AIConfig) -> str:
        if provider == "gemini":
            return self._call_gemini(model, system, prompt, schema, attachments, cfg)
        if provider == "groq":
            return self._call_groq(model, system, prompt, schema, cfg)
        raise BackendError(f"Nhà cung cấp AI không hỗ trợ: {provider}", retryable=False)

    @staticmethod
    def _call_gemini(model: str, system: str, prompt: str, schema: dict, attachments: list[Attachment],
                     cfg: AIConfig) -> str:
        parts: list[dict] = [{"text": prompt}]
        for item in attachments:
            parts.append({"inline_data": {"mime_type": item.mime_type,
                                          "data": base64.b64encode(item.data).decode("ascii")}})
        body = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json",
                                 "responseSchema": to_gemini_schema(schema)},
        }
        try:
            response = httpx.post(GEMINI_URL.format(model=model), json=body, timeout=cfg.request_timeout_seconds,
                                  headers={"x-goog-api-key": cfg.gemini_api_key, "User-Agent": "EcoStream/0.3"})
        except httpx.HTTPError as exc:
            raise BackendError(f"Gemini không phản hồi: {type(exc).__name__}") from exc
        if response.status_code != 200:
            detail = ""
            try:
                msg = (response.json().get("error") or {}).get("message")
                if msg:
                    detail = f" ({str(msg)[:120]})"
            except Exception:
                pass
            raise BackendError(f"Gemini trả về HTTP {response.status_code}{detail}",
                               retryable=response.status_code in (408, 429) or response.status_code >= 500)
        try:
            data = response.json()
            return data["candidates"][0]["content"]["parts"][0]["text"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise BackendError("Gemini trả về nội dung rỗng hoặc bị chặn") from exc

    @staticmethod
    def _call_groq(model: str, system: str, prompt: str, schema: dict, cfg: AIConfig) -> str:
        system_full = (system + "\n\nChỉ trả về một đối tượng JSON hợp lệ đúng JSON Schema sau, không thêm chữ nào khác:\n"
                       + json.dumps(schema, ensure_ascii=False))
        body = {"model": model, "temperature": 0, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system_full}, {"role": "user", "content": prompt}]}
        try:
            response = httpx.post(GROQ_URL, json=body, timeout=cfg.request_timeout_seconds,
                                  headers={"Authorization": f"Bearer {cfg.groq_api_key}", "User-Agent": "EcoStream/0.3"})
        except httpx.HTTPError as exc:
            raise BackendError(f"Groq không phản hồi: {type(exc).__name__}") from exc
        if response.status_code != 200:
            detail = ""
            try:
                msg = (response.json().get("error") or {}).get("message")
                if msg:
                    detail = f" ({str(msg)[:120]})"
            except Exception:
                pass
            raise BackendError(f"Groq trả về HTTP {response.status_code}{detail}",
                               retryable=response.status_code in (408, 429) or response.status_code >= 500)
        try:
            return response.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise BackendError("Groq trả về nội dung rỗng") from exc

    def _plan(self, cfg: AIConfig, tier: str, needs_vision: bool) -> list[tuple[str, str]]:
        """Ordered (provider, model) attempts for a tier."""
        def models_for(provider: str) -> list[str]:
            if provider == "gemini" and cfg.gemini_api_key:
                if tier == "vision":
                    return [cfg.vision_model, cfg.vision_fallback_model]
                if tier == "report":
                    return [cfg.report_model, cfg.fast_model]
                return [cfg.fast_model]
            if provider == "groq" and cfg.groq_api_key and not needs_vision:
                return [cfg.groq_report_model if tier == "report" else cfg.groq_fast_model]
            return []

        plan: list[tuple[str, str]] = []
        for provider in (cfg.primary_provider, cfg.fallback_provider):
            for model in models_for(provider):
                if (provider, model) not in plan and model:
                    plan.append((provider, model))
        return plan

    # ── public API ─────────────────────────────────────────────────────────
    def generate_json(self, *, task: str, system: str, prompt: str, schema: dict, response_model: Type[T],
                      tier: str = "fast", attachments: Optional[list[Attachment]] = None,
                      cache_key: Optional[str] = None, quota: Optional[QuotaContext] = None,
                      use_cache: bool = True, demo_key: Optional[str] = None) -> tuple[T, CallMeta]:
        cfg = get_config()
        attachments = attachments or []
        if cache_key is None:
            digest = hashlib.sha256((system + "\n" + prompt).encode("utf-8"))
            for item in attachments:
                digest.update(item.data)
            cache_key = digest.hexdigest()

        if not cfg.enabled:
            raise AIUnavailable("AI đang tắt (AI_ENABLED=false)")
        if use_cache:
            cached = self._read_cache(cfg, task, cache_key, demo_key)
            if cached is not None:
                try:
                    obj = response_model.model_validate(cached["payload"])
                    return obj, CallMeta(cached.get("provider", "cache"), cached.get("model", ""), cached["source"], cache_key)
                except (ValidationError, KeyError, TypeError):
                    pass

        plan = self._plan(cfg, tier, needs_vision=bool(attachments))
        if not plan:
            raise AIUnavailable("Chưa cấu hình khóa API cho tác vụ AI này")
        try:
            rate_limiter.consume(quota or QuotaContext(), cfg.max_calls_per_org_per_day, cfg.max_calls_per_ip_per_hour)
        except AIQuotaExceeded as exc:
            raise AIUnavailable(f"{exc}; vui lòng nhập tay") from exc

        errors: list[str] = []
        for provider, model in plan:
            if self.breaker.is_open(provider):
                errors.append(f"{provider}: tạm ngắt do lỗi liên tiếp")
                continue
            last_err: Optional[BackendError] = None
            text: Optional[str] = None
            for attempt in range(2):
                self._throttle(cfg)
                try:
                    text = self._call_backend(provider, model, system, prompt, schema, attachments, cfg)
                    last_err = None
                    break
                except BackendError as exc:
                    last_err = exc
                    if exc.retryable and attempt == 0:
                        if cfg.min_interval_seconds > 0:
                            time.sleep(min(2.0, cfg.min_interval_seconds))
                        continue
                    break
            if last_err is not None or text is None:
                if last_err and last_err.retryable:
                    self.breaker.failure(provider)
                errors.append(f"{provider}/{model}: {last_err}")
                continue
            try:
                obj = response_model.model_validate_json(_strip_fences(text))
            except (ValidationError, ValueError) as exc:
                errors.append(f"{provider}/{model}: JSON không đúng schema ({type(exc).__name__})")
                continue
            self.breaker.success(provider)
            if use_cache:
                self._write_cache(cfg, task, cache_key, {"payload": obj.model_dump(mode="json"),
                                                         "provider": provider, "model": model})
            return obj, CallMeta(provider, model, "network", cache_key)
        logger.warning("AI task %s failed: %s", task, "; ".join(errors))
        raise AIUnavailable("AI không trả được kết quả hợp lệ (" + "; ".join(errors)[:300] + ")")


def _strip_fences(text: str) -> str:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    return text.strip()


_provider: Optional[AIProvider] = None
_provider_lock = threading.Lock()


def get_provider() -> AIProvider:
    global _provider
    with _provider_lock:
        if _provider is None:
            _provider = AIProvider()
        return _provider
