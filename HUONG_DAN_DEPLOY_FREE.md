# Triển khai EcoStream

Tài liệu này ghi chú triển khai Docker cho môi trường thử nghiệm. Không có nền tảng nào được bảo đảm miễn phí, luôn sẵn sàng hoặc phù hợp để lưu chứng từ nhạy cảm. Hãy kiểm tra giá, điều khoản, giới hạn tài nguyên và vùng lưu trữ hiện hành của nhà cung cấp.

## Docker

Trong repository có `Dockerfile` và `docker-compose.yml`. Build và chạy:

```bash
docker compose build
docker compose up
```

Compose ánh xạ cổng máy chủ 8000 vào cổng 8000 trong container và mount `runs/` từ máy chủ. Dừng bằng `Ctrl+C`; để chạy nền có thể dùng `docker compose up -d` và dừng bằng `docker compose down`.

Trước khi triển khai:

- **Hai biến bắt buộc.** Server từ chối khởi động trên địa chỉ mạng nếu thiếu một trong hai:
  - `ECOSTREAM_API_KEY`: tối thiểu 16 ký tự. Tạo bằng `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
  - `ECOSTREAM_ENCRYPTION_KEY`: khóa mã hóa file gốc. Tạo bằng `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
  - Đặt bằng secret manager hoặc biến môi trường bảo mật, hoặc tệp `.env` không commit vào Git. Không ghi khóa thật vào compose file. Đổi `ECOSTREAM_ENCRYPTION_KEY` sau này sẽ làm các file đã lưu không còn giải mã được, nên hãy lưu khóa ở nơi an toàn.
- Container chạy bằng user `ecostream` (uid 1000). Thư mục `runs/` trên máy chủ phải ghi được bởi uid 1000 (`sudo chown -R 1000:1000 runs`).
- Đặt reverse proxy/HTTPS, xác thực người dùng và kiểm soát truy cập phù hợp. API key chia sẻ không thay thế phân quyền đa người dùng.
- Bảo vệ ổ lưu trữ `runs/`; dữ liệu tải lên có thể chứa thông tin doanh nghiệp/cá nhân.
- Đánh giá backup, retention, xóa dữ liệu, giám sát lỗi và cập nhật dependency.
- Chạy test và thử bằng dữ liệu không nhạy cảm trước khi mở dịch vụ.

Các cấu hình `render.yaml` và `railway.json` là cấu hình triển khai tùy chọn có trong repository; việc tồn tại của chúng không khẳng định dịch vụ đang được duy trì hay có chi phí bằng 0. Không triển khai trực tiếp lên Internet nếu chưa hoàn tất các biện pháp bảo mật ở trên.

## Render / Railway (bản web chính thức)

EcoStream chỉ còn bản web: app và trang giới thiệu dùng chung một codebase và một module `ecostream/ai/`.

1. Tạo service từ repository (Render đọc `render.yaml`, Railway đọc `railway.json`; cả hai build bằng `Dockerfile`).
2. Đặt biến môi trường trong dashboard (mẫu đầy đủ ở `.env.example`):
   - Bắt buộc: `ECOSTREAM_API_KEY`, `ECOSTREAM_ENCRYPTION_KEY`, `ECOSTREAM_ORG_KEYS` (mỗi doanh nghiệp một mã), `ECOSTREAM_ALLOWED_ORIGINS`, `ECOSTREAM_TRUST_PROXY=true`.
   - AI (tùy chọn): `AI_ENABLED=true`, `GEMINI_API_KEY` (Google AI Studio), `GROQ_API_KEY` (dự phòng cho tác vụ chỉ có chữ), tên model `AI_VISION_MODEL`, `AI_FAST_MODEL`, `AI_REPORT_MODEL`. Kiểm tra tên model và hạn mức Free Tier hiện hành trước khi deploy. Khóa API chỉ nằm ở server, trình duyệt không bao giờ nhận. Chỉ cần đặt một lần: người dùng cuối không nhập khóa, chỉ thấy ô "Dùng AI" (tích sẵn khi `AI_DEFAULT_ON=true`) và ô đồng ý.
3. **Ổ đĩa bền vững.** Gói free của Render không có disk: mỗi lần deploy/restart sẽ mất `runs/` và cache AI. Dùng gói có Disk (Render) hoặc Volume (Railway) mount vào `/data`, đặt `ECOSTREAM_RUNS_DIR=/data/runs`, và bảo đảm thư mục ghi được bởi uid 1000. Nếu chấp nhận dữ liệu tạm, nhắc người dùng tải file về ngay sau khi tính.
4. **Cold start.** Gói free ngủ khi không có truy cập; lần mở đầu mất khoảng 30–60 giây. Trước buổi demo, mở web trước vài phút. Đặt `AI_DEMO_CACHE=true` để ảnh mẫu trong `data/ai_demo_samples/` luôn có kết quả ngay cả khi mạng hội trường chập chờn hoặc hết quota.
5. **Job nền.** AI đọc chứng từ trong một luồng nền của chính tiến trình web, nên chạy **1 instance**. Nếu máy chủ khởi động lại khi job đang chạy, job báo lỗi và người dùng bấm "Thử lại" (tệp đã đọc xong lấy từ cache, không tốn quota).
6. Sau khi deploy: đăng nhập bằng một mã trong `ECOSTREAM_ORG_KEYS`, chạy thử với ảnh mẫu và bộ `data/dataset_01_ecogarment_2026/inputs/`, xem `/api/ai/status`.

### Free Tier và dữ liệu thật

Ở gói miễn phí, nhà cung cấp có thể dùng dữ liệu gửi lên để cải thiện sản phẩm. Khi `AI_FREE_TIER=true`, giao diện hiện cảnh báo chỉ dùng dữ liệu giả lập. Trước khi nhận chứng từ thật của doanh nghiệp: chuyển sang gói trả phí có cam kết không dùng dữ liệu để huấn luyện, đặt `AI_FREE_TIER=false`, và rà soát chính sách lưu trữ/xóa dữ liệu.

### Đã gỡ: bản desktop

Bản desktop (PyInstaller, pywebview, bộ cài Windows/macOS, workflow `build-desktop.yml`) đã bị gỡ: EcoStream chỉ còn chạy trên web.
