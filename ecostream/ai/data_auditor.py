"""Feature 4: deterministic data checks (always run) + optional AI wording of the warnings."""
from __future__ import annotations

import json
import statistics
from collections import defaultdict
from typing import Iterable, Optional

from ecostream.ai.config import load_prompt
from ecostream.ai.provider import AIUnavailable, get_provider
from ecostream.ai.rate_limit import QuotaContext
from ecostream.ai.schemas import AUDIT_EXPLANATION_JSON_SCHEMA, AuditExplanationResult, AuditIssue, AuditResult
from ecostream.ingestion.survey_workbook import FUEL_NAMES, FUEL_ROWS, SurveyItem

SPIKE_RATIO = 2.0
SPIKE_HIGH_RATIO = 2.5
DROP_RATIO = 0.3
MAGNITUDE_LOW, MAGNITUDE_HIGH = 300.0, 3000.0  # ~1000× (kWh↔MWh, lít↔m³, decimal comma)

_UNIT_LABEL = {"liter": "lít", "kg": "kg", "m3": "m³", "kWh": "kWh"}


def _factor_id(item: SurveyItem) -> Optional[str]:
    from ecostream.orchestrator.survey_pipeline import FACTOR_IDS, MOBILE_FACTOR_IDS
    if item.sheet == "1.2" and item.kind in MOBILE_FACTOR_IDS:
        return MOBILE_FACTOR_IDS[item.kind]
    return FACTOR_IDS.get(item.kind)


def _series_key(item: SurveyItem) -> tuple:
    if item.sheet == "1.2":
        row = "".join(ch for ch in item.coordinate if ch.isdigit())
        return ("1.2", item.kind, row)
    return (item.sheet, item.kind, "")


def _label(key: tuple, unit: str) -> str:
    sheet, kind, row = key
    name = "Điện mua lưới" if kind == "electricity" else FUEL_NAMES.get(kind, kind)
    where = {"1.1": "đốt cố định", "1.2": f"di động, dòng {row}" if row else "di động", "2.1": "sheet 2.1"}.get(sheet, sheet)
    return f"{name} ({where}, {_UNIT_LABEL.get(unit, unit)})"


def _period(year: int, month: int) -> str:
    return f"{year}-{month:02d}"


def run_rules(items: Iterable[SurveyItem], year: int, ai_cells: Optional[dict] = None) -> list[AuditIssue]:
    """Pure Python rules. Values in the issue are filled here and never changed by AI."""
    series: dict[tuple, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    units: dict[tuple, set] = defaultdict(set)
    factors: dict[tuple, Optional[str]] = {}
    for item in items:
        key = _series_key(item)
        series[key][item.month] += item.quantity
        units[key].add(item.unit)
        factors[key] = _factor_id(item)

    issues: list[AuditIssue] = []

    def add(severity, rule, key, unit, message, suggestion, month=None, observed=None, baseline=None):
        issues.append(AuditIssue(
            id=f"A{len(issues) + 1:03d}", severity=severity, rule_triggered=rule,
            period=_period(year, month) if month else None, factor_id=factors.get(key),
            field=_label(key, unit), observed_value=observed, baseline_median=baseline,
            message=message, suggestion=suggestion,
        ))

    for key in sorted(series, key=lambda k: (k[0], k[1], k[2])):
        months = series[key]
        unit = sorted(units[key])[0]
        label = _label(key, unit)
        if len(units[key]) > 1:
            add("high", "unit_mismatch", key, unit,
                f"{label}: các tháng dùng đơn vị khác nhau ({', '.join(sorted(units[key]))}).",
                "Thống nhất một đơn vị cho cả năm trước khi tính.")
        present = sorted(m for m, v in months.items() if v > 0)
        zeros = sorted(m for m, v in months.items() if v == 0)
        if present:
            first, last = present[0], present[-1]
            for m in zeros:
                if first < m < last:
                    add("high", "negative_or_zero", key, unit,
                        f"{label}: tháng {m:02d}/{year} bằng 0 trong khi các tháng xung quanh có tiêu thụ.",
                        "Kiểm tra lại hóa đơn tháng này hoặc ghi chú lý do ngừng hoạt động.", month=m, observed=0.0)
            missing = [m for m in range(1, 13) if m not in months]
            if missing and len(present) >= 2:
                add("high" if key[1] == "electricity" else "medium", "missing_period", key, unit,
                    f"{label}: có số liệu {len(present)}/12 tháng, thiếu tháng {', '.join(str(m) for m in missing)}.",
                    "Bổ sung chứng từ các tháng còn thiếu hoặc xác nhận cơ sở không sử dụng trong các tháng đó.")
        if len(present) >= 3:
            for m in present:
                others = [months[o] for o in present if o != m]
                median = statistics.median(others)
                if median <= 0:
                    continue
                ratio = months[m] / median
                observed, baseline = round(months[m], 4), round(median, 4)
                if MAGNITUDE_LOW <= ratio <= MAGNITUDE_HIGH or (1 / MAGNITUDE_HIGH) <= ratio <= (1 / MAGNITUDE_LOW):
                    add("high", "magnitude_1000x", key, unit,
                        f"{label}: tháng {m:02d}/{year} lệch khoảng 1000 lần so với trung vị các tháng khác.",
                        "Nghi nhầm đơn vị (kWh/MWh, lít/m³) hoặc dấu thập phân; đối chiếu lại hóa đơn gốc.",
                        month=m, observed=observed, baseline=baseline)
                elif ratio > SPIKE_RATIO:
                    add("high" if ratio >= SPIKE_HIGH_RATIO else "medium", "outlier_spike", key, unit,
                        f"{label}: tháng {m:02d}/{year} cao gấp {ratio:.1f} lần trung vị các tháng khác.",
                        "Đối chiếu lại hóa đơn tháng này, kiểm tra nhập thừa chữ số 0 hoặc gộp hai hóa đơn.",
                        month=m, observed=observed, baseline=baseline)
                elif ratio < DROP_RATIO:
                    add("medium", "outlier_drop", key, unit,
                        f"{label}: tháng {m:02d}/{year} chỉ bằng {ratio:.2f} lần trung vị các tháng khác.",
                        "Kiểm tra có thiếu hóa đơn trong tháng hoặc nhập thiếu chữ số không.",
                        month=m, observed=observed, baseline=baseline)

    for cell, entry in sorted((ai_cells or {}).items()):
        if entry.get("approved"):
            continue
        if entry.get("factor_id") == "unknown" or entry.get("status") == "review_blank":
            issues.append(AuditIssue(
                id=f"A{len(issues) + 1:03d}", severity="high", rule_triggered="unmapped_factor",
                period=entry.get("period"), factor_id=entry.get("factor_id"),
                field=f"{entry.get('raw_description', '')[:80]} ({cell})",
                message=f"Dòng chứng từ \"{entry.get('raw_description', '')[:80]}\" chưa xác định được loại nhiên liệu hoặc số lượng.",
                suggestion="Mở chứng từ gốc, nhập tay số liệu vào đúng dòng rồi bấm Duyệt.",
            ))
    return issues


def _status(issues: list[AuditIssue]) -> str:
    if any(issue.severity == "high" for issue in issues):
        return "error"
    return "warning" if issues else "ok"


def explain_with_ai(issues: list[AuditIssue], quota: Optional[QuotaContext] = None) -> bool:
    """Rewrite message/suggestion in place. Keeps Python wording on any mismatch."""
    if not issues:
        return False
    payload = [{"id": i.id, "severity": i.severity, "period": i.period, "field": i.field, "rule": i.rule_triggered,
                "observed_value": i.observed_value, "baseline_median": i.baseline_median, "message": i.message}
               for i in issues[:40]]
    try:
        result, _ = get_provider().generate_json(
            task="audit", system=load_prompt("data_auditor"),
            prompt="Danh sách cảnh báo (JSON):\n" + json.dumps(payload, ensure_ascii=False),
            schema=AUDIT_EXPLANATION_JSON_SCHEMA, response_model=AuditExplanationResult, tier="fast", quota=quota,
        )
    except AIUnavailable:
        return False
    by_id = {e.id: e for e in result.explanations}
    expected = {p["id"] for p in payload}
    if set(by_id) != expected:
        return False  # AI added or dropped issues → ignore its wording entirely
    for issue in issues[:40]:
        explanation = by_id[issue.id]
        if explanation.message.strip():
            issue.message = explanation.message.strip()
        if explanation.suggestion.strip():
            issue.suggestion = explanation.suggestion.strip()
    return True


def audit(items: Iterable[SurveyItem], year: int, ai_cells: Optional[dict] = None, use_ai: bool = False,
          quota: Optional[QuotaContext] = None) -> AuditResult:
    issues = run_rules(items, year, ai_cells)
    explained = explain_with_ai(issues, quota) if use_ai else False
    return AuditResult(audit_status=_status(issues), issues=issues, explained_by_ai=explained)


__all__ = ["audit", "run_rules", "FUEL_ROWS"]
