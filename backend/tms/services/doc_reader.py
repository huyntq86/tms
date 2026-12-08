"""Đọc chứng từ (hóa đơn, booking / D.O) từ ảnh, PDF, file XML hóa đơn điện tử hoặc mã QR để điền sẵn form.

Thứ tự nguồn, chính xác nhất trước:
1. File XML hóa đơn điện tử (TT78)           -> đọc thẳng dữ liệu gốc.
2. Nội dung mã QR trên hóa đơn               -> MST, số, ngày, tiền.
3. Dịch vụ AI đọc ảnh / PDF (nếu đã cấu hình DOC_AI_API_KEY) -> hiểu bố cục, đọc tốt ảnh chụp.
4. Chữ trong PDF (PDF có sẵn lớp chữ)        -> phân tích theo mẫu.
5. Chữ do điện thoại nhận dạng (ML Kit)      -> phân tích theo mẫu.

Kết quả chỉ để ĐIỀN SẴN: người dùng xem lại rồi mới lưu. Mỗi ô kèm cờ kiểm tra chéo (số cont, MST, ngày, tổng tiền).
"""

from __future__ import annotations

import base64
import io
import json
import re
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime

from flask import current_app

from ..common.errors import Unprocessable

KINDS = ("invoice", "booking")
MAX_BYTES = 12 * 1024 * 1024


# ------------------------------------------------------------------ tiện ích chữ / số

def _plain(s: str) -> str:
    """Bỏ dấu, chữ thường: so khớp được cả chữ OCR mất dấu ("Tong tien thanh toan")."""
    s = unicodedata.normalize("NFD", s or "")
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return s.replace("đ", "d").replace("Đ", "D").lower()


_AMOUNT = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.,\s]\d{3})+|\d{4,})(?:[.,]\d{1,2})?(?![\d])")


def _amounts(line: str) -> list[int]:
    out = []
    for m in _AMOUNT.finditer(line):
        digits = re.sub(r"\D", "", m.group(1))
        if digits and len(digits) <= 13:
            out.append(int(digits))
    return out


def _date(y: str, m: str, d: str) -> str | None:
    try:
        return date(int(y), int(m), int(d)).isoformat()
    except ValueError:
        return None


def _find_date(text: str) -> str | None:
    p = _plain(text)
    m = re.search(r"ngay\s*(\d{1,2})\s*thang\s*(\d{1,2})\s*nam\s*(\d{4})", p)
    if m:
        return _date(m.group(3), m.group(2), m.group(1))
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        return _date(m.group(1), m.group(2), m.group(3))
    m = re.search(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b", text)
    if m:
        return _date(m.group(3), m.group(2), m.group(1))
    return None


def _tax_codes(text: str) -> list[str]:
    """MST 10 số hoặc 10 số + '-' + 3 số (chi nhánh), sau chữ 'Mã số thuế' / 'MST'."""
    p = _plain(text)
    out = []
    for m in re.finditer(r"(?:ma so thue|mst|tax code)\s*[:.]?\s*([0-9][0-9 ]{9,14}(?:-\s?\d{3})?)", p):
        code = re.sub(r"\s", "", m.group(1))
        code = re.sub(r"^(\d{10})(\d{3})$", r"\1-\2", code)
        if re.fullmatch(r"\d{10}(-\d{3})?", code) and code not in out:
            out.append(code)
    return out


def valid_tax_code(code: str | None) -> bool:
    return bool(code and re.fullmatch(r"\d{10}(-\d{3})?", code))


def _own_tax_code() -> str:
    return re.sub(r"\D", "", str(current_app.config.get("TENANT_CODE") or ""))


# ------------------------------------------------------------------ hóa đơn: XML / QR / chữ

def parse_invoice_xml(data: bytes) -> dict:
    """Hóa đơn điện tử XML (Thông tư 78): KHHDon, SHDon, NLap, NBan/Ten, NBan/MST, TgTTTBSo, TSuat."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise Unprocessable("File XML không đọc được, kiểm tra lại có đúng file hóa đơn điện tử không") from e
    for el in root.iter():
        if "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]

    def first(*paths):
        for p in paths:
            el = root.find(".//" + p)
            if el is not None and (el.text or "").strip():
                return el.text.strip()
        return None

    total = first("TgTTTBSo", "TgTTTBSO", "TongTienThanhToan")
    rate = first("TSuat", "ThueSuat")
    out = {
        "invoice_no": first("SHDon", "SoHoaDon"),
        "invoice_series": first("KHHDon", "KyHieu"),
        "invoice_date": (first("NLap", "NgayLap") or "")[:10] or None,
        "supplier_name": first("NBan/Ten", "NguoiBan/Ten", "TenNguoiBan"),
        "supplier_tax_code": first("NBan/MST", "NguoiBan/MST", "MSTNguoiBan"),
        "total": int(float(total)) if total else None,
        "vat_rate": _rate(rate),
    }
    return out


def _rate(raw) -> int | None:
    if raw is None:
        return None
    m = re.search(r"(\d{1,2})", str(raw))
    return int(m.group(1)) if m and int(m.group(1)) in (0, 5, 8, 10) else None


def parse_invoice_qr(qr: str) -> dict:
    """Mã QR hóa đơn: thường là chuỗi 'MST|ký hiệu|số|ngày|tổng tiền' hoặc đường dẫn tra cứu có tham số."""
    qr = (qr or "").strip()
    out: dict = {}
    if qr.lower().startswith("http"):
        from urllib.parse import parse_qs, urlparse

        q = {k.lower(): v[0] for k, v in parse_qs(urlparse(qr).query).items()}
        out["supplier_tax_code"] = q.get("mst") or q.get("taxcode") or q.get("nbmst")
        out["invoice_no"] = q.get("shdon") or q.get("sohoadon") or q.get("invoiceno")
        out["invoice_series"] = q.get("khhdon") or q.get("kyhieu")
        if q.get("tgtttbso") or q.get("total"):
            out["total"] = int(float(q.get("tgtttbso") or q.get("total")))
        return {k: v for k, v in out.items() if v}
    parts = [p.strip() for p in re.split(r"[|;\n\t]", qr) if p.strip()]
    nums = []
    for p in parts:
        digits = re.sub(r"[\s.,]", "", p)
        if "tax" not in out and re.fullmatch(r"\d{10}(-\d{3})?", p.replace(" ", "")):
            out.setdefault("supplier_tax_code", p.replace(" ", ""))
        elif re.fullmatch(r"[0-9][A-Z]\d{2}[A-Z]{2,3}", p.upper()):
            out.setdefault("invoice_series", p.upper())
        elif _find_date(p) and len(p) <= 19:
            out.setdefault("invoice_date", _find_date(p))
        elif digits.isdigit():
            nums.append(int(digits))
    if nums:
        small = [n for n in nums if n < 100000000 and len(str(n)) <= 8]
        if small and "invoice_no" not in out:
            out["invoice_no"] = str(small[0])
        big = max(nums)
        if big >= 1000:
            out["total"] = big
    return out


_TOTAL_KEYS = ("tong tien thanh toan", "tong cong tien thanh toan", "tong thanh toan", "tong so tien thanh toan",
               "tong cong", "total amount", "grand total", "thanh tien")


def parse_invoice_text(text: str) -> dict:
    """Phân tích chữ trên hóa đơn (từ PDF hoặc điện thoại nhận dạng)."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    plain = [_plain(ln) for ln in lines]
    out: dict = {}
    own = _own_tax_code()
    codes = [c for c in _tax_codes("\n".join(lines)) if re.sub(r"\D", "", c)[:10] != own[:10]]
    if codes:
        out["supplier_tax_code"] = codes[0]
    # số hóa đơn: "Số: 0001234", "Số hóa đơn: 123", "No.: 123"
    for p in plain:
        m = re.search(r"(?:^|\s)(?:so hoa don|so hd|so|no)\s*[.:]\s*(\d{1,8})\b", p)
        if m:
            out["invoice_no"] = m.group(1).lstrip("0") or "0"
            break
    for p, ln in zip(plain, lines, strict=False):
        m = re.search(r"ky hieu\s*(?:hoa don)?\s*[.:]?\s*([0-9a-z/]{5,12})", p)
        if m:
            out["invoice_series"] = ln[m.start(1):m.end(1)].upper() if len(ln) == len(p) else m.group(1).upper()
            break
    d = _find_date(text or "")
    if d:
        out["invoice_date"] = d
    # tổng tiền: dòng "Tổng tiền thanh toán" (số ở cùng dòng hoặc dòng kế), không có thì số lớn nhất
    total = None
    for key in _TOTAL_KEYS:
        for i, p in enumerate(plain):
            if key in p:
                cand = _amounts(lines[i]) or (_amounts(lines[i + 1]) if i + 1 < len(lines) else [])
                cand = [c for c in cand if c >= 1000]
                if cand:
                    total = max(cand)
                    break
        if total:
            break
    if total is None:
        allv = [a for ln in lines for a in _amounts(ln) if 1000 <= a < 10_000_000_000]
        total = max(allv) if allv else None
        if total:
            out["_total_guess"] = True
    if total:
        out["total"] = total
    for p in plain:
        m = re.search(r"thue suat\s*(?:gtgt)?\s*[:.]?\s*(\d{1,2})\s*%", p) or re.search(r"\bvat\s*(\d{1,2})\s*%", p)
        if m and int(m.group(1)) in (0, 5, 8, 10):
            out["vat_rate"] = int(m.group(1))
            break
    # tên người bán: dòng sau "Đơn vị bán hàng" / "Tên người bán", hoặc dòng đầu có "CÔNG TY"
    for i, p in enumerate(plain):
        m = re.search(r"(?:don vi ban hang|ten nguoi ban|nguoi ban hang|seller)\s*[:.]?\s*(.*)", p)
        if m:
            name = lines[i][len(lines[i]) - len(m.group(1)):].strip() if m.group(1) else ""
            if not name and i + 1 < len(lines):
                name = lines[i + 1]
            if name:
                out["supplier_name"] = name.strip(" :")
                break
    if "supplier_name" not in out:
        for ln, p in zip(lines, plain, strict=False):
            if re.search(r"\b(cong ty|cty|doanh nghiep|chi nhanh|cua hang|tram thu phi)\b", p) and len(ln) < 120:
                out["supplier_name"] = ln
                break
    return out


# ------------------------------------------------------------------ booking / D.O

def parse_booking_text(text: str) -> dict:
    from .dispatch_service import valid_container_no

    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    plain = [_plain(ln) for ln in lines]
    out: dict = {}
    for i, p in enumerate(plain):
        m = re.search(r"(booking\s*(?:no|number|#)?|so booking|b/?l\s*(?:no)?|bill of lading|so bill|d/?o\s*(?:no)?)"
                      r"\s*[.:#]?\s*((?=[a-z0-9\-/]*\d)[a-z0-9][a-z0-9\-/]{4,24})", p)
        if m and "ref_no" not in out:
            out["ref_no"] = lines[i][m.start(2):m.end(2)].upper() if len(lines[i]) == len(p) else m.group(2).upper()
            out["kind"] = "EXPORT" if "booking" in m.group(1) else "IMPORT"
        m = re.search(r"(?:vessel|ten tau|tau)\s*(?:/\s*voy(?:age)?)?\s*[.:]\s*(.+)", p)
        if m and "vessel" not in out:
            out["vessel"] = lines[i][-len(m.group(1)):].strip()
        m = re.search(r"(?:voyage|voy|chuyen tau)\s*(?:no)?\s*[.:]\s*([a-z0-9\-/]{2,12})", p)
        if m and "voyage" not in out:
            out["voyage"] = m.group(1).upper()
        if re.search(r"(cut[\s-]?off|closing|cat mang|han ha)", p) and "cutoff" not in out:
            d = _find_date(lines[i]) or (_find_date(lines[i + 1]) if i + 1 < len(lines) else None)
            t = re.search(r"\b(\d{1,2})[:h](\d{2})\b", lines[i])
            if d:
                out["cutoff"] = f"{d}T{int(t.group(1)):02d}:{t.group(2)}" if t else f"{d}T00:00"
    text_up = (text or "").upper()
    conts = []
    for m in re.finditer(r"(\d{1,3})\s*[X×*]\s*(20|40|45)\s*'?\s*(DC|GP|HC|HQ|RF|RH|OT|FR|TK)?", text_up):
        conts.append({"size_type": f"{m.group(2)}{(m.group(3) or 'DC').replace('GP', 'DC').replace('HQ', 'HC')}",
                      "qty": int(m.group(1))})
    for m in re.finditer(r"(20|40|45)\s*'?\s*(DC|GP|HC|HQ|RF|RH|OT|FR|TK)\s*[X×*]\s*(\d{1,3})", text_up):
        conts.append({"size_type": f"{m.group(1)}{m.group(2).replace('GP', 'DC').replace('HQ', 'HC')}",
                      "qty": int(m.group(3))})
    if conts:
        out["containers"] = conts
    nos = []
    for m in re.finditer(r"\b([A-Z]{3}[UJZR])\s?(\d{6})\s?-?\s?(\d)\b", text_up):
        no = m.group(1) + m.group(2) + m.group(3)
        if no not in nos:
            nos.append(no)
    if nos:
        out["container_nos"] = nos
        out["_container_ok"] = {no: valid_container_no(no) for no in nos}
    for ln, p in zip(lines, plain, strict=False):
        m = re.search(r"(?:shipper|khach hang|consignee|nguoi gui|chu hang)\s*[.:]\s*(.+)", p)
        if m:
            out["customer"] = ln[-len(m.group(1)):].strip()
            break
    for ln, p in zip(lines, plain, strict=False):
        m = re.search(r"(?:carrier|hang tau|shipping line|line)\s*[.:]\s*(.+)", p)
        if m:
            out["shipping_line"] = ln[-len(m.group(1)):].strip()
            break
    return out


# ------------------------------------------------------------------ AI đọc ảnh / PDF

_AI_PROMPTS = {
    "invoice": (
        "Đây là ảnh hoặc PDF một hóa đơn / phiếu thu / biên lai ở Việt Nam (chi phí vận tải: nâng hạ cont, lưu bãi, "
        "cầu đường, sửa xe...). Trả về DUY NHẤT một JSON với các khóa: invoice_no (số hóa đơn, chuỗi), invoice_series "
        "(ký hiệu), invoice_date (YYYY-MM-DD), supplier_name (đơn vị bán / thu tiền), supplier_tax_code (MST người "
        "bán, 10 hoặc 10-3 số), total (tổng tiền thanh toán gồm VAT, số nguyên VND), vat_rate (0, 5, 8 hoặc 10), "
        "description (nội dung chính, ngắn), confidence (object: khóa -> 'high'|'low'). Ô không thấy để null. "
        "Không đoán: chữ mờ thì để null hoặc confidence 'low'. MST người mua là {own}, đừng nhầm là người bán."
    ),
    "booking": (
        "Đây là booking (hàng xuất) hoặc lệnh giao hàng / D.O / bill (hàng nhập) của hãng tàu. Trả về DUY NHẤT một "
        "JSON với các khóa: kind ('EXPORT' nếu booking, 'IMPORT' nếu D.O/bill), ref_no (số booking hoặc số bill/D.O), "
        "shipping_line (hãng tàu), vessel (tên tàu), voyage (chuyến), customer (shipper / consignee), cutoff (giờ cắt "
        "máng / closing time, YYYY-MM-DDTHH:MM), storage_until (hạn lưu cont, YYYY-MM-DD), empty_return_until "
        "(hạn trả rỗng, YYYY-MM-DD), containers (danh sách {{size_type: '20DC'|'40HC'|..., qty}}), container_nos "
        "(danh sách số cont 11 ký tự), pickup (nơi lấy cont), dropoff (nơi hạ / trả cont), confidence "
        "(object: khóa -> 'high'|'low'). Ô không thấy để null. Không đoán."
    ),
}


def ai_key_configured() -> bool:
    """Máy chủ đã có khóa dịch vụ AI (DOC_AI_API_KEY trong .env)."""
    return bool(current_app.config.get("DOC_AI_API_KEY"))


def ai_enabled() -> bool:
    """AI chỉ chạy khi máy chủ có khóa VÀ công ty bật trong Cấu hình (Đọc chứng từ)."""
    if not ai_key_configured():
        return False
    from . import settings_service

    try:
        return bool(settings_service.get("doc.ai_enabled"))
    except Exception:  # noqa: BLE001
        return False


def ai_extract(data: bytes, mime: str, kind: str) -> dict:
    key = current_app.config.get("DOC_AI_API_KEY")
    model = current_app.config.get("DOC_AI_MODEL") or "claude-sonnet-5-5"
    b64 = base64.standard_b64encode(data).decode()
    if mime == "application/pdf":
        block = {"type": "document", "source": {"type": "base64", "media_type": mime, "data": b64}}
    else:
        block = {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}}
    body = {"model": model, "max_tokens": 1500, "messages": [{"role": "user", "content": [
        block, {"type": "text", "text": _AI_PROMPTS[kind].format(own=_own_tax_code() or "không rõ")}]}]}
    req = urllib.request.Request(
        current_app.config.get("DOC_AI_URL") or "https://api.anthropic.com/v1/messages",
        data=json.dumps(body).encode(), method="POST",
        headers={"content-type": "application/json", "x-api-key": key, "anthropic-version": "2023-06-01"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - địa chỉ cố định trong cấu hình
            payload = json.loads(resp.read())
    except Exception as e:  # noqa: BLE001
        current_app.logger.warning("doc_ai_failed", extra={"error": str(e)[:300]})
        raise Unprocessable("Dịch vụ đọc chứng từ đang bận hoặc không kết nối được, thử lại sau hoặc nhập tay",
                            code="DOC_AI_UNAVAILABLE") from e
    text = "".join(b.get("text", "") for b in payload.get("content", []) if b.get("type") == "text")
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise Unprocessable("Không đọc được nội dung chứng từ, chụp lại rõ hơn hoặc nhập tay")
    try:
        return json.loads(m.group(0))
    except ValueError as e:
        raise Unprocessable("Không đọc được nội dung chứng từ, chụp lại rõ hơn hoặc nhập tay") from e


def pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        return ""
    try:
        reader = PdfReader(io.BytesIO(data))
        return "\n".join((pg.extract_text() or "") for pg in reader.pages[:5])
    except Exception:  # noqa: BLE001
        return ""


# ------------------------------------------------------------------ kiểm tra chéo + đầu ra

def _clean(kind: str, f: dict) -> tuple[dict, list[str], dict]:
    warn: list[str] = []
    conf = dict(f.pop("confidence", None) or {})
    f = {k: v for k, v in f.items() if not k.startswith("_") and v not in (None, "", [])}
    if kind == "invoice":
        if "total" in f:
            try:
                f["total"] = int(round(float(str(f["total"]).replace(".", "").replace(",", ""))))
            except ValueError:
                f.pop("total")
        if f.get("supplier_tax_code"):
            code = re.sub(r"[^\d-]", "", str(f["supplier_tax_code"]))
            if valid_tax_code(code):
                f["supplier_tax_code"] = code
            else:
                warn.append(f"Mã số thuế đọc được ({f['supplier_tax_code']}) không đúng 10 hoặc 13 số, kiểm tra lại")
                conf["supplier_tax_code"] = "low"
        if f.get("invoice_date"):
            try:
                d = date.fromisoformat(str(f["invoice_date"])[:10])
                f["invoice_date"] = d.isoformat()
                if d > date.today():
                    warn.append("Ngày hóa đơn sau ngày hôm nay, kiểm tra lại")
                    conf["invoice_date"] = "low"
            except ValueError:
                f.pop("invoice_date")
        if "vat_rate" in f and _rate(f["vat_rate"]) is None:
            f.pop("vat_rate")
        if "total" in f and f["total"] < 1000:
            warn.append("Tổng tiền đọc được rất nhỏ, kiểm tra lại")
            conf["total"] = "low"
    else:
        from .dispatch_service import valid_container_no

        bad = [no for no in f.get("container_nos") or [] if not valid_container_no(str(no))]
        if bad:
            warn.append("Số container chưa khớp số kiểm tra (có thể đọc nhầm ký tự): " + ", ".join(map(str, bad)))
        if f.get("cutoff"):
            try:
                datetime.fromisoformat(str(f["cutoff"])[:16])
            except ValueError:
                f.pop("cutoff")
    return f, warn, conf


def read(kind: str, data: bytes | None = None, filename: str | None = None, mime: str | None = None,
         qr: str | None = None, text: str | None = None) -> dict:
    if kind not in KINDS:
        raise Unprocessable("Loại chứng từ chưa hỗ trợ")
    if data and len(data) > MAX_BYTES:
        raise Unprocessable("File quá lớn (tối đa 12 MB)")
    name = (filename or "").lower()
    mime = (mime or "").lower()
    if data and not mime:
        mime = "application/pdf" if name.endswith(".pdf") else ("text/xml" if name.endswith(".xml") else "image/jpeg")
    fields: dict = {}
    source = None
    if data and kind == "invoice" and (name.endswith(".xml") or "xml" in mime):
        fields, source = parse_invoice_xml(data), "xml"
    if not source and qr and kind == "invoice":
        q = parse_invoice_qr(qr)
        if q.get("total") or q.get("invoice_no"):
            fields, source = q, "qr"
    is_media = bool(data) and (mime.startswith("image/") or mime == "application/pdf")
    if is_media and ai_enabled():
        ai = ai_extract(data, mime if mime in ("image/jpeg", "image/png", "image/webp", "image/gif",
                                               "application/pdf") else "image/jpeg", kind)
        # dữ liệu từ XML / QR chính xác hơn: chỉ lấy AI cho ô còn trống
        merged = {**ai, **{k: v for k, v in fields.items() if v not in (None, "")}}
        fields, source = merged, (source + "+ai" if source else "ai")
    if not source or len([k for k in fields if not k.startswith("_")]) < 2:
        raw = text or ""
        if data and mime == "application/pdf":
            raw = pdf_text(data) + "\n" + raw
        if raw.strip():
            parsed = parse_invoice_text(raw) if kind == "invoice" else parse_booking_text(raw)
            fields = {**parsed, **{k: v for k, v in fields.items() if v not in (None, "")}}
            source = source or ("pdf_text" if data and mime == "application/pdf" and raw.strip() else "ocr")
    guess_total = fields.get("_total_guess")
    fields, warnings, conf = _clean(kind, fields)
    if guess_total and "total" in fields:
        conf["total"] = "low"
        warnings.append("Không thấy dòng \"Tổng tiền thanh toán\": đã lấy số lớn nhất trên chứng từ, kiểm tra lại")
    if not fields:
        hint = "" if ai_enabled() else (" (chưa bật AI đọc ảnh trong Hệ thống → Cấu hình → Đọc chứng từ: dùng app để"
                                        " quét, hoặc tải file PDF / XML)")
        raise Unprocessable("Chưa đọc được thông tin nào từ chứng từ, chụp lại rõ, thẳng và đủ sáng" + hint,
                            code="DOC_EMPTY")
    for k in fields:
        conf.setdefault(k, "high" if source in ("xml", "qr") else ("low" if source == "ocr" else "high"))
    return {"kind": kind, "source": source, "fields": fields, "confidence": conf, "warnings": warnings,
            "ai_enabled": ai_enabled()}
