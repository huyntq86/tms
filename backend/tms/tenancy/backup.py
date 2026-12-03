"""Sao lưu / khôi phục dữ liệu từng công ty: CSDL (pg_dump) + ảnh chứng từ, gói một tệp .tar.gz.

Tệp nằm ở TENANT_BACKUP_DIR/<MST>/<MST>_<yyyymmdd_HHMMSS>_<kiểu>.tar.gz, gồm:
  db.dump    CSDL dạng custom của pg_dump (pg_restore được)
  uploads/   ảnh EIR, hóa đơn, chứng từ, logo
  meta.json  MST, tên, thời điểm, phiên bản cấu trúc dữ liệu
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from datetime import datetime, timedelta

from sqlalchemy.engine import make_url

from ..common.timeutil import BUSINESS_TZ, utcnow
from . import registry, store
from .store import Tenant

NAME_RE = re.compile(r"^(?P<code>[0-9-]{10,14})_(?P<ts>\d{8}_\d{6})_(?P<kind>manual|auto|prerestore)\.tar\.gz$")
KIND_LABELS = {"manual": "Thủ công", "auto": "Tự động", "prerestore": "Trước khi khôi phục"}


class BackupError(Exception):
    pass


def backup_root() -> str:
    return os.getenv("TENANT_BACKUP_DIR", "/data/backups")


def keep_count() -> int:
    return int(os.getenv("TENANT_BACKUP_KEEP", "14"))


def tenant_dir(code: str) -> str:
    return os.path.join(backup_root(), re.sub(r"[^0-9-]", "", code))


def _libpq_url(t: Tenant | dict) -> str:
    return make_url(registry.tenant_db_url(t)).set(drivername="postgresql").render_as_string(hide_password=False)


def _run(cmd: list[str], timeout: int = 3600) -> None:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise BackupError(f"Máy chủ thiếu công cụ {cmd[0]} (cập nhật image: docker compose build)") from exc
    if r.returncode != 0:
        raise BackupError((r.stderr or r.stdout or "lỗi không rõ").strip()[-800:])


def _server_major(t: Tenant | dict) -> int | None:
    from sqlalchemy import create_engine, text

    eng = create_engine(registry.tenant_db_url(t))
    try:
        with eng.connect() as c:
            return int(c.scalar(text("SHOW server_version_num"))) // 10000
    except Exception:  # noqa: BLE001
        return None
    finally:
        eng.dispose()


def _bin(name: str, t: Tenant | dict) -> str:
    """Công cụ PostgreSQL đúng phiên bản máy chủ CSDL nếu có (/usr/lib/postgresql/<bản>/bin), không thì bản mặc định."""
    major = _server_major(t)
    p = f"/usr/lib/postgresql/{major}/bin/{name}" if major else ""
    return p if p and os.path.exists(p) else name


# Lệnh do pg_dump bản mới sinh ra mà máy chủ bản cũ không hiểu: bỏ khi khôi phục
_NEWER_SETTINGS = re.compile(r"^SET (transaction_timeout|idle_session_timeout)\b.*$", re.M)


def _schema_rev(t: Tenant | dict) -> str | None:
    from sqlalchemy import create_engine, text

    eng = create_engine(registry.tenant_db_url(t))
    try:
        with eng.connect() as c:
            return c.scalar(text("SELECT version_num FROM alembic_version"))
    except Exception:  # noqa: BLE001
        return None
    finally:
        eng.dispose()


def list_backups(code: str) -> list[dict]:
    d = tenant_dir(code)
    if not os.path.isdir(d):
        return []
    out = []
    for name in os.listdir(d):
        m = NAME_RE.match(name)
        if not m:
            continue
        p = os.path.join(d, name)
        ts = datetime.strptime(m["ts"], "%Y%m%d_%H%M%S").replace(tzinfo=BUSINESS_TZ)
        out.append({"name": name, "path": p, "at": ts, "kind": m["kind"], "kind_label": KIND_LABELS[m["kind"]],
                    "size": os.path.getsize(p)})
    return sorted(out, key=lambda x: x["name"].split("_", 1)[1], reverse=True)


def backup_path(code: str, name: str) -> str:
    """Đường dẫn an toàn tới một tệp sao lưu của đúng công ty (chặn ../)."""
    m = NAME_RE.match(name or "")
    if not m or m["code"] != code:
        raise BackupError("Tệp sao lưu không hợp lệ")
    p = os.path.join(tenant_dir(code), name)
    if not os.path.isfile(p):
        raise BackupError("Không tìm thấy tệp sao lưu")
    return p


def create_backup(code: str, kind: str = "manual", actor: str = "system") -> dict:
    t = _get(code)
    os.makedirs(tenant_dir(code), exist_ok=True)
    stamp = datetime.now(BUSINESS_TZ).strftime("%Y%m%d_%H%M%S")
    name = f"{t.tax_code}_{stamp}_{kind}.tar.gz"
    final = os.path.join(tenant_dir(code), name)
    with tempfile.TemporaryDirectory(dir=tenant_dir(code)) as tmp:
        dump = os.path.join(tmp, "db.dump")
        _run([_bin("pg_dump", t), "--format=custom", "--no-owner", "--no-privileges", f"--file={dump}",
              f"--dbname={_libpq_url(t)}"])
        meta = {"tax_code": t.tax_code, "name": t.name, "created_at": utcnow().isoformat(), "kind": kind,
                "schema_rev": _schema_rev(t), "by": actor}
        with open(os.path.join(tmp, "meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        part = final + ".part"
        with tarfile.open(part, "w:gz") as tar:
            tar.add(dump, "db.dump")
            tar.add(os.path.join(tmp, "meta.json"), "meta.json")
            up = registry.tenant_upload_dir(t)
            if os.path.isdir(up):
                tar.add(up, "uploads")
        os.replace(part, final)
    _prune(code)
    store.audit(actor, "tenant.backup", code, file=name)
    return {"name": name, "size": os.path.getsize(final)}


def _prune(code: str) -> None:
    """Giữ TENANT_BACKUP_KEEP bản tự động mới nhất; bản thủ công và bản trước khôi phục giữ đến khi xóa tay."""
    autos = [b for b in list_backups(code) if b["kind"] == "auto"]
    for b in autos[keep_count():]:
        os.remove(b["path"])


def delete_backup(code: str, name: str, actor: str) -> None:
    os.remove(backup_path(code, name))
    store.audit(actor, "tenant.backup_delete", code, file=name)


def _safe_members(tar: tarfile.TarFile):
    for m in tar.getmembers():
        if m.name.startswith("/") or ".." in m.name.split("/") or m.issym() or m.islnk():
            raise BackupError(f"Tệp sao lưu chứa đường dẫn không an toàn: {m.name}")
        yield m


def restore_backup(code: str, name: str, actor: str) -> dict:
    """Khôi phục CSDL + ảnh chứng từ của công ty về thời điểm sao lưu. Tự sao lưu trạng thái hiện tại trước."""
    t = _get(code)
    src = backup_path(code, name)
    before = create_backup(code, "prerestore", actor)
    with tempfile.TemporaryDirectory(dir=tenant_dir(code)) as tmp:
        with tarfile.open(src, "r:gz") as tar:
            tar.extractall(tmp, members=list(_safe_members(tar)))  # noqa: S202 - đã kiểm tra từng mục
        meta = json.load(open(os.path.join(tmp, "meta.json"), encoding="utf-8"))
        if meta.get("tax_code") != t.tax_code:
            raise BackupError("Tệp sao lưu thuộc công ty khác")
        registry.drop_cached(code)  # đóng kết nối đang mở của app công ty
        sql = os.path.join(tmp, "restore.sql")
        _run([_bin("pg_restore", t), "--clean", "--if-exists", "--no-owner", "--no-privileges", f"--file={sql}",
              os.path.join(tmp, "db.dump")])
        with open(sql, encoding="utf-8") as f:
            script = _NEWER_SETTINGS.sub("", f.read())
        with open(sql, "w", encoding="utf-8") as f:
            f.write(script)
        _run([_bin("psql", t), "-X", "-q", "-v", "ON_ERROR_STOP=1", "--single-transaction", f"--dbname={_libpq_url(t)}",
              f"--file={sql}"])
        up = registry.tenant_upload_dir(t)
        src_up = os.path.join(tmp, "uploads")
        if os.path.isdir(src_up):
            old = up + ".old"
            shutil.rmtree(old, ignore_errors=True)
            if os.path.isdir(up):
                os.replace(up, old)
            shutil.copytree(src_up, up)
            shutil.rmtree(old, ignore_errors=True)
    # Bản sao lưu cũ hơn cấu trúc hiện tại: nâng cấp lên bản mới nhất
    rev = registry.upgrade(t)
    with store.session() as s:
        row = s.get(Tenant, t.id)
        row.schema_rev = rev
        s.commit()
    store.invalidate(code)
    registry.drop_cached(code)
    store.audit(actor, "tenant.restore", code, file=name, safety_copy=before["name"], rev=rev)
    return {"restored": name, "safety_copy": before["name"], "schema_rev": rev}


def run_due(echo=print, hour: int | None = None) -> list[str]:
    """Sao lưu tự động: mỗi công ty đang hoạt động (bật tự động) một bản / ngày, sau TENANT_BACKUP_HOUR giờ (mặc định 2h)."""
    hour = int(os.getenv("TENANT_BACKUP_HOUR", "2")) if hour is None else hour
    now = datetime.now(BUSINESS_TZ)
    if now.hour < hour:
        return []
    done = []
    with store.session() as s:
        codes = [t.tax_code for t in s.query(Tenant).filter(Tenant.status == "ACTIVE", Tenant.backup_auto.is_(True))]
    for code in codes:
        last = next((b for b in list_backups(code) if b["kind"] == "auto"), None)
        if last and last["at"].date() == now.date():
            continue
        if last and now - last["at"] < timedelta(hours=12):
            continue
        try:
            create_backup(code, "auto", "scheduler")
            done.append(code)
            echo(f"  sao lưu {code}: xong")
        except Exception as exc:  # noqa: BLE001 - một công ty lỗi không chặn công ty khác
            store.audit("scheduler", "tenant.backup_failed", code, error=str(exc)[:500])
            echo(f"  sao lưu {code}: LỖI {exc}")
    return done


def _get(code: str) -> Tenant:
    with store.session() as s:
        t = s.query(Tenant).filter(Tenant.tax_code == code).one_or_none()
        if t is None:
            raise BackupError(f"Không có công ty {code}")
        s.expunge(t)
        return t
