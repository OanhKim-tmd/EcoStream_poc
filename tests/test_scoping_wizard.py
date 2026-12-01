"""Unit tests for Feature 5: AI Scoping Wizard (Guided Onboarding)."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from ecostream.ai.config import load_prompt
from ecostream.ai.fuel_normalizer import allowed_factor_ids
from ecostream.ai.provider import AIUnavailable, CallMeta, to_gemini_schema
from ecostream.ai.schemas import (
    ChecklistItem,
    DepartmentChecklist,
    DetectedSource,
    ExcelTemplateConfig,
    ScopingAnswers,
    ScopingWizardResult,
    scoping_wizard_json_schema,
)
from ecostream.ai.scoping_wizard import run_scoping_wizard


class ScopingWizardTests(unittest.TestCase):
    def test_prompt_and_gemini_schema_compatible(self):
        prompt = load_prompt("scoping_wizard")
        self.assertIn("{factor_catalog}", prompt)
        self.assertIn("31/03/2027", prompt)

        raw_schema = scoping_wizard_json_schema(allowed_factor_ids())
        gemini_schema = to_gemini_schema(raw_schema)
        self.assertEqual(gemini_schema["type"], "OBJECT")
        self.assertIn("detected_sources", gemini_schema["properties"])
        enum_values = (
            gemini_schema["properties"]["detected_sources"]["items"]["properties"]["suggested_factor_id"]["enum"]
        )
        self.assertIn("custom_pending", enum_values)

    def test_rule_based_fallback_when_ai_unavailable(self):
        answers = ScopingAnswers(
            facility_name="Công ty TNHH Dệt Nhuộm Minh Phát",
            sector_code="TEXTILE_DYEING",
            has_stationary_combustion=True,
            stationary_fuels=["dầu DO"],
            has_mobile_combustion=True,
            has_purchased_steam=True,
            has_onsite_wastewater=True,
        )
        mock_provider = MagicMock()
        mock_provider.generate_json.side_effect = AIUnavailable("AI đang tắt")

        with patch("ecostream.ai.scoping_wizard.get_provider", return_value=mock_provider):
            result, meta = run_scoping_wizard(answers)

        self.assertIsNone(meta)
        self.assertEqual(result.sector_code, "TEXTILE_DYEING")
        self.assertTrue({"1.1", "1.2", "1.4", "2.1", "2.2"}.issubset(set(result.excel_template_config.enabled_tabs)))
        self.assertIn("Cung cap thong tin khai khoang", result.excel_template_config.hidden_tabs)
        self.assertTrue(any(s.suggested_factor_id == "EF-SCOPE2-VN-GRID" for s in result.detected_sources))
        self.assertGreaterEqual(len(result.department_checklists), 2)

    def test_ai_output_guardrail_sanitizes_unknown_factor_and_syncs_tabs(self):
        answers = ScopingAnswers(
            facility_name="Nhà máy Nhựa Bao Bì An Hòa",
            sector_code="PLASTICS_RUBBER",
            has_refrigerants=True,
        )
        fake_result = ScopingWizardResult(
            sector_code="PLASTICS_RUBBER",
            detected_sources=[
                DetectedSource(
                    source_id="src_elec",
                    scope="Scope 2",
                    category="purchased_electricity",
                    label_vi="Điện lưới EVN",
                    priority="high",
                    suggested_factor_id="EF-SCOPE2-VN-GRID",
                    expected_unit="kWh",
                    survey_sheet="2.1",
                    requires_user_confirmation=False,
                ),
                DetectedSource(
                    source_id="src_chiller_r410a",
                    scope="Scope 1",
                    category="fugitive_emissions",
                    label_vi="Nạp bổ sung gas lạnh R410A Chiller",
                    priority="high",
                    suggested_factor_id="HALLUCINATED-FACTOR-999",
                    expected_unit="kg",
                    survey_sheet="1.4",
                    requires_user_confirmation=False,
                ),
            ],
            department_checklists=[
                DepartmentChecklist(
                    department="Phòng Kế toán",
                    items=[
                        ChecklistItem(
                            source_id="src_elec",
                            document_name="Hóa đơn điện EVN 2025-2026",
                            if_missing_guide="Tải lại trên cổng CSKH EVN.",
                        )
                    ],
                )
            ],
            # Cố tình trả thiếu tab "1.4" để kiểm tra hàm đồng bộ tab bằng Python
            excel_template_config=ExcelTemplateConfig(
                enabled_tabs=["Thông tin chung", "2.1"],
                hidden_tabs=[],
            ),
            ai_confidence_notes=[],
        )
        fake_meta = CallMeta(provider="gemini", model="gemini-2.5-flash-lite", source="network", input_hash="abc")
        mock_provider = MagicMock()
        mock_provider.generate_json.return_value = (fake_result, fake_meta)

        with patch("ecostream.ai.scoping_wizard.get_provider", return_value=mock_provider):
            result, meta = run_scoping_wizard(answers)

        self.assertIs(meta, fake_meta)
        chiller = next(s for s in result.detected_sources if s.source_id == "src_chiller_r410a")
        self.assertEqual(chiller.suggested_factor_id, "custom_pending")
        self.assertTrue(chiller.requires_user_confirmation)
        self.assertIn("1.4", result.excel_template_config.enabled_tabs)
        self.assertIn("1.1", result.excel_template_config.hidden_tabs)
        self.assertIn("Cung cap thong tin khai khoang", result.excel_template_config.hidden_tabs)

    def test_api_endpoint_scoping_wizard(self):
        from fastapi.testclient import TestClient
        from ecostream.app import server

        mock_provider = MagicMock()
        mock_provider.generate_json.side_effect = AIUnavailable("AI đang tắt")
        client = TestClient(server.app)
        with patch("ecostream.ai.scoping_wizard.get_provider", return_value=mock_provider):
            res = client.post(
                "/api/ai/scoping-wizard",
                json={
                    "facility_name": "Nhà máy Thực phẩm Đông lạnh ABC",
                    "is_in_2441_list": True,
                    "sector_code": "FOOD_BEVERAGE",
                    "has_stationary_combustion": True,
                    "stationary_fuels": ["gas LPG"],
                    "has_refrigerants": True,
                    "has_onsite_wastewater": True,
                },
            )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["mode"], "rule_fallback")
        self.assertEqual(body["result"]["sector_code"], "FOOD_BEVERAGE")
        self.assertIn("1.4", body["result"]["excel_template_config"]["enabled_tabs"])


if __name__ == "__main__":
    unittest.main()
