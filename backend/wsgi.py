import os

from dotenv import load_dotenv

load_dotenv()

if os.getenv("CONSOLE_ONLY", "0") == "1":
    # Tiến trình console riêng: chỉ /console, chỉ IP nội bộ (CONSOLE_ALLOWED_NETS), cổng gắn vào IP private
    from tms.tenancy.console import create_console_app  # noqa: E402

    console_app = app = create_console_app(console_only=True)
elif os.getenv("MULTI_TENANT", "0").lower() in ("1", "true", "yes", "on"):
    # Nhiều công ty: console + cổng đăng nhập theo MST; mỗi công ty /t/<MST>/ với database riêng
    from tms.tenancy.dispatcher import build_wsgi  # noqa: E402

    console_app, app = build_wsgi()
else:
    # Một công ty (như các bản trước)
    from tms import create_app  # noqa: E402

    app = create_app()
    console_app = None
