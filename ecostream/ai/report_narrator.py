"""Feature 3: AI-written executive summary and recommendations, with numeric post-check.

The model only sees numbers Python already calculated. Every number in its text is then
checked against that input; sentences with an unknown number are dropped.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Optional

from ecostream.ai.config import load_prompt
from ecostream.ai.provider import AIUnavailable, get_provider
from ecostream.ai.rate_limit import QuotaContext
from ecostream.ai.schemas import AI_DISCLAIMER, NARRATIVE_JSON_SCHEMA, ReportNarrative
from ecostream.models.results import AuditReport

_MONTH_RE = re.compile(r"\s*tháng\s*\d{1,2}/\d{4}\s*$", re.I)
_NUMBER_RE = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)*(?![\w])")


def build_input(report: AuditReport) -> dict:
    """Facts for the model: rounded, aggregated, no company names/addresses (PII)."""
    s = report.summary
    total = s.total_co2e_tonnes
    by_source: dict[tuple[str, str], float] = defaultdict(float)
    monthly = [0.0] * 12
    for calc in report.calculations:
        name = _MONTH_RE.sub("", calc.description).strip()
        by_source[(name, calc.scope.value)] += calc.co2e_tonnes
        match = re.search(r"tháng\s*(\d{1,2})/", calc.description)
        if match and 1 <= int(match.group(1)) <= 12:
            monthly[int(match.group(1)) - 1] += calc.co2e_tonnes
    top = sorted(by_source.items(), key=lambda kv: kv[1], reverse=True)[:3]
    pct = (lambda v: round(v / total * 100, 1) if total > 0 else 0.0)
    return {
        "reporting_year": s.reporting_period,
        "industry_sector": s.industry_sector or "Chưa xác nhận",
        "total_tco2e": round(total, 2),
        "scope_1_tco2e": round(s.scope_1_tonnes, 2),
        "scope_2_tco2e": round(s.scope_2_tonnes, 2),
        "scope_1_share_pct": pct(s.scope_1_tonnes),
        "scope_2_share_pct": pct(s.scope_2_tonnes),
        "top_sources": [{"source": name, "scope": scope, "tco2e": round(value, 2), "share_pct": pct(value)}
                        for (name, scope), value in top],
        "monthly_tco2e": [round(v, 2) for v in monthly],
        "uncalculated_source_count": len(s.uncalculated_sources),
    }


def _collect_numbers(value, out: set[float]) -> None:
    if isinstance(value, bool):
        return
    if isinstance(value, (int, float)):
        out.add(float(value))
    elif isinstance(value, str):
        for token in _NUMBER_RE.findall(value):
            out.update(_interpretations(token))
    elif isinstance(value, dict):
        for item in value.values():
            _collect_numbers(item, out)
    elif isinstance(value, list):
        for item in value:
            _collect_numbers(item, out)


def _interpretations(token: str) -> set[float]:
    """A Vietnamese/English number may use '.' or ',' for thousands or decimals."""
    results: set[float] = set()
    candidates = {token.replace(",", ""), token.replace(".", "").replace(",", "."), token.replace(",", ".")}
    for cand in candidates:
        if cand.count(".") > 1:
            continue
        try:
            results.add(float(cand))
        except ValueError:
            pass
    return results


def _allowed(facts: dict) -> set[float]:
    allowed: set[float] = set(float(n) for n in range(0, 13))  # months, "Scope 1/2", "top 3"
    _collect_numbers(facts, allowed)
    return allowed


def _number_ok(value: float, allowed: set[float]) -> bool:
    for ref in allowed:
        tolerance = max(0.051, abs(ref) * 0.005)  # rounding to 1 decimal / 0.5 %
        if abs(value - ref) <= tolerance:
            return True
    return False


def text_numbers_ok(text: str, allowed: set[float]) -> bool:
    for token in _NUMBER_RE.findall(text or ""):
        if not any(_number_ok(v, allowed) for v in _interpretations(token)):
            return False
    return True


def verify(narrative: ReportNarrative, facts: dict) -> tuple[ReportNarrative, int]:
    """Drop every sentence/item containing a number not present in ``facts``."""
    allowed = _allowed(facts)
    dropped = 0
    sentences = re.split(r"(?<=[.!?])\s+", narrative.executive_summary.strip())
    kept = [s for s in sentences if text_numbers_ok(s, allowed)]
    dropped += len(sentences) - len(kept)
    narrative.executive_summary = " ".join(kept).strip()
    hotspots = [h for h in narrative.hotspot_analysis if text_numbers_ok(h, allowed)]
    dropped += len(narrative.hotspot_analysis) - len(hotspots)
    narrative.hotspot_analysis = hotspots
    recs = []
    for rec in narrative.reduction_recommendations:
        if _NUMBER_RE.search(rec.expected_impact or ""):
            rec.expected_impact = ""  # impact must stay qualitative
            dropped += 1
        if text_numbers_ok(rec.action, allowed):
            recs.append(rec)
        else:
            dropped += 1
    narrative.reduction_recommendations = recs
    narrative.ai_disclaimer = AI_DISCLAIMER
    return narrative, dropped


def generate(report: AuditReport, quota: Optional[QuotaContext] = None, use_cache: bool = True) -> Optional[dict]:
    """Return a verified narrative dict, or None when AI is unavailable or output is unusable."""
    if not report.calculations:
        return None
    facts = build_input(report)
    prompt = "Kết quả kiểm kê đã tính (JSON):\n" + json.dumps(facts, ensure_ascii=False)
    for attempt in range(2):
        try:
            narrative, meta = get_provider().generate_json(
                task="narrative", system=load_prompt("report_narrator"), prompt=prompt,
                schema=NARRATIVE_JSON_SCHEMA, response_model=ReportNarrative, tier="report",
                quota=quota, use_cache=use_cache and attempt == 0,
            )
        except AIUnavailable:
            return None
        narrative, dropped = verify(narrative, facts)
        if narrative.executive_summary:
            out = narrative.model_dump()
            out["meta"] = meta.as_dict()
            out["dropped_sentences"] = dropped
            out["facts"] = facts
            return out
        prompt += "\n\nLưu ý: lần trước có con số không có trong đầu vào. Chỉ dùng đúng các số trong JSON."
    return None
