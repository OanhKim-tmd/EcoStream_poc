"""Pydantic schemas for the 4 AI features plus the JSON schemas sent to the model.

The model's output is always re-validated here; anything that does not fit is
rejected or downgraded to ``needs_review`` by the calling module.
"""
from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

Confidence = Literal["high", "medium", "low"]


def _coerce_confidence(value) -> str:
    text = str(value or "").strip().lower()
    return text if text in ("high", "medium", "low") else "low"


# ── Feature 1: invoice extraction ────────────────────────────────────────────
class InvoiceItem(BaseModel):
    raw_description: str = Field(max_length=500)
    quantity: Optional[float] = None
    unit: str = Field(default="", max_length=40)
    confidence: Confidence = "low"
    source_location: str = Field(default="", max_length=300)
    needs_review: bool = True

    _conf = field_validator("confidence", mode="before")(_coerce_confidence)


class InvoiceExtraction(BaseModel):
    document_type: Literal["fuel_invoice", "electricity_invoice", "lpg_invoice", "other"] = "other"
    billing_period: Optional[str] = Field(default=None, max_length=20)
    items: List[InvoiceItem] = Field(default_factory=list, max_length=60)

    @field_validator("document_type", mode="before")
    @classmethod
    def _doc_type(cls, value):
        text = str(value or "").strip().lower()
        return text if text in ("fuel_invoice", "electricity_invoice", "lpg_invoice") else "other"


INVOICE_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "document_type": {"type": "string", "enum": ["fuel_invoice", "electricity_invoice", "lpg_invoice", "other"]},
        "billing_period": {"type": "string", "nullable": True, "description": "YYYY-MM hoặc null"},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "raw_description": {"type": "string"},
                    "quantity": {"type": "number", "nullable": True},
                    "unit": {"type": "string"},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    "source_location": {"type": "string"},
                    "needs_review": {"type": "boolean"},
                },
                "required": ["raw_description", "quantity", "unit", "confidence", "source_location", "needs_review"],
            },
        },
    },
    "required": ["document_type", "billing_period", "items"],
}


# ── Feature 2: fuel / unit normalisation ─────────────────────────────────────
class FuelMapping(BaseModel):
    index: int
    matched_factor_id: str = Field(max_length=60)
    raw_quantity: Optional[float] = None
    raw_unit: str = Field(default="", max_length=40)
    target_unit: str = Field(default="", max_length=20)
    conversion_factor: Optional[float] = None
    conversion_source: str = Field(default="", max_length=300)
    confidence: Confidence = "low"

    _conf = field_validator("confidence", mode="before")(_coerce_confidence)


class FuelMappingResult(BaseModel):
    mappings: List[FuelMapping] = Field(default_factory=list, max_length=100)


def fuel_mapping_json_schema(factor_ids: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "mappings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "index": {"type": "integer"},
                        "matched_factor_id": {"type": "string", "enum": factor_ids + ["unknown"]},
                        "raw_quantity": {"type": "number", "nullable": True},
                        "raw_unit": {"type": "string"},
                        "target_unit": {"type": "string"},
                        "conversion_factor": {"type": "number", "nullable": True},
                        "conversion_source": {"type": "string"},
                        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    },
                    "required": ["index", "matched_factor_id", "raw_quantity", "raw_unit", "target_unit",
                                 "conversion_factor", "conversion_source", "confidence"],
                },
            }
        },
        "required": ["mappings"],
    }


# ── Feature 3: report narrative ──────────────────────────────────────────────
AI_DISCLAIMER = "Nội dung do AI soạn dựa trên số liệu đã kiểm kê, cần rà soát trước khi ban hành."


class Recommendation(BaseModel):
    action: str = Field(max_length=400)
    target_scope: str = Field(default="", max_length=40)
    difficulty: str = Field(default="", max_length=60)
    expected_impact: str = Field(default="", max_length=400)


class ReportNarrative(BaseModel):
    ai_disclaimer: str = AI_DISCLAIMER
    executive_summary: str = Field(default="", max_length=3000)
    hotspot_analysis: List[str] = Field(default_factory=list, max_length=6)
    reduction_recommendations: List[Recommendation] = Field(default_factory=list, max_length=8)


NARRATIVE_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "executive_summary": {"type": "string"},
        "hotspot_analysis": {"type": "array", "items": {"type": "string"}},
        "reduction_recommendations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "action": {"type": "string"},
                    "target_scope": {"type": "string"},
                    "difficulty": {"type": "string"},
                    "expected_impact": {"type": "string"},
                },
                "required": ["action", "target_scope", "difficulty", "expected_impact"],
            },
        },
    },
    "required": ["executive_summary", "hotspot_analysis", "reduction_recommendations"],
}


# ── Feature 4: data audit ────────────────────────────────────────────────────
class AuditIssue(BaseModel):
    id: str
    severity: Literal["high", "medium", "low"]
    period: Optional[str] = None
    factor_id: Optional[str] = None
    field: str
    rule_triggered: str
    observed_value: Optional[float] = None
    baseline_median: Optional[float] = None
    message: str
    suggestion: str


class AuditResult(BaseModel):
    audit_status: Literal["ok", "warning", "error"]
    issues: List[AuditIssue] = Field(default_factory=list)
    explained_by_ai: bool = False


class AuditExplanation(BaseModel):
    id: str
    message: str = Field(max_length=500)
    suggestion: str = Field(max_length=500)


class AuditExplanationResult(BaseModel):
    explanations: List[AuditExplanation] = Field(default_factory=list)


AUDIT_EXPLANATION_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "explanations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "message": {"type": "string"},
                    "suggestion": {"type": "string"},
                },
                "required": ["id", "message", "suggestion"],
            },
        }
    },
    "required": ["explanations"],
}
