"""Generate fictional "photographed" invoices + their pre-computed AI results (AI_DEMO_CACHE).

Everything here is synthetic demo data (names, tax codes and numbers are invented).
The demo cache lets a live presentation run with no network/quota: when an uploaded
file's SHA-256 matches a sample, the stored JSON is returned instead of calling Gemini.

    python scripts/generate_ai_demo_samples.py [--font /path/to/DejaVuSans.ttf]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "data" / "ai_demo_samples"
CACHE = ROOT / "data" / "ai_demo_cache"
DEFAULT_FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "C:/Windows/Fonts/arial.ttf",
                 "/Library/Fonts/Arial Unicode.ttf"]

INVOICES = [
    {
        "file": "anh_hoa_don_xang_dau_thang_03_2026.jpg",
        "title": "HÓA ĐƠN GIÁ TRỊ GIA TĂNG",
        "lines_head": ["CỬA HÀNG XĂNG DẦU DEMO SỐ 01 (DỮ LIỆU GIẢ LẬP)", "Ký hiệu: 1C26TDM  -  Số: 0000315",
                       "Ngày 18 tháng 03 năm 2026", "Đơn vị mua: CÔNG TY DEMO ECOSTREAM (giả lập)"],
        "rows": [("1", "Dầu Điêzen DO 0,05S (Máy phát điện & Lò hơi)", "Lít", "1.240,00"),
                 ("2", "Xăng RON 95-III (Đội xe vận tải)", "Lít", "312,50")],
        "result": {"document_type": "fuel_invoice", "billing_period": "2026-03", "items": [
            {"raw_description": "Dầu Điêzen DO 0,05S (Máy phát điện & Lò hơi)", "quantity": 1240.0, "unit": "Lít",
             "confidence": "high", "source_location": "Trang 1, dòng 1 bảng hàng hóa", "needs_review": False},
            {"raw_description": "Xăng RON 95-III (Đội xe vận tải)", "quantity": 312.5, "unit": "Lít",
             "confidence": "high", "source_location": "Trang 1, dòng 2 bảng hàng hóa", "needs_review": False}]},
    },
    {
        "file": "anh_hoa_don_dien_thang_04_2026.jpg",
        "title": "HÓA ĐƠN TIỀN ĐIỆN",
        "lines_head": ["CÔNG TY ĐIỆN LỰC DEMO (DỮ LIỆU GIẢ LẬP)", "Kỳ: 1 (Từ ngày 01/04/2026 đến ngày 30/04/2026)",
                       "Khách hàng: CÔNG TY DEMO ECOSTREAM (giả lập)", "Mã khách hàng: PD00000000"],
        "rows": [("1", "Điện năng tác dụng - giờ bình thường", "kWh", "28.400"),
                 ("2", "Điện năng tác dụng - giờ cao điểm", "kWh", "9.150"),
                 ("3", "Điện năng tác dụng - giờ thấp điểm", "kWh", "10.050"),
                 ("", "Cộng điện năng tác dụng (Ap)", "kWh", "47.600")],
        "result": {"document_type": "electricity_invoice", "billing_period": "2026-04", "items": [
            {"raw_description": "Cộng điện năng tác dụng (Ap) - điện mua lưới", "quantity": 47600.0, "unit": "kWh",
             "confidence": "high", "source_location": "Trang 1, dòng Cộng điện năng tác dụng", "needs_review": False}]},
    },
]


def find_font(explicit: str | None) -> str:
    for candidate in ([explicit] if explicit else []) + DEFAULT_FONTS:
        if candidate and Path(candidate).is_file():
            return candidate
    raise SystemExit("Không tìm thấy font TTF có dấu tiếng Việt; truyền --font")


def render(invoice: dict, font_path: str, seed: int) -> Image.Image:
    rng = random.Random(seed)
    big, normal = ImageFont.truetype(font_path, 34), ImageFont.truetype(font_path, 24)
    img = Image.new("RGB", (1240, 900), (250, 248, 240))
    draw = ImageDraw.Draw(img)
    y = 50
    for text in invoice["lines_head"][:1]:
        draw.text((60, y), text, font=normal, fill=(30, 30, 30)); y += 45
    draw.text((330, y), invoice["title"], font=big, fill=(150, 20, 20)); y += 70
    for text in invoice["lines_head"][1:]:
        draw.text((60, y), text, font=normal, fill=(30, 30, 30)); y += 40
    y += 20
    cols = (60, 130, 830, 960, 1180)
    draw.rectangle((cols[0], y, cols[-1], y + 45), outline=(60, 60, 60), width=2)
    for x, head in zip(cols, ("STT", "Tên hàng hóa, dịch vụ", "ĐVT", "Số lượng")):
        draw.text((x + 10, y + 10), head, font=normal, fill=(20, 20, 20))
    y += 45
    for row in invoice["rows"]:
        draw.rectangle((cols[0], y, cols[-1], y + 50), outline=(90, 90, 90), width=1)
        for x, value in zip(cols, row):
            draw.text((x + 10, y + 12), value, font=normal, fill=(20, 20, 20))
        y += 50
    draw.text((60, y + 40), "DỮ LIỆU GIẢ LẬP — CHỈ DÙNG ĐỂ DEMO", font=normal, fill=(180, 60, 60))
    # Make it look photographed: slight rotation, blur and grain.
    img = img.rotate(rng.uniform(-1.6, 1.6), expand=True, fillcolor=(205, 200, 190))
    img = img.filter(ImageFilter.GaussianBlur(0.7))
    pixels = img.load()
    for _ in range(9000):
        x, yy = rng.randrange(img.width), rng.randrange(img.height)
        shade = rng.randrange(150, 230)
        pixels[x, yy] = (shade, shade, shade)
    return img


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--font")
    args = parser.parse_args()
    font = find_font(args.font)
    SAMPLES.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    for seed, invoice in enumerate(INVOICES, 1):
        path = SAMPLES / invoice["file"]
        render(invoice, font, seed).save(path, format="JPEG", quality=82)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        (CACHE / f"invoice_{digest}.json").write_text(json.dumps(invoice["result"], ensure_ascii=False, indent=2),
                                                      encoding="utf-8")
        print(f"{path.relative_to(ROOT)} → invoice_{digest[:12]}….json")


if __name__ == "__main__":
    main()
