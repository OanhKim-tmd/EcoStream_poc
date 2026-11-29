"""Feature 2: map raw invoice lines to factor_ids in ecostream/factors/database.py.

Order of work:
1. Python first (classify_fuel + fixed unit table). Lines it handles never reach the LLM.
2. Remaining lines go to the model, which may only pick an allowed factor_id or "unknown"
   and may only quote a per-unit conversion printed on the line (e.g. "bình 12kg").
3. Python validates the answer and does every multiplication itself.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Optional

from ecostream.ai.config import load_prompt
from ecostream.ai.provider import AIUnavailable, get_provider
from ecostream.ai.rate_limit import QuotaContext
from ecostream.ai.schemas import FuelMappingResult, fuel_mapping_json_schema
from ecostream.factors.database import get_factor_database
from ecostream.ingestion.survey_workbook import FUEL_ROWS, SurveyValidationError, classify_fuel, normalize_quantity

# factor_id → (survey kind, mobile?)  Only Scope 1/2 factors the survey workflow can calculate.
FACTOR_TO_KIND: dict[str, tuple[str, bool]] = {
    "EF-SCOPE1-COAL": ("mixed_coal", False),
    "EF-SCOPE1-COAL-SUBBITUMINOUS": ("subbituminous", False),
    "EF-SCOPE1-COAL-ANTHRACITE": ("anthracite", False),
    "EF-SCOPE1-DIESEL": ("diesel", False),
    "EF-SCOPE1-FO": ("fo", False),
    "EF-SCOPE1-PETROL": ("petrol", False),
    "EF-SCOPE1-NATURAL-GAS": ("naturalgas", False),
    "EF-SCOPE1-LPG": ("lpg", False),
    "EF-SCOPE1-DIESEL-MOBILE": ("diesel", True),
    "EF-SCOPE1-PETROL-MOBILE": ("petrol", True),
    "EF-SCOPE2-VN-GRID": ("electricity", False),
}
KIND_TO_FACTOR = {"mixed_coal": "EF-SCOPE1-COAL", "bituminous": "EF-SCOPE1-COAL",
                  "subbituminous": "EF-SCOPE1-COAL-SUBBITUMINOUS", "anthracite": "EF-SCOPE1-COAL-ANTHRACITE",
                  "diesel": "EF-SCOPE1-DIESEL", "fo": "EF-SCOPE1-FO", "petrol": "EF-SCOPE1-PETROL",
                  "naturalgas": "EF-SCOPE1-NATURAL-GAS", "lpg": "EF-SCOPE1-LPG", "electricity": "EF-SCOPE2-VN-GRID"}
MOBILE_FACTOR = {"diesel": "EF-SCOPE1-DIESEL-MOBILE", "petrol": "EF-SCOPE1-PETROL-MOBILE"}
MOBILE_HINTS = ("xe ", "đội xe", "ô tô", "xe tải", "phương tiện", "vận tải")

# Fixed, physics-only conversions (Python, never the model): unit → (target unit, factor)
STANDARD_CONVERSIONS = {
    ("electricity", "mwh"): ("kWh", 1000.0),
    ("liter", "m3"): ("lít", 1000.0),
    ("liter", "m³"): ("lít", 1000.0),
}


def allowed_factor_ids() -> list[str]:
    db = get_factor_database()
    return [fid for fid in FACTOR_TO_KIND if db.get(fid) is not None]


def factor_catalog() -> str:
    db = get_factor_database()
    lines = []
    for fid in allowed_factor_ids():
        factor = db.get(fid)
        lines.append(f"- {fid} — {factor.name} — {'kWh' if fid == 'EF-SCOPE2-VN-GRID' else factor.unit}")
    return "\n".join(lines)


@dataclass
class NormalizedLine:
    index: int
    raw_description: str
    raw_quantity: Optional[float]
    raw_unit: str
    source_document: str
    source_location: str
    month: Optional[int]
    extraction_confidence: str
    factor_id: str = "unknown"
    kind: str = ""
    mobile: bool = False
    normalized_quantity: Optional[float] = None
    normalized_unit: str = ""
    conversion_note: str = ""
    confidence: str = "low"
    needs_review: bool = True
    method: str = "python"
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def _is_mobile(text: str) -> bool:
    low = text.casefold()
    return any(hint in low for hint in MOBILE_HINTS) and "xe nâng" not in low


def _standard_unit_quantity(kind: str, quantity: float, unit: str, location: str) -> tuple[float, str, str]:
    """Apply fixed conversions then the survey's own unit validation. Returns (qty, unit, note)."""
    unit_key = unit.strip().casefold().replace("³", "3")
    std = "electricity" if kind == "electricity" else FUEL_ROWS[kind][2]
    note = ""
    conv = STANDARD_CONVERSIONS.get((std, unit_key))
    if conv:
        target, factor = conv
        note = f"{quantity:g} {unit} × {factor:g} = {quantity * factor:g} {target} (Python quy đổi)"
        quantity, unit = quantity * factor, target
    qty, norm_unit = normalize_quantity(kind, quantity, unit, location)
    if not note and qty != quantity:
        note = f"{quantity:g} {unit} → {qty:g} {norm_unit} (Python quy đổi)"
    return qty, norm_unit, note


def _python_pass(line: NormalizedLine) -> bool:
    text = line.raw_description
    low = text.casefold()
    unit_low = line.raw_unit.strip().casefold()
    kind = classify_fuel(text)
    if kind is None and (unit_low in ("kwh", "mwh", "kw.h") or "điện" in low):
        kind = "electricity"
    if kind is None or kind not in KIND_TO_FACTOR:
        return False
    mobile = kind in MOBILE_FACTOR and _is_mobile(text)
    line.kind, line.mobile = kind, mobile
    line.factor_id = MOBILE_FACTOR[kind] if mobile else KIND_TO_FACTOR[kind]
    if line.raw_quantity is None:
        line.notes.append("chưa đọc được số lượng")
        return True
    try:
        qty, unit, note = _standard_unit_quantity(kind, line.raw_quantity, line.raw_unit, line.source_location)
    except SurveyValidationError:
        # Known fuel, non-standard unit (e.g. "bình"): let the model quote the conversion.
        line.factor_id, line.kind, line.mobile = "unknown", "", False
        return False
    line.normalized_quantity, line.normalized_unit, line.conversion_note = qty, unit, note
    line.confidence = line.extraction_confidence
    line.method = "python"
    return True


def _apply_mapping(line: NormalizedLine, mapping, allowed: set[str]) -> None:
    fid = mapping.matched_factor_id if mapping.matched_factor_id in allowed else "unknown"
    line.method, line.confidence = "ai", mapping.confidence
    if fid == "unknown":
        line.factor_id = "unknown"
        line.notes.append("AI không xác định được loại nhiên liệu")
        return
    kind, mobile = FACTOR_TO_KIND[fid]
    line.factor_id, line.kind, line.mobile = fid, kind, mobile
    if line.raw_quantity is None:
        return
    quantity, unit = line.raw_quantity, line.raw_unit
    note_parts = []
    factor = mapping.conversion_factor
    if factor is not None:
        if not (0 < factor < 1e6) or not mapping.conversion_source.strip():
            line.notes.append("quy đổi AI đề xuất không có căn cứ trên chứng từ; cần nhập tay")
            return
        target = mapping.target_unit or ("kWh" if kind == "electricity" else FUEL_ROWS[kind][2])
        converted = quantity * factor  # Python multiplies, the model only quoted the factor
        note_parts.append(f"{quantity:g} {unit} × {factor:g} {target}/{unit} = {converted:g} {target} "
                          f"(căn cứ: {mapping.conversion_source.strip()[:120]}; Python tính)")
        quantity, unit = converted, target
    try:
        qty, norm_unit, note = _standard_unit_quantity(kind, quantity, unit, line.source_location)
    except SurveyValidationError as exc:
        line.notes.append(str(exc))
        return
    if note:
        note_parts.append(note)
    line.normalized_quantity, line.normalized_unit = qty, norm_unit
    line.conversion_note = "; ".join(note_parts)


def normalize_lines(lines: list[NormalizedLine], quota: Optional[QuotaContext] = None) -> tuple[list[NormalizedLine], list[str]]:
    warnings: list[str] = []
    pending = [line for line in lines if not _python_pass(line)]
    if pending:
        allowed = allowed_factor_ids()
        payload = [{"index": line.index, "raw_description": line.raw_description,
                    "quantity": line.raw_quantity, "unit": line.raw_unit} for line in pending]
        try:
            result, _meta = get_provider().generate_json(
                task="normalize", system=load_prompt("fuel_normalizer").replace("{factor_catalog}", factor_catalog()),
                prompt="Các dòng hàng hóa cần phân loại (JSON):\n" + json.dumps(payload, ensure_ascii=False),
                schema=fuel_mapping_json_schema(allowed), response_model=FuelMappingResult, tier="fast", quota=quota,
            )
            by_index = {m.index: m for m in result.mappings}
            for line in pending:
                mapping = by_index.get(line.index)
                if mapping is None:
                    line.notes.append("AI không trả kết quả cho dòng này")
                    continue
                _apply_mapping(line, mapping, set(allowed))
        except AIUnavailable as exc:
            warnings.append(f"Chuẩn hóa AI không chạy được ({exc}); các dòng chưa nhận dạng cần nhập tay")
            for line in pending:
                line.notes.append("chưa nhận dạng được loại nhiên liệu/đơn vị")
    for line in lines:
        line.needs_review = bool(
            line.factor_id == "unknown" or line.normalized_quantity is None or line.month is None
            or line.confidence != "high" or line.extraction_confidence != "high"
            or (line.conversion_note and line.method == "ai")
        )
    return lines, warnings


_SPACES = re.compile(r"\s+")


def clean_text(value: str, limit: int = 200) -> str:
    return _SPACES.sub(" ", str(value or "")).strip()[:limit]
