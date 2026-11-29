"""Feature 1: read scanned PDFs and photographed invoices into a reviewable draft."""
from __future__ import annotations

import base64
import io
import json
import re
from pathlib import Path
from typing import Optional

from ecostream.ai.config import get_config, load_prompt
from ecostream.ai.provider import Attachment, AIUnavailable, CallMeta, get_provider, sha256_bytes
from ecostream.ai.rate_limit import QuotaContext
from ecostream.ai.schemas import INVOICE_JSON_SCHEMA, InvoiceExtraction

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".heic", ".heif"}
MAX_IMAGE_EDGE = 2000
_PERIOD_RE = re.compile(r"^(20\d{2})-(0[1-9]|1[0-2])$")


def is_image(filename: str) -> bool:
    return Path(filename).suffix.lower() in IMAGE_EXTENSIONS


def pdf_has_text_layer(data: bytes) -> bool:
    """A PDF is treated as a scan when pypdf extracts (almost) no characters from it."""
    try:
        import pypdf
        reader = pypdf.PdfReader(io.BytesIO(data))
        text = "".join((page.extract_text() or "") for page in reader.pages[:20])
    except Exception:
        return False
    return len(re.sub(r"\s+", "", text)) >= 20


def is_ai_candidate(filename: str, data: bytes) -> bool:
    ext = Path(filename).suffix.lower()
    if ext in IMAGE_EXTENSIONS:
        return True
    return ext == ".pdf" and not pdf_has_text_layer(data)


def image_signature_ok(filename: str, data: bytes) -> bool:
    ext = Path(filename).suffix.lower()
    head = data[:16]
    if ext == ".png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in (".jpg", ".jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext in (".heic", ".heif"):
        return head[4:8] == b"ftyp" and head[8:12] in (b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1", b"heim", b"heis")
    return False


MAX_PREVIEW_EDGE = 1400
MAX_MASKS_PER_PAGE = 40
MASK_PADDING = 0.004  # grow each box slightly so edge pixels of text are covered too

# Page masks: {page_index: [(x, y, w, h), ...]} in fractions (0..1) of the rendered page.
PageMasks = dict


def _open_image(filename: str, data: bytes):
    from PIL import Image, ImageOps
    ext = Path(filename).suffix.lower()
    if ext in (".heic", ".heif"):
        try:
            import pi_heif  # lighter wheel of pillow-heif
            pi_heif.register_heif_opener()
        except ImportError:
            try:
                import pillow_heif
                pillow_heif.register_heif_opener()
            except ImportError as exc:
                raise AIUnavailable("Máy chủ chưa cài thư viện đọc ảnh HEIC") from exc
    Image.MAX_IMAGE_PIXELS = 60_000_000
    with Image.open(io.BytesIO(data)) as image:
        return ImageOps.exif_transpose(image).convert("RGB")


def render_pages(filename: str, data: bytes, max_edge: int = MAX_IMAGE_EDGE) -> list:
    """Render an image or scanned PDF to upright RGB page images (same geometry for preview and AI)."""
    ext = Path(filename).suffix.lower()
    try:
        if ext == ".pdf":
            import pypdfium2 as pdfium
            pdf = pdfium.PdfDocument(data)
            try:
                limit = get_config().max_pdf_pages
                if len(pdf) > limit:
                    raise AIUnavailable(f"PDF scan có {len(pdf)} trang, vượt giới hạn {limit} trang cho AI; hãy tách tệp")
                pages = []
                for index in range(len(pdf)):
                    page = pdf[index]
                    width, height = page.get_size()
                    scale = min(3.0, max_edge / max(width, height, 1))
                    pages.append(page.render(scale=scale).to_pil().convert("RGB"))
                return pages
            finally:
                pdf.close()
        image = _open_image(filename, data)
        image.thumbnail((max_edge, max_edge))
        return [image]
    except AIUnavailable:
        raise
    except Exception as exc:
        raise AIUnavailable(f"Không mở được {filename}: {type(exc).__name__}") from exc


def validate_masks(raw) -> PageMasks:
    """Validate one file's masks from the browser. Raises ValueError on malformed input."""
    if raw in (None, "", {}):
        return {}
    if not isinstance(raw, dict) or len(raw) > 50:
        raise ValueError("vùng che không hợp lệ")
    out: PageMasks = {}
    for page_key, boxes in raw.items():
        page = int(page_key)
        if not 0 <= page < 50 or not isinstance(boxes, list) or len(boxes) > MAX_MASKS_PER_PAGE:
            raise ValueError("vùng che không hợp lệ")
        clean = []
        for box in boxes:
            if not isinstance(box, (list, tuple)) or len(box) != 4:
                raise ValueError("vùng che phải có 4 số x, y, rộng, cao")
            x, y, w, h = (float(v) for v in box)
            if not all(0.0 <= v <= 1.0 for v in (x, y, w, h)) or w <= 0 or h <= 0:
                raise ValueError("tọa độ vùng che phải nằm trong ảnh")
            clean.append((round(x, 5), round(y, 5), round(min(w, 1 - x), 5), round(min(h, 1 - y), 5)))
        if clean:
            out[page] = clean
    return out


def count_masks(masks: Optional[PageMasks]) -> int:
    return sum(len(boxes) for boxes in (masks or {}).values())


def apply_masks(image, boxes) -> None:
    """Paint opaque black boxes onto ``image`` in place."""
    from PIL import ImageDraw
    if not boxes:
        return
    draw = ImageDraw.Draw(image)
    width, height = image.size
    for x, y, w, h in boxes:
        left = max(0, int((x - MASK_PADDING) * width))
        top = max(0, int((y - MASK_PADDING) * height))
        right = min(width, int((x + w + MASK_PADDING) * width) + 1)
        bottom = min(height, int((y + h + MASK_PADDING) * height) + 1)
        draw.rectangle((left, top, right, bottom), fill=(0, 0, 0))


def _jpeg(image, quality: int = 85) -> bytes:
    out = io.BytesIO()
    image.save(out, format="JPEG", quality=quality)
    return out.getvalue()


def prepare_attachments(filename: str, data: bytes, masks: Optional[PageMasks] = None) -> list[Attachment]:
    """Upright, downscaled, REDACTED JPEG pages: the only thing ever sent to the vision model."""
    masks = masks or {}
    attachments = []
    for index, page in enumerate(render_pages(filename, data, MAX_IMAGE_EDGE)):
        apply_masks(page, masks.get(index, []))
        attachments.append(Attachment(_jpeg(page), "image/jpeg"))
    return attachments


def preview_pages(filename: str, data: bytes) -> list[dict]:
    """Pages for the in-browser redaction tool (not stored, not sent to AI)."""
    pages = []
    for page in render_pages(filename, data, MAX_PREVIEW_EDGE):
        encoded = base64.b64encode(_jpeg(page, 80)).decode("ascii")
        pages.append({"data_url": f"data:image/jpeg;base64,{encoded}", "width": page.width, "height": page.height})
    return pages


def postprocess(extraction: InvoiceExtraction, reporting_year: Optional[int]) -> tuple[InvoiceExtraction, list[str], Optional[int]]:
    """Python checks after the model: positive numbers, period inside the reporting year."""
    warnings: list[str] = []
    month: Optional[int] = None
    period = (extraction.billing_period or "").strip()
    match = _PERIOD_RE.match(period)
    if match:
        year, month = int(match.group(1)), int(match.group(2))
        if reporting_year is not None and year != reporting_year:
            warnings.append(f"kỳ {period} không thuộc năm báo cáo {reporting_year}")
            month = None
    else:
        extraction.billing_period = None
        warnings.append("không xác định được kỳ hóa đơn")
    for item in extraction.items:
        if item.confidence == "low":
            item.quantity = None
        if item.quantity is not None and not (0 < item.quantity < 1e10):
            item.quantity = None
        item.needs_review = bool(item.needs_review or item.quantity is None or item.confidence != "high" or month is None)
    return extraction, warnings, month


def extract_invoice(filename: str, data: bytes, reporting_year: Optional[int],
                    quota: Optional[QuotaContext] = None,
                    masks: Optional[PageMasks] = None) -> tuple[InvoiceExtraction, list[str], Optional[int], CallMeta]:
    attachments = prepare_attachments(filename, data, masks)
    original_hash = sha256_bytes(data)
    # Different masks → different content sent → separate cache entry.
    cache_key = original_hash if not masks else sha256_bytes(
        data + json.dumps({str(k): v for k, v in sorted(masks.items())}, sort_keys=True).encode("utf-8"))
    pages = f" ({len(attachments)} trang, theo thứ tự)" if len(attachments) > 1 else ""
    extraction, meta = get_provider().generate_json(
        task="invoice", system=load_prompt("invoice_extractor"),
        prompt=f"Tệp: {filename}{pages}. Hãy trích xuất theo đúng schema.",
        schema=INVOICE_JSON_SCHEMA, response_model=InvoiceExtraction, tier="vision",
        attachments=attachments, cache_key=cache_key, demo_key=original_hash, quota=quota,
    )
    extraction, warnings, month = postprocess(extraction, reporting_year)
    return extraction, warnings, month, meta
