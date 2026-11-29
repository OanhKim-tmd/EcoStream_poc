# EcoStream

**EcoStream** là ứng dụng web thử nghiệm hỗ trợ thu thập chứng từ, điền biểu khảo sát kiểm kê khí nhà kính cấp cơ sở, tính toán một phần Scope 1/2 và xuất bản nháp đối soát. Dự án được xây dựng dựa trên các biểu mẫu và tài liệu tham khảo về kiểm kê KNK tại Việt Nam trong `data/test_documents/`.

> Đây là công cụ hỗ trợ xử lý dữ liệu, không thay thế chuyên gia kiểm kê, quy trình MRV, thẩm định độc lập hay tư vấn pháp lý. Kết quả phải được cơ sở kiểm tra với chứng từ gốc, hệ số và phương pháp áp dụng cho kỳ báo cáo trước khi sử dụng chính thức.

## Phạm vi hoạt động hiện tại

Luồng khảo sát chính:

1. Tải chứng từ lên giao diện web và khai báo doanh nghiệp, cơ sở, năm báo cáo.
2. EcoStream nhận dạng một số dòng dữ liệu hoạt động từ định dạng được hỗ trợ, tạo bản sao biểu khảo sát và ghi lại tệp đã/chưa dùng cùng cảnh báo.
3. Người dùng rà soát, bổ sung hoặc sửa biểu khảo sát trong giao diện/tệp Excel.
4. Chạy tính toán từ biểu đã rà soát và tải xuống workbook kiểm kê cùng báo cáo Word dự thảo.

Phạm vi tính hiện thực hiện là **một phần các nguồn Scope 1 và Scope 2 được ánh xạ giữa biểu khảo sát và workbook kiểm kê**. Không coi các ô không có dữ liệu là số 0; ứng dụng không tự suy diễn lượng tiêu thụ, không nội suy tháng thiếu và không tự tính mức giảm nhẹ/hạn ngạch khi thiếu dữ liệu, phương pháp và bằng chứng cần thiết.

EcoStream chạy dưới dạng **một ứng dụng web** (không còn bản desktop/offline). Không có gói Pro, mã bản quyền hay watermark; mỗi doanh nghiệp đăng nhập bằng mã truy cập do quản trị viên cấp. Mọi tệp kết quả đều tải được ngay sau khi tính.

### Nhiên liệu được tính vào tổng phát thải

Chỉ nhiên liệu có **hệ số phát thải riêng** trong EcoStream mới được cộng vào tổng: than (antraxit, bitum, sub-bitum, than trộn), dầu DO, dầu FO, xăng, khí tự nhiên, LPG và điện lưới.

Các nhiên liệu sau vẫn được ghi vào biểu khảo sát nhưng **chưa được cộng vào tổng** và được liệt kê "CHƯA TÍNH" trong cảnh báo và báo cáo:

- Sinh khối (gỗ, than củi, bã mía, trấu, rơm rạ, viên nén, biogas, nhiên liệu sinh học lỏng). Theo IPCC 2006, CO₂ từ sinh khối được báo cáo riêng, còn CH₄/N₂O cần hệ số riêng.
- Chất thải dùng làm nhiên liệu, than bùn, LNG, dầu hỏa và các sản phẩm dầu mỏ khác. EcoStream chưa có hệ số riêng cho các loại này.

Phiên bản trước mượn hệ số than, diesel hoặc LPG cho các nhiên liệu này, khiến kết quả sai. Cách làm đó đã bị bỏ: chuyên gia cần bổ sung hệ số trước khi các nguồn này được tính.

Cột mã vật tư, nhiệt trị, thiết bị và nhà cung cấp trong sheet 1.1 chỉ được điền từ chứng từ hoặc do người dùng nhập; ứng dụng không tự điền giá trị mẫu.

### Cách EcoStream đọc chứng từ

Chứng từ **có lớp chữ** (Excel, Word, CSV, PDF có chữ như hóa đơn điện tử) luôn được đọc bằng quy tắc cố định trên máy chủ:

- **Microsoft MarkItDown** và **pypdf** chuyển Excel, Word, PDF thành văn bản có cấu trúc.
- **Bộ nhận dạng theo quy tắc** xác định loại nhiên liệu, kỳ hóa đơn, lượng, đơn vị và loại bỏ hóa đơn trùng.

**PDF scan và ảnh chụp hóa đơn** (`.png`, `.jpg`, `.heic`) chỉ được đọc khi bật **chế độ AI** cho lượt kiểm kê (xem mục "Tính năng AI"). Khi tắt AI, các tệp này vẫn được nhận và lưu, nhưng ứng dụng cảnh báo để người dùng nhập tay ở bước rà soát.

Phép tính phát thải (lượng × hệ số) luôn là **tất định** bằng Python, không dùng mô hình ngôn ngữ, nên cùng dữ liệu luôn cho cùng kết quả và kiểm tra lại được từng dòng.

**Quyền riêng tư:** chứng từ được tải lên và lưu (đã mã hóa) trên máy chủ EcoStream. Khi người dùng bật chế độ AI, nội dung PDF scan/ảnh hóa đơn và các dòng hàng hóa được gửi qua API của nhà cung cấp LLM đã cấu hình (mặc định Google Gemini, dự phòng Groq) để trích xuất bản nháp; phép tính phát thải vẫn do Python thực hiện. Người dùng có thể tắt AI cho từng đợt kiểm kê, khi đó chứng từ không được gửi tới bên thứ ba. Ở gói miễn phí (Free Tier) của nhà cung cấp, dữ liệu có thể được dùng để cải thiện sản phẩm: chỉ dùng dữ liệu giả lập/kiểm thử ở chế độ này.

### Tính năng AI (tùy chọn)

Nguyên tắc: **AI đề xuất, người dùng duyệt, Python tính.** Mã nằm trong `ecostream/ai/`, mọi lời gọi API đi qua `ecostream/ai/provider.py`.

| # | Tính năng | Cách hoạt động |
| --- | --- | --- |
| 1 | Đọc PDF scan & ảnh hóa đơn | Trước khi gửi, người dùng **tô đen thông tin nhạy cảm** (tên, mã số thuế, địa chỉ, SĐT) trên ảnh xem trước; máy chủ EcoStream xóa các vùng đó rồi mới gửi ảnh cho AI (PDF scan được chuyển thành ảnh từng trang). Job chạy nền, đọc từng tệp (cách nhau `AI_MIN_INTERVAL_SECONDS`). Ô AI điền tô **xanh**; ô độ chắc thấp để trống, tô **vàng**. |
| 2 | Chuẩn hóa nhiên liệu & đơn vị | Python nhận dạng trước; chỉ dòng chưa rõ mới hỏi AI. AI chỉ được chọn `factor_id` có trong `ecostream/factors/database.py` hoặc `unknown`, và chỉ trích quy cách in trên chứng từ (vd. "bình 12kg"); **Python làm phép nhân**. |
| 3 | Nhận xét & khuyến nghị cho báo cáo Word | AI chỉ nhận số liệu Python đã tính (không có tên, địa chỉ doanh nghiệp). Python soát mọi con số trong văn bản; câu có số lạ bị loại. Mục 5 của báo cáo Word gắn nhãn "AI soạn, cần rà soát". |
| 4 | Kiểm tra dữ liệu bất thường | Luật Python (thiếu tháng, giá trị 0 bất thường, tăng/giảm đột biến so với trung vị, lệch ~1000 lần, lệch đơn vị, dòng chưa nhận dạng) **luôn chạy**, kể cả khi tắt AI. AI chỉ viết lại câu cảnh báo, không được thêm/bớt cảnh báo. |

Ràng buộc trong luồng:

- Còn ô AI chưa duyệt thì không tính được. Sửa giá trị một ô AI rồi lưu cũng tính là đã duyệt ô đó.
- Có cảnh báo mức cao thì giao diện yêu cầu tích "Tôi đã kiểm tra" trước khi tính.
- Vùng che lưu trong `survey_metadata.json` (để chạy lại job dùng đúng vùng che) và số vùng che ghi trong nhật ký AI. Bản gốc vẫn lưu mã hóa trên máy chủ EcoStream; nhà cung cấp AI chỉ nhận bản đã che. PDF có chữ không bao giờ được gửi cho AI.
- Kết quả AI được lưu kèm nhà cung cấp, model, hash đầu vào và thời điểm (`runs/<run_id>/intermediate/ai_extraction.json`, `ai_review.json` ghi người duyệt).
- Tắt AI (`AI_ENABLED=false`), thiếu khóa API, hết lượt hoặc nhà cung cấp lỗi: ứng dụng chạy đầy đủ luồng không AI.
- Chống chạm giới hạn Free Tier: cache theo SHA-256 của tệp, hàng đợi tuần tự, hạn mức theo doanh nghiệp/ngày và theo IP/giờ, tạm ngắt nhà cung cấp sau 3 lỗi liên tiếp.
- `AI_DEMO_CACHE=true`: tệp trùng với ảnh mẫu trong `data/ai_demo_samples/` được trả kết quả lưu sẵn (`data/ai_demo_cache/`), không cần mạng hay khóa API. Tạo lại bằng `python scripts/generate_ai_demo_samples.py`. Endpoint công khai `/api/ai/demo/samples` và `/api/ai/demo/extract/{tên}` dùng cho khung "Dùng thử" mà không gọi API.

**Bật AI:** người dùng web không cần làm gì ngoài tích ô đồng ý; quản trị viên bật AI một lần trên máy chủ. Trên Render/Railway, đặt `AI_ENABLED=true` và `GEMINI_API_KEY` trong mục Environment của dashboard. Chạy trên máy: sao chép `.env.example` thành `.env` (đã nằm trong `.gitignore`), điền giá trị, rồi chỉ cần `python -m ecostream.app`: server tự đọc `.env` và không ghi đè biến môi trường đã đặt sẵn. `AI_DEFAULT_ON=true` (mặc định) làm ô "Dùng AI" được tích sẵn; người dùng vẫn bỏ tích được và vẫn phải tự tích đồng ý gửi chứng từ.

Tên model đặt qua biến môi trường (`AI_VISION_MODEL`, `AI_FAST_MODEL`, `AI_REPORT_MODEL`…), xem `.env.example`. Kiểm tra tên model và hạn mức Free Tier còn hiệu lực trước khi deploy.

### Đã gỡ: pipeline multi-agent cũ

Pipeline multi-agent cũ (`ecostream/agents/`, `.claude/agents/`, `.claude/workflows/`, `ecostream/extraction/`, `orchestrator/pipeline.py`, `cli.py`, các endpoint `/api/demo`, `/api/upload`, `/api/export/*`, `/api/report/*`) đã được xóa khỏi mã nguồn. Sản phẩm hiện tại chỉ có **luồng khảo sát** mô tả trong tài liệu này. Trang `/monitor` vẫn đọc các run trong `runs/` qua `/api/orchestrator/runs`.

## Truy cập và triển khai

Người dùng cuối dùng EcoStream qua trình duyệt tại địa chỉ web của bản triển khai (Render, Railway hoặc Docker), đăng nhập bằng mã truy cập của doanh nghiệp. Hướng dẫn triển khai: [HUONG_DAN_DEPLOY_FREE.md](HUONG_DAN_DEPLOY_FREE.md).

## Chạy từ mã nguồn (phát triển)

Yêu cầu: Python 3.10 trở lên. Từ thư mục gốc dự án:

```bash
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m ecostream.app
```

Ứng dụng in địa chỉ máy chủ khi khởi động (thường là `http://127.0.0.1:8000`). Mở địa chỉ đó trong trình duyệt. Dừng máy chủ bằng `Ctrl+C`.

- `/` — giao diện khảo sát và kết quả.
- `/docs` — tài liệu API của luồng khảo sát.

Trang monitor kỹ thuật `/monitor` vẫn có trong mã nguồn để debug pipeline cũ, nhưng không nằm trong luồng người dùng cuối.

Giao diện dùng stylesheet và phông chữ lưu sẵn trong `ecostream/app/static/vendor/`, không tải gì từ CDN.

### Xác thực

- Không đặt khóa nào: chế độ phát triển cục bộ, mọi request đều được phép (server chỉ nghe `127.0.0.1`).
- `ECOSTREAM_API_KEY`: khóa quản trị, xem được mọi doanh nghiệp. Gửi qua header `X-API-Key`.
- `ECOSTREAM_ORG_KEYS="org_a:khoa_a,org_b:khoa_b"`: mỗi doanh nghiệp (`org_id`) một mã truy cập (≥12 ký tự). Trình duyệt đăng nhập qua `/api/auth/login` và nhận cookie phiên HttpOnly (12 giờ); client API gửi header `X-Org-Key`. Mỗi doanh nghiệp chỉ thấy các đợt kiểm kê của mình. Đổi hoặc xóa khóa trong biến môi trường sẽ làm các phiên cũ hết hiệu lực.

Server từ chối nghe trên địa chỉ mạng nếu thiếu `ECOSTREAM_API_KEY` hoặc `ECOSTREAM_ENCRYPTION_KEY`.

## Chứng từ đầu vào

Endpoint khảo sát hiện nhận tối đa 100 tệp (có thể đổi bằng `ECOSTREAM_MAX_SURVEY_FILES`), mỗi tệp tối đa 10 MB, với đuôi `.xlsx`, `.csv`, `.pdf`, `.docx`, `.png`, `.jpg`, `.jpeg`, `.heic`. Chữ ký tệp được kiểm tra (ảnh giả bị từ chối). PDF scan và ảnh chỉ được đọc khi bật AI (tối đa `AI_MAX_PDF_PAGES` trang mỗi PDF scan); khi tắt AI chúng chỉ sinh cảnh báo nhập thủ công. Luôn xem trạng thái và cảnh báo trong giao diện.

Việc tự điền phụ thuộc định dạng và cách trình bày chứng từ. Một số dòng nhiên liệu và điện có tháng, lượng, đơn vị rõ ràng có thể được nhận dạng; chứng từ bố cục khác, thiếu dữ liệu hoặc không được hỗ trợ cần nhập/rà soát thủ công. Không mặc định dữ liệu trong mọi tệp sẽ được trích xuất chính xác.

Đầu ra của luồng khảo sát được lưu dưới `runs/<run_id>/deliverables/`:

- `Bang_khao_sat_da_dien.xlsx` — bản khảo sát để rà soát.
- `GHGs_inventory_da_tinh.xlsx` — workbook kiểm kê đã điền các trường được hỗ trợ.
- `Bao_cao_kiem_ke_KNK.docx` — báo cáo Word dự thảo.

Thư mục `runs/` (hoặc `ECOSTREAM_RUNS_DIR`) là dữ liệu sinh ra khi chạy, không phải mã nguồn. Trên web, trỏ nó vào ổ đĩa bền vững. Người dùng có thể xóa một đợt kiểm kê (chứng từ gốc, bản nháp AI, kết quả) bằng nút "Xóa đợt kiểm kê này" hoặc `DELETE /api/survey/runs/{run_id}`.

## Chạy thử

Có thể dùng bộ dữ liệu giả lập đã có:

```bash
python -m ecostream.app
```

Mở giao diện, điền thông tin cơ sở rồi tải các tệp trong `data/demo_full_2026/` theo hướng dẫn tại `data/demo_full_2026/README.txt`. Để thử AI không cần khóa API: đặt `AI_ENABLED=true AI_DEMO_CACHE=true`, bật AI ở bước 2 và tải các ảnh trong `data/ai_demo_samples/`. Dữ liệu này chỉ phục vụ thử nghiệm, không phải chứng từ thật hay kết quả đã thẩm định. Để tạo lại một số bộ demo, xem các script `scripts/generate_*.py` tương ứng.

## Kiểm thử

```bash
python -m unittest discover -s tests
```

### Sửa giao diện

Giao diện dùng Tailwind CSS build sẵn (`ecostream/app/static/vendor/app.css`) và phông chữ trong `vendor/fonts/`. Nếu thêm class Tailwind mới vào `index.html`, `monitor.html` hoặc `monitor.js`, hãy build lại. Bước này cần Node.js và mạng một lần:

```bash
bash scripts/build_offline_assets.sh
```

## Tài liệu nguồn trong `data/test_documents/`

Thư mục này lưu tài liệu tham khảo và mẫu nghiệp vụ để phát triển/đối chiếu, không phải thư mục đầu vào bắt buộc khi chạy ứng dụng:

| Tệp | Nội dung nhận diện từ tài liệu |
| --- | --- |
| `06.01.2025.-Bang-khao-sat-SLHD-cap-co-so-VN.xlsx` | Biểu khảo sát số liệu hoạt động cấp cơ sở; ứng dụng dùng tệp này làm mẫu khảo sát. |
| `17-btnmt.pdf` | Thông tư 17/2022/TT-BTNMT; tài liệu về kỹ thuật đo đạc, báo cáo, thẩm định giảm nhẹ phát thải và kiểm kê KNK trong lĩnh vực quản lý chất thải. |
| `20.05.25.-IE.-QDPL-Viet-Nam-ve-KK-KNK-Ms.-Huyen.pdf` | Tài liệu trình bày các quy định pháp luật Việt Nam về kiểm kê KNK, do Viện Năng lượng trình bày (05/2025). |
| `20.5.2025.-Dao-tao-KK-KNK-co-so-thuc-hanh.pdf` | Tài liệu hướng dẫn thực hành kiểm kê KNK cấp cơ sở cho nhà máy nhiệt điện than (05/2025). |
| `20.5.2025.-Tong-quan-ppl-theo-IPCC.pdf` | Tài liệu tổng quan phương pháp luận kiểm kê KNK theo hướng dẫn quốc tế và quy định Việt Nam (05/2025). |
| `2.-ND06._GHGs-Report-NS2PC_Final_VN (1).docx` | Báo cáo kiểm kê KNK của một cơ sở/doanh nghiệp; tài liệu tham khảo cấu trúc và nội dung báo cáo. |
| `2. Pham_vi_cong_viec_Bao_cao_ket_qua_giam_nhe_KNK_NMND.docx` | Tài liệu phạm vi công việc báo cáo kết quả giảm nhẹ KNK cho nhà máy nhiệt điện. |
| `Bao_cao_cụ_thể_theo_mau_ND06.docx` | Báo cáo mẫu/tham khảo theo cấu trúc Nghị định 06. |
| `_GHGs-inventory.xlsx` | Workbook kiểm kê KNK mẫu, dùng tham khảo cấu trúc bảng tính. |
| `USTH_Inn 2026_EcoStream - Dịch vụ kiểm kê phân tich phát thải carbon được hỗ trợ bởi nền tảng AI (4).docx` | Tài liệu giới thiệu/đề xuất EcoStream; không phải đặc tả xác nhận mọi tính năng đã triển khai. |

Danh mục trên chỉ mô tả nội dung nhận diện được từ tên và tài liệu; cần đọc bản gốc để xác minh điều khoản, hiệu lực, biểu mẫu và phương pháp. Phần mềm không tự bảo đảm tuân thủ chỉ vì tham chiếu các tài liệu này.

## Cấu trúc chính

```text
ecostream/                 Ứng dụng Python: web, khảo sát, tính toán, ingestion, báo cáo
  app/                     FastAPI và giao diện tĩnh (static/vendor/: CSS và phông chữ đóng gói sẵn)
  ai/                      Lớp AI tùy chọn: provider, schemas, 4 tính năng, prompts/ tiếng Việt
  ingestion/               Đọc/chuyển đổi chứng từ (MarkItDown, pypdf) và biểu mẫu khảo sát
  orchestrator/            survey_pipeline.py: luồng khảo sát; ai_pipeline.py: nối AI vào luồng; state.py: workspace theo run
  reporting/               Tạo workbook/báo cáo
  factors/                  Cơ sở hệ số trong ứng dụng
data/
  test_documents/          Biểu mẫu và tài liệu nguồn tham khảo
  samples/, demo_full_2026/ Dữ liệu mẫu và dữ liệu giả lập
  ai_demo_samples/, ai_demo_cache/ Ảnh hóa đơn giả lập và kết quả AI lưu sẵn cho demo
runs/                      Kết quả phát sinh (được bỏ qua khỏi Git)
tests/                     Kiểm thử tự động
scripts/                    Tiện ích tạo dữ liệu mẫu và build CSS
```

## Ghi chú về phương pháp và pháp lý

Tài liệu nguồn trong repository gồm Thông tư 17/2022/TT-BTNMT và tài liệu đào tạo/tổng quan được lưu trong `data/test_documents/`. Đây là nguồn tham khảo, không phải tư vấn pháp lý hoặc khẳng định về hiệu lực hiện hành. Trước khi lập báo cáo chính thức, cần đối chiếu văn bản pháp luật mới nhất, biểu mẫu có thẩm quyền, ranh giới kiểm kê, hệ số phát thải đúng kỳ và phương pháp áp dụng cho cơ sở.

Các tổng hợp do phần mềm tạo là kết quả xử lý theo dữ liệu đầu vào và logic đang triển khai; không mặc định tương đương kết quả trong workbook tham khảo, không được xem là báo cáo đã thẩm định và không tự động xác nhận điều kiện giảm nhẹ phát thải/hạn ngạch.

## Đóng góp

Chạy test trước khi gửi thay đổi. Không đưa chứng từ, thông tin cá nhân, khóa API, khóa ký hoặc dữ liệu nội bộ của doanh nghiệp vào Git. Đây là phần mềm thương mại, không phải mã nguồn mở. Điều khoản sử dụng xem tại [LICENSE](LICENSE); bản quyền thuộc Vũ Thị Kim Oanh, Phạm Hồng Vân, Phạm Quang Vinh.
