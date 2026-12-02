"""Giao diện theo từng công ty: tên, logo, màu, kiểu thanh menu, thanh thông báo hệ thống (web + app)."""

from __future__ import annotations

import colorsys
import os
import time
from datetime import datetime

from flask import current_app

from ..common.errors import Unprocessable
from ..common.timeutil import BUSINESS_TZ, utcnow
from . import settings_service as cfg

LOGO_MAX = 512 * 1024
LOGO_TYPES = {b"\x89PNG": ("png", "image/png"), b"\xff\xd8\xff": ("jpg", "image/jpeg"),
              b"RIFF": ("webp", "image/webp")}


# ------------------------------------------------------------------ màu

def _rgb(hex_: str) -> tuple[float, float, float]:
    h = hex_.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))  # type: ignore[return-value]


def _hex(r: float, g: float, b: float) -> str:
    return "#" + "".join(f"{max(0, min(255, round(x * 255))):02x}" for x in (r, g, b))


def _shade(hex_: str, lightness: float, sat_mul: float = 1.0) -> str:
    h, _l, s = colorsys.rgb_to_hls(*_rgb(hex_))
    return _hex(*colorsys.hls_to_rgb(h, lightness, min(1.0, s * sat_mul)))


def _ink_on(hex_: str) -> str:
    r, g, b = _rgb(hex_)
    return "#ffffff" if (0.299 * r + 0.587 * g + 0.114 * b) < 0.6 else "#1d2321"


def palette(primary: str, accent: str, sidebar: str) -> dict[str, str]:
    """Biến CSS sinh từ màu chủ đạo: nút, chọn menu, nền thanh menu (tối / theo màu chủ đạo / sáng)."""
    p = {"brand": primary, "brand-ink": _ink_on(primary), "accent": accent, "accent-ink": _ink_on(accent),
         "brand-soft": _shade(primary, 0.94, 0.6), "brand-line": _shade(primary, 0.82, 0.6)}
    if sidebar == "light":
        p.update({"side-bg": "#ffffff", "side-ink": "#3a4440", "side-muted": "#8a948f", "side-hover": _shade(primary, 0.95, 0.5),
                  "side-active": _shade(primary, 0.9, 0.7), "side-active-ink": _shade(primary, 0.25),
                  "side-line": "#e6e9e3"})
    elif sidebar == "brand":
        p.update({"side-bg": _shade(primary, 0.22), "side-ink": "#e8f0ec", "side-muted": _shade(primary, 0.7, 0.4),
                  "side-hover": _shade(primary, 0.3), "side-active": _shade(primary, 0.4), "side-active-ink": "#ffffff",
                  "side-line": _shade(primary, 0.3)})
    else:
        p.update({"side-bg": _shade(primary, 0.1, 0.35), "side-ink": "#cfd8d3", "side-muted": "#7d918a",
                  "side-hover": _shade(primary, 0.16, 0.4), "side-active": primary, "side-active-ink": _ink_on(primary),
                  "side-line": _shade(primary, 0.18, 0.35)})
    return p


# ------------------------------------------------------------------ thương hiệu

def branding() -> dict:
    name = cfg.get("brand.name") or current_app.config.get("TENANT_NAME") or "TMS"
    words = [w for w in name.replace("CÔNG TY", "").split() if w[:1].isalnum()]
    initials = "".join(w[0] for w in words[-2:]).upper() or "T"
    primary, accent, side = cfg.get("brand.primary"), cfg.get("brand.accent"), cfg.get("brand.sidebar")
    ver = int(cfg.get("brand.logo_ver") or 0)
    return {"name": name, "slogan": cfg.get("brand.slogan") or "", "initials": initials[:2], "primary": primary,
            "accent": accent, "sidebar": side, "logo_ver": ver if logo_path() else 0,
            "css": palette(primary, accent, side)}


def logo_dir() -> str:
    return os.path.join(current_app.config["UPLOAD_DIR"], "branding")


def logo_path() -> str | None:
    d = logo_dir()
    for ext in ("png", "jpg", "webp"):
        p = os.path.join(d, f"logo.{ext}")
        if os.path.exists(p):
            return p
    return None


def save_logo(data: bytes, actor_id: int) -> None:
    if not data:
        raise Unprocessable("Chọn tệp logo", field_errors={"logo": ["Bắt buộc"]})
    if len(data) > LOGO_MAX:
        raise Unprocessable("Logo tối đa 512 KB", field_errors={"logo": ["Quá lớn"]})
    kind = next((v for k, v in LOGO_TYPES.items() if data.startswith(k)), None)
    if kind is None or (kind[0] == "webp" and data[8:12] != b"WEBP"):
        raise Unprocessable("Logo phải là ảnh PNG, JPG hoặc WEBP", field_errors={"logo": ["Sai định dạng"]})
    remove_logo(actor_id, commit=False)
    os.makedirs(logo_dir(), exist_ok=True)
    with open(os.path.join(logo_dir(), f"logo.{kind[0]}"), "wb") as f:
        f.write(data)
    cfg.set_value("brand.logo_ver", int(time.time()), actor_id)


def remove_logo(actor_id: int, commit: bool = True) -> None:
    p = logo_path()
    while p:
        os.remove(p)
        p = logo_path()
    if commit:
        cfg.set_value("brand.logo_ver", 0, actor_id)


# ------------------------------------------------------------------ thanh thông báo

def notice(audience: str) -> dict | None:
    """Thông báo hệ thống đang hiệu lực cho nơi hiển thị: web, app-drivers, app-staff."""
    if not cfg.get("notice.enabled") or not (cfg.get("notice.text") or "").strip():
        return None
    until = (cfg.get("notice.until") or "").strip()
    if until:
        try:
            end = datetime.fromisoformat(until)
            end = end if end.tzinfo else end.replace(tzinfo=BUSINESS_TZ)
            if utcnow() > end:
                return None
        except ValueError:
            pass
    target = cfg.get("notice.audience")
    allowed = {"all": True, "web": audience == "web", "app": audience.startswith("app"),
               "drivers": audience == "app-drivers", "staff": audience in ("web", "app-staff")}
    if not allowed.get(target, False):
        return None
    return {"text": cfg.get("notice.text"), "level": cfg.get("notice.level"), "audience": target,
            "until": until or None}
