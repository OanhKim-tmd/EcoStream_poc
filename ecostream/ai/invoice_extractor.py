"""Feature 1: read scanned PDFs and photographed invoices into a reviewable draft."""
from __future__ import annotations

import io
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


def prepare_attachment(filename: str, data: bytes) -> Attachment:
    """Normalise an upload for the vision model (HEIC→JPEG, downscale, page cap)."""
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        import pypdf
        pages = len(pypdf.PdfReader(io.BytesIO(data)).pages)
        limit = get_config().max_pdf_pages
        if pages > limit:
            raise AIUnavailable(f"PDF scan có {pages} trang, vượt giới hạn {limit} trang cho AI; hãy tách tệp")
        return Attachment(data, "application/pdf")
    try:
        from PIL import Image, ImageOps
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
            image = ImageOps.exif_transpose(image).convert("RGB")
            image.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE))
            out = io.BytesIO()
            image.save(out, format="JPEG", quality=85)
        return Attachment(out.getvalue(), "image/jpeg")
    except AIUnavailable:
        raise
    except Exception as exc:
        raise AIUnavailable(f"Không mở được ảnh {filename}: {type(exc).__name__}") from exc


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
                    quota: Optional[QuotaContext] = None) -> tuple[InvoiceExtraction, list[str], Optional[int], CallMeta]:
    attachment = prepare_attachment(filename, data)
    extraction, meta = get_provider().generate_json(
        task="invoice", system=load_prompt("invoice_extractor"),
        prompt=f"Tệp: {filename}. Hãy trích xuất theo đúng schema.",
        schema=INVOICE_JSON_SCHEMA, response_model=InvoiceExtraction, tier="vision",
        attachments=[attachment], cache_key=sha256_bytes(data), quota=quota,
    )
    extraction, warnings, month = postprocess(extraction, reporting_year)
    return extraction, warnings, month, meta
