"""
updater.py — kiểm tra & cập nhật code app từ GitHub cho bản portable Windows.

Được launcher.py gọi TRƯỚC khi khởi động server:
  1. Gọi GitHub API lấy commit mới nhất của nhánh main, so với SHA đang lưu
     trong update_state.json.
  2. Nếu có bản mới → hiện thông báo (message + ngày commit) và hỏi [Y/n].
     Chỉ khi user đồng ý mới tải zipball về, đồng bộ code vào app/.
  3. Mọi lỗi (mất mạng, token sai, chưa cấu hình...) chỉ in cảnh báo rồi
     tiếp tục khởi động bản hiện tại — KHÔNG bao giờ chặn app.

Giao diện: hỏi update bằng hộp thoại Windows native (MessageBoxW qua ctypes,
không cần cài gì thêm — Python embeddable không có tkinter). Không phải
Windows/lỗi GUI → fallback hỏi Y/n trong console.

An toàn:
  - app/.env không bao giờ bị đè (repo gitignore .env nên zipball không có).
  - Nếu requirements.txt trên repo khác bản local → thử tự tải wheel pure-Python
    (py3-none-any, không cần biên dịch) từ PyPI và giải nén thẳng vào
    runtime/Lib/site-packages (không cần pip — bản portable dùng Python nhúng
    không có pip). Chỉ package nào KHÔNG có bản universal wheel (cần biên dịch
    C, hoặc chỉ có sdist) mới từ chối update, báo user cần bản portable đầy đủ
    mới — xem CLAUDE.md 2026-09-24 "auto-update tự cài dependency".
  - updater.py TỰ cập nhật chính nó (từ windows-portable/templates/ trong
    zipball — file .py đang chạy đã nằm trong RAM, đè an toàn; hiệu lực từ
    lần chạy sau). KHÔNG tự update file .bat (sửa .bat đang chạy gây lỗi
    Windows) và update.ini (chứa token user đã điền).

Cấu hình trong update.ini (cạnh file này): repo, branch, token. Repo public
không cần token (GitHub API không xác thực: 60 request/giờ/IP, đủ dùng);
token (fine-grained PAT, Contents: Read-only) chỉ cần khi trỏ tới repo private.
"""

import configparser
import io
import json
import shutil
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE        = Path(__file__).resolve().parent   # <gói>/system
ROOT        = HERE.parent                       # thư mục người dùng giải nén
APP_DIR     = ROOT / "app"
STATE_FILE  = HERE / "update_state.json"
CONFIG_FILE = HERE / "update.ini"

# Những gì được đồng bộ từ repo vào app/ (khớp FilesToCopy của build_portable.ps1)
SYNC_FILES = [
    "server.py", "runner.py", "login.py", "config.py", "captcha.py",
    "api_search.py", "excel_export.py", "pdf_export.py",
    "invoice_template.xlsx", "requirements.txt",
]
SYNC_DIRS = ["templates", "invoice_assets"]


def _load_config() -> dict | None:
    if not CONFIG_FILE.exists():
        print("[Update] Không thấy update.ini — bỏ qua kiểm tra cập nhật.")
        return None
    cfg = configparser.ConfigParser()
    cfg.read(CONFIG_FILE, encoding="utf-8")
    sec = cfg["update"] if cfg.has_section("update") else {}
    token = (sec.get("token") or "").strip()   # trống = repo public, gọi không xác thực
    return {
        "repo":   (sec.get("repo") or "madu2116/tra-cuu-hoa-don").strip(),
        "branch": (sec.get("branch") or "main").strip(),
        "token":  token,
    }


def _api_get(url: str, token: str) -> bytes:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "TraCuuHoaDon-updater",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def _pypi_get(url: str) -> bytes:
    """GET không cần auth (PyPI public)."""
    req = urllib.request.Request(url, headers={"User-Agent": "TraCuuHoaDon-updater"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def _requirements_diff(new_req: str, old_req: str) -> list[str]:
    """Các dòng requirement có trong bản mới mà KHÔNG có y nguyên trong bản cũ
    (package mới thêm hoặc đổi version) — bỏ qua dòng giống hệt để không tải
    lại những gì đã có sẵn."""
    old_lines = {l.strip() for l in old_req.splitlines() if l.strip()}
    return [l.strip() for l in new_req.splitlines() if l.strip() and l.strip() not in old_lines]


def _find_universal_wheel_url(name: str, version: str) -> str | None:
    """Tìm URL wheel py3-none-any (pure Python, không cần biên dịch) cho
    name==version trên PyPI. None nếu không có (cần bản binary/sdist)."""
    try:
        data = json.loads(_pypi_get(f"https://pypi.org/pypi/{name}/{version}/json"))
    except Exception:
        return None
    for f in data.get("urls", []):
        fname = f.get("filename", "")
        if f.get("packagetype") == "bdist_wheel" and (
            fname.endswith("-py3-none-any.whl") or fname.endswith("-py2.py3-none-any.whl")
        ):
            return f.get("url")
    return None


def _install_wheel(url: str, site_packages: Path) -> bool:
    """Tải wheel rồi giải nén thẳng vào site-packages — wheel pure-Python chỉ
    là 1 file zip đúng cấu trúc site-packages nên không cần pip để "cài"."""
    try:
        wheel_bytes = _pypi_get(url)
        zipfile.ZipFile(io.BytesIO(wheel_bytes)).extractall(site_packages)
        return True
    except Exception as e:
        print(f"[Update] ⚠ Lỗi tải/giải nén {url}: {e!r}")
        return False


def _try_auto_install_deps(new_req: str, old_req: str) -> bool:
    """Cố tự cài các dependency mới/đổi version qua wheel pure-Python (không
    cần pip). True nếu TẤT CẢ cài được (hoặc không có gì đổi) — False nếu có
    cái nào cần biên dịch/không có universal wheel → phải chờ bản ZIP đầy đủ."""
    diff = _requirements_diff(new_req, old_req)
    if not diff:
        return True

    site_packages = ROOT / "runtime" / "Lib" / "site-packages"
    for line in diff:
        if "==" not in line:
            print(f"[Update] ⚠ Không parse được dòng requirement: {line!r} — cần bản ZIP đầy đủ.")
            return False
        name, _, version = line.partition("==")
        name, version = name.strip(), version.strip()
        print(f"[Update] Cần cài thêm: {name}=={version}...")
        url = _find_universal_wheel_url(name, version)
        if not url:
            print(f"[Update] ⚠ {name}=={version} không có bản pure-Python (cần biên dịch) — cần bản ZIP đầy đủ.")
            return False
        if not _install_wheel(url, site_packages):
            return False
        print(f"[Update] ✓ Đã cài {name}=={version}.")
    return True


def _local_sha() -> str | None:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8")).get("sha")
    except Exception:
        return None


def _save_sha(sha: str):
    STATE_FILE.write_text(json.dumps({"sha": sha}), encoding="utf-8")


def _latest_commit(cfg: dict) -> dict:
    """Trả về {"sha", "message", "date"} của commit mới nhất trên branch."""
    data = json.loads(_api_get(
        f"https://api.github.com/repos/{cfg['repo']}/commits/{cfg['branch']}",
        cfg["token"],
    ))
    commit = data.get("commit", {})
    return {
        "sha":     data["sha"],
        "message": (commit.get("message") or "").split("\n")[0],
        "date":    (commit.get("author") or {}).get("date", ""),
    }


def _apply_update(zip_bytes: bytes) -> bool:
    """Đồng bộ SYNC_FILES/SYNC_DIRS từ zipball vào app/. True nếu thành công.

    Nếu requirements.txt thay đổi: thử tự cài dependency mới qua wheel
    pure-Python (xem _try_auto_install_deps). Chỉ từ chối (trả False) khi có
    dependency cần biên dịch/không có universal wheel — lúc đó cần bản
    portable ZIP đầy đủ mới, không tự cài được.
    """
    zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    names = zf.namelist()
    prefix = names[0].split("/")[0] + "/"   # zipball GitHub: "{owner}-{repo}-{sha7}/..."

    new_req = zf.read(f"{prefix}requirements.txt").decode("utf-8").strip()
    old_req_path = APP_DIR / "requirements.txt"
    old_req = old_req_path.read_text(encoding="utf-8").strip() if old_req_path.exists() else ""
    if new_req != old_req:
        print("[Update] requirements.txt đã thay đổi — thử tự cài dependency mới (không cần pip)...")
        if not _try_auto_install_deps(new_req, old_req):
            return False
        print("[Update] ✓ Đã tự cài xong dependency mới.")

    for f in SYNC_FILES:
        member = f"{prefix}{f}"
        if member in names:
            (APP_DIR / f).write_bytes(zf.read(member))

    for d in SYNC_DIRS:
        dir_members = [n for n in names if n.startswith(f"{prefix}{d}/") and not n.endswith("/")]
        if not dir_members:
            continue
        target = APP_DIR / d
        shutil.rmtree(target, ignore_errors=True)   # xóa sạch tránh file cũ mồ côi
        for n in dir_members:
            rel = n[len(prefix):]
            dest = APP_DIR / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(n))

    # Tự cập nhật các file launcher (hiệu lực từ lần chạy sau — file .py đang
    # chạy đã nằm trong RAM, .vbs thì wscript đã thoát ngay sau khi Run).
    for fname, folder in (("updater.py", HERE), ("launcher.py", HERE), ("TraCuuHoaDon.vbs", ROOT)):
        member = f"{prefix}windows-portable/templates/{fname}"
        if member in names:
            (folder / fname).write_bytes(zf.read(member))

    return True


def _msgbox(text: str, title: str, flags: int) -> int | None:
    """Hộp thoại Windows native. Trả về mã nút bấm, hoặc None nếu không khả dụng."""
    try:
        import ctypes
        return ctypes.windll.user32.MessageBoxW(0, text, title, flags)
    except Exception:
        return None

# MessageBoxW flags
_MB_YESNO        = 0x00000004
_MB_ICONQUESTION = 0x00000020
_MB_ICONINFO     = 0x00000040
_MB_TOPMOST      = 0x00040000
_IDYES           = 6


def _ask_update(latest: dict, local: str | None) -> bool:
    """Hỏi user có update không — ưu tiên dialog Windows, fallback console Y/n."""
    detail = (
        f"Nội dung:  {latest['message']}\n"
        f"Ngày:  {latest['date'][:10]}\n"
        f"Phiên bản:  {(local or 'chưa rõ')[:7]}  →  {latest['sha'][:7]}"
    )
    ret = _msgbox(
        f"Có bản cập nhật mới!\n\n{detail}\n\nCập nhật ngay?",
        "Tra cứu Hóa đơn — Cập nhật",
        _MB_YESNO | _MB_ICONQUESTION | _MB_TOPMOST,
    )
    if ret is not None:
        return ret == _IDYES

    # Fallback console (không phải Windows / GUI lỗi)
    print()
    print("=" * 55)
    print("  CÓ BẢN CẬP NHẬT MỚI!")
    print(f"  • Nội dung : {latest['message']}")
    print(f"  • Ngày     : {latest['date'][:10]}")
    print(f"  • Phiên bản: {(local or 'chưa rõ')[:7]} → {latest['sha'][:7]}")
    print("=" * 55)
    try:
        ans = input("  Cập nhật ngay? [Y/n]: ").strip().lower()
    except EOFError:
        return False
    return ans in ("", "y", "yes")


def main(app_is_running: bool = False):
    cfg = _load_config()
    if not cfg:
        return

    print(f"[Update] Đang kiểm tra bản mới ({cfg['repo']}, nhánh {cfg['branch']})...")
    latest = _latest_commit(cfg)
    local = _local_sha()

    if latest["sha"] == local:
        print(f"[Update] ✓ Đang dùng bản mới nhất ({latest['sha'][:7]}).")
        return

    # App đang chạy sẵn → không thể ghi đè file → chỉ thông báo, không apply
    if app_is_running:
        detail = (
            f"Nội dung:  {latest['message']}\n"
            f"Ngày:  {latest['date'][:10]}\n"
            f"Phiên bản:  {(local or 'chưa rõ')[:7]}  →  {latest['sha'][:7]}"
        )
        _msgbox(
            f"Có bản cập nhật mới!\n\n{detail}\n\n"
            "Bấm nút \"Tắt ứng dụng\" trên web rồi mở lại để cập nhật.",
            "Tra cứu Hóa đơn — Cập nhật",
            _MB_ICONINFO | _MB_TOPMOST,
        )
        print(f"[Update] ℹ Có bản mới ({latest['sha'][:7]}) nhưng app đang chạy — không thể apply ngay.")
        return

    if not _ask_update(latest, local):
        print("[Update] Bỏ qua — khởi động bản hiện tại.")
        return

    print("[Update] Đang tải bản mới...")
    zip_bytes = _api_get(
        f"https://api.github.com/repos/{cfg['repo']}/zipball/{latest['sha']}",
        cfg["token"],
    )
    if _apply_update(zip_bytes):
        _save_sha(latest["sha"])
        print(f"[Update] ✓ Đã cập nhật lên {latest['sha'][:7]} — khởi động bản mới.")
        _msgbox(
            f"Đã cập nhật thành công lên bản {latest['sha'][:7]}.\n"
            "Ứng dụng sẽ khởi động ngay bây giờ.",
            "Tra cứu Hóa đơn — Cập nhật",
            _MB_ICONINFO | _MB_TOPMOST,
        )
    else:
        _msgbox(
            "Bản cập nhật này cần 1 dependency không tự cài được (cần biên dịch).\n"
            "Tải file portable ZIP mới tại github.com/madu2116/tra-cuu-hoa-don/releases\n\n"
            "Ứng dụng vẫn chạy bình thường với phiên bản hiện tại.",
            "Tra cứu Hóa đơn — Cần bản đầy đủ",
            _MB_ICONINFO | _MB_TOPMOST,
        )


def run(app_is_running: bool = False):
    """Entry point an toàn (không bao giờ raise) — launcher.py và __main__ đều gọi hàm này."""
    try:
        main(app_is_running)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            print("[Update] ⚠ Token không hợp lệ/hết hạn — kiểm tra lại update.ini. Bỏ qua.")
        else:
            print(f"[Update] ⚠ GitHub trả lỗi HTTP {e.code} — bỏ qua kiểm tra cập nhật.")
    except Exception as e:
        print(f"[Update] ⚠ Không kiểm tra được cập nhật ({e!r}) — khởi động bản hiện tại.")


if __name__ == "__main__":
    run()
