"""Feature 5: Guided AI Scoping Wizard (Onboarding trước khi thu thập & tính toán)."""
from __future__ import annotations

import json
from typing import Optional

from ecostream.ai.config import load_prompt
from ecostream.ai.fuel_normalizer import allowed_factor_ids, factor_catalog
from ecostream.ai.provider import AIUnavailable, CallMeta, get_provider
from ecostream.ai.rate_limit import QuotaContext
from ecostream.ai.schemas import (
    ChecklistItem,
    DepartmentChecklist,
    DetectedSource,
    ExcelTemplateConfig,
    ScopingAnswers,
    ScopingWizardResult,
    scoping_wizard_json_schema,
)

ALL_SURVEY_SHEETS = (
    "Thông tin chung", "1.1", "1.2", "1.3", "1.4", "2.1", "2.2",
    "Biện pháp giảm thiểu", "Cung cap thong tin khai khoang",
)


def _rule_based_fallback(answers: ScopingAnswers) -> ScopingWizardResult:
    """Fallback 100% bằng Python khi AI tắt, lỗi mạng hoặc hết quota."""
    sources: list[DetectedSource] = [
        DetectedSource(
            source_id="src_electricity_grid",
            scope="Scope 2",
            category="purchased_electricity",
            label_vi="Điện lưới mua từ EVN",
            priority="high",
            suggested_factor_id="EF-SCOPE2-VN-GRID",
            expected_unit="kWh",
            survey_sheet="2.1",
            requires_user_confirmation=False,
        )
    ]
    enabled = {"Thông tin chung", "2.1", "Biện pháp giảm thiểu"}
    accounting_items = [
        ChecklistItem(
            source_id="src_electricity_grid",
            document_name="Hóa đơn tiền điện EVN 24 tháng (01/2025 - 12/2026)",
            if_missing_guide="Tải lại hóa đơn điện tử trên cổng CSKH của EVN theo mã khách hàng.",
        )
    ]
    eng_items: list[ChecklistItem] = []

    if answers.has_stationary_combustion:
        enabled.add("1.1")
        sources.append(DetectedSource(
            source_id="src_stationary_fuel",
            scope="Scope 1",
            category="stationary_combustion",
            label_vi="Nhiên liệu đốt cố định (lò hơi / máy phát điện)",
            priority="high",
            suggested_factor_id="EF-SCOPE1-DIESEL",
            expected_unit="lít",
            survey_sheet="1.1",
            requires_user_confirmation=True,
        ))
        accounting_items.append(ChecklistItem(
            source_id="src_stationary_fuel",
            document_name="Hóa đơn VAT mua nhiên liệu (dầu DO/FO, than, gas LPG, sinh khối)",
            if_missing_guide="Tổng hợp từ sổ cái chi phí nhiên liệu 2025-2026 và đối chiếu nhà cung cấp.",
        ))

    if answers.has_mobile_combustion:
        enabled.add("1.2")
        sources.append(DetectedSource(
            source_id="src_mobile_fuel",
            scope="Scope 1",
            category="mobile_combustion",
            label_vi="Nhiên liệu đội xe nội bộ / xe nâng",
            priority="medium",
            suggested_factor_id="EF-SCOPE1-DIESEL-MOBILE",
            expected_unit="lít",
            survey_sheet="1.2",
            requires_user_confirmation=True,
        ))
        eng_items.append(ChecklistItem(
            source_id="src_mobile_fuel",
            document_name="Phiếu xuất dầu/xăng hoặc bảng kê đổ nhiên liệu đội xe 2025-2026",
            if_missing_guide="Ước tính từ số km hoặc giờ chạy nhân định mức tiêu hao nhiên liệu.",
        ))

    if answers.has_purchased_steam:
        enabled.add("2.2")
        sources.append(DetectedSource(
            source_id="src_purchased_steam",
            scope="Scope 2",
            category="purchased_steam",
            label_vi="Hơi bão hòa mua từ bên ngoài (KCN)",
            priority="high",
            suggested_factor_id="custom_pending",
            expected_unit="tấn hơi",
            survey_sheet="2.2",
            requires_user_confirmation=True,
            technical_note="Áp dụng công thức EF hơi theo Quyết định 334/QĐ-BCT.",
        ))

    if answers.has_refrigerants or answers.has_onsite_wastewater:
        enabled.add("1.4")
        sources.append(DetectedSource(
            source_id="src_fugitive_wastewater",
            scope="Scope 1",
            category="fugitive_and_wastewater",
            label_vi="Nạp bổ sung gas lạnh / Trạm xử lý nước thải nội bộ",
            priority="medium",
            suggested_factor_id="custom_pending",
            expected_unit="kg gas / m3 nước thải",
            survey_sheet="1.4",
            requires_user_confirmation=True,
        ))

    checklists = [DepartmentChecklist(department="Phòng Kế toán", items=accounting_items)]
    if eng_items:
        checklists.append(DepartmentChecklist(department="Phòng Kỹ thuật / Cơ điện", items=eng_items))

    return ScopingWizardResult(
        sector_code=answers.sector_code,
        detected_sources=sources,
        department_checklists=checklists,
        excel_template_config=ExcelTemplateConfig(
            enabled_tabs=sorted(enabled),
            hidden_tabs=[s for s in ALL_SURVEY_SHEETS if s not in enabled],
        ),
        ai_confidence_notes=[
            "Kết quả tạo từ bộ quy tắc chuẩn (AI tạm không khả dụng); vui lòng rà soát lại danh mục nguồn phát thải."
        ],
    )


def run_scoping_wizard(
    answers: ScopingAnswers,
    quota: Optional[QuotaContext] = None,
) -> tuple[ScopingWizardResult, Optional[CallMeta]]:
    """Chạy AI Scoping Wizard, hậu kiểm bằng Python và fallback an toàn nếu AI lỗi."""
    allowed = allowed_factor_ids()
    system_prompt = load_prompt("scoping_wizard").replace("{factor_catalog}", factor_catalog())
    user_prompt = (
        "Thông tin khảo sát ban đầu của cơ sở (JSON):\n"
        + json.dumps(answers.model_dump(mode="json"), ensure_ascii=False)
    )
    try:
        result, meta = get_provider().generate_json(
            task="scoping_wizard",
            system=system_prompt,
            prompt=user_prompt,
            schema=scoping_wizard_json_schema(allowed),
            response_model=ScopingWizardResult,
            tier="fast",
            quota=quota,
        )
    except AIUnavailable:
        return _rule_based_fallback(answers), None

    # Python guardrail: đảm bảo mọi suggested_factor_id đều tồn tại hoặc là custom_pending
    allowed_set = set(allowed)
    for src in result.detected_sources:
        if src.suggested_factor_id not in allowed_set:
            src.suggested_factor_id = "custom_pending"
            src.requires_user_confirmation = True

    # Đồng bộ enabled_tabs với các survey_sheet thực sự phát hiện được
    required_tabs = {"Thông tin chung", "2.1", "Biện pháp giảm thiểu"} | {
        src.survey_sheet for src in result.detected_sources
    }
    result.excel_template_config.enabled_tabs = sorted(required_tabs)
    result.excel_template_config.hidden_tabs = [
        s for s in ALL_SURVEY_SHEETS if s not in required_tabs
    ]
    return result, meta
