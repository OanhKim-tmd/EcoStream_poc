"""Glue between the AI features and the survey workflow (runs/<run_id>/...).

State files (all under the run directory):
- intermediate/ai_extraction.json  raw AI output per document + call metadata (audit trail)
- intermediate/ai_review.json      cells proposed by AI and their approval status
- intermediate/ai_audit.json       last data-audit result
- intermediate/ai_narrative.json   last verified report narrative
"""
from __future__ import annotations

import json
import time
from dataclasses import asdict
from pathlib import Path
from typing import Optional

from openpyxl.utils import get_column_letter

from ecostream.ai.config import get_config
from ecostream.ai.provider import AIUnavailable
from ecostream.ai.rate_limit import QuotaContext
from ecostream.ingestion.survey_workbook import (
    FUEL_NAMES, FUEL_ROWS, SurveyData, SurveyGeneralInfo, SurveyItem, SurveyValidationError, read_survey,
)
from ecostream.orchestrator.state import BlackboardWorkspace

AI_REVIEW_FILE = "ai_review.json"
AI_EXTRACTION_FILE = "ai_extraction.json"
AI_AUDIT_FILE = "ai_audit.json"
AI_NARRATIVE_FILE = "ai_narrative.json"
AI_JOB_FILE = "ai_job.json"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def job_status_path(workspace: BlackboardWorkspace) -> str:
    return str(Path(workspace.intermediate_dir) / AI_JOB_FILE)


def load_review(workspace: BlackboardWorkspace) -> dict:
    data = workspace.load_intermediate_json(AI_REVIEW_FILE)
    return data if isinstance(data, dict) else {"cells": {}}


def save_review(workspace: BlackboardWorkspace, review: dict) -> None:
    workspace.save_intermediate_json(AI_REVIEW_FILE, review)


def pending_cells(workspace: BlackboardWorkspace) -> list[str]:
    return sorted(cell for cell, entry in load_review(workspace).get("cells", {}).items() if not entry.get("approved"))


def _cell_for(kind: str, mobile: bool, month: Optional[int]) -> Optional[tuple[str, str]]:
    if not month or not kind:
        return None
    if kind == "electricity":
        return "2.1", f"E{month + 2}"
    if mobile or kind not in FUEL_ROWS:
        return None  # mobile rows are assigned by the exporter
    return "1.1", f"{get_column_letter(month + 5)}{FUEL_ROWS[kind][0]}"


def _survey_item(line, month: int) -> SurveyItem:
    loc = f"{line.source_document} / {line.source_location or 'AI'} / AI đọc ({line.raw_description[:60]})"
    if line.kind == "electricity":
        return SurveyItem("electricity", month, line.normalized_quantity, "kWh", line.source_document, loc, "2.1",
                          f"E{month + 2}")
    if line.mobile:
        return SurveyItem(line.kind, month, line.normalized_quantity, line.normalized_unit, line.source_document, loc,
                          "1.2", "", False, "Phương tiện theo hóa đơn (AI đọc)")
    sheet, coord = _cell_for(line.kind, False, month)
    return SurveyItem(line.kind, month, line.normalized_quantity, line.normalized_unit, line.source_document, loc,
                      sheet, coord)


def run_ai_extraction(job, *, run_id: str, base_runs_dir: Optional[str], data: SurveyData,
                      documents: list[tuple[str, bytes]], year: int, facility: str, company: str,
                      general_info: SurveyGeneralInfo, quota: QuotaContext, masks: Optional[dict] = None) -> None:
    """Job body: read each scan/image, normalise, merge into the survey, record review cells."""
    from ecostream.ai.fuel_normalizer import NormalizedLine, clean_text, normalize_lines
    from ecostream.ai.invoice_extractor import count_masks, extract_invoice, validate_masks
    from ecostream.orchestrator.survey_pipeline import SURVEY_FILE, _meta, _workspace
    from ecostream.reporting.survey_template_exporter import export_survey

    workspace = _workspace(run_id, base_runs_dir)
    extraction_log, warnings, lines = [], [], []
    doc_status: dict[str, str] = {}
    for position, (name, payload) in enumerate(documents, 1):
        job.message = f"AI đang đọc chứng từ {position}/{len(documents)}: {name}"
        doc_masks = validate_masks((masks or {}).get(name))
        masked = count_masks(doc_masks)
        try:
            extraction, doc_warnings, month, meta = extract_invoice(name, payload, year, quota, doc_masks)
        except AIUnavailable as exc:
            warnings.append(f"{name}: AI không đọc được ({exc}); cần nhập tay")
            doc_status[name] = "AI không đọc được — cần nhập tay"
            extraction_log.append({"filename": name, "error": str(exc)[:300], "masked_regions": masked, "at": _now()})
            job.done = position
            continue
        warnings.extend(f"{name}: {w}; các dòng của chứng từ này cần rà soát" for w in doc_warnings)
        extraction_log.append({"filename": name, "result": extraction.model_dump(), "meta": meta.as_dict(),
                               "month": month, "masked_regions": masked, "at": _now()})
        for item in extraction.items:
            lines.append(NormalizedLine(
                index=len(lines), raw_description=clean_text(item.raw_description), raw_quantity=item.quantity,
                raw_unit=clean_text(item.unit, 40), source_document=name,
                source_location=clean_text(item.source_location, 120), month=month,
                extraction_confidence=item.confidence,
            ))
        privacy = f", đã che {masked} vùng trước khi gửi" if masked else ", không che vùng nào"
        doc_status[name] = f"AI đã đọc {len(extraction.items)} dòng{privacy} — cần duyệt"
        job.done = position

    job.message = "Đang chuẩn hóa nhiên liệu và đơn vị"
    lines, norm_warnings = normalize_lines(lines, quota)
    warnings.extend(norm_warnings)

    metadata = _meta(workspace)
    reviewed_meanwhile = bool(metadata.get("reviewed"))
    ai_items: list[tuple[SurveyItem, object]] = []
    blanks = []
    for line in lines:
        fillable = (line.normalized_quantity is not None and line.month and line.factor_id != "unknown"
                    and (line.kind in FUEL_ROWS or line.kind == "electricity"))
        if fillable and not reviewed_meanwhile:
            ai_items.append((_survey_item(line, line.month), line))
        else:
            blanks.append(line)

    survey_path = Path(workspace.deliverables_dir) / SURVEY_FILE
    if ai_items:
        merged = SurveyData(items=list(data.items) + [item for item, _ in ai_items], warnings=[],
                            extra_cells=data.extra_cells, general_info=data.general_info)
        warnings.extend(export_survey(merged, str(survey_path), facility, company, general_info=general_info))

    base_cells = {(i.sheet, i.coordinate) for i in data.items if i.coordinate}
    review = load_review(workspace)
    cells = review.setdefault("cells", {})

    def entry(line, status, value=None):
        return {
            "status": status, "value": value, "unit": line.normalized_unit or line.raw_unit,
            "raw_description": line.raw_description, "raw_quantity": line.raw_quantity, "raw_unit": line.raw_unit,
            "factor_id": line.factor_id, "kind": line.kind, "fuel_name": FUEL_NAMES.get(line.kind, "Điện mua lưới" if line.kind == "electricity" else ""),
            "period": f"{year}-{line.month:02d}" if line.month else None,
            "source_document": line.source_document, "source_location": line.source_location,
            "confidence": line.confidence, "extraction_confidence": line.extraction_confidence,
            "conversion_note": line.conversion_note, "method": line.method, "notes": line.notes,
            "approved": False, "approved_by": None, "approved_at": None,
        }

    for item, line in ai_items:
        key = f"{item.sheet}!{item.coordinate}"
        record = entry(line, "ai_review" if line.needs_review else "ai", line.normalized_quantity)
        if (item.sheet, item.coordinate) in base_cells:
            record["notes"] = list(record["notes"]) + ["đã cộng với số liệu đọc bằng Python ở cùng ô"]
            record["status"] = "ai_review"
        if key in cells:  # several AI lines in one cell: keep all sources, cell holds the sum
            previous = cells[key]
            record["value"] = (previous.get("value") or 0) + (record["value"] or 0)
            record["status"] = "ai_review"
            record["raw_description"] = f"{previous['raw_description']} + {record['raw_description']}"[:300]
            record["notes"] = list(previous.get("notes", [])) + ["cộng nhiều dòng chứng từ vào cùng ô"] + record["notes"]
        cells[key] = record
    for n, line in enumerate(blanks, 1):
        target = _cell_for(line.kind, line.mobile, line.month)
        key = f"{target[0]}!{target[1]}" if target and target[0] + "!" + target[1] not in cells else f"review!{line.source_document}#{line.index}"
        record = entry(line, "review_blank", line.normalized_quantity)
        if reviewed_meanwhile and line.normalized_quantity is not None:
            record["notes"] = list(record["notes"]) + ["biểu đã được sửa trước khi AI xong; hãy nhập tay giá trị đề xuất"]
        cells[key] = record
    review["updated_at"] = _now()
    save_review(workspace, review)

    previous_log = workspace.load_intermediate_json(AI_EXTRACTION_FILE) or []
    workspace.save_intermediate_json(AI_EXTRACTION_FILE, previous_log + extraction_log)

    metadata = _meta(workspace)
    for entry_meta in metadata.get("files", []):
        if entry_meta["filename"] in doc_status:
            entry_meta["status"] = doc_status[entry_meta["filename"]]
            entry_meta["records"] = sum(1 for _, line in ai_items if line.source_document == entry_meta["filename"])
    metadata["warnings"] = list(dict.fromkeys(list(metadata.get("warnings", [])) + warnings))
    (Path(workspace.run_dir) / "survey_metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    if ai_items:
        extracted = workspace.load_intermediate_json("survey_extracted.json") or []
        workspace.save_intermediate_json("survey_extracted.json", extracted + [item.__dict__ for item, _ in ai_items])
    filled, pending = len(ai_items), len(blanks)
    job.message = f"AI đã điền {filled} ô, {pending} dòng cần nhập tay. Hãy duyệt các ô tô màu."


def approve(workspace: BlackboardWorkspace, cells: Optional[list[str]], approved_by: str) -> dict:
    review = load_review(workspace)
    targets = set(cells or review.get("cells", {}).keys())
    for key, record in review.get("cells", {}).items():
        if key in targets and not record.get("approved"):
            record.update({"approved": True, "approved_by": approved_by, "approved_at": _now()})
    save_review(workspace, review)
    return review


def sync_after_save(workspace: BlackboardWorkspace, book) -> None:
    """A user who edits an AI cell has reviewed it: mark approved (by edit)."""
    review = load_review(workspace)
    changed = False
    for key, record in review.get("cells", {}).items():
        if record.get("approved") or key.startswith("review!"):
            continue
        sheet, _, coord = key.partition("!")
        if sheet not in book.sheetnames:
            continue
        value = book[sheet][coord].value
        try:
            current = None if value in (None, "") else float(value)
        except (TypeError, ValueError):
            current = None
        proposed = record.get("value")
        if current is not None and (proposed is None or abs(current - float(proposed)) > 1e-9):
            record.update({"approved": True, "approved_by": "user_edit", "approved_at": _now(), "edited_value": current})
            changed = True
    if changed:
        save_review(workspace, review)


def run_audit(run_id: str, base_runs_dir: Optional[str], use_ai: bool, quota: Optional[QuotaContext]) -> dict:
    from ecostream.ai.data_auditor import audit
    from ecostream.orchestrator.survey_pipeline import SURVEY_FILE, _meta, _workspace

    workspace = _workspace(run_id, base_runs_dir)
    metadata = _meta(workspace)
    try:
        items = read_survey(str(Path(workspace.deliverables_dir) / SURVEY_FILE), source_name=SURVEY_FILE).items
    except SurveyValidationError:
        items = []
    cfg = get_config()
    result = audit(items, int(metadata["year"]), load_review(workspace).get("cells", {}),
                   use_ai=use_ai and ai_enabled_for_run(metadata) and cfg.available, quota=quota)
    out = result.model_dump()
    out["checked_at"] = _now()
    workspace.save_intermediate_json(AI_AUDIT_FILE, out)
    return out


def ai_enabled_for_run(metadata: dict) -> bool:
    return bool((metadata.get("ai") or {}).get("enabled"))


def narrative_unavailable_reason(metadata: dict) -> Optional[str]:
    """Plain-language reason shown when the AI narrative is missing (None when AI is not used)."""
    if not ai_enabled_for_run(metadata):
        return None
    cfg = get_config()
    if not cfg.enabled:
        return "AI đang tắt trên máy chủ (AI_ENABLED=false)."
    if not cfg.has_network_provider:
        return ("Máy chủ chưa có khóa API (GEMINI_API_KEY hoặc GROQ_API_KEY). Chế độ demo chỉ có kết quả đọc ảnh mẫu "
                "lưu sẵn; phần nhận xét cần gọi AI thật vì phụ thuộc số liệu của từng lượt.")
    return ("AI không trả được nhận xét hợp lệ (hết lượt, lỗi mạng, hoặc nội dung chứa con số không khớp bảng tổng hợp "
            "nên đã bị loại). Có thể bấm \"Soạn lại nhận xét AI\".")


def narrative_for(report, metadata: dict, quota: Optional[QuotaContext], use_cache: bool = True) -> Optional[dict]:
    if not ai_enabled_for_run(metadata) or not get_config().available:
        return None
    from ecostream.ai.report_narrator import generate
    return generate(report, quota, use_cache=use_cache)


def regenerate_narrative(run_id: str, base_runs_dir: Optional[str], quota: Optional[QuotaContext]) -> Optional[dict]:
    from ecostream.models.results import AuditReport
    from ecostream.orchestrator.survey_pipeline import REPORT_FILE, _meta, _workspace
    from ecostream.reporting.report_template_exporter import export_report

    workspace = _workspace(run_id, base_runs_dir)
    metadata = _meta(workspace)
    summary_path = Path(workspace.deliverables_dir) / "final_inventory_summary.json"
    if not summary_path.is_file():
        raise SurveyValidationError("Chưa tính phát thải; hãy bấm Tính phát thải trước")
    if not ai_enabled_for_run(metadata):
        raise SurveyValidationError("Phiên này không bật AI")
    report = AuditReport.model_validate_json(summary_path.read_text(encoding="utf-8"))
    narrative = narrative_for(report, metadata, quota, use_cache=False)
    if narrative is None:
        raise AIUnavailable((narrative_unavailable_reason(metadata) or "AI chưa soạn được nhận xét") + " Báo cáo giữ nguyên.")
    warnings = workspace.load_intermediate_json("survey_warnings.json") or []
    target = Path(workspace.deliverables_dir) / REPORT_FILE
    tmp = target.with_suffix(".tmp.docx")
    export_report(report, str(tmp), metadata["files"], warnings, general_info=metadata.get("general_info"),
                  narrative=narrative)
    tmp.replace(target)
    workspace.save_intermediate_json(AI_NARRATIVE_FILE, narrative)
    return narrative


def retry_ai(run_id: str, base_runs_dir: Optional[str], org_id: str, quota: QuotaContext) -> dict:
    """Rebuild the survey from stored originals and re-run the AI job (cached files cost nothing)."""
    import tempfile

    from ecostream.ai.jobs import job_manager
    from ecostream.ingestion.survey_workbook import extract_documents
    from ecostream.orchestrator.survey_pipeline import SURVEY_FILE, _meta, _workspace
    from ecostream.reporting.survey_template_exporter import export_survey

    workspace = _workspace(run_id, base_runs_dir)
    metadata = _meta(workspace)
    ai_meta = metadata.get("ai") or {}
    if not ai_meta.get("enabled") or not ai_meta.get("documents"):
        raise SurveyValidationError("Phiên này không có chứng từ do AI đọc")
    if metadata.get("reviewed"):
        raise SurveyValidationError("Biểu khảo sát đã được sửa; không chạy lại AI để tránh ghi đè. Hãy nhập tay hoặc tạo phiên mới")
    stored = workspace.load_intermediate_json(AI_JOB_FILE) or {}
    live = job_manager.get(stored.get("job_id", ""), job_status_path(workspace)) if stored else None
    if live is not None and live.status in ("queued", "running"):
        raise SurveyValidationError("AI đang xử lý phiên này")
    ai_names = set(ai_meta["documents"])
    ai_documents = []
    with tempfile.TemporaryDirectory(prefix="ai_retry_") as tmp:
        paths = []
        for entry in metadata["files"]:
            name = entry["filename"]
            content = workspace.read_raw_input(name)
            if name in ai_names:
                ai_documents.append((name, content))
                entry["status"], entry["records"] = "đang chờ AI đọc", 0
            elif Path(name).suffix.lower() not in (".png", ".jpg", ".jpeg", ".heic", ".heif"):
                target = Path(tmp) / name
                target.write_bytes(content)
                paths.append(str(target))
        data = extract_documents(paths, int(metadata["year"])) if paths else SurveyData()
        info = SurveyGeneralInfo.from_dict(metadata.get("general_info"))
        survey_path = Path(workspace.deliverables_dir) / SURVEY_FILE
        metadata["warnings"] = export_survey(data, str(survey_path), metadata["facility"], metadata["company"], general_info=info)
    (Path(workspace.run_dir) / "survey_metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    workspace.save_intermediate_json("survey_extracted.json", [item.__dict__ for item in data.items])
    save_review(workspace, {"cells": {}})
    from functools import partial
    body = partial(run_ai_extraction, run_id=run_id, base_runs_dir=base_runs_dir, data=data, documents=ai_documents,
                   year=int(metadata["year"]), facility=metadata["facility"], company=metadata["company"],
                   general_info=info, quota=quota, masks=ai_meta.get("masks") or {})
    job = job_manager.submit(run_id, org_id, len(ai_documents), body, status_path=job_status_path(workspace))
    return job.public()


__all__ = ["run_ai_extraction", "approve", "sync_after_save", "run_audit", "pending_cells", "regenerate_narrative",
           "narrative_for", "load_review", "job_status_path", "retry_ai"]
