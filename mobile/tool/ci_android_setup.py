"""Chạy trên CI sau `flutter create`: tên app, quyền, chữ ký phát hành.

Chữ ký: nếu có biến môi trường ANDROID_KEYSTORE_BASE64 + ANDROID_KEYSTORE_PASSWORD (GitHub Secrets) thì ký bằng
khóa cố định -> các bản sau cài đè (cập nhật) được. Không có thì dùng khóa debug tạm của máy build (mỗi lần build khác
nhau, cập nhật phải gỡ bản cũ).
"""

import base64
import os
import re
import sys
from pathlib import Path

APP_LABEL = "TMS"
ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "android" / "app"


def manifest():
    m = APP / "src" / "main" / "AndroidManifest.xml"
    s = m.read_text()
    s = re.sub(r'android:label="[^"]*"', f'android:label="{APP_LABEL}"', s, count=1)
    perms = ["INTERNET", "ACCESS_FINE_LOCATION", "ACCESS_COARSE_LOCATION"]
    add = "".join(f'    <uses-permission android:name="android.permission.{p}"/>\n'
                  for p in perms if f"android.permission.{p}\"" not in s)
    s = s.replace("<application", add + "    <application", 1)
    # Android 11+: khai báo để mở trang web bằng trình duyệt (tải file Excel, gửi tệp)
    if "android.intent.action.VIEW" not in s or 'android:scheme="https"' not in s:
        s = s.replace("</manifest>", '    <queries>\n        <intent>\n'
                      '            <action android:name="android.intent.action.VIEW"/>\n'
                      '            <data android:scheme="https"/>\n        </intent>\n        <intent>\n'
                      '            <action android:name="android.intent.action.VIEW"/>\n'
                      '            <data android:scheme="http"/>\n        </intent>\n    </queries>\n</manifest>', 1)
    m.write_text(s)
    print("Manifest: label", APP_LABEL, "| quyền:", ", ".join(perms))


def signing():
    ks_b64 = os.getenv("ANDROID_KEYSTORE_BASE64", "").strip()
    pw = os.getenv("ANDROID_KEYSTORE_PASSWORD", "").strip()
    alias = os.getenv("ANDROID_KEY_ALIAS", "tms").strip() or "tms"
    key_pw = os.getenv("ANDROID_KEY_PASSWORD", "").strip() or pw
    if not ks_b64 or not pw:
        print("::warning::Chưa có ANDROID_KEYSTORE_BASE64 / ANDROID_KEYSTORE_PASSWORD – APK ký bằng khóa debug tạm "
              "(cập nhật bản sau phải gỡ bản cũ). Xem docs/DEPLOYMENT.md mục Phát hành mobile.")
        return False
    ks = APP / "release.jks"
    ks.write_bytes(base64.b64decode(ks_b64))
    kts = APP / "build.gradle.kts"
    groovy = APP / "build.gradle"
    if kts.exists():
        s = kts.read_text()
        block = (f'    signingConfigs {{\n        create("release") {{\n            storeFile = file("release.jks")\n'
                 f'            storePassword = System.getenv("ANDROID_KEYSTORE_PASSWORD")\n'
                 f'            keyAlias = "{alias}"\n'
                 f'            keyPassword = System.getenv("ANDROID_KEY_PASSWORD")?.takeIf {{ it.isNotBlank() }}'
                 f' ?: System.getenv("ANDROID_KEYSTORE_PASSWORD")\n'
                 f'        }}\n    }}\n\n    buildTypes {{')
        s = s.replace("    buildTypes {", block, 1)
        s = s.replace('signingConfig = signingConfigs.getByName("debug")',
                      'signingConfig = signingConfigs.getByName("release")')
        kts.write_text(s)
    elif groovy.exists():
        s = groovy.read_text()
        block = (f"    signingConfigs {{\n        release {{\n            storeFile file('release.jks')\n"
                 f"            storePassword System.getenv('ANDROID_KEYSTORE_PASSWORD')\n"
                 f"            keyAlias '{alias}'\n"
                 f"            keyPassword System.getenv('ANDROID_KEY_PASSWORD') ?: System.getenv('ANDROID_KEYSTORE_PASSWORD')\n"
                 f"        }}\n    }}\n\n    buildTypes {{")
        s = s.replace("    buildTypes {", block, 1)
        s = s.replace("signingConfig signingConfigs.debug", "signingConfig signingConfigs.release")
        groovy.write_text(s)
    else:
        sys.exit("Không tìm thấy android/app/build.gradle(.kts)")
    os.environ.setdefault("ANDROID_KEY_PASSWORD", key_pw)
    print("Chữ ký: khóa phát hành cố định (alias", alias + ")")
    return True


def proguard():
    """ML Kit nhận dạng chữ: chỉ dùng mô hình chữ Latin; bỏ cảnh báo R8 về các mô hình chữ khác không đóng gói."""
    rules = APP / "proguard-rules.pro"
    extra = "\n".join(f"-dontwarn com.google.mlkit.vision.text.{x}.**"
                      for x in ("chinese", "devanagari", "japanese", "korean")) + "\n"
    old = rules.read_text() if rules.exists() else ""
    if "mlkit.vision.text.chinese" not in old:
        rules.write_text(old + extra)


if __name__ == "__main__":
    manifest()
    proguard()
    signed = signing()
    out = os.getenv("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"signed={'true' if signed else 'false'}\n")
