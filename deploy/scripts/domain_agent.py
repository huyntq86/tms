#!/usr/bin/env python3
"""dapms-domain-agent: chạy trên máy chủ (systemd timer mỗi phút).

Hỏi console DAPMS các tên miền riêng cần thêm / gỡ -> gọi add-domain.sh (nginx + SSL) -> báo kết quả về console.
Chỉ dùng thư viện chuẩn Python 3. Đọc SECRET_KEY, CONSOLE_BIND, CONSOLE_PORT, CERTBOT_EMAIL từ deploy/.env.
"""

import hashlib
import hmac
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEPLOY = HERE.parent
ENV_FILE = Path(os.getenv("DAPMS_ENV", DEPLOY / ".env"))


def read_env(path: Path) -> dict:
    env = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        env[k.strip()] = v
    return env


def main() -> int:
    env = read_env(ENV_FILE)
    if env.get("MULTI_TENANT", "0") != "1":
        return 0
    token = env.get("CONSOLE_AGENT_TOKEN") or hmac.new(
        env.get("SECRET_KEY", "dev-secret-change-me-0123456789abcdef").encode(), b"tenant:domain-agent",
        hashlib.sha256).hexdigest()
    bind = env.get("CONSOLE_BIND") or "127.0.0.1"
    base = f"http://{bind}:{env.get('CONSOLE_PORT') or '8020'}/console/agent"
    hdr = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    def call(method, url, body=None):
        req = urllib.request.Request(url, method=method, headers=hdr,
                                     data=json.dumps(body).encode() if body is not None else None)
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read() or b"{}")

    try:
        data = call("GET", base + "/jobs")
    except Exception as exc:  # noqa: BLE001
        print(f"Không gọi được console {base}: {exc}", file=sys.stderr)
        return 1
    email = env.get("CERTBOT_EMAIL") or data.get("email") or ""
    upstream_env = dict(os.environ)
    if env.get("DAPMS_UPSTREAM"):
        upstream_env["DAPMS_UPSTREAM"] = env["DAPMS_UPSTREAM"]
    for job in data.get("jobs", []):
        d = job["domain"]
        cmd = [str(HERE / "add-domain.sh")] + (["--remove", d] if job["action"] == "remove" else [d] + ([email] if email else []))
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=600, env=upstream_env)
        out = (p.stdout + "\n" + p.stderr).strip()
        if job["action"] == "remove":
            result = "removed" if p.returncode == 0 else "error"
        else:
            result = {0: "ok", 3: "wait_dns"}.get(p.returncode, "error")
        print(f"{d}: {job['action']} -> {result}")
        try:
            call("POST", f"{base}/jobs/{job['id']}",
                 {"result": result, "note": out[-1500:], "domain": d, "tenant": job.get("tenant")})
        except Exception as exc:  # noqa: BLE001
            print(f"Không báo được kết quả {d}: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
