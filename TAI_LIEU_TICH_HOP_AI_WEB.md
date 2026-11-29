# EcoStream — Tài liệu Cập nhật Tích hợp AI (Phiên bản Web)

> 4 tính năng AI cốt lõi · Chỉ chạy trên Web (bỏ app offline/desktop) · Ưu tiên model rẻ & Free Tier
>
> **Trạng thái:** Pha 1 đã triển khai trong mã (`ecostream/ai/`, `ecostream/orchestrator/ai_pipeline.py`, test `tests/test_ai_features.py`). Chưa làm: trang giới thiệu riêng (mới có endpoint dùng thử công khai) và toàn bộ Pha 2.

---

## 0. Thay đổi so với bản trước

| Nội dung | Bản cũ | Bản này |
|---|---|---|
| Hình thức phân phối | App desktop offline + Web | **Chỉ Web** (1 bản deploy trên Render hoặc Railway) |
| Khi tắt AI | App chạy offline hoàn toàn | Web vẫn chạy đủ luồng cũ (đọc PDF text/Excel, nhập tay, tính, xuất file), chỉ không gọi LLM |
| Vị trí module | `ai/` | `ecostream/ai/` (nằm trong package hiện có) |
| Xác thực | `ECOSTREAM_API_KEY` chung, tùy chọn | Bắt buộc. Pha 1 dùng mã truy cập theo `org_id`, Pha 2 dùng tài khoản người dùng |
| Lưu trữ | Thư mục `runs/` trên máy người dùng | Thư mục `runs/` trên **ổ đĩa bền vững** của server (đã mã hóa bằng `ECOSTREAM_ENCRYPTION_KEY`) |
| Xử lý nhiều hóa đơn | Gọi đồng bộ | **Job chạy nền + polling** để tránh timeout HTTP và cold start |
| `factor_id` ví dụ | `scope1_lpg_stationary` (không tồn tại) | ID thật trong `ecostream/factors/database.py`, ví dụ `EF-SCOPE1-LPG` |
| Quy đổi đơn vị | LLM tự tính `normalized_quantity` | LLM chỉ trích hệ số quy đổi (vd. 12 kg/bình), **Python nhân** |

---

## 1. Tổng quan & Nguyên tắc Thiết kế

Bản cập nhật bổ sung 4 tính năng AI vào luồng kiểm kê khí nhà kính (Scope 1/2) hiện có của EcoStream mà không phá vỡ kiến trúc cũ. EcoStream giờ là **một ứng dụng web duy nhất**. Người dùng truy cập qua trình duyệt, mọi xử lý (đọc chứng từ, gọi AI, tính toán, xuất Excel/Word) diễn ra trên server.

### Luồng xử lý tổng thể

1. **Đăng nhập** bằng mã truy cập của doanh nghiệp (`org_id`), tạo đợt kiểm kê (run) và khai báo doanh nghiệp, cơ sở, năm báo cáo.
2. **Tải chứng từ** lên web: PDF text, PDF scan, ảnh chụp hóa đơn (`.png`, `.jpg`, `.heic`), Excel/CSV, DOCX.
3. **Phân luồng tự động** (Python):
   - PDF text, Excel, CSV, DOCX → bộ đọc hiện có (`markitdown_loader.py`, `pdf_survey_parser.py`, `survey_workbook.py`).
   - PDF scan, ảnh → đưa vào hàng đợi **[AI #1]** (chỉ khi AI đang bật).
4. **[AI #1] Đọc PDF scan & ảnh hóa đơn** (job nền) → số liệu thô + `source_location`.
5. **[AI #2] Chuẩn hóa nhiên liệu & đơn vị** → map vào `factor_id` có trong `ecostream/factors/database.py`.
6. **Biểu khảo sát rà soát** trên web: ô AI điền tô xanh nhạt; ô độ chắc chắn thấp để trống và tô vàng.
7. **[AI #4] Kiểm tra dữ liệu bất thường**: Python chạy luật trước, AI viết cảnh báo dễ hiểu.
8. **Người dùng duyệt**: xác nhận hoặc sửa từng ô AI đề xuất. Không duyệt thì không được bấm "Tính toán".
9. **Python tính toán**: lượng × hệ số, tổng hợp Scope 1/2, điểm tin cậy theo luật cố định (`engine/calculator.py`, `engine/reliability.py`).
10. **[AI #3] Soạn diễn giải & gợi ý giảm phát thải** → chèn vào báo cáo Word với nhãn "AI soạn, cần rà soát".
11. **Tải kết quả** về máy: `Bang_khao_sat_da_dien.xlsx`, `GHGs_inventory_da_tinh.xlsx`, `Bao_cao_kiem_ke_KNK.docx`.

### Nguyên tắc bắt buộc (Hard Constraints)

1. **AI đề xuất, người dùng duyệt, Python tính.** LLM không được tính phát thải, nhân hệ số, quy đổi đơn vị hay tạo số liệu mới. Mọi phép nhân/chia nằm trong Python.
2. **AI là tùy chọn (Graceful Degradation).** Khi `AI_ENABLED=false`, khi hết quota hoặc khi nhà cung cấp LLM lỗi, web vẫn chạy đủ luồng hiện có. PDF scan và ảnh khi đó được nhận nhưng chuyển sang trạng thái "cần nhập tay" (đúng hành vi hiện tại).
3. **Một lớp điều phối duy nhất (`ecostream/ai/provider.py`).** Nghiệp vụ kiểm kê không gọi SDK của Gemini/Groq trực tiếp. Đổi model hoặc nhà cung cấp chỉ cần sửa biến môi trường.
4. **Khóa API chỉ ở server.** `GEMINI_API_KEY`, `GROQ_API_KEY` đặt trong biến môi trường của Render/Railway. Trình duyệt chỉ gọi endpoint của EcoStream, không bao giờ nhận khóa LLM.
5. **Mọi kết quả AI đều truy vết được.** Lưu kèm model, nhà cung cấp, hash file đầu vào, thời điểm, người duyệt.

---

## 2. Chiến lược Chọn Model Rẻ & Miễn phí

Ưu tiên **Google Gemini API Free Tier** (đọc trực tiếp PDF và ảnh, hỗ trợ ép JSON Schema), dùng **Groq Free Tier** làm dự phòng cho tác vụ chỉ có text.

> **Lưu ý:** Tên model, hạn mức Free Tier và giá thay đổi thường xuyên. Trước khi deploy, kiểm tra lại trang giá chính thức của Google AI Studio và Groq, rồi đặt tên model qua biến môi trường (mục 4), không hard-code trong mã.

| Tác vụ | Model chính | Model dự phòng | Ghi chú |
|---|---|---|---|
| #1 Đọc PDF scan & ảnh | Gemini Flash (biến `AI_VISION_MODEL`) | Gemini Flash bản mạnh hơn cho ảnh mờ | Cần model có vision. Groq không dùng được cho tác vụ này nên lỗi thì chuyển "cần nhập tay" |
| #2 Chuẩn hóa nhiên liệu | Gemini Flash-Lite (`AI_FAST_MODEL`) | Groq `openai/gpt-oss-20b` | Phân loại theo danh sách cố định, cần nhanh và rẻ |
| #3 Soạn diễn giải Word | Gemini Flash (`AI_REPORT_MODEL`) | Groq `openai/gpt-oss-120b` | Văn phong tiếng Việt tự nhiên |
| #4 Diễn giải cảnh báo | Gemini Flash (`AI_FAST_MODEL`) | Groq `openai/gpt-oss-120b` | Python phát hiện lỗi, AI chỉ viết câu chữ nên tốn ít token |
| Nâng cấp production (Pha 2) | Gemini Paid Tier hoặc Claude Haiku | — | Dùng khi xử lý dữ liệu doanh nghiệp thật, cần cam kết không dùng dữ liệu để huấn luyện |

### Chống chạm giới hạn Free Tier trên web công khai

Trên web, bất kỳ ai có link đều có thể gửi request, nên cần thêm các lớp bảo vệ so với app local:

- **Cache theo hash file (SHA-256)**: tải lại cùng một hóa đơn thì trả kết quả cũ, không gọi API. Cache lưu trong `runs/_ai_cache/` trên ổ bền vững (mở rộng `ingestion/cache.py`).
- **Hàng đợi tuần tự có giãn cách**: một worker nền xử lý lần lượt, cách nhau `AI_MIN_INTERVAL_SECONDS` (mặc định 2 giây) để không vượt RPM.
- **Hạn mức theo `org_id` và theo IP**: `AI_MAX_CALLS_PER_ORG_PER_DAY` (vd. 50), `AI_MAX_CALLS_PER_IP_PER_HOUR` (vd. 20). Vượt hạn mức thì trả về trạng thái "AI tạm hết lượt, vui lòng nhập tay" thay vì lỗi.
- **Ngắt mạch (circuit breaker)**: khi nhà cung cấp trả lỗi 429/5xx liên tiếp 3 lần, tạm tắt AI 5 phút, chuyển sang fallback hoặc nhập tay.
- **Demo Fallback Cache (`AI_DEMO_CACHE=true`)**: lưu sẵn JSON kết quả của bộ chứng từ mẫu trong `data/`. Khi file tải lên trùng hash với chứng từ mẫu thì trả ngay kết quả có sẵn, để buổi thuyết trình không phụ thuộc mạng hội trường hay quota.

---

## 3. Mô tả Chi tiết 4 Tính năng AI

### Tính năng 1: Đọc PDF scan & ảnh hóa đơn (AI Invoice-to-GHG)

**Vấn đề:** Web hiện chỉ trích được PDF text/Excel. Ảnh bị từ chối, PDF scan chỉ sinh cảnh báo nhập thủ công. Đây là rào cản lớn nhất với SME Việt Nam.

**Đầu vào:**
- PDF scan (PDF không có lớp chữ): dựng thành ảnh từng trang (`pypdfium2`); quá `AI_MAX_PDF_PAGES` trang thì từ chối và yêu cầu tách tệp.
- **Che thông tin trước khi gửi:** người dùng tô đen tên, mã số thuế, địa chỉ… trên ảnh xem trước (`POST /api/ai/inspect`); máy chủ xóa các vùng đó rồi mới gửi. Nhà cung cấp AI không bao giờ nhận bản gốc.
- Ảnh `.png`, `.jpg`, `.heic`: server chuyển HEIC sang JPEG (`pi-heif`), xoay theo EXIF, thu nhỏ cạnh dài tối đa 2000 px để tiết kiệm token.
- Giới hạn: tối đa 10 MB/tệp, 10 trang/tệp PDF scan (cấu hình được).

**Luồng web:**
1. `POST /api/survey/prepare` nhận file như hiện nay. File scan/ảnh được đưa vào hàng đợi AI, response trả về `ai_job_id`.
2. Trình duyệt gọi `GET /api/survey/runs/{run_id}/ai/job` mỗi 2 giây để hiển thị tiến độ ("Đang đọc hóa đơn 3/12…").
3. Xong job, kết quả được ghi vào `runs/<run_id>/intermediate/ai_extraction.json` và biểu khảo sát tự cập nhật.

**Đầu ra bắt buộc (Strict JSON Schema):**

```json
{
  "document_type": "fuel_invoice",
  "billing_period": "2026-01",
  "items": [
    {
      "raw_description": "Xăng RON 95-III (Đội xe vận tải)",
      "quantity": 312.5,
      "unit": "Lít",
      "confidence": "high",
      "source_location": "Trang 1, dòng 1 bảng hàng hóa",
      "needs_review": false
    },
    {
      "raw_description": "Dầu Điêzen DO 0,05S (Máy phát điện & Lò hơi)",
      "quantity": 1240.0,
      "unit": "Lít",
      "confidence": "high",
      "source_location": "Trang 1, dòng 2 bảng hàng hóa",
      "needs_review": false
    }
  ]
}
```

- `document_type` ∈ {`fuel_invoice`, `electricity_invoice`, `lpg_invoice`, `other`}.
- `billing_period` theo định dạng `YYYY-MM`, hoặc `null` nếu không đọc được.
- `confidence` ∈ {`high`, `medium`, `low`}.

**Quy tắc xử lý & giao diện:**
- Mọi ô AI điền mang cờ `filled_by_ai: true` và tô **xanh nhạt** trên biểu khảo sát.
- `confidence: "low"` → server ép `quantity: null`, `needs_review: true`, ô tô **vàng** để người dùng nhập tay.
- Python kiểm tra lại sau AI: `quantity` phải là số dương, `unit` phải thuộc danh sách đơn vị hỗ trợ, `billing_period` phải nằm trong năm báo cáo. Sai một trong các điều kiện thì hạ xuống `needs_review: true`.
- `source_location` được map vào `EvidenceProvenance.page_or_line` / `snippet` hiện có (`models/activity.py`), nên truy vết giống chứng từ đọc bằng Python.
- Ô AI điền có nút "Xem nguồn" mở ảnh trang tương ứng để đối chiếu.

**Tiêu chí hoàn thành:**
- Tải 1 PDF scan hoặc ảnh hóa đơn xăng dầu/điện → biểu khảo sát hiện đúng kỳ, số lượng, đơn vị trong **dưới 10 giây** (không tính cold start của server).
- Ảnh mờ, ảnh không phải hóa đơn, hoặc AI lỗi → không crash, ô chuyển vàng/"cần nhập tay".
- `AI_ENABLED=false` → hành vi giống hệt hiện tại.

---

### Tính năng 2: Chuẩn hóa tên nhiên liệu & đơn vị (map `factor_id`)

**Vấn đề:** Hóa đơn ghi tên rất đa dạng ("dầu DO 0.05S", "50 bình LPG 12kg", "điện sản xuất giờ cao điểm"), map bằng từ khóa cố định dễ sót hoặc sai đơn vị.

**Đầu vào:** Danh sách dòng hàng thô từ Tính năng 1 (hoặc dòng không map được từ bộ đọc Python) + danh mục `factor_id` hợp lệ **đọc động** từ `ecostream/factors/database.py` lúc chạy.

**Danh mục hợp lệ (phạm vi kiểm kê Scope 1/2):**
`EF-SCOPE1-DIESEL`, `EF-SCOPE1-PETROL`, `EF-SCOPE1-LPG`, `EF-SCOPE1-COAL`, `EF-SCOPE1-FO`, `EF-SCOPE1-NATURAL-GAS`, `EF-SCOPE1-DIESEL-MOBILE`, `EF-SCOPE1-PETROL-MOBILE`, `EF-SCOPE1-COAL-SUBBITUMINOUS`, `EF-SCOPE1-COAL-ANTHRACITE`, `EF-SCOPE2-VN-GRID`, `EF-SCOPE2-SOLAR-ROOFTOP`, cùng giá trị `unknown`. Không đưa factor Scope 3 vào enum vì luồng kiểm kê hiện chỉ tính Scope 1/2.

**Đầu ra bắt buộc (Strict JSON Schema):**

```json
{
  "mappings": [
    {
      "raw_description": "50 bình LPG 12kg",
      "matched_factor_id": "EF-SCOPE1-LPG",
      "raw_quantity": 50,
      "raw_unit": "bình",
      "target_unit": "kg",
      "conversion_factor": 12.0,
      "conversion_source": "Ghi trên hóa đơn: bình 12kg",
      "confidence": "high"
    }
  ]
}
```

Server (Python) tự tính và lưu thêm:

```json
{
  "normalized_quantity": 600.0,
  "normalized_unit": "kg",
  "conversion_note": "50 bình × 12 kg/bình = 600 kg (Python tính)",
  "needs_review": true
}
```

**Quy tắc xử lý:**
- `matched_factor_id` bị ép bằng enum trong JSON Schema. Nếu model vẫn trả giá trị ngoài danh sách thì Python đổi thành `unknown`.
- `conversion_factor` chỉ được lấy từ thông tin ghi trên chứng từ (`conversion_source` bắt buộc). Không có thì để `null` và người dùng nhập.
- Bắt buộc người dùng duyệt khi: `unknown`, có quy đổi đơn vị (`conversion_factor` khác `null`), hoặc `confidence` khác `high`.
- Quy đổi chuẩn (MWh → kWh, m³ → lít…) dùng bảng hằng số trong Python, không hỏi AI.
- LLM không bao giờ nhận hoặc trả hệ số phát thải.

**Tiêu chí hoàn thành:** 100% đầu ra là `factor_id` có trong registry hoặc `unknown`, không phát sinh `KeyError` ở bước tính. Có test đơn vị kiểm tra trường hợp model trả ID lạ.

---

### Tính năng 3: Soạn diễn giải & gợi ý giảm phát thải cho Báo cáo Word

**Vấn đề:** Báo cáo hiện chỉ có bảng số liệu. SME cần tóm tắt điều hành và hướng hành động để trình lãnh đạo hoặc đối tác.

**Đầu vào:** JSON kết quả Python đã tính xong: tổng tCO₂e, tỷ trọng Scope 1/2, top 3 nguồn phát thải lớn nhất, xu hướng 12 tháng, lĩnh vực hoạt động. Không gửi tên khách hàng, mã số thuế, địa chỉ cho LLM; thay bằng "Cơ sở".

**Luồng web:** Khi người dùng bấm "Tính toán", server tính xong rồi gọi AI #3 (có timeout 30 giây). Nếu AI lỗi/timeout, báo cáo Word vẫn xuất bình thường, không có mục Nhận xét. Giao diện có nút "Soạn lại nhận xét AI" để thử lại.

**Đầu ra bắt buộc (Structured JSON → chèn vào template Word):**

```json
{
  "ai_disclaimer": "Nội dung do AI soạn dựa trên số liệu đã kiểm kê, cần rà soát trước khi ban hành.",
  "executive_summary": "Trong năm 2026, tổng phát thải khí nhà kính đạt ...",
  "hotspot_analysis": [
    "Nguồn phát thải lớn nhất là dầu DO cho lò hơi và máy phát điện, chiếm ...%"
  ],
  "reduction_recommendations": [
    {
      "action": "Tối ưu lịch bảo dưỡng lò hơi và theo dõi định mức tiêu hao dầu DO",
      "target_scope": "Scope 1",
      "difficulty": "Thấp - Trung bình",
      "expected_impact": "Giảm tiêu hao nhiên liệu trực tiếp tại điểm phát thải lớn nhất"
    }
  ]
}
```

**Quy tắc xử lý:**
- Prompt bắt buộc model chỉ dùng con số có trong JSON đầu vào.
- **Python hậu kiểm số liệu**: trích mọi con số trong văn bản AI trả về, so với tập số trong JSON đầu vào (cho phép làm tròn). Có số lạ thì loại đoạn đó hoặc gọi lại một lần, vẫn sai thì bỏ mục Nhận xét.
- `expected_impact` chỉ mô tả định tính, không đưa con số % giảm tự đặt ra.
- Mọi đoạn chèn vào Word kèm nhãn "AI soạn, cần rà soát" (in nghiêng, màu khác).
- Sửa `reporting/report_template_exporter.py` để thêm mục "Nhận xét & Khuyến nghị (AI soạn, cần rà soát)" khi có dữ liệu.

**Tiêu chí hoàn thành:** File Word có mục Nhận xét & Khuyến nghị tiếng Việt mạch lạc, mọi con số khớp 100% với bảng tổng hợp của Python (kiểm bằng test hậu kiểm).

---

### Tính năng 4: Kiểm tra dữ liệu bất thường (AI Data Auditor)

**Vấn đề:** Doanh nghiệp dễ nhập thiếu tháng, nhầm dấu phẩy/chấm thập phân, hoặc nhầm đơn vị (Lít/m³, kWh/MWh), làm sai cả báo cáo.

**Đầu vào:** Bảng khảo sát 12 tháng (sau AI #1, #2 hoặc nhập tay), chạy khi người dùng bấm "Kiểm tra" và tự động trước "Tính toán".

**Cơ chế Hybrid:**

*Lớp Python (tất định, luôn chạy kể cả khi tắt AI):*

| `rule_triggered` | Điều kiện | Mức độ |
|---|---|---|
| `missing_period` | Một nguồn có dữ liệu ở một số tháng nhưng trống tháng khác | high |
| `negative_or_zero` | Giá trị âm, hoặc bằng 0 giữa các tháng có tiêu thụ | high |
| `outlier_spike` | Giá trị > 2 lần trung vị các tháng còn lại của cùng nguồn | high nếu > 3 lần, còn lại medium |
| `outlier_drop` | Giá trị < 0,3 lần trung vị các tháng còn lại | medium |
| `unit_mismatch` | Cùng nguồn nhưng đơn vị khác nhau giữa các tháng | high |
| `magnitude_1000x` | Tỷ lệ với trung vị gần 1000 hoặc 1/1000 (dấu hiệu nhầm kWh/MWh, lít/m³, dấu thập phân) | high |
| `unmapped_factor` | Còn dòng `unknown` chưa được duyệt | high |

*Lớp AI (chỉ khi AI bật):* nhận danh sách cờ từ Python + bảng tóm tắt, viết lại `message` và `suggestion` tiếng Việt dễ hiểu. AI **không thêm hoặc bớt** issue; số lượng issue đầu ra phải bằng đầu vào. Khi tắt AI, dùng câu mẫu soạn sẵn trong Python.

**Đầu ra bắt buộc:**

```json
{
  "audit_status": "warning",
  "issues": [
    {
      "severity": "high",
      "period": "2026-07",
      "factor_id": "EF-SCOPE1-DIESEL",
      "field": "Dầu DO - lò hơi (lít)",
      "rule_triggered": "outlier_spike",
      "observed_value": 3720.0,
      "baseline_median": 1240.0,
      "message": "Lượng dầu DO tháng 07/2026 cao gấp 3 lần trung vị các tháng khác.",
      "suggestion": "Đối chiếu lại hóa đơn tháng 07, kiểm tra nhập thừa chữ số 0 hoặc gộp 2 hóa đơn."
    }
  ]
}
```

- `audit_status` ∈ {`ok`, `warning`, `error`}. Có issue `high` thì là `error` và giao diện yêu cầu người dùng xác nhận "Tôi đã kiểm tra" trước khi cho tính.
- `observed_value`, `baseline_median` do Python điền, AI không được sửa.

**Tiêu chí hoàn thành:** Trong file test, sửa 1 tháng tăng gấp 3 lần hoặc xóa trống 1 tháng → hệ thống bắt đúng lỗi và hiện thẻ cảnh báo trên giao diện rà soát, cả khi bật và khi tắt AI.

---

## 4. Kiến trúc Web & Module `ecostream/ai/`

### Sơ đồ triển khai

```
Trình duyệt (index.html)
    │  HTTPS, header X-Org-Key
    ▼
FastAPI (ecostream/app/server.py)  ── 1 instance trên Render/Railway
    ├── Bộ đọc Python (ecostream/ingestion/)
    ├── Worker AI nền (asyncio queue, 1 luồng tuần tự)
    │       └── ecostream/ai/provider.py ──► Gemini API / Groq API
    ├── Engine tính (ecostream/engine/)
    ├── Xuất Excel/Word (ecostream/reporting/)
    └── Ổ đĩa bền vững /data/runs  (file gốc mã hóa, cache AI, kết quả)
```

Pha 1 chạy **1 instance** nên hàng đợi trong bộ nhớ (`asyncio.Queue`) là đủ. Khi job đang chạy mà server khởi động lại, job chuyển sang trạng thái `failed` và người dùng bấm "Thử lại" (kết quả đã xong nằm trong cache nên không tốn quota).

### Cấu trúc module

```
ecostream/ai/
├── __init__.py
├── config.py             # Đọc biến môi trường, is_ai_enabled()
├── provider.py           # Lớp gọi API thống nhất: Gemini, Groq, demo cache, retry, circuit breaker
├── rate_limit.py         # Hạn mức theo org_id / IP, giãn cách request
├── jobs.py               # Hàng đợi job nền + trạng thái job
├── schemas.py            # Pydantic schemas cho 4 tính năng
├── invoice_extractor.py  # Tính năng 1
├── fuel_normalizer.py    # Tính năng 2
├── report_narrator.py    # Tính năng 3 (+ hậu kiểm số liệu)
├── data_auditor.py       # Tính năng 4 (luật Python + diễn giải AI)
└── prompts/              # Prompt tiếng Việt, mỗi tính năng 1 file .md
```

Gọi HTTP tới Gemini/Groq bằng `httpx` (đã có trong `requirements.txt`) để tránh thêm SDK nặng. Thư viện mới cần thêm: `pillow`, `pi-heif` (và `cryptography`, vốn đã dùng nhưng chưa khai báo).

### Endpoint mới

| Method | Đường dẫn | Mục đích |
|---|---|---|
| GET | `/api/ai/status` | AI có bật không, nhà cung cấp, còn bao nhiêu lượt hôm nay, đang Free Tier hay không |
| GET | `/api/survey/runs/{run_id}/ai/job` | Tiến độ job đọc hóa đơn |
| POST | `/api/survey/runs/{run_id}/ai/retry` | Chạy lại job lỗi (dựng lại biểu từ chứng từ gốc đã lưu; tệp đã đọc lấy từ cache) |
| POST | `/api/auth/login`, `/api/auth/logout` | Đăng nhập bằng mã truy cập, cookie phiên HttpOnly |
| DELETE | `/api/survey/runs/{run_id}` | Xóa đợt kiểm kê |
| GET/POST | `/api/ai/demo/samples`, `/api/ai/demo/extract/{tên}` | Dùng thử AI trên ảnh mẫu, công khai, chỉ trả demo cache |
| POST | `/api/survey/runs/{run_id}/ai/approve` | Lưu quyết định duyệt/sửa từng ô AI (ghi `approved_by`, thời điểm) |
| POST | `/api/survey/runs/{run_id}/audit` | Chạy Tính năng 4 |
| POST | `/api/survey/runs/{run_id}/narrative` | Soạn lại Tính năng 3 |

Endpoint hiện có (`/api/survey/prepare`, `/calculate`, `/files/{kind}`…) giữ nguyên, chỉ bổ sung trường AI vào response. Tất cả endpoint đều yêu cầu xác thực.

### Biến môi trường (đặt trong dashboard Render/Railway, không commit)

```env
# Bắt buộc (đã có)
ECOSTREAM_API_KEY=...                 # khóa quản trị, >= 16 ký tự
ECOSTREAM_ENCRYPTION_KEY=...          # Fernet key mã hóa file gốc
ECOSTREAM_RUNS_DIR=/data/runs         # trỏ vào ổ đĩa bền vững
ECOSTREAM_ALLOWED_ORIGINS=https://ecostream.example.com
ECOSTREAM_ORG_KEYS=org_demo:khoa_truy_cap_1,org_abc:khoa_truy_cap_2   # Pha 1

# AI
AI_ENABLED=true
AI_PRIMARY_PROVIDER=gemini
AI_FALLBACK_PROVIDER=groq
GEMINI_API_KEY=...
GROQ_API_KEY=...
AI_VISION_MODEL=gemini-2.5-flash      # kiểm tra tên model còn hiệu lực trước khi deploy
AI_FAST_MODEL=gemini-2.5-flash-lite
AI_REPORT_MODEL=gemini-2.5-flash
AI_FREE_TIER=true                     # bật banner cảnh báo dữ liệu giả lập
AI_DEMO_CACHE=true
AI_MIN_INTERVAL_SECONDS=2
AI_REQUEST_TIMEOUT_SECONDS=30
AI_MAX_CALLS_PER_ORG_PER_DAY=50
AI_MAX_CALLS_PER_IP_PER_HOUR=20
```

### Lưu ý khi deploy lên Render/Railway

- **Ổ đĩa bền vững là bắt buộc.** Gói free của Render không có persistent disk: mỗi lần deploy/restart sẽ mất `runs/` và cache AI. Chọn một trong hai: gói có Disk/Volume (Render Disk, Railway Volume) mount vào `/data`, hoặc chấp nhận dữ liệu tạm và ghi rõ trên giao diện "Kết quả được giữ tối đa 24 giờ, hãy tải file về ngay".
- **Cold start.** Gói free ngủ sau một thời gian không có truy cập, lần mở đầu mất khoảng 30–60 giây. Trước buổi demo, mở web trước vài phút hoặc dùng gói trả phí thấp nhất.
- **Timeout HTTP.** Không xử lý 12 hóa đơn trong một request; luôn dùng job nền + polling.
- **HTTPS** do Render/Railway cung cấp sẵn. Cập nhật `render.yaml` thêm các biến AI với `sync: false`.
- **Một codebase duy nhất.** Trang giới thiệu là route `/` (hoặc site tĩnh riêng) có nút "Dùng thử" dẫn tới `/app`. Khung "Dùng thử AI đọc hóa đơn mẫu" chỉ cho chọn **hóa đơn mẫu có sẵn** (không cho upload tự do), trả từ demo cache, không tốn quota và không cần đăng nhập.

---

## 5. Lộ trình Triển khai 2 Pha

### Pha 1 — 4 tính năng AI trên Web cho Demo/Deadline (ưu tiên số 1)

1. **Dọn phần offline/desktop**: xóa `scripts/desktop_launcher.py`, `scripts/build_desktop_app.py`, `scripts/installer_windows.iss`, `build_windows_exe.bat`, `EcoStream.spec`, `requirements-desktop.txt`, `.github/workflows/build-desktop.yml`; bỏ nhánh `LOCALAPPDATA` trong `server.py`; xóa mục desktop trong `README.md` và `HUONG_DAN_DEPLOY_FREE.md`.
2. **Xác thực theo `org_id`**: đọc `ECOSTREAM_ORG_KEYS`, mỗi run gắn `org_id`, chỉ org sở hữu mới xem/tải được run đó. Màn hình nhập mã truy cập trên `index.html`.
3. **Nền AI**: `config.py`, `provider.py` (Gemini + fallback Groq + demo cache + circuit breaker), `schemas.py`, `rate_limit.py`, `jobs.py`, `GET /api/ai/status`.
4. **Tính năng 1 + 2**: nối vào `/api/survey/prepare`, cho phép ảnh `.png/.jpg/.heic`, tô xanh ô AI điền, tô vàng ô cần rà soát, nút "Xem nguồn", lưu quyết định duyệt.
5. **Tính năng 4**: luật Python trước (chạy được khi tắt AI), rồi lớp AI diễn giải; thẻ cảnh báo trên giao diện rà soát.
6. **Tính năng 3**: gắn vào bước "Tính toán" và `report_template_exporter.py`, kèm hậu kiểm số liệu.
7. **Công tắc AI cho từng run** (mặc định theo `AI_ENABLED`), banner Free Tier, checkbox đồng ý gửi dữ liệu cho nhà cung cấp AI.
8. **Test**: schema hợp lệ, `factor_id` lạ → `unknown`, luật auditor (gấp 3, trống tháng, nhầm 1000 lần), hậu kiểm số liệu Tính năng 3, chạy toàn luồng với `AI_ENABLED=false`. Provider được mock nên test không gọi mạng.
9. **Deploy** lên Render hoặc Railway có ổ bền vững, chạy thử bộ chứng từ mẫu trong `data/`, cập nhật `README.md`, `HUONG_DAN_SU_DUNG_WEB.md`, `CHANGELOG.md`.

### Pha 2 — Bảo mật & Vận hành Thật (sau Deadline)

- Chuyển sang Paid Tier (Gemini Paid hoặc Claude Haiku) có cam kết không dùng dữ liệu đầu vào để huấn luyện; tắt `AI_FREE_TIER`.
- Tài khoản người dùng thật (email + mật khẩu hoặc đăng nhập Google), phân quyền multi-tenant cho đơn vị tư vấn quản lý nhiều doanh nghiệp.
- Chuyển lưu trữ sang cơ sở dữ liệu (PostgreSQL) + object storage (S3-compatible) thay cho thư mục `runs/`, hàng đợi job bằng Redis để chạy nhiều instance.
- Che thông tin định danh (PII redaction) trước khi gửi LLM: tên, mã số thuế, địa chỉ, số điện thoại trên hóa đơn.
- Mã hóa `survey_metadata.json`, audit log chi tiết (model, input_hash, output, approved_by, timestamp), chính sách tự xóa dữ liệu sau N ngày.
- Hạn mức chi phí theo `org_id`, dashboard theo dõi số lượt gọi và chi phí AI.

---

## 6. Riêng tư & Cập nhật Tài liệu Bắt buộc

**Sửa `README.md`:**
- Bỏ câu "Ứng dụng không gửi chứng từ tới dịch vụ AI bên ngoài (Gemini, OpenAI…) và không cần khóa API", thay bằng: *"EcoStream chạy trên web. Chứng từ được tải lên và lưu (đã mã hóa) trên máy chủ EcoStream. Khi bật chế độ AI, nội dung PDF scan/ảnh hóa đơn và các dòng hàng hóa được gửi qua API của nhà cung cấp LLM đã cấu hình (mặc định Google Gemini) để trích xuất nháp; phép tính phát thải vẫn do Python thực hiện. Người dùng có thể tắt AI cho từng đợt kiểm kê, khi đó chứng từ không được gửi tới bên thứ ba."*
- Xóa mục "Chạy không cần Internet" và hướng dẫn cài bản desktop; thay bằng link web và hướng dẫn chạy server để phát triển.

**Banner chế độ Free Tier (hiện khi `AI_FREE_TIER=true`):**
> ⚠️ Chế độ AI đang dùng gói miễn phí. Theo chính sách của nhà cung cấp, dữ liệu gửi ở gói miễn phí có thể được dùng để cải thiện sản phẩm. **Chỉ dùng dữ liệu giả lập/kiểm thử, không tải lên hóa đơn chứa thông tin thật của khách hàng.**

**Đồng ý trước khi gửi:** lần đầu bật AI trong một run, người dùng phải tích "Tôi đồng ý gửi nội dung chứng từ tới nhà cung cấp AI để trích xuất nháp". Lưu lại thời điểm đồng ý trong metadata của run.

**Lưu trữ & xóa:** ghi rõ trên giao diện thời gian giữ dữ liệu trên server và có nút "Xóa đợt kiểm kê này" để xóa file gốc, cache AI và kết quả.
