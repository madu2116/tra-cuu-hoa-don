#!/bin/bash
# Build lại portable ZIP từ Linux (không cần Windows).
# Yêu cầu: windows-portable/dist/TraCuuHoaDon/runtime/ đã tồn tại (tạo 1 lần
# bằng cross-build uv — xem CLAUDE.md mục 2026-07-05 "cross-build từ Linux").
# Cách chạy:  ./windows-portable/build_zip_linux.sh v1.5
set -e

VERSION="${1:?Cách dùng: build_zip_linux.sh <version, vd v1.5>}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIST="$ROOT/windows-portable/dist"
D="$DIST/TraCuuHoaDon"
TPL="$ROOT/windows-portable/templates"

[ -d "$D/runtime/Lib/site-packages" ] || { echo "LỖI: chưa có runtime — xem hướng dẫn cross-build trong CLAUDE.md"; exit 1; }

echo "=== 1/4: Copy app code ==="
cp "$ROOT"/{server.py,runner.py,login.py,config.py,captcha.py,api_search.py,excel_export.py,pdf_export.py,invoice_template.xlsx,requirements.txt} "$D/app/"
rm -rf "$D/app/templates" "$D/app/invoice_assets"
cp -r "$ROOT/templates" "$ROOT/invoice_assets" "$D/app/"
mkdir -p "$D/app/output" "$D/system"

echo "=== 2/4: Copy launcher ==="
cp "$TPL"/{TraCuuHoaDon.vbs,README_USER.txt} "$D/"
cp "$TPL"/{updater.py,launcher.py,update.ini} "$D/system/"
# Repo public → updater gọi GitHub không cần token. KHÔNG nhúng token vào gói
# phát hành công khai (ai tải gói cũng đọc được token).
sed -i "s|^token =.*|token =|" "$D/system/update.ini"

# .env của app (portable dùng Chrome sẵn có, không chứa credentials)
printf 'LOGIN_URL=https://hoadondientu.gdt.gov.vn\r\nOUTPUT_DIR=output\r\nHEADLESS=true\r\nSLOW_MO=100\r\nBROWSER_CHANNEL=chrome\r\n' > "$D/app/.env"

echo "=== 3/4: Ghi SHA hiện tại vào update_state.json ==="
SHA="$(git -C "$ROOT" rev-parse HEAD)"
printf '{"sha": "%s"}' "$SHA" > "$D/system/update_state.json"
echo "    SHA: ${SHA:0:7}"

echo "=== 4/4: Đóng gói ==="
cd "$DIST"
rm -f TraCuuHoaDon-*-portable.zip
python3 -c "import shutil; shutil.make_archive('TraCuuHoaDon-$VERSION-portable','zip','.','TraCuuHoaDon')"
python3 -c "
import zipfile
z = zipfile.ZipFile('TraCuuHoaDon-$VERSION-portable.zip')
assert z.testzip() is None, 'ZIP hỏng!'
ini = z.read('TraCuuHoaDon/system/update.ini').decode()
assert not any(l.startswith('token = ') and len(l) > 10 for l in ini.splitlines()), 'update.ini có token — KHÔNG phát hành!'
print('Integrity: OK | token: trống (đúng cho bản public)')
"
du -sh "TraCuuHoaDon-$VERSION-portable.zip"
echo "HOÀN TẤT: $DIST/TraCuuHoaDon-$VERSION-portable.zip"
