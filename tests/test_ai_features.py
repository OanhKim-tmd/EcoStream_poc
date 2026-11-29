"""AI layer tests. The LLM backend is mocked: no network call is ever made."""
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image

from ecostream.ai import provider as provider_mod
from ecostream.ai.data_auditor import run_rules
from ecostream.ai.fuel_normalizer import NormalizedLine, normalize_lines
from ecostream.ai.provider import AIProvider, AIUnavailable, get_provider
from ecostream.ai.rate_limit import rate_limiter
from ecostream.ai.report_narrator import text_numbers_ok, verify, _allowed
from ecostream.ai.schemas import ReportNarrative, InvoiceExtraction
from ecostream.ingestion.survey_workbook import SurveyItem

INVOICE = {
    "document_type": "fuel_invoice", "billing_period": "2026-03",
    "items": [
        {"raw_description": "Dầu Điêzen DO 0,05S (Máy phát điện)", "quantity": 1240.0, "unit": "Lít",
         "confidence": "high", "source_location": "Trang 1, dòng 1", "needs_review": False},
        {"raw_description": "50 bình LPG 12kg", "quantity": 50, "unit": "bình",
         "confidence": "high", "source_location": "Trang 1, dòng 2", "needs_review": False},
        {"raw_description": "Xăng RON 95 (mờ)", "quantity": 99, "unit": "Lít",
         "confidence": "low", "source_location": "Trang 1, dòng 3", "needs_review": True},
    ],
}
NARRATIVE = {
    "executive_summary": "Trong năm 2026, tổng phát thải đạt {total} tCO₂e. Phát thải dự kiến giảm 37,5% sau cải tiến.",
    "hotspot_analysis": ["Nguồn lớn nhất là {top}."],
    "reduction_recommendations": [
        {"action": "Bảo dưỡng máy phát định kỳ", "target_scope": "Scope 1", "difficulty": "Thấp",
         "expected_impact": "Giảm tiêu hao nhiên liệu"},
    ],
}


def fake_backend(calls):
    def _call(self, provider, model, system, prompt, schema, attachments, cfg):
        calls.append({"provider": provider, "model": model, "attachments": len(attachments),
                      "data": [a.data for a in attachments], "prompt": prompt})
        props = schema.get("properties", {})
        if "document_type" in props:
            return json.dumps(INVOICE)
        if "mappings" in props:
            rows = json.loads(prompt.split("\n", 1)[1])
            out = []
            for row in rows:
                factor = "EF-SCOPE1-LPG" if "lpg" in row["raw_description"].lower() else "NOT-A-FACTOR"
                out.append({"index": row["index"], "matched_factor_id": factor, "raw_quantity": row["quantity"],
                            "raw_unit": row["unit"], "target_unit": "kg",
                            "conversion_factor": 12 if factor == "EF-SCOPE1-LPG" else None,
                            "conversion_source": "bình 12kg" if factor == "EF-SCOPE1-LPG" else "",
                            "confidence": "high"})
            return json.dumps({"mappings": out})
        if "executive_summary" in props:
            facts = json.loads(prompt.split("\n", 1)[1].split("\n\n")[0])
            text = json.dumps(NARRATIVE, ensure_ascii=False)
            text = text.replace("{total}", f"{facts['total_tco2e']:.2f}".replace(".", ","))
            text = text.replace("{top}", facts["top_sources"][0]["source"] if facts["top_sources"] else "điện")
            return text
        if "explanations" in props:
            issues = json.loads(prompt.split("\n", 1)[1])
            return json.dumps({"explanations": [{"id": i["id"], "message": "AI: " + i["message"],
                                                 "suggestion": "Đối chiếu hóa đơn"} for i in issues]})
        raise AssertionError("unexpected schema")
    return _call


class AIBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {
            "AI_ENABLED": "true", "GEMINI_API_KEY": "test-key", "GROQ_API_KEY": "", "AI_MIN_INTERVAL_SECONDS": "0",
            "AI_CACHE_DIR": os.path.join(self.tmp.name, "cache"), "AI_DEMO_CACHE": "false",
            "AI_MAX_CALLS_PER_ORG_PER_DAY": "100", "AI_MAX_CALLS_PER_IP_PER_HOUR": "100",
        })
        self.env.start()
        self.calls = []
        self.patch = mock.patch.object(AIProvider, "_call_backend", fake_backend(self.calls))
        self.patch.start()
        get_provider().breaker.reset()
        rate_limiter.reset()

    def tearDown(self):
        self.patch.stop()
        self.env.stop()
        self.tmp.cleanup()


class ProviderTests(AIBase):
    def test_disabled_raises_unavailable(self):
        with mock.patch.dict(os.environ, {"AI_ENABLED": "false"}):
            with self.assertRaises(AIUnavailable):
                get_provider().generate_json(task="t", system="s", prompt="p", schema={"type": "object", "properties": {"document_type": {}}},
                                             response_model=InvoiceExtraction)

    def test_cache_hit_skips_network(self):
        schema = {"type": "object", "properties": {"document_type": {"type": "string"}}}
        for _ in range(2):
            obj, meta = get_provider().generate_json(task="invoice", system="s", prompt="p", schema=schema,
                                                     response_model=InvoiceExtraction, cache_key="abc")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(meta.source, "cache")
        self.assertEqual(obj.billing_period, "2026-03")

    def test_invalid_json_and_breaker(self):
        def broken(self_, *args, **kwargs):
            raise provider_mod.BackendError("HTTP 503")
        with mock.patch.object(AIProvider, "_call_backend", broken):
            for _ in range(3):
                with self.assertRaises(AIUnavailable):
                    get_provider().generate_json(task="x", system="s", prompt=str(_), schema={"type": "object"},
                                                 response_model=InvoiceExtraction, use_cache=False)
        self.assertTrue(get_provider().breaker.is_open("gemini"))

    def test_quota_exhaustion_is_graceful(self):
        with mock.patch.dict(os.environ, {"AI_MAX_CALLS_PER_ORG_PER_DAY": "1"}):
            schema = {"type": "object", "properties": {"document_type": {"type": "string"}}}
            get_provider().generate_json(task="q", system="s", prompt="1", schema=schema, response_model=InvoiceExtraction)
            with self.assertRaises(AIUnavailable):
                get_provider().generate_json(task="q", system="s", prompt="2", schema=schema, response_model=InvoiceExtraction)


class NormalizerTests(AIBase):
    def _line(self, idx, desc, qty, unit):
        return NormalizedLine(index=idx, raw_description=desc, raw_quantity=qty, raw_unit=unit, source_document="a.png",
                              source_location="Trang 1", month=3, extraction_confidence="high")

    def test_python_first_and_ai_conversion_computed_by_python(self):
        lines, warnings = normalize_lines([
            self._line(0, "Dầu DO 0,05S", 1240.0, "Lít"),
            self._line(1, "50 bình LPG 12kg", 50, "bình"),
            self._line(2, "Hàng hóa lạ", 10, "cái"),
        ])
        diesel, lpg, other = lines
        self.assertEqual((diesel.factor_id, diesel.method, diesel.normalized_quantity), ("EF-SCOPE1-DIESEL", "python", 1240.0))
        self.assertFalse(diesel.needs_review)
        self.assertEqual(lpg.factor_id, "EF-SCOPE1-LPG")
        self.assertEqual(lpg.normalized_quantity, 600.0)
        self.assertIn("Python tính", lpg.conversion_note)
        self.assertTrue(lpg.needs_review)
        self.assertEqual(other.factor_id, "unknown")  # invented factor id rejected
        self.assertTrue(other.needs_review)
        self.assertEqual(len(self.calls), 1)  # only the 2 unresolved lines went to the model, in one call

    def test_mwh_converted_by_python(self):
        lines, _ = normalize_lines([self._line(0, "Tiền điện sản xuất", 12.5, "MWh")])
        self.assertEqual(lines[0].factor_id, "EF-SCOPE2-VN-GRID")
        self.assertEqual(lines[0].normalized_quantity, 12500.0)
        self.assertEqual(self.calls, [])

    def test_ai_unavailable_marks_lines_for_manual_entry(self):
        with mock.patch.dict(os.environ, {"AI_ENABLED": "false"}):
            lines, warnings = normalize_lines([self._line(0, "50 bình LPG 12kg", 50, "bình")])
        self.assertEqual(lines[0].factor_id, "unknown")
        self.assertTrue(lines[0].needs_review)
        self.assertTrue(warnings)


class AuditorTests(unittest.TestCase):
    def _items(self, values, kind="diesel", sheet="1.1"):
        return [SurveyItem(kind, m, v, "liter" if kind != "electricity" else "kWh", "x", "x", sheet, f"F{m}")
                for m, v in values.items()]

    def test_spike_3x_detected(self):
        values = {m: 1000.0 for m in range(1, 13)}
        values[7] = 3100.0
        issues = run_rules(self._items(values), 2026)
        spike = [i for i in issues if i.rule_triggered == "outlier_spike"]
        self.assertEqual(len(spike), 1)
        self.assertEqual(spike[0].period, "2026-07")
        self.assertEqual(spike[0].severity, "high")
        self.assertEqual(spike[0].observed_value, 3100.0)

    def test_missing_month_detected(self):
        values = {m: 500.0 for m in range(1, 13) if m != 5}
        issues = run_rules(self._items(values, "electricity", "2.1"), 2026)
        missing = [i for i in issues if i.rule_triggered == "missing_period"]
        self.assertEqual(len(missing), 1)
        self.assertIn("5", missing[0].message)
        self.assertEqual(missing[0].severity, "high")

    def test_1000x_unit_error_detected(self):
        values = {m: 12.0 for m in range(1, 13)}
        values[2] = 12000.0
        issues = run_rules(self._items(values, "electricity", "2.1"), 2026)
        self.assertTrue(any(i.rule_triggered == "magnitude_1000x" and i.period == "2026-02" for i in issues))

    def test_clean_series_has_no_issue(self):
        self.assertEqual(run_rules(self._items({m: 1000.0 + m for m in range(1, 13)}), 2026), [])


class NarrativeVerifyTests(unittest.TestCase):
    def test_sentence_with_invented_number_dropped(self):
        facts = {"total_tco2e": 123.46, "scope_1_share_pct": 40.0, "top_sources": [{"share_pct": 61.2}]}
        narrative = ReportNarrative(
            executive_summary="Tổng phát thải đạt 123,46 tCO₂e. Scope 1 chiếm 40%. Có thể giảm 37,5% chi phí.",
            hotspot_analysis=["Dầu DO chiếm 61,2%.", "Than chiếm 12,9%."],
        )
        narrative, dropped = verify(narrative, facts)
        self.assertIn("123,46", narrative.executive_summary)
        self.assertNotIn("37,5", narrative.executive_summary)
        self.assertEqual(narrative.hotspot_analysis, ["Dầu DO chiếm 61,2%."])
        self.assertEqual(dropped, 2)

    def test_thousand_separators(self):
        allowed = _allowed({"total": 1234.5})
        self.assertTrue(text_numbers_ok("đạt 1.234,5 tấn", allowed))
        self.assertTrue(text_numbers_ok("đạt 1,234.5 tấn", allowed))
        self.assertFalse(text_numbers_ok("đạt 1.334,5 tấn", allowed))


def _png_bytes() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (64, 40), "white").save(out, format="PNG")
    return out.getvalue()


FORM = {"company": "Cơ sở AI", "location": "Nhà máy AI", "period": "2026"}


class WebFlowTests(AIBase):
    def setUp(self):
        super().setUp()
        from ecostream.app import server
        self.server = server
        self.runs = os.path.join(self.tmp.name, "runs")
        os.makedirs(self.runs)
        self.runs_patch = mock.patch.object(server, "RUNS_DIR", self.runs)
        self.runs_patch.start()
        self.client = TestClient(server.app)

    def tearDown(self):
        self.runs_patch.stop()
        super().tearDown()

    def _prepare(self, use_ai="true", consent="true", headers=None):
        files = [("files", ("hoa_don_xang_dau.png", _png_bytes(), "image/png"))]
        return self.client.post("/api/survey/prepare", data={**FORM, "use_ai": use_ai, "ai_consent": consent},
                                files=files, headers=headers or {})

    def _wait_job(self, run_id, headers=None):
        from ecostream.ai.jobs import job_manager
        job_id = self.client.get(f"/api/survey/runs/{run_id}/ai/job", headers=headers or {}).json()["job_id"]
        job = job_manager.wait(job_id, 20)
        self.assertEqual(job.status, "done", job.error)
        return job

    def test_consent_required(self):
        res = self._prepare(consent="false")
        self.assertEqual(res.status_code, 422)

    def test_full_ai_flow_review_gate_and_narrative(self):
        res = self._prepare()
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertTrue(body["ai"]["enabled"])
        self.assertTrue(body["ai_job_id"])
        run_id = body["run_id"]
        self._wait_job(run_id)

        data = self.client.get(f"/api/survey/runs/{run_id}/survey/data").json()
        cells = data["ai_cells"]
        diesel = cells["1.1!H8"]  # March (col H), diesel row 8
        self.assertEqual(diesel["value"], 1240.0)
        self.assertEqual(diesel["status"], "ai")
        lpg = cells["1.1!H13"]
        self.assertEqual(lpg["value"], 600.0)
        self.assertEqual(lpg["status"], "ai_review")
        blanks = [c for c in cells.values() if c["status"] == "review_blank"]
        self.assertEqual(len(blanks), 1)  # low-confidence petrol line left blank
        self.assertIsNone(blanks[0]["raw_quantity"])
        row8 = next(r for r in data["sheet_1_1"] if r["row"] == 8)
        self.assertEqual(row8["months"][2], 1240.0)

        blocked = self.client.post(f"/api/survey/runs/{run_id}/calculate")
        self.assertEqual(blocked.status_code, 422)
        self.assertIn("chưa được duyệt", blocked.json()["detail"])

        audit = self.client.post(f"/api/survey/runs/{run_id}/audit").json()
        self.assertTrue(any(i["rule_triggered"] == "unmapped_factor" for i in audit["issues"]))
        self.assertTrue(audit["explained_by_ai"])

        approved = self.client.post(f"/api/survey/runs/{run_id}/ai/approve", json={"all": True}).json()
        self.assertTrue(all(c["approved"] for c in approved["ai_cells"].values()))

        result = self.client.post(f"/api/survey/runs/{run_id}/calculate")
        self.assertEqual(result.status_code, 200, result.text)
        outcome = result.json()
        narrative = outcome["narrative"]
        self.assertIsNotNone(narrative)
        self.assertNotIn("37,5", narrative["executive_summary"])  # invented number removed
        report = self.client.get(f"/api/survey/runs/{run_id}/files/report")
        with zipfile.ZipFile(io.BytesIO(report.content)) as docx:
            xml = docx.read("word/document.xml").decode("utf-8")
        self.assertIn("AI soạn, cần rà soát", xml)

        extraction = json.loads(Path(self.runs, run_id, "intermediate", "ai_extraction.json").read_text(encoding="utf-8"))
        self.assertEqual(extraction[0]["meta"]["provider"], "gemini")
        self.assertTrue(extraction[0]["meta"]["input_hash"])

    def test_user_edit_counts_as_approval(self):
        run_id = self._prepare().json()["run_id"]
        self._wait_job(run_id)
        data = self.client.get(f"/api/survey/runs/{run_id}/survey/data").json()
        row8 = next(r for r in data["sheet_1_1"] if r["row"] == 8)
        row8["months"][2] = 1250
        res = self.client.post(f"/api/survey/runs/{run_id}/survey/save", json={"sheet_1_1": [row8]})
        self.assertEqual(res.status_code, 200, res.text)
        cell = res.json()["ai_cells"]["1.1!H8"]
        self.assertTrue(cell["approved"])
        self.assertEqual(cell["approved_by"], "user_edit")

    def test_ai_off_keeps_manual_flow(self):
        with mock.patch.dict(os.environ, {"AI_ENABLED": "false"}):
            res = self._prepare(use_ai="false", consent="false")
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertFalse(body["ai"]["enabled"])
        self.assertIsNone(body["ai_job_id"])
        self.assertTrue(any("chỉ đọc được khi bật AI" in w for w in body["warnings"]))
        self.assertEqual(self.calls, [])

    def test_fake_image_rejected(self):
        files = [("files", ("anh.png", b"not an image at all", "image/png"))]
        res = self.client.post("/api/survey/prepare", data={**FORM, "use_ai": "false"}, files=files)
        self.assertEqual(res.status_code, 422)

    def test_org_isolation_and_cookie_login(self):
        keys = {"ECOSTREAM_ORG_KEYS": "org_a:khoa-org-a-123456,org_b:khoa-org-b-123456", "ECOSTREAM_API_KEY": ""}
        with mock.patch.dict(os.environ, keys):
            self.assertEqual(self.client.get("/api/ai/status").status_code, 401)
            res = self._prepare(headers={"X-Org-Key": "khoa-org-a-123456"})
            self.assertEqual(res.status_code, 200, res.text)
            run_id = res.json()["run_id"]
            self._wait_job(run_id, {"X-Org-Key": "khoa-org-a-123456"})
            other = self.client.get(f"/api/survey/runs/{run_id}", headers={"X-Org-Key": "khoa-org-b-123456"})
            self.assertEqual(other.status_code, 404)
            listed = self.client.get("/api/orchestrator/runs", headers={"X-Org-Key": "khoa-org-b-123456"}).json()
            self.assertEqual(listed["runs"], [])

            browser = TestClient(self.server.app)
            self.assertEqual(browser.post("/api/auth/login", json={"access_key": "sai"}).status_code, 401)
            login = browser.post("/api/auth/login", json={"access_key": "khoa-org-a-123456"})
            self.assertEqual(login.status_code, 200)
            self.assertEqual(browser.get(f"/api/survey/runs/{run_id}/files/survey").status_code, 200)
            self.assertEqual(browser.get("/api/auth/status").json()["org_id"], "org_a")

        with mock.patch.dict(os.environ, {"ECOSTREAM_ORG_KEYS": "org_a:khoa-moi-khac-123456", "ECOSTREAM_API_KEY": ""}):
            # rotating the key invalidates existing sessions
            self.assertEqual(browser.get(f"/api/survey/runs/{run_id}/files/survey").status_code, 401)

    def test_demo_cache_works_without_api_key_or_network(self):
        from ecostream.ai.config import DEMO_SAMPLES_DIR
        sample = DEMO_SAMPLES_DIR / "anh_hoa_don_xang_dau_thang_03_2026.jpg"
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "", "AI_DEMO_CACHE": "true"}):
            files = [("files", (sample.name, sample.read_bytes(), "image/jpeg"))]
            res = self.client.post("/api/survey/prepare", data={**FORM, "use_ai": "true", "ai_consent": "true"}, files=files)
            self.assertEqual(res.status_code, 200, res.text)
            run_id = res.json()["run_id"]
            self._wait_job(run_id)
            cells = self.client.get(f"/api/survey/runs/{run_id}/survey/data").json()["ai_cells"]
        self.assertEqual(cells["1.1!H8"]["value"], 1240.0)
        mobile = [c for k, c in cells.items() if k.startswith("1.2!")]
        self.assertEqual([c["value"] for c in mobile], [312.5])
        self.assertEqual(self.calls, [])
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "", "AI_DEMO_CACHE": "true"}):
            self.client.post(f"/api/survey/runs/{run_id}/ai/approve", json={"all": True})
            outcome = self.client.post(f"/api/survey/runs/{run_id}/calculate").json()
            self.assertIsNone(outcome["narrative"])
            self.assertIn("chưa có khóa API", outcome["narrative_note"])
            regen = self.client.post(f"/api/survey/runs/{run_id}/narrative")
            self.assertEqual(regen.status_code, 503)
            self.assertIn("chưa có khóa API", regen.json()["detail"])
        public = self.client.post(f"/api/ai/demo/extract/{sample.name}")
        self.assertEqual(public.status_code, 200)
        self.assertEqual(public.json()["month"], 3)

    def test_masks_are_applied_before_image_reaches_ai(self):
        masks = {"hoa_don_xang_dau.png": {"0": [[0.0, 0.0, 0.5, 0.5]]}}
        files = [("files", ("hoa_don_xang_dau.png", _png_bytes(), "image/png"))]
        res = self.client.post("/api/survey/prepare", files=files,
                               data={**FORM, "use_ai": "true", "ai_consent": "true", "ai_masks": json.dumps(masks)})
        self.assertEqual(res.status_code, 200, res.text)
        run_id = res.json()["run_id"]
        self._wait_job(run_id)
        sent = [c for c in self.calls if c["attachments"]][0]["data"][0]
        image = Image.open(io.BytesIO(sent)).convert("L")
        self.assertLess(image.getpixel((5, 5)), 20)        # inside the masked box: black
        self.assertGreater(image.getpixel((60, 36)), 235)  # outside: untouched white
        meta = self.client.get(f"/api/survey/runs/{run_id}").json()
        self.assertEqual(meta["ai"]["masks"]["hoa_don_xang_dau.png"], {"0": [[0.0, 0.0, 0.5, 0.5]]})
        self.assertIn("đã che 1 vùng", meta["files"][0]["status"])
        log = json.loads(Path(self.runs, run_id, "intermediate", "ai_extraction.json").read_text(encoding="utf-8"))
        self.assertEqual(log[0]["masked_regions"], 1)

    def test_invalid_masks_rejected(self):
        files = [("files", ("hoa_don_xang_dau.png", _png_bytes(), "image/png"))]
        for bad in ('{"hoa_don_xang_dau.png": {"0": [[0.5, 0.5, 2, 0.1]]}}', '{"a.png": {"0": [[1, 2]]}}', "not json"):
            res = self.client.post("/api/survey/prepare", files=files,
                                   data={**FORM, "use_ai": "true", "ai_consent": "true", "ai_masks": bad})
            self.assertEqual(res.status_code, 422, bad)

    def test_inspect_preview_and_scanned_pdf_pages(self):
        from reportlab.pdfgen import canvas
        from ecostream.ai.invoice_extractor import prepare_attachments
        buf = io.BytesIO()
        pdf = canvas.Canvas(buf)
        for _ in range(2):
            pdf.rect(50, 50, 200, 100, fill=1)  # graphics only = scan-like, no text layer
            pdf.showPage()
        pdf.save()
        scan = buf.getvalue()
        res = self.client.post("/api/ai/inspect", files={"file": ("scan.pdf", scan, "application/pdf")})
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertTrue(body["ai_candidate"])
        self.assertEqual(len(body["pages"]), 2)
        self.assertTrue(body["pages"][0]["data_url"].startswith("data:image/jpeg;base64,"))
        attachments = prepare_attachments("scan.pdf", scan, {1: [(0.0, 0.0, 1.0, 1.0)]})
        self.assertEqual([a.mime_type for a in attachments], ["image/jpeg", "image/jpeg"])
        page2 = Image.open(io.BytesIO(attachments[1].data)).convert("L")
        self.assertLess(page2.getextrema()[1], 30)  # fully masked page sends no content

        text_pdf = io.BytesIO()
        pdf = canvas.Canvas(text_pdf)
        pdf.drawString(72, 720, "Hoa don dien tu co lop chu: Dau DO 1240 lit thang 03/2026")
        pdf.save()
        res = self.client.post("/api/ai/inspect", files={"file": ("text.pdf", text_pdf.getvalue(), "application/pdf")})
        self.assertFalse(res.json()["ai_candidate"])
        self.assertEqual(res.json()["pages"], [])
        self.assertEqual(self.calls, [])  # inspect never calls the AI provider

    def test_delete_run(self):
        run_id = self._prepare().json()["run_id"]
        self._wait_job(run_id)
        self.assertEqual(self.client.delete(f"/api/survey/runs/{run_id}").status_code, 200)
        self.assertFalse(os.path.exists(os.path.join(self.runs, run_id)))
        self.assertEqual(self.client.get(f"/api/survey/runs/{run_id}").status_code, 404)


if __name__ == "__main__":
    unittest.main()
