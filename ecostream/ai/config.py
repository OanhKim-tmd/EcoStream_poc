"""AI configuration read from environment variables (server side only)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEMO_CACHE_DIR = PROJECT_ROOT / "data" / "ai_demo_cache"
DEMO_SAMPLES_DIR = PROJECT_ROOT / "data" / "ai_demo_samples"
PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"


def load_prompt(name: str) -> str:
    return (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class AIConfig:
    enabled: bool
    primary_provider: str
    fallback_provider: str
    gemini_api_key: str
    groq_api_key: str
    vision_model: str
    vision_fallback_model: str
    fast_model: str
    report_model: str
    groq_fast_model: str
    groq_report_model: str
    free_tier: bool
    demo_cache: bool
    min_interval_seconds: float
    request_timeout_seconds: float
    max_calls_per_org_per_day: int
    max_calls_per_ip_per_hour: int
    max_pdf_pages: int
    cache_dir: str

    @property
    def has_network_provider(self) -> bool:
        return bool(self.gemini_api_key or self.groq_api_key)

    @property
    def available(self) -> bool:
        """AI can serve at least something (network provider or demo cache)."""
        return self.enabled and (self.has_network_provider or self.demo_cache)

    @property
    def vision_available(self) -> bool:
        return self.enabled and (bool(self.gemini_api_key) or self.demo_cache)


def get_config() -> AIConfig:
    """Read configuration on every call so a redeploy/env change or a test patch applies."""
    runs_dir = os.environ.get("ECOSTREAM_RUNS_DIR", str(PROJECT_ROOT / "runs"))
    return AIConfig(
        enabled=_bool("AI_ENABLED", False),
        primary_provider=os.environ.get("AI_PRIMARY_PROVIDER", "gemini").strip().lower(),
        fallback_provider=os.environ.get("AI_FALLBACK_PROVIDER", "groq").strip().lower(),
        gemini_api_key=os.environ.get("GEMINI_API_KEY", "").strip(),
        groq_api_key=os.environ.get("GROQ_API_KEY", "").strip(),
        vision_model=os.environ.get("AI_VISION_MODEL", "gemini-2.5-flash").strip(),
        vision_fallback_model=os.environ.get("AI_VISION_FALLBACK_MODEL", "gemini-2.5-pro").strip(),
        fast_model=os.environ.get("AI_FAST_MODEL", "gemini-2.5-flash-lite").strip(),
        report_model=os.environ.get("AI_REPORT_MODEL", "gemini-2.5-flash").strip(),
        groq_fast_model=os.environ.get("AI_GROQ_FAST_MODEL", "openai/gpt-oss-20b").strip(),
        groq_report_model=os.environ.get("AI_GROQ_REPORT_MODEL", "openai/gpt-oss-120b").strip(),
        free_tier=_bool("AI_FREE_TIER", True),
        demo_cache=_bool("AI_DEMO_CACHE", False),
        min_interval_seconds=max(0.0, _float("AI_MIN_INTERVAL_SECONDS", 2.0)),
        request_timeout_seconds=max(5.0, _float("AI_REQUEST_TIMEOUT_SECONDS", 30.0)),
        max_calls_per_org_per_day=max(0, _int("AI_MAX_CALLS_PER_ORG_PER_DAY", 50)),
        max_calls_per_ip_per_hour=max(0, _int("AI_MAX_CALLS_PER_IP_PER_HOUR", 20)),
        max_pdf_pages=max(1, _int("AI_MAX_PDF_PAGES", 10)),
        cache_dir=os.environ.get("AI_CACHE_DIR", os.path.join(runs_dir, "_ai_cache")),
    )
