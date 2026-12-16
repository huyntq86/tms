"""Console quản trị nhiều công ty + cổng đăng nhập theo mã số thuế."""

import os
import secrets
from datetime import timedelta
from functools import wraps

import click
from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from sqlalchemy import select, text

from ..common.security import hash_password, validate_password_strength, verify_password
from . import backup, registry, store
from .store import ConsoleAudit, ConsoleUser, DomainJob, DomainStatus, Tenant, TenantStatus, utcnow

HERE = os.path.dirname(__file__)


DEFAULT_NETS = "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,127.0.0.0/8,::1/128,fc00::/7"


def _nets(raw: str):
    import ipaddress

    out = []
    for part in (raw or "").split(","):
        part = part.strip()
        if part:
            out.append(ipaddress.ip_network(part, strict=False))
    return out


def ip_allowed(ip: str | None, nets) -> bool:
    import ipaddress

    try:
        addr = ipaddress.ip_address((ip or "").split("%")[0])
    except ValueError:
        return False
    if getattr(addr, "ipv4_mapped", None):
        addr = addr.ipv4_mapped
    return any(addr in n for n in nets)


def agent_token() -> str:
    """Khóa của domain-agent: CONSOLE_AGENT_TOKEN hoặc suy ra từ SECRET_KEY (agent trên máy chủ đọc cùng file .env)."""
    return os.getenv("CONSOLE_AGENT_TOKEN") or registry._derive(
        os.getenv("SECRET_KEY", "dev-secret-change-me-0123456789abcdef"), "domain-agent")


def create_console_app(overrides: dict | None = None, console_enabled: bool = True,
                       console_only: bool = False) -> Flask:
    """console_enabled=False: chỉ phục vụ cổng nhập MST (trang công khai), /console trả 404.
    console_only=True: chỉ phục vụ console (cổng riêng gắn IP nội bộ), không có cổng nhập MST."""
    app = Flask(__name__, template_folder=os.path.join(HERE, "templates"),
                static_folder=os.path.join(HERE, "..", "admin", "static"), static_url_path="/console/static")
    secret = os.getenv("SECRET_KEY", "dev-secret-change-me-0123456789abcdef")
    app.config.update(
        SECRET_KEY=registry._derive(secret, "console"),
        SESSION_COOKIE_NAME="dapms_console", SESSION_COOKIE_PATH="/console", SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE="auto" if os.getenv("APP_ENV") == "prod" else False,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=4), CONSOLE_MAX_FAILED=5,
        CONSOLE_ENABLED=console_enabled, CONSOLE_ONLY=console_only,
        CONSOLE_ALLOWED_NETS=_nets(os.getenv("CONSOLE_ALLOWED_NETS", DEFAULT_NETS)),
    )
    if console_only:
        # Console truy cập bằng http://<IP nội bộ>:<cổng> – không có HTTPS nên cookie không đặt cờ Secure
        app.config["SESSION_COOKIE_SECURE"] = True if os.getenv("CONSOLE_COOKIE_SECURE", "0") == "1" else "auto"
    if overrides:
        app.config.update(overrides)
    app.json.ensure_ascii = False
    from .. import _auto_secure_cookie

    _auto_secure_cookie(app)
    _routes(app)
    _cli(app)
    return app


# ------------------------------------------------------------------ hỗ trợ

def _csrf():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


def _check_csrf():
    tok = request.form.get("_csrf", "")
    if not tok or not secrets.compare_digest(tok, session.get("csrf", "")):
        abort(400, "CSRF token không hợp lệ, tải lại trang")


def _ip():
    return request.headers.get("X-Real-IP") or request.remote_addr


def login_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        uid = session.get("cuid")
        if not uid:
            return redirect(url_for("console_login", next=request.path))
        with store.session() as s:
            u = s.get(ConsoleUser, uid)
        if not u or not u.active:
            session.clear()
            return redirect(url_for("console_login"))
        g.cuser = u
        if request.method == "POST":
            _check_csrf()
        return fn(*a, **kw)

    return wrapper


def _tenant(code: str) -> Tenant:
    with store.session() as s:
        t = s.scalar(select(Tenant).where(Tenant.tax_code == code))
    if not t:
        abort(404)
    return t


# ------------------------------------------------------------------ routes

def _routes(app: Flask):
    @app.before_request
    def _guard():
        path = request.path
        is_console = path == "/console" or path.startswith("/console/")
        if is_console and path.startswith("/console/static/"):
            return None
        if is_console:
            # Console: chỉ khi bật ở tiến trình này và IP kết nối thuộc mạng nội bộ cho phép.
            # Không đọc X-Forwarded-For: tiến trình console nhận kết nối trực tiếp, không qua proxy.
            if not app.config["CONSOLE_ENABLED"] or not ip_allowed(request.remote_addr,
                                                                    app.config["CONSOLE_ALLOWED_NETS"]):
                abort(404)
        elif app.config["CONSOLE_ONLY"] and path not in ("/health", "/ready"):
            return redirect("/console")
        return None

    # ---------- API cho domain-agent chạy trên máy chủ (cấu hình nginx + SSL cho tên miền riêng)
    def _agent_ok():
        tok = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        return bool(tok) and secrets.compare_digest(tok, agent_token())

    @app.get("/console/agent/jobs")
    def agent_jobs():
        if not _agent_ok():
            abort(404)
        now = utcnow()
        with store.session() as s:
            jobs = [j for j in s.scalars(select(DomainJob).order_by(DomainJob.id))
                    if j.status != DomainStatus.ACTIVE and (j.next_try_at is None or j.next_try_at <= now)]
            return jsonify({"jobs": [{"id": j.id, "domain": j.domain, "action": "add" if j.present else "remove",
                                      "tenant": j.tenant_code, "attempts": j.attempts} for j in jobs],
                            "email": os.getenv("CERTBOT_EMAIL", "")})

    @app.post("/console/agent/jobs/<int:job_id>")
    def agent_report(job_id):
        if not _agent_ok():
            abort(404)
        b = request.get_json(silent=True) or {}
        result, note = b.get("result"), (b.get("note") or "")[-1500:]
        with store.session() as s:
            j = s.get(DomainJob, job_id)
            if not j:
                return jsonify({"ok": False}), 404
            j.attempts += 1
            j.note = note or None
            if result == "removed":
                s.delete(j)
            elif result == "ok":
                j.status, j.next_try_at = DomainStatus.ACTIVE, None
            elif result == "wait_dns":
                j.status, j.next_try_at = DomainStatus.WAIT_DNS, utcnow() + timedelta(minutes=2 if j.attempts < 30 else 15)
            else:
                j.status = DomainStatus.ERROR if j.present else DomainStatus.REMOVING
                j.next_try_at = utcnow() + timedelta(minutes=min(15 * j.attempts, 120))
            s.commit()
        store.audit("domain-agent", f"domain.{result}", b.get("tenant"), domain=b.get("domain"), note=note[-200:])
        return jsonify({"ok": True})

    @app.context_processor
    def _ctx():
        main = store.normalize_domain(os.getenv("SERVER_NAME", ""))
        return {"csrf_token": _csrf, "TS": TenantStatus, "cuser": getattr(g, "cuser", None),
                "main_base": f"https://{main}" if main else ""}

    @app.get("/health")
    def health():
        return jsonify({"status": "ok"})

    @app.get("/ready")
    def ready():
        try:
            with store.engine().connect() as c:
                c.execute(text("SELECT 1"))
            return jsonify({"status": "ready", "console_db": "ok"})
        except Exception:  # noqa: BLE001
            return jsonify({"status": "not_ready", "console_db": "error"}), 503

    # ---------- cổng đăng nhập theo MST
    @app.get("/")
    def portal():
        return render_template("console/portal.html", last=request.cookies.get("dapms_mst", ""))

    @app.get("/go")
    def portal_go():
        raw = request.args.get("mst", "")
        code = store.normalize_tax_code(raw)
        info = store.lookup(code) if code else None
        if not info or info["status"] not in (TenantStatus.ACTIVE, TenantStatus.SUSPENDED):
            return render_template("console/portal.html", last=raw,
                                   error="Mã số thuế không đúng hoặc công ty chưa đăng ký sử dụng"), 404
        dest = f"/t/{code}/admin/login"
        if request.args.get("username"):
            from urllib.parse import urlencode

            dest += "?" + urlencode({"username": request.args["username"]})
        resp = make_response(redirect(dest))
        resp.set_cookie("dapms_mst", code, max_age=3600 * 24 * 365, httponly=True, samesite="Lax",
                        secure=os.getenv("APP_ENV") == "prod")
        return resp

    @app.get("/api/v1/tenants/<raw>")
    def tenant_lookup(raw):
        """Ứng dụng di động tra MST -> tên công ty + đường dẫn API."""
        code = store.normalize_tax_code(raw)
        info = store.lookup(code) if code else None
        if not info or info["status"] not in (TenantStatus.ACTIVE, TenantStatus.SUSPENDED):
            return jsonify({"error": {"code": "TENANT_NOT_FOUND", "message": "Mã số thuế chưa đăng ký sử dụng",
                                      "field_errors": {}}}), 404
        if info["status"] == TenantStatus.SUSPENDED:
            return jsonify({"error": {"code": "TENANT_SUSPENDED", "message": "Công ty đang tạm khóa",
                                      "field_errors": {}}}), 403
        return jsonify({"tax_code": code, "name": info["name"], "short_name": info["label"],
                        "base_path": f"/t/{code}", "api_base": f"/t/{code}/api/v1"})

    # ---------- console: đăng nhập
    @app.route("/console/login", methods=["GET", "POST"])
    def console_login():
        if request.method == "POST":
            _check_csrf()
            username = (request.form.get("username") or "").strip()
            pw = request.form.get("password") or ""
            with store.session() as s:
                u = s.scalar(select(ConsoleUser).where(ConsoleUser.username == username))
                now = utcnow()
                if u and u.locked_until and u.locked_until > now:
                    flash("Tài khoản tạm khóa do nhập sai nhiều lần, thử lại sau 15 phút", "error")
                elif u and u.active and verify_password(u.password_hash, pw):
                    u.failed_logins, u.locked_until, u.last_login_at = 0, None, now
                    s.commit()
                    session.clear()
                    session.permanent = True
                    session["cuid"] = u.id
                    store.audit(u.username, "console.login", ip=_ip())
                    nxt = request.args.get("next", "")
                    return redirect(nxt if nxt.startswith("/console") else url_for("console_home"))
                else:
                    if u:
                        u.failed_logins += 1
                        if u.failed_logins >= app.config["CONSOLE_MAX_FAILED"]:
                            u.locked_until, u.failed_logins = now + timedelta(minutes=15), 0
                        s.commit()
                    store.audit(username[:64], "console.login_failed", ip=_ip())
                    flash("Sai tên đăng nhập hoặc mật khẩu", "error")
        return render_template("console/login.html")

    @app.post("/console/logout")
    def console_logout():
        _check_csrf()
        session.clear()
        return redirect(url_for("console_login"))

    # ---------- danh sách công ty
    @app.get("/console")
    @app.get("/console/")
    @login_required
    def console_home():
        q = (request.args.get("q") or "").strip()
        rows = []
        for t in registry.all_tenants():
            if q and q.lower() not in f"{t.tax_code} {t.name} {t.short_name or ''}".lower():
                continue
            rows.append((t, registry.stats(t) if request.args.get("stats", "1") == "1" else {}))
        with store.session() as s:
            jobs = {j.domain: j for j in s.scalars(select(DomainJob))}
        return render_template("console/home.html", rows=rows, q=q, jobs=jobs, DS=DomainStatus)

    @app.route("/console/tenants/new", methods=["GET", "POST"])
    @login_required
    def console_new():
        if request.method == "POST":
            f = request.form
            try:
                dom = (f.get("domain") or "").strip()
                if dom:
                    nd = store.normalize_domain(dom)
                    if not nd:
                        raise registry.ProvisionError("Tên miền không hợp lệ (ví dụ đúng: tms.congtya.vn)")
                    with store.session() as s:
                        if s.scalar(select(Tenant.id).where(Tenant.domain == nd)):
                            raise registry.ProvisionError(f"Tên miền {nd} đã gán cho công ty khác")
                t, pw = registry.provision(
                    f.get("tax_code", ""), f.get("name", ""), admin_username=(f.get("admin_username") or "admin").strip(),
                    admin_password=f.get("admin_password") or None,
                    admin_full_name=f.get("admin_full_name") or "Quản trị công ty", actor=g.cuser.username,
                    short_name=f.get("short_name"), address=f.get("address"), contact_name=f.get("contact_name"),
                    contact_phone=f.get("contact_phone"), contact_email=f.get("contact_email"), note=f.get("note"),
                    max_users=int(f["max_users"]) if (f.get("max_users") or "").isdigit() else None,
                    max_vehicles=int(f["max_vehicles"]) if (f.get("max_vehicles") or "").isdigit() else None,
                    max_trailers=int(f["max_trailers"]) if (f.get("max_trailers") or "").isdigit() else None)
                if dom:
                    t = registry.set_domain(t.tax_code, dom, g.cuser.username)
            except registry.ProvisionError as exc:
                flash(str(exc), "error")
                return render_template("console/new.html", f=f), 422
            session["new_pw"] = {"code": t.tax_code, "username": (f.get("admin_username") or "admin").strip(),
                                 "password": pw}
            return redirect(url_for("console_tenant", code=t.tax_code))
        return render_template("console/new.html", f={})

    @app.route("/console/tenants/<code>", methods=["GET", "POST"])
    @login_required
    def console_tenant(code):
        t = _tenant(code)
        actor = g.cuser.username
        if request.method == "POST":
            act = request.form.get("action")
            try:
                if act == "update":
                    with store.session() as s:
                        row = s.get(Tenant, t.id)
                        for k in ("name", "short_name", "address", "contact_name", "contact_phone", "contact_email",
                                  "note"):
                            if k in request.form:
                                setattr(row, k, (request.form.get(k) or "").strip() or None)
                        if not row.name:
                            raise registry.ProvisionError("Tên công ty bắt buộc")
                        for k in ("max_users", "max_vehicles", "max_trailers"):
                            v = (request.form.get(k) or "").strip()
                            setattr(row, k, int(v) if v.isdigit() and int(v) > 0 else None)
                        s.commit()
                    store.invalidate(code)
                    store.audit(actor, "tenant.update", code)
                    if "domain" in request.form:
                        registry.set_domain(code, request.form.get("domain"), actor)
                    flash("Đã lưu thông tin công ty", "success")
                elif act in ("suspend", "activate"):
                    registry.set_status(code, TenantStatus.SUSPENDED if act == "suspend" else TenantStatus.ACTIVE,
                                        actor)
                    flash("Đã tạm khóa công ty" if act == "suspend" else "Đã mở lại công ty", "success")
                elif act == "upgrade":
                    rev = registry.upgrade(t)
                    with store.session() as s:
                        s.get(Tenant, t.id).schema_rev = rev
                        s.commit()
                    store.audit(actor, "tenant.upgrade", code, rev=rev)
                    flash(f"Đã cập nhật cấu trúc dữ liệu tới bản {rev}", "success")
                elif act == "reset_admin":
                    username = (request.form.get("username") or "admin").strip()
                    pw = registry.reset_admin_password(code, username, actor)
                    session["new_pw"] = {"code": code, "username": username, "password": pw}
                    flash(f"Đã đặt lại mật khẩu cho {username}", "success")
                elif act == "retry":
                    pw = request.form.get("admin_password") or None
                    t2, pw = registry.provision(code, t.name, admin_username=request.form.get("admin_username")
                                                or "admin", admin_password=pw, actor=actor)
                    session["new_pw"] = {"code": code, "username": request.form.get("admin_username") or "admin",
                                         "password": pw}
                    flash("Đã khởi tạo lại", "success")
                elif act == "retry_domain":
                    with store.session() as s:
                        j = s.scalar(select(DomainJob).where(DomainJob.domain == t.domain))
                        if j:
                            j.next_try_at, j.status = None, DomainStatus.PENDING if j.present else j.status
                            s.commit()
                    flash("Đã yêu cầu cấu hình lại tên miền, kết quả sau khoảng 1 phút", "success")
                elif act == "modules":
                    from ..modules import MODULES, OPTIONAL_MODULES, normalize

                    on = set(request.form.getlist("module"))
                    off = normalize([k for k in MODULES if k not in on])
                    with store.session() as s:
                        row = s.get(Tenant, t.id)
                        row.modules_off = ",".join(k for k in off if k not in OPTIONAL_MODULES) or None
                        row.modules_on = ",".join(k for k in OPTIONAL_MODULES if k in on) or None
                        row.backup_auto = request.form.get("backup_auto") == "1"
                        s.commit()
                    store.invalidate(code)
                    registry.drop_cached(code)
                    store.audit(actor, "tenant.modules", code, off=off)
                    flash("Đã lưu module chức năng" + (f" (tắt: {', '.join(MODULES[k][0] for k in off)})" if off
                                                       else " (bật tất cả)"), "success")
                elif act == "backup":
                    b = backup.create_backup(code, "manual", actor)
                    flash(f"Đã sao lưu: {b['name']} ({b['size'] / 1048576:.1f} MB)", "success")
                elif act == "backup_delete":
                    backup.delete_backup(code, request.form.get("name") or "", actor)
                    flash("Đã xóa bản sao lưu", "success")
                elif act == "restore":
                    if request.form.get("confirm") != code:
                        raise registry.ProvisionError("Gõ đúng mã số thuế để xác nhận khôi phục")
                    r = backup.restore_backup(code, request.form.get("name") or "", actor)
                    flash(f"Đã khôi phục từ {r['restored']}. Bản trước khi khôi phục: {r['safety_copy']}", "success")
                elif act == "drop":
                    if request.form.get("confirm") != code:
                        raise registry.ProvisionError("Gõ đúng mã số thuế để xác nhận xóa")
                    registry.drop(code, actor)
                    flash(f"Đã xóa công ty {code} và toàn bộ dữ liệu", "success")
                    return redirect(url_for("console_home"))
                else:
                    abort(400)
            except (registry.ProvisionError, backup.BackupError) as exc:
                flash(str(exc), "error")
            return redirect(url_for("console_tenant", code=code))
        with store.session() as s:
            logs = list(s.scalars(select(ConsoleAudit).where(ConsoleAudit.tenant_code == code)
                                  .order_by(ConsoleAudit.id.desc()).limit(30)))
        newpw = session.pop("new_pw", None)
        if newpw and newpw.get("code") != code:
            newpw = None
        from ..modules import MODULE_SECTIONS, MODULES, OPTIONAL_MODULES, effective_off

        off = set(effective_off(t.modules_off, getattr(t, "modules_on", None)))
        return render_template("console/tenant.html", t=t, st=registry.stats(t), logs=logs, newpw=newpw,
                               modules=[(k, v[0], v[1], k not in off) for k, v in MODULES.items()],
                               optional_modules=OPTIONAL_MODULES,
                               module_sections=MODULE_SECTIONS,
                               backups=backup.list_backups(code), backup_keep=backup.keep_count(),
                               job=registry.domain_job(t.domain), DS=DomainStatus,
                               db_url=registry.tenant_db_url(t).split("@")[-1],
                               upload_dir=registry.tenant_upload_dir(t))

    @app.route("/console/tenants/<code>/backups/<name>")
    @login_required
    def console_backup_download(code, name):
        t = _tenant(code)
        try:
            p = backup.backup_path(t.tax_code, name)
        except backup.BackupError:
            abort(404)
        store.audit(g.cuser.username, "tenant.backup_download", code, file=name, ip=_ip())
        return send_file(p, as_attachment=True, download_name=name, mimetype="application/gzip")

    # ---------- tài khoản console
    @app.route("/console/users", methods=["GET", "POST"])
    @login_required
    def console_users():
        if request.method == "POST":
            act = request.form.get("action")
            with store.session() as s:
                if act == "create":
                    username = (request.form.get("username") or "").strip()
                    pw = request.form.get("password") or ""
                    errs = validate_password_strength(pw)
                    if not username or errs:
                        flash("; ".join(errs) or "Nhập tên đăng nhập", "error")
                    elif s.scalar(select(ConsoleUser).where(ConsoleUser.username == username)):
                        flash("Tên đăng nhập đã tồn tại", "error")
                    else:
                        s.add(ConsoleUser(username=username, password_hash=hash_password(pw),
                                          full_name=request.form.get("full_name") or username))
                        s.commit()
                        store.audit(g.cuser.username, "console.user_create", username=username)
                        flash("Đã tạo tài khoản console", "success")
                elif act == "toggle":
                    u = s.get(ConsoleUser, int(request.form.get("id", 0)))
                    if u and u.id != g.cuser.id:
                        u.active = not u.active
                        s.commit()
                        store.audit(g.cuser.username, "console.user_toggle", username=u.username, active=u.active)
                elif act == "password":
                    u = s.get(ConsoleUser, g.cuser.id)
                    pw = request.form.get("new_password") or ""
                    errs = validate_password_strength(pw)
                    if not verify_password(u.password_hash, request.form.get("old_password") or ""):
                        flash("Mật khẩu hiện tại không đúng", "error")
                    elif errs:
                        flash("; ".join(errs), "error")
                    else:
                        u.password_hash = hash_password(pw)
                        s.commit()
                        store.audit(g.cuser.username, "console.password")
                        flash("Đã đổi mật khẩu", "success")
            return redirect(url_for("console_users"))
        with store.session() as s:
            users = list(s.scalars(select(ConsoleUser).order_by(ConsoleUser.id)))
        return render_template("console/users.html", users=users)

    @app.get("/console/audit")
    @login_required
    def console_audit():
        with store.session() as s:
            logs = list(s.scalars(select(ConsoleAudit).order_by(ConsoleAudit.id.desc()).limit(300)))
        return render_template("console/audit.html", logs=logs)


# ------------------------------------------------------------------ CLI

def bootstrap(echo=print) -> dict:
    """Khởi tạo console DB, tài khoản console đầu tiên, đăng ký DB cũ, migration mọi tenant. Chạy mỗi lần deploy."""
    store.ensure_console_db()
    out = {}
    with store.session() as s:
        has_user = s.scalar(select(ConsoleUser.id).limit(1))
        if not has_user and os.getenv("CONSOLE_ADMIN_PASSWORD"):
            s.add(ConsoleUser(username=os.getenv("CONSOLE_ADMIN_USER", "console"),
                              password_hash=hash_password(os.environ["CONSOLE_ADMIN_PASSWORD"]),
                              full_name="Quản trị console"))
            s.commit()
            echo("Đã tạo tài khoản console từ CONSOLE_ADMIN_USER / CONSOLE_ADMIN_PASSWORD")
    legacy = os.getenv("LEGACY_TENANT_TAX_CODE")
    if legacy:
        registry.register_existing(legacy, os.getenv("LEGACY_TENANT_NAME", "Công ty"), store.base_database_url(),
                                   upload_dir=os.getenv("UPLOAD_DIR", "/tmp/tms-uploads"), actor="deploy")
    for t in registry.all_tenants():
        if t.status not in (TenantStatus.ACTIVE, TenantStatus.SUSPENDED):
            continue
        try:
            rev = registry.upgrade(t)
            with store.session() as s:
                s.get(Tenant, t.id).schema_rev = rev
                s.commit()
            out[t.tax_code] = rev
        except Exception as exc:  # noqa: BLE001
            out[t.tax_code] = f"ERROR: {exc}"
        echo(f"{t.tax_code} {t.name}: {out[t.tax_code]}")
    store.invalidate()
    return out


def _cli(app: Flask):
    grp = click.Group("tenants", help="Quản lý nhiều công ty (tenant)")

    @grp.command("init")
    def init_cmd():
        """Tạo console DB, đăng ký DB cũ (LEGACY_TENANT_TAX_CODE), chạy migration cho mọi công ty."""
        res = bootstrap(click.echo)
        if any(str(v).startswith("ERROR") for v in res.values()):
            raise SystemExit(1)

    @grp.command("list")
    def list_cmd():
        for t in registry.all_tenants():
            click.echo(f"{t.tax_code}\t{t.status}\t{t.db_name}\t{t.name}")

    @grp.command("create")
    @click.option("--tax-code", required=True)
    @click.option("--name", required=True)
    @click.option("--admin", "admin_username", default="admin")
    @click.option("--password", default=None, help="Bỏ trống để sinh ngẫu nhiên")
    def create_cmd(tax_code, name, admin_username, password):
        t, pw = registry.provision(tax_code, name, admin_username=admin_username, admin_password=password,
                                   actor="cli")
        click.echo(f"Đã tạo {t.tax_code} ({t.db_name}). Đăng nhập /t/{t.tax_code}/admin – {admin_username} / {pw}")

    @grp.command("run-alerts")
    def alerts_cmd():
        """Cảnh báo định kỳ cho mọi công ty đang hoạt động (scheduler gọi mỗi 15 phút)."""
        from ..services import alerts_service

        for code, res in registry.run_for_all(lambda app: alerts_service.run_all()).items():
            click.echo(f"{code}: {res}")

    @grp.command("backup")
    @click.option("--tax-code", help="Mã số thuế công ty (bỏ trống + --all: mọi công ty đang hoạt động)")
    @click.option("--all", "all_", is_flag=True, help="Sao lưu mọi công ty đang hoạt động")
    @click.option("--due", is_flag=True, help="Chỉ công ty đến hạn sao lưu tự động hằng ngày (dùng cho lịch chạy)")
    def backup_cmd(tax_code, all_, due):
        """Sao lưu CSDL + ảnh chứng từ của công ty vào TENANT_BACKUP_DIR."""
        if due:
            backup.run_due(click.echo)
            return
        with store.session() as s:
            codes = [tax_code] if tax_code else [t.tax_code for t in s.scalars(
                select(Tenant).where(Tenant.status == TenantStatus.ACTIVE))] if all_ else []
        if not codes:
            raise click.ClickException("Chọn --tax-code <MST> hoặc --all")
        for c in codes:
            b = backup.create_backup(store.normalize_tax_code(c) or c, "manual", "cli")
            click.echo(f"{c}: {b['name']} ({b['size'] / 1048576:.1f} MB)")

    @grp.command("demo-data")
    @click.option("--tax-code", required=True, help="Mã số thuế công ty cần thêm dữ liệu demo")
    def demo_cmd(tax_code):
        """Thêm dữ liệu demo vào một công ty (giữ nguyên dữ liệu đang có; chạy lại được)."""
        from ..demo_data import create_demo

        t = store.lookup(store.normalize_tax_code(tax_code) or "")
        if t is None:
            raise click.ClickException(f"Không có công ty {tax_code}")
        tapp = registry.build_app(t)
        try:
            with tapp.app_context(), tapp.test_request_context("/"):
                create_demo(click.echo)
        finally:
            registry._dispose(tapp)

    app.cli.add_command(grp)

    @app.cli.command("console-set-password")
    @click.option("--username", default="console")
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
    def set_password_cmd(username, password):
        """Đặt lại mật khẩu tài khoản console (tạo mới nếu chưa có), mở khóa."""
        store.ensure_console_db()
        errs = validate_password_strength(password)
        if errs:
            raise click.UsageError("; ".join(errs))
        with store.session() as s:
            u = s.scalar(select(ConsoleUser).where(ConsoleUser.username == username))
            if u is None:
                u = ConsoleUser(username=username, full_name=username)
                s.add(u)
            u.password_hash = hash_password(password)
            u.failed_logins, u.locked_until, u.active = 0, None, True
            s.commit()
        store.audit("cli", "console.password_reset", username=username)
        click.echo(f"Đã đặt mật khẩu console cho {username}")

    @app.cli.command("console-create-user")
    @click.option("--username", required=True)
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
    def create_user_cmd(username, password):
        """Tạo tài khoản quản trị console."""
        store.ensure_console_db()
        errs = validate_password_strength(password)
        if errs:
            raise click.UsageError("; ".join(errs))
        with store.session() as s:
            s.add(ConsoleUser(username=username, password_hash=hash_password(password), full_name=username))
            s.commit()
        click.echo(f"Đã tạo tài khoản console {username}")
