"""FastAPI web service: survey-first workflow (chứng từ → biểu khảo sát → Scope 1/2 → kết quả)."""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import sys
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional

from cryptography.fernet import Fernet
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

import uvicorn

from ecostream.ai.config import DEMO_SAMPLES_DIR, get_config as get_ai_config
from ecostream.ai.invoice_extractor import IMAGE_EXTENSIONS, image_signature_ok, is_ai_candidate
from ecostream.ai.provider import AIUnavailable
from ecostream.ai.rate_limit import QuotaContext, rate_limiter
from ecostream.factors.database import get_factor_database
from ecostream.ingestion.survey_workbook import (
    SURVEY_NAME,
    TEMPLATES,
    SurveyGeneralInfo,
    SurveyValidationError,
)
from ecostream.orchestrator.state import BlackboardWorkspace
from ecostream.orchestrator.survey_pipeline import (
    INVENTORY_FILE,
    REPORT_FILE,
    SURVEY_FILE,
    calculate_survey,
    get_survey_status,
    get_survey_workbook_data,
    prepare_survey,
    save_survey_workbook_data,
)

app = FastAPI(
    title="EcoStream — Kiểm kê khí nhà kính cấp cơ sở",
    description="Luồng khảo sát: chứng từ → biểu khảo sát (rà soát) → Scope 1/2 → workbook kiểm kê và báo cáo Word dự thảo.",
    version="0.3.0",
)

# Web-only deployment: one server process, runs stored under ECOSTREAM_RUNS_DIR
# (mount a persistent disk there on Render/Railway).
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT_ROOT = os.path.dirname(BASE_DIR)
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
SAMPLES_DIR = os.path.join(PROJECT_ROOT, "data", "dataset_03_minimal")
RUNS_DIR = os.environ.get("ECOSTREAM_RUNS_DIR", os.path.join(PROJECT_ROOT, "runs"))


def _validate_safe_identifier(name: str, field_name: str = "identifier") -> str:
    if not name or not re.fullmatch(r"[a-zA-Z0-9_.-]+", name) or ".." in name or "/" in name or "\\" in name:
        raise HTTPException(status_code=400, detail=f"Invalid {field_name}: path traversal detected")
    return name


def _sanitize_upload_filename(raw_filename: str) -> str:
    import unicodedata

    raw = (raw_filename or "").strip()
    if not raw or "/" in raw or "\\" in raw or ".." in raw or "\x00" in raw:
        raise HTTPException(status_code=400, detail="Invalid filename: path traversal detected")
    stem, ext = os.path.splitext(raw)
    normalized = unicodedata.normalize("NFKD", stem.replace("đ", "d").replace("Đ", "D"))
    normalized = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    stem_clean = re.sub(r"[^a-zA-Z0-9_-]+", "_", normalized).strip("_") or "upload"
    ext_clean = re.sub(r"[^a-zA-Z0-9.]+", "", ext.lower())
    return _validate_safe_identifier(f"{stem_clean}{ext_clean}", "filename")


def _verify_safe_path(base_dir: str, filename: str) -> str:
    _validate_safe_identifier(filename, "filename")
    abs_base = os.path.abspath(base_dir)
    target = os.path.abspath(os.path.join(base_dir, filename))
    if os.path.commonpath([abs_base, target]) != abs_base:
        raise HTTPException(status_code=403, detail="Forbidden: path traversal attempt blocked")
    return target


# ── Authentication ───────────────────────────────────────────────────────────
# Admin: ECOSTREAM_API_KEY (sees every org). Organisations (Pha 1: 1 org_id = 1 doanh
# nghiệp): ECOSTREAM_ORG_KEYS="org_a:khoa_a,org_b:khoa_b". Browsers log in once and get
# an HttpOnly signed cookie so <a download> links work; API clients send X-API-Key or
# X-Org-Key. With no key configured (local development) every request is allowed.
SESSION_COOKIE = "ecostream_session"
SESSION_TTL_SECONDS = 12 * 3600
_EPHEMERAL_SESSION_SECRET = secrets.token_hex(32)
_ORG_ID_RE = re.compile(r"[a-zA-Z0-9_-]{1,64}")
MIN_ORG_KEY_LENGTH = 12


@dataclass(frozen=True)
class Principal:
    org_id: str
    is_admin: bool


def _org_keys() -> dict:
    """Map access key → org_id from ECOSTREAM_ORG_KEYS (invalid entries are ignored)."""
    result = {}
    for part in os.environ.get("ECOSTREAM_ORG_KEYS", "").split(","):
        org, sep, key = part.strip().partition(":")
        org, key = org.strip(), key.strip()
        if sep and _ORG_ID_RE.fullmatch(org) and len(key) >= MIN_ORG_KEY_LENGTH:
            result[key] = org
    return result


def _auth_configured() -> bool:
    return bool(os.environ.get("ECOSTREAM_API_KEY")) or bool(_org_keys())


def _key_hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _match_key(candidate: Optional[str]) -> Optional[tuple[Principal, str]]:
    if not candidate:
        return None
    admin_key = os.environ.get("ECOSTREAM_API_KEY")
    if admin_key and secrets.compare_digest(candidate, admin_key):
        return Principal("admin", True), admin_key
    for key, org in _org_keys().items():
        if secrets.compare_digest(candidate, key):
            return Principal(org, False), key
    return None


def _session_secret() -> bytes:
    base = (os.environ.get("ECOSTREAM_SESSION_SECRET") or os.environ.get("ECOSTREAM_ENCRYPTION_KEY")
            or os.environ.get("ECOSTREAM_API_KEY") or _EPHEMERAL_SESSION_SECRET)
    return hashlib.sha256(b"ecostream-session|" + base.encode("utf-8")).digest()


def _make_session(principal: Principal, key: str) -> str:
    payload = {"o": principal.org_id, "a": principal.is_admin, "k": _key_hash(key),
               "e": int(time.time()) + SESSION_TTL_SECONDS}
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii")
    signature = hmac.new(_session_secret(), body.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{body}.{signature}"


def _read_session(token: Optional[str]) -> Optional[Principal]:
    if not token or "." not in token:
        return None
    body, _, signature = token.rpartition(".")
    expected = hmac.new(_session_secret(), body.encode("ascii", "ignore"), hashlib.sha256).hexdigest()
    if not secrets.compare_digest(signature, expected):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(body.encode("ascii")))
    except (ValueError, TypeError):
        return None
    if int(payload.get("e", 0)) < time.time():
        return None
    # A session dies when its key is rotated out of the environment.
    if payload.get("a"):
        admin_key = os.environ.get("ECOSTREAM_API_KEY", "")
        valid = bool(admin_key) and _key_hash(admin_key) == payload.get("k")
    else:
        valid = any(_key_hash(key) == payload.get("k") and org == payload.get("o") for key, org in _org_keys().items())
    return Principal(str(payload.get("o")), bool(payload.get("a"))) if valid else None


def verify_api_key(
    request: Request,
    x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
    x_org_key: Optional[str] = Header(None, alias="X-Org-Key"),
) -> Principal:
    """Resolve the caller (admin, organisation, or open local development)."""
    if not _auth_configured():
        return Principal("public", True)
    matched = _match_key(x_api_key) or _match_key(x_org_key)
    if matched:
        return matched[0]
    session = _read_session(request.cookies.get(SESSION_COOKIE))
    if session:
        return session
    raise HTTPException(status_code=401, detail="Unauthorized: đăng nhập bằng mã truy cập hoặc gửi header X-API-Key",
                        headers={"WWW-Authenticate": "ApiKey"})


def client_ip(request: Request) -> str:
    """Behind Render/Railway's proxy, the last X-Forwarded-For hop is the one the proxy added."""
    if os.environ.get("ECOSTREAM_TRUST_PROXY", "").lower() in ("1", "true", "yes"):
        forwarded = request.headers.get("x-forwarded-for", "")
        hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
        if hops:
            return hops[-1][:64]
    return (request.client.host if request.client else "unknown")[:64]


def _quota(request: Request, principal: Principal) -> QuotaContext:
    return QuotaContext(org_id=principal.org_id, ip=client_ip(request))


def _require_run(run_id: str, principal: Principal) -> str:
    """Return the run directory if ``principal`` may access it (404 otherwise, no existence leak)."""
    _validate_safe_identifier(run_id, "run_id")
    run_dir = os.path.join(RUNS_DIR, run_id)
    if run_id.startswith("_") or not os.path.isdir(run_dir):
        raise HTTPException(status_code=404, detail="Không tìm thấy phiên kiểm kê")
    if not principal.is_admin and _load_tenant_meta(run_dir).get("org_id") != principal.org_id:
        raise HTTPException(status_code=404, detail="Không tìm thấy phiên kiểm kê")
    return run_dir


def _save_tenant_meta(run_dir: str, org_id: Optional[str], user_id: Optional[str]) -> None:
    if org_id or user_id:
        os.makedirs(run_dir, exist_ok=True)
        meta_path = os.path.join(run_dir, "tenant_meta.json")
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump({"org_id": org_id or "public", "user_id": user_id or "anonymous"}, f, ensure_ascii=False, indent=2)


def _load_tenant_meta(run_dir: str) -> dict:
    meta_path = os.path.join(run_dir, "tenant_meta.json")
    if os.path.exists(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            pass
    return {"org_id": "public", "user_id": "anonymous"}


allowed_origins_env = os.environ.get("ECOSTREAM_ALLOWED_ORIGINS", "")
allowed_origins = [origin.strip() for origin in allowed_origins_env.split(",") if origin.strip()] if allowed_origins_env else [
    "http://localhost", "http://localhost:8000", "http://localhost:3000",
    "http://127.0.0.1", "http://127.0.0.1:8000", "http://127.0.0.1:3000",
]
app.add_middleware(CORSMiddleware, allow_origins=allowed_origins, allow_credentials=False,
                   allow_methods=["GET", "POST", "DELETE", "OPTIONS"], allow_headers=["*"])

MAX_SURVEY_FILES = max(1, int(os.environ.get("ECOSTREAM_MAX_SURVEY_FILES", "100")))
MAX_SURVEY_FILE_BYTES = 10 * 1024 * 1024
MAX_SURVEY_TOTAL_BYTES = 50 * 1024 * 1024
MAX_UPLOAD_UNCOMPRESSED_BYTES = 250 * 1024 * 1024
MAX_OFFICE_ARCHIVE_MEMBERS = 20_000
MAX_OFFICE_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_OFFICE_COMPRESSION_RATIO = 100
UPLOAD_BODY_LIMIT = 52 * 1024 * 1024
_BODY_LIMIT_EXCEPTION = type("BodyLimitExceeded", (Exception,), {})


class UploadBodyLimitMiddleware:
    """Reject oversized upload requests before multipart parsing/spooling."""

    def __init__(self, app, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path") != "/api/survey/prepare" or scope.get("method") != "POST":
            await self.app(scope, receive, send)
            return
        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        try:
            declared = int(headers.get(b"content-length", b"0"))
        except ValueError:
            declared = self.max_bytes + 1
        if declared > self.max_bytes:
            await self._reject(send)
            return
        total = 0
        exceeded = False

        async def limited_receive():
            nonlocal total, exceeded
            message = await receive()
            if message["type"] == "http.request":
                total += len(message.get("body", b""))
                if total > self.max_bytes:
                    exceeded = True
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message):
            if exceeded and message["type"] == "http.response.start":
                raise _BODY_LIMIT_EXCEPTION
            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except _BODY_LIMIT_EXCEPTION:
            await self._reject(send)

    async def _reject(self, send):
        body = b'{"detail":"Upload request exceeds 52 MB limit"}'
        await send({"type": "http.response.start", "status": 413, "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


app.add_middleware(UploadBodyLimitMiddleware, max_bytes=UPLOAD_BODY_LIMIT)


def _validate_uploaded_document(path: str, filename: str) -> int:
    """Check signatures and bound Office archive expansion; return uncompressed bytes."""
    ext = os.path.splitext(filename)[1].lower()
    with open(path, "rb") as stream:
        signature = stream.read(8)
    if ext in IMAGE_EXTENSIONS:
        with open(path, "rb") as stream:
            if not image_signature_ok(filename, stream.read(16)):
                raise HTTPException(status_code=422, detail=f"Tệp ảnh không đúng định dạng {ext}: {filename}")
        return 0
    if ext == ".pdf":
        if not signature.startswith(b"%PDF-"):
            raise HTTPException(status_code=422, detail=f"Tệp không phải PDF hợp lệ: {filename}")
        return 0
    if ext == ".csv":
        if b"\x00" in signature:
            raise HTTPException(status_code=422, detail=f"CSV có định dạng nhị phân không hợp lệ: {filename}")
        return 0
    if ext not in (".xlsx", ".docx") or not signature.startswith(b"PK\x03\x04"):
        raise HTTPException(status_code=422, detail=f"Chữ ký tệp không khớp định dạng {ext}: {filename}")
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            total_size = sum(item.file_size for item in members)
            compressed_size = max(1, os.path.getsize(path))
            if (len(members) > MAX_OFFICE_ARCHIVE_MEMBERS or total_size > MAX_OFFICE_UNCOMPRESSED_BYTES
                    or total_size / compressed_size > MAX_OFFICE_COMPRESSION_RATIO):
                raise HTTPException(status_code=413, detail=f"Tệp Office bung quá lớn hoặc nén bất thường: {filename}")
            names = {item.filename for item in members}
            required = {"[Content_Types].xml", "xl/workbook.xml"} if ext == ".xlsx" else {"[Content_Types].xml", "word/document.xml"}
            if not required.issubset(names):
                raise HTTPException(status_code=422, detail=f"Cấu trúc {ext} không hợp lệ: {filename}")
            bad_member = archive.testzip()
            if bad_member:
                raise HTTPException(status_code=422, detail=f"Tệp Office bị hỏng: {filename}")
            return total_size
    except (zipfile.BadZipFile, OSError) as exc:
        raise HTTPException(status_code=422, detail=f"Tệp Office không phải ZIP hợp lệ: {filename}") from exc


# Serve bundled UI assets (offline CSS, fonts, icons).
if os.path.exists(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", response_class=HTMLResponse)
def serve_index():
    index_path = os.path.join(STATIC_DIR, "index.html")
    if os.path.exists(index_path):
        with open(index_path, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    return HTMLResponse("<h2>EcoStream Dashboard UI is being loaded...</h2>")


@app.get("/monitor", response_class=HTMLResponse, dependencies=[Depends(verify_api_key)])
def serve_monitor():
    path = os.path.join(STATIC_DIR, "monitor.html")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    raise HTTPException(status_code=404, detail="monitor.html not found")


@app.get("/monitor.js", dependencies=[Depends(verify_api_key)])
def serve_monitor_js():
    path = os.path.join(STATIC_DIR, "monitor.js")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="monitor.js not found")
    return FileResponse(path, media_type="application/javascript")


@app.get("/api/auth/status")
def get_auth_status(request: Request, x_api_key: Optional[str] = Header(None, alias="X-API-Key"),
                    x_org_key: Optional[str] = Header(None, alias="X-Org-Key")):
    if not _auth_configured():
        return {"auth_required": False, "authenticated": True, "org_id": "public", "is_admin": True,
                "mode": "development_unrestricted"}
    matched = _match_key(x_api_key) or _match_key(x_org_key)
    principal = matched[0] if matched else _read_session(request.cookies.get(SESSION_COOKIE))
    return {"auth_required": True, "authenticated": principal is not None,
            "org_id": principal.org_id if principal else None, "is_admin": bool(principal and principal.is_admin),
            "mode": "production_secured"}


class LoginRequest(BaseModel):
    access_key: str = Field(min_length=1, max_length=256)


_LOGIN_FAILURES: dict = {}
_LOGIN_LOCK = threading.Lock()
LOGIN_MAX_FAILURES = 10
LOGIN_WINDOW_SECONDS = 600


def _is_https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"


@app.post("/api/auth/login")
def login(payload: LoginRequest, request: Request):
    if not _auth_configured():
        return {"authenticated": True, "org_id": "public", "is_admin": True}
    ip, now = client_ip(request), time.time()
    with _LOGIN_LOCK:
        recent = [t for t in _LOGIN_FAILURES.get(ip, []) if now - t < LOGIN_WINDOW_SECONDS]
        _LOGIN_FAILURES[ip] = recent
        if len(recent) >= LOGIN_MAX_FAILURES:
            raise HTTPException(status_code=429, detail="Sai mã quá nhiều lần; thử lại sau 10 phút")
    matched = _match_key(payload.access_key.strip())
    if not matched:
        with _LOGIN_LOCK:
            _LOGIN_FAILURES.setdefault(ip, []).append(now)
        raise HTTPException(status_code=401, detail="Mã truy cập không đúng")
    principal, key = matched
    response = JSONResponse({"authenticated": True, "org_id": principal.org_id, "is_admin": principal.is_admin})
    response.set_cookie(SESSION_COOKIE, _make_session(principal, key), max_age=SESSION_TTL_SECONDS, httponly=True,
                        samesite="strict", secure=_is_https(request), path="/")
    return response


@app.post("/api/auth/logout")
def logout():
    response = JSONResponse({"authenticated": False})
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


# ── AI status & public demo ─────────────────────────────────────────────────
FREE_TIER_NOTICE = ("Chế độ AI đang dùng gói miễn phí. Theo chính sách của nhà cung cấp, dữ liệu gửi ở gói miễn phí "
                    "có thể được dùng để cải thiện sản phẩm. Chỉ dùng dữ liệu giả lập/kiểm thử, không tải lên hóa đơn "
                    "chứa thông tin thật của khách hàng.")


@app.get("/api/ai/status")
def ai_status(principal: Principal = Depends(verify_api_key)):
    cfg = get_ai_config()
    return {
        "enabled": cfg.enabled, "available": cfg.available, "vision_available": cfg.vision_available,
        "network_provider": cfg.has_network_provider, "primary_provider": cfg.primary_provider,
        "fallback_provider": cfg.fallback_provider, "free_tier": cfg.free_tier, "demo_cache": cfg.demo_cache,
        "remaining_today": rate_limiter.remaining_today(principal.org_id, cfg.max_calls_per_org_per_day),
        "free_tier_notice": FREE_TIER_NOTICE if cfg.free_tier else "",
        "default_on": os.environ.get("AI_DEFAULT_ON", "true").strip().lower() in ("1", "true", "yes", "on"),
        "consent_text": "Tôi đồng ý gửi nội dung chứng từ (PDF scan, ảnh hóa đơn, dòng hàng hóa) tới nhà cung cấp AI "
                        "đã cấu hình để trích xuất bản nháp. Phép tính phát thải vẫn do EcoStream thực hiện.",
    }


def _demo_samples() -> list:
    if not DEMO_SAMPLES_DIR.is_dir():
        return []
    return sorted(p for p in DEMO_SAMPLES_DIR.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS | {".pdf"})


@app.get("/api/ai/demo/samples")
def ai_demo_samples():
    """Public: sample invoices whose AI result is pre-computed (no LLM call, no login)."""
    return {"samples": [{"name": p.name, "url": f"/api/ai/demo/samples/{p.name}"} for p in _demo_samples()]}


@app.get("/api/ai/demo/samples/{name}")
def ai_demo_sample_file(name: str):
    path = next((p for p in _demo_samples() if p.name == name), None)
    if path is None:
        raise HTTPException(status_code=404, detail="Không có tệp mẫu này")
    return FileResponse(str(path))


@app.post("/api/ai/demo/extract/{name}")
def ai_demo_extract(name: str):
    from ecostream.ai.config import DEMO_CACHE_DIR
    from ecostream.ai.invoice_extractor import postprocess
    from ecostream.ai.provider import sha256_bytes
    from ecostream.ai.schemas import InvoiceExtraction

    path = next((p for p in _demo_samples() if p.name == name), None)
    if path is None:
        raise HTTPException(status_code=404, detail="Không có tệp mẫu này")
    cached = DEMO_CACHE_DIR / f"invoice_{sha256_bytes(path.read_bytes())}.json"
    if not cached.is_file():
        raise HTTPException(status_code=404, detail="Chưa có kết quả AI lưu sẵn cho tệp mẫu này")
    extraction = InvoiceExtraction.model_validate_json(cached.read_text(encoding="utf-8"))
    extraction, warnings, month = postprocess(extraction, None)
    return {"sample": name, "result": extraction.model_dump(), "warnings": warnings, "month": month,
            "source": "demo_cache", "note": "Kết quả AI lưu sẵn cho chứng từ giả lập; không gọi API."}


MAX_MASKS_FIELD_BYTES = 200_000


def _parse_ai_masks(raw: str) -> dict:
    """Browser masks {original filename: {page: [[x,y,w,h], ...]}} → keyed by sanitized filename."""
    from ecostream.ai.invoice_extractor import validate_masks

    if not raw or not raw.strip():
        return {}
    if len(raw) > MAX_MASKS_FIELD_BYTES:
        raise HTTPException(status_code=413, detail="Dữ liệu vùng che quá lớn")
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or len(data) > MAX_SURVEY_FILES:
            raise ValueError("vùng che không hợp lệ")
        result = {}
        for name, page_masks in data.items():
            clean = validate_masks(page_masks)
            if clean:
                result[_sanitize_upload_filename(str(name))] = {str(k): [list(b) for b in v] for k, v in clean.items()}
        return result
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=f"Vùng che không hợp lệ: {exc}") from exc


@app.post("/api/ai/inspect")
async def ai_inspect(file: UploadFile = File(...), principal: Principal = Depends(verify_api_key)):
    """Preview pages for the redaction tool. Nothing is stored and nothing is sent to AI here."""
    from ecostream.ai.invoice_extractor import preview_pages

    name = _sanitize_upload_filename(file.filename or "")
    ext = os.path.splitext(name)[1].lower()
    if ext not in IMAGE_EXTENSIONS and ext != ".pdf":
        raise HTTPException(status_code=422, detail=f"Chỉ xem trước ảnh hoặc PDF: {name}")
    content = await file.read(MAX_SURVEY_FILE_BYTES + 1)
    if len(content) > MAX_SURVEY_FILE_BYTES:
        raise HTTPException(status_code=413, detail=f"Tệp quá 10 MB: {name}")
    if ext == ".pdf" and not content.startswith(b"%PDF-"):
        raise HTTPException(status_code=422, detail=f"Tệp không phải PDF hợp lệ: {name}")
    if ext in IMAGE_EXTENSIONS and not image_signature_ok(name, content[:16]):
        raise HTTPException(status_code=422, detail=f"Tệp ảnh không đúng định dạng {ext}: {name}")
    if not is_ai_candidate(name, content):
        return {"filename": name, "ai_candidate": False, "pages": [],
                "note": "PDF có lớp chữ: đọc bằng phần mềm trên máy chủ, không gửi cho AI"}
    try:
        pages = preview_pages(name, content)
    except AIUnavailable as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"filename": name, "ai_candidate": True, "pages": pages}


@app.post("/api/ai/scoping-wizard")
def ai_scoping_wizard(
    request: Request,
    payload: dict,
    principal: Principal = Depends(verify_api_key),
):
    """Guided AI Scoping Wizard (Bước 0): phân loại nguồn phát thải & sinh checklist phòng ban."""
    from pydantic import ValidationError
    from ecostream.ai.schemas import ScopingAnswers
    from ecostream.ai.scoping_wizard import run_scoping_wizard

    try:
        answers = ScopingAnswers.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc
    result, meta = run_scoping_wizard(answers, quota=_quota(request, principal))
    return {
        "result": result.model_dump(mode="json"),
        "meta": meta.as_dict() if meta else None,
        "mode": "ai" if meta else "rule_fallback",
    }


def _flag(value: str) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


@app.post("/api/survey/prepare")
async def prepare_survey_from_documents(
    request: Request,
    files: List[UploadFile] = File(...), company: str = Form(...), location: str = Form(...), period: int = Form(...),
    contact_name: str = Form(""), contact_role: str = Form(""), contact_phone: str = Form(""), contact_email: str = Form(""),
    facility_address: str = Form(""), facility_phone: str = Form(""), facility_email: str = Form(""),
    legal_representative: str = Form(""), legal_rep_title: str = Form(""), industry_sector: str = Form(""),
    operating_status: str = Form(""), start_year: str = Form(""), facility_representative: str = Form(""),
    use_ai: str = Form("false"), ai_consent: str = Form("false"), ai_masks: str = Form(""),
    principal: Principal = Depends(verify_api_key),
):
    if not company.strip() or not location.strip():
        raise HTTPException(status_code=422, detail="Tên doanh nghiệp và cơ sở không được để trống")
    if len(company) > 300 or len(location) > 300:
        raise HTTPException(status_code=422, detail="Tên doanh nghiệp/cơ sở vượt quá 300 ký tự")
    metadata_values = (contact_name, contact_role, contact_phone, contact_email, facility_address, facility_phone,
                       facility_email, legal_representative, legal_rep_title, industry_sector, operating_status,
                       start_year, facility_representative)
    if any(len(value) > 500 for value in metadata_values):
        raise HTTPException(status_code=422, detail="Thông tin cơ sở vượt quá giới hạn độ dài")
    if not files or len(files) > MAX_SURVEY_FILES:
        raise HTTPException(status_code=422, detail=f"Chọn 1–{MAX_SURVEY_FILES} chứng từ")
    general_info = SurveyGeneralInfo(
        contact_name=contact_name.strip(), contact_role=contact_role.strip(), contact_phone=contact_phone.strip(),
        contact_email=contact_email.strip(), facility_name=location.strip(), facility_address=facility_address.strip(),
        facility_phone=facility_phone.strip(), facility_email=facility_email.strip(), legal_representative=legal_representative.strip(),
        legal_rep_title=legal_rep_title.strip(), industry_sector=industry_sector.strip(), operating_status=operating_status.strip(),
        start_year=start_year.strip(), facility_representative=facility_representative.strip(),
    )
    cfg = get_ai_config()
    wants_ai = _flag(use_ai)
    if wants_ai and not _flag(ai_consent):
        raise HTTPException(status_code=422, detail="Cần tích đồng ý gửi chứng từ tới nhà cung cấp AI, hoặc tắt AI")
    ai_on = wants_ai and cfg.available
    ai_options = {"enabled": ai_on, "requested": wants_ai}
    if ai_on:
        ai_options.update({"consent_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                           "consent_by": principal.org_id, "free_tier": cfg.free_tier,
                           "provider": cfg.primary_provider})
    elif wants_ai:
        ai_options["reason"] = "AI chưa được cấu hình trên máy chủ"
    masks_by_name = _parse_ai_masks(ai_masks) if ai_on else {}
    with tempfile.TemporaryDirectory() as temp_dir:
        paths, total_bytes, expanded_bytes = [], 0, 0
        ai_documents, image_files = [], []
        try:
            for file in files:
                name = _sanitize_upload_filename(file.filename or "")
                ext = os.path.splitext(name)[1].lower()
                if ext not in (".xlsx", ".csv", ".pdf", ".docx") and ext not in IMAGE_EXTENSIONS:
                    raise HTTPException(status_code=422, detail=f"Không hỗ trợ định dạng tệp: {name}")
                destination = _verify_safe_path(temp_dir, name)
                if os.path.exists(destination):
                    raise HTTPException(status_code=422, detail=f"Tệp trùng tên: {name}")
                content = await file.read(MAX_SURVEY_FILE_BYTES + 1)
                if len(content) > MAX_SURVEY_FILE_BYTES:
                    raise HTTPException(status_code=413, detail=f"Tệp quá 10 MB: {name}")
                total_bytes += len(content)
                if total_bytes > MAX_SURVEY_TOTAL_BYTES:
                    raise HTTPException(status_code=413, detail="Tổng dung lượng chứng từ vượt quá 50 MB")
                with open(destination, "wb") as stream:
                    stream.write(content)
                expanded_bytes += _validate_uploaded_document(destination, name)
                if expanded_bytes > MAX_UPLOAD_UNCOMPRESSED_BYTES:
                    raise HTTPException(status_code=413, detail="Tổng dữ liệu Office sau giải nén vượt quá 250 MB")
                paths.append(destination)
                if ext in IMAGE_EXTENSIONS or ext == ".pdf":
                    if ai_on and is_ai_candidate(name, content) and (cfg.vision_available):
                        ai_documents.append((name, content))
                    elif ext in IMAGE_EXTENSIONS:
                        image_files.append(name)
            result = prepare_survey(paths, company.strip(), location.strip(), period, RUNS_DIR,
                                    general_info=general_info, ai_documents=ai_documents, image_files=image_files,
                                    ai_options=dict(ai_options, documents=[n for n, _ in ai_documents],
                                                    masks={n: m for n, m in masks_by_name.items()
                                                           if n in {d for d, _ in ai_documents}}),
                                    org_id=principal.org_id, quota=_quota(request, principal))
            _save_tenant_meta(os.path.join(RUNS_DIR, result["run_id"]), principal.org_id, None)
            return result
        except SurveyValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/survey/template", dependencies=[Depends(verify_api_key)])
def download_blank_survey():
    return FileResponse(TEMPLATES / SURVEY_NAME, filename=SURVEY_NAME)


@app.get("/api/survey/runs/{run_id}")
def survey_run_status(run_id: str, principal: Principal = Depends(verify_api_key)):
    _require_run(run_id, principal)
    try:
        return get_survey_status(run_id, RUNS_DIR)
    except SurveyValidationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/survey/runs/{run_id}/survey/preview")
def preview_survey(run_id: str, principal: Principal = Depends(verify_api_key)):
    _require_run(run_id, principal)
    from dataclasses import asdict
    from html import escape
    from ecostream.ingestion.survey_workbook import read_survey

    _validate_safe_identifier(run_id, "run_id")
    try:
        metadata = get_survey_status(run_id, RUNS_DIR)
    except SurveyValidationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    workspace = BlackboardWorkspace(run_id, RUNS_DIR)
    survey = os.path.join(workspace.deliverables_dir, SURVEY_FILE)
    if not os.path.isfile(survey):
        raise HTTPException(status_code=404, detail="Chưa có biểu khảo sát")
    gi = dict(metadata.get("general_info") or {})
    try:
        data = read_survey(survey)
        if data.general_info:
            for key, value in asdict(data.general_info).items():
                if value:
                    gi[key] = value
        rows = "".join(f"<tr><td>{escape(item.sheet)}!{escape(item.coordinate)}</td><td>{escape(item.kind)}</td><td>{item.month}</td><td>{item.quantity:g}</td><td>{escape(item.unit)}</td></tr>" for item in data.items)
    except SurveyValidationError as exc:
        rows = f"<tr><td colspan='5'>{escape(str(exc))}</td></tr>"
    info_lines = [
        ("Người cung cấp thông tin", gi.get("contact_name", "")), ("Chức vụ/Bộ phận", gi.get("contact_role", "")),
        ("Điện thoại (người cung cấp)", gi.get("contact_phone", "")), ("Email (người cung cấp)", gi.get("contact_email", "")),
        ("1. Tên cơ sở", gi.get("facility_name") or metadata.get("facility", "")), ("Địa chỉ", gi.get("facility_address", "")),
        ("Điện thoại cơ sở", gi.get("facility_phone", "")), ("Email cơ sở", gi.get("facility_email", "")),
        ("Người đại diện pháp luật", f"{gi.get('legal_representative', '')}{' — ' + gi.get('legal_rep_title', '') if gi.get('legal_rep_title') else ''}".strip(" —")),
        ("Ngành nghề SX/KD", gi.get("industry_sector", "")),
        ("Tình trạng / Năm bắt đầu", f"{gi.get('operating_status', '')}{' / ' + gi.get('start_year', '') if gi.get('start_year') else ''}".strip(" /")),
        ("Đại diện cơ sở", gi.get("facility_representative", "")),
    ]
    empty_badge = '<span style="color:#94a3b8">Chưa điền</span>'
    info_rows = "".join(
        f"<tr><th style='text-align:left;width:32%;background:#f8fafc'>{escape(label)}</th><td>{escape(val) if val else empty_badge}</td></tr>"
        for label, val in info_lines
    )
    provenance = "".join(f"<li>{escape(str(entry['filename']))}: {escape(str(entry['status']))} — {entry['records']} dòng</li>" for entry in metadata['files'])
    warnings = "".join(f"<li>{escape(str(message))}</li>" for message in metadata['warnings'])
    return HTMLResponse("<!doctype html><html lang='vi'><meta charset='utf-8'><title>Biểu khảo sát</title><style>body{font:15px Arial,sans-serif;margin:1.5rem;color:#0f172a}td,th{border:1px solid #cbd5e1;padding:.45rem .6rem}table{border-collapse:collapse;width:100%;margin-bottom:1.25rem}button{margin:.75rem 0;padding:.45rem .9rem;cursor:pointer}h2{margin:1.25rem 0 .5rem;font-size:1.05rem}@media print{button{display:none}}</style><h1>Biểu khảo sát số liệu hoạt động — bản xem để in</h1><p>Kiểm tra lại thông tin cơ sở, số liệu và nguồn trước khi tính. Bản xem này gồm thông tin chung (CV 1790/VNL-P16) và dữ liệu Scope 1/2 được hỗ trợ; tải Excel để xem toàn bộ mẫu.</p><button onclick='window.print()'>In trang</button><h2>Thông tin chung của cơ sở (CV 1790/VNL-P16)</h2><table><tbody>" + info_rows + "</tbody></table><h2>Số liệu hoạt động Scope 1/2</h2><table><thead><tr><th>Ô khảo sát</th><th>Nguồn</th><th>Tháng</th><th>Số lượng</th><th>Đơn vị</th></tr></thead><tbody>" + rows + "</tbody></table><h2>Chứng từ</h2><ul>" + provenance + "</ul><h2>Cần rà soát</h2><ul>" + warnings + "</ul></html>")


class SurveyWorkbookSaveRequest(BaseModel):
    general_info: Optional[dict] = None
    sheet_1_1: Optional[list] = None
    sheet_1_2: Optional[list] = None
    sheet_2_1: Optional[list] = None
    extra_cells: Optional[dict] = None


@app.get("/api/survey/runs/{run_id}/survey/data")
def read_survey_workbook_data(run_id: str, principal: Principal = Depends(verify_api_key)):
    _require_run(run_id, principal)
    _validate_safe_identifier(run_id, "run_id")
    try:
        return get_survey_workbook_data(run_id, RUNS_DIR)
    except SurveyValidationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/survey/runs/{run_id}/survey/save")
def write_survey_workbook_data(run_id: str, payload: SurveyWorkbookSaveRequest, principal: Principal = Depends(verify_api_key)):
    _require_run(run_id, principal)
    _validate_safe_identifier(run_id, "run_id")
    try:
        return save_survey_workbook_data(run_id, payload.model_dump(exclude_none=True), RUNS_DIR)
    except SurveyValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/survey/runs/{run_id}/calculate")
async def calculate_survey_run(request: Request, run_id: str, reviewed: Optional[UploadFile] = File(None), principal: Principal = Depends(verify_api_key)):
    _require_run(run_id, principal)
    _validate_safe_identifier(run_id, "run_id")
    with tempfile.TemporaryDirectory() as temp_dir:
        path = None
        if reviewed is not None:
            if not (reviewed.filename or "").lower().endswith(".xlsx"):
                raise HTTPException(status_code=422, detail="Bản khảo sát đã sửa phải là tệp .xlsx")
            content = await reviewed.read(MAX_SURVEY_FILE_BYTES + 1)
            if len(content) > MAX_SURVEY_FILE_BYTES:
                raise HTTPException(status_code=413, detail="Tệp khảo sát quá 10 MB")
            path = os.path.join(temp_dir, "reviewed.xlsx")
            with open(path, "wb") as stream:
                stream.write(content)
            _validate_uploaded_document(path, "reviewed.xlsx")
        try:
            return calculate_survey(run_id, path, RUNS_DIR, quota=_quota(request, principal))
        except SurveyValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/survey/runs/{run_id}/files/{kind}")
def download_survey_file(run_id: str, kind: str, principal: Principal = Depends(verify_api_key)):
    _require_run(run_id, principal)
    _validate_safe_identifier(run_id, "run_id")
    names = {"survey": SURVEY_FILE, "inventory": INVENTORY_FILE, "report": REPORT_FILE}
    if kind not in names:
        raise HTTPException(status_code=404, detail="Loại tệp không tồn tại")
    try:
        get_survey_status(run_id, RUNS_DIR)
    except SurveyValidationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    workspace = BlackboardWorkspace(run_id, RUNS_DIR)
    path = os.path.join(workspace.deliverables_dir, names[kind])
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Tệp chưa được tạo")
    return FileResponse(path, filename=names[kind])


@app.get("/api/survey/runs/{run_id}/survey")
def download_generated_survey(run_id: str, principal: Principal = Depends(verify_api_key)):
    return download_survey_file(run_id, "survey", principal)


@app.get("/api/orchestrator/runs", include_in_schema=False)
def list_runs(org_id: Optional[str] = Query(None), x_org_id: Optional[str] = Header(None, alias="X-Org-Id"),
              principal: Principal = Depends(verify_api_key)):
    if not os.path.exists(RUNS_DIR):
        return {"runs": []}
    filter_org = (org_id or x_org_id) if principal.is_admin else principal.org_id
    runs = []
    for name in sorted(os.listdir(RUNS_DIR), reverse=True):
        run_dir = os.path.join(RUNS_DIR, name)
        if name.startswith("_") or not os.path.isdir(run_dir):
            continue
        tenant_meta = _load_tenant_meta(run_dir)
        if filter_org and tenant_meta.get("org_id") != filter_org and not (principal.is_admin and tenant_meta.get("org_id") == "public"):
            continue
        workspace = BlackboardWorkspace(name, RUNS_DIR)
        state = workspace.load_state()
        runs.append({"run_id": name, "org_id": tenant_meta.get("org_id", "public"), "user_id": tenant_meta.get("user_id", "anonymous"),
                     "state": state.model_dump() if state else None, "phase": state.phase.value if state else "UNKNOWN",
                     "progress_pct": state.progress_pct if state else 0.0, "start_time": state.start_time if state else None,
                     "end_time": state.end_time if state else None,
                     "queries_count": len(workspace.load_intermediate_json("query_log.json") or []),
                     "assumptions_count": len(workspace.load_intermediate_json("assumption_log.json") or []),
                     "deliverables_count": len(workspace.list_deliverables()), "intermediate_count": len(workspace.list_intermediate_files()),
                     "has_deliverables": bool(workspace.list_deliverables())})
    return {"runs": runs}


@app.get("/api/orchestrator/runs/{run_id}")
def get_run_details(run_id: str, principal: Principal = Depends(verify_api_key)):
    _require_run(run_id, principal)
    _validate_safe_identifier(run_id, "run_id")
    workspace = BlackboardWorkspace(run_id, RUNS_DIR)
    state = workspace.load_state()
    if not state:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    index = workspace.load_index()
    intermediate = {name: workspace.load_intermediate_json(filename) for name, filename in {
        "scope1": "scope1_extracted.json", "scope2": "scope2_extracted.json", "scope3": "scope3_extracted.json",
        "mitigation": "mitigation_extracted.json", "math_results": "math_results.json", "mitigation_summary": "mitigation_summary.json",
        "queries": "query_log.json", "assumptions": "assumption_log.json",
    }.items()}
    return {"run_id": run_id, "state": state.model_dump(), "index": index.model_dump() if index else None,
            "intermediate": {key: (value or []) if key in ("scope1", "scope2", "scope3", "mitigation", "queries", "assumptions") else value for key, value in intermediate.items()},
            "intermediate_files": workspace.list_intermediate_files(), "deliverables": workspace.list_deliverables(),
            "manifest": workspace.get_file_manifest(), "math_results": intermediate["math_results"],
            "mitigation_summary": intermediate["mitigation_summary"], "queries": intermediate["queries"] or [], "assumptions": intermediate["assumptions"] or []}


@app.get("/api/orchestrator/runs/{run_id}/files")
def get_run_files(run_id: str, principal: Principal = Depends(verify_api_key)):
    _require_run(run_id, principal)
    _validate_safe_identifier(run_id, "run_id")
    workspace = BlackboardWorkspace(run_id, RUNS_DIR)
    if not os.path.exists(workspace.run_dir):
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    return workspace.get_file_manifest()


@app.get("/api/orchestrator/runs/{run_id}/intermediate/{filename}")
def get_intermediate_file(run_id: str, filename: str, principal: Principal = Depends(verify_api_key)):
    _require_run(run_id, principal)
    _validate_safe_identifier(run_id, "run_id")
    workspace = BlackboardWorkspace(run_id, RUNS_DIR)
    path = _verify_safe_path(workspace.intermediate_dir, filename)
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail=f"Intermediate file {filename} not found")
    if filename.endswith(".json"):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return FileResponse(path, media_type="text/plain; charset=utf-8", filename=filename)


@app.get("/api/orchestrator/runs/{run_id}/deliverables/{filename}")
def download_deliverable(run_id: str, filename: str, principal: Principal = Depends(verify_api_key)):
    _require_run(run_id, principal)
    _validate_safe_identifier(run_id, "run_id")
    workspace = BlackboardWorkspace(run_id, RUNS_DIR)
    path = _verify_safe_path(workspace.deliverables_dir, filename)
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail=f"Deliverable {filename} not found")
    media_type = "application/octet-stream"
    if filename.endswith(".html"):
        media_type = "text/html"
    elif filename.endswith((".md", ".txt")):
        media_type = "text/markdown; charset=utf-8"
    elif filename.endswith(".json"):
        media_type = "application/json"
    elif filename.endswith(".pdf"):
        media_type = "application/pdf"
    elif filename.endswith(".docx"):
        media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    return FileResponse(path, media_type=media_type, filename=filename)


# ── AI endpoints bound to a run ─────────────────────────────────────────────
class ApproveRequest(BaseModel):
    cells: Optional[List[str]] = None  # None or empty with all=true → approve every AI cell
    all: bool = False


@app.get("/api/survey/runs/{run_id}/ai/job")
def ai_job_status(run_id: str, principal: Principal = Depends(verify_api_key)):
    from ecostream.ai.jobs import job_manager
    from ecostream.orchestrator.ai_pipeline import AI_JOB_FILE, job_status_path

    _require_run(run_id, principal)
    workspace = BlackboardWorkspace(run_id, RUNS_DIR)
    stored = workspace.load_intermediate_json(AI_JOB_FILE)
    if not isinstance(stored, dict):
        return {"status": "none"}
    job = job_manager.get(stored.get("job_id", ""), job_status_path(workspace))
    return job.public() if job else {"status": "none"}


@app.post("/api/survey/runs/{run_id}/ai/retry")
def ai_job_retry(request: Request, run_id: str, principal: Principal = Depends(verify_api_key)):
    from ecostream.orchestrator.ai_pipeline import retry_ai

    _require_run(run_id, principal)
    try:
        return retry_ai(run_id, RUNS_DIR, principal.org_id, _quota(request, principal))
    except SurveyValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/survey/runs/{run_id}/ai/approve")
def ai_approve(run_id: str, payload: ApproveRequest, principal: Principal = Depends(verify_api_key)):
    from ecostream.orchestrator.ai_pipeline import approve

    _require_run(run_id, principal)
    if not payload.all and not payload.cells:
        raise HTTPException(status_code=422, detail="Chọn ô cần duyệt hoặc gửi all=true")
    review = approve(BlackboardWorkspace(run_id, RUNS_DIR), None if payload.all else payload.cells, principal.org_id)
    return {"ai_cells": review.get("cells", {})}


@app.post("/api/survey/runs/{run_id}/audit")
def ai_audit(request: Request, run_id: str, principal: Principal = Depends(verify_api_key)):
    from ecostream.orchestrator.ai_pipeline import run_audit

    _require_run(run_id, principal)
    try:
        return run_audit(run_id, RUNS_DIR, use_ai=True, quota=_quota(request, principal))
    except SurveyValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/survey/runs/{run_id}/narrative")
def ai_narrative(request: Request, run_id: str, principal: Principal = Depends(verify_api_key)):
    from ecostream.orchestrator.ai_pipeline import regenerate_narrative

    _require_run(run_id, principal)
    try:
        return {"narrative": regenerate_narrative(run_id, RUNS_DIR, _quota(request, principal))}
    except SurveyValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except AIUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.delete("/api/survey/runs/{run_id}")
def delete_run(run_id: str, principal: Principal = Depends(verify_api_key)):
    """Delete originals, AI drafts and outputs of a run (cached AI answers expire separately)."""
    run_dir = _require_run(run_id, principal)
    shutil.rmtree(run_dir, ignore_errors=True)
    return {"deleted": run_id}


@app.get("/api/factors", dependencies=[Depends(verify_api_key)])
def list_factors():
    return [factor.model_dump() for factor in get_factor_database().get_all_factors()]


def find_available_port(start_port: int = 8000, host: str = "127.0.0.1", max_attempts: int = 20) -> int:
    for port in range(start_port, start_port + max_attempts):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.bind((host, port))
            return port
        except OSError:
            sock.close()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind((host, 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
MIN_API_KEY_LENGTH = 16


def assert_safe_to_serve(host: str) -> None:
    if host in LOOPBACK_HOSTS:
        return
    problems = []
    api_key = os.environ.get("ECOSTREAM_API_KEY", "")
    if len(api_key) < MIN_API_KEY_LENGTH:
        problems.append(f"ECOSTREAM_API_KEY (tối thiểu {MIN_API_KEY_LENGTH} ký tự)")
    encryption_key = os.environ.get("ECOSTREAM_ENCRYPTION_KEY", "")
    if not encryption_key:
        problems.append("ECOSTREAM_ENCRYPTION_KEY")
    else:
        try:
            Fernet(encryption_key.encode("utf-8"))
        except (ValueError, TypeError):
            problems.append("ECOSTREAM_ENCRYPTION_KEY không phải khóa Fernet hợp lệ; tạo bằng Fernet.generate_key()")
    if problems:
        raise RuntimeError("Từ chối khởi động trên địa chỉ mạng: thiếu cấu hình bảo mật: " + ", ".join(problems))


def load_env_file(path: Optional[str] = None) -> list:
    """Load KEY=VALUE lines from .env (project root) without overriding variables already set.

    Lets an admin keep AI/API settings in one file instead of typing them on every start.
    Render/Railway dashboards set real environment variables, which always take precedence.
    """
    path = path or os.path.join(PROJECT_ROOT, ".env")
    loaded = []
    if not os.path.isfile(path):
        return loaded
    with open(path, encoding="utf-8") as stream:
        for raw in stream:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip().removeprefix("export ").strip()
            value = value.split(" #", 1)[0].strip().strip('"').strip("'")
            if re.fullmatch(r"[A-Z_][A-Z0-9_]*", key) and key not in os.environ:
                os.environ[key] = value
                loaded.append(key)
    return loaded


def run_server(host: Optional[str] = None, port: Optional[int] = None):
    loaded = load_env_file()
    if loaded:
        print(f"[EcoStream] Đã đọc {len(loaded)} biến từ .env")
    env_port = os.environ.get("PORT")
    env_host = os.environ.get("ECOSTREAM_HOST") or os.environ.get("HOST")
    if env_port:
        actual_host, actual_port = host or env_host or "0.0.0.0", int(env_port)
    else:
        actual_host = host or env_host or "127.0.0.1"
        actual_port = find_available_port(port or 8000, actual_host)
    assert_safe_to_serve(actual_host)
    print(f"\n[EcoStream] Survey web server is live at: http://{actual_host}:{actual_port}\n")
    uvicorn.run(app, host=actual_host, port=actual_port)


if __name__ == "__main__":
    run_server()
