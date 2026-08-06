#!/usr/bin/env bash

# Build DzExporter.app và đóng gói thành file .dmg bằng PyInstaller + hdiutil.
# Có thể chọn Python khác bằng: PYTHON=/path/to/python ./build.sh

set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [[ -z "${PYTHON:-}" && -x "$ROOT_DIR/.venv/bin/python3" ]]; then
    PYTHON="$ROOT_DIR/.venv/bin/python3"
else
    PYTHON="${PYTHON:-python3}"
fi
SPEC_FILE="$ROOT_DIR/exporter.spec"

fail() {
    echo "Lỗi: $*" >&2
    exit 1
}

echo "==> Đang build DzExporter"
echo "    Thư mục dự án: $ROOT_DIR"

[[ "$(uname -s)" == "Darwin" ]] || fail "File build này dành cho macOS."
command -v "$PYTHON" >/dev/null 2>&1 || fail "Không tìm thấy Python: $PYTHON"
[[ -f "$SPEC_FILE" ]] || fail "Không tìm thấy $SPEC_FILE"
[[ -f "$ROOT_DIR/exporter.py" ]] || fail "Không tìm thấy exporter.py"
[[ -f "$ROOT_DIR/icon.icns" ]] || fail "Không tìm thấy icon.icns"

"$PYTHON" -c 'import tkinter' >/dev/null 2>&1 \
    || fail "Python hiện tại không có tkinter. Hãy dùng Python có hỗ trợ tkinter."

"$PYTHON" -m PyInstaller --version >/dev/null 2>&1 \
    || fail "Chưa cài PyInstaller cho Python này. Cài bằng: $PYTHON -m pip install pyinstaller"

command -v hdiutil >/dev/null 2>&1 || fail "Không tìm thấy hdiutil (cần để tạo file .dmg)."

echo "==> Xóa artifact build cũ"
rm -rf "$ROOT_DIR/build" "$ROOT_DIR/dist"

echo "==> Chạy PyInstaller"
"$PYTHON" -m PyInstaller \
    --noconfirm \
    --clean \
    --distpath "$ROOT_DIR/dist" \
    --workpath "$ROOT_DIR/build" \
    "$SPEC_FILE"

APP_NAME="DzExporter"
APP_PATH="$ROOT_DIR/dist/$APP_NAME.app"
[[ -d "$APP_PATH" ]] || fail "Build hoàn tất nhưng không tìm thấy: $APP_PATH"

echo "==> Tạo file DMG"
DMG_PATH="$ROOT_DIR/dist/$APP_NAME.dmg"
STAGING_DIR="$(mktemp -d)"
trap 'rm -rf "$STAGING_DIR"' EXIT

cp -R "$APP_PATH" "$STAGING_DIR/"
ln -s /Applications "$STAGING_DIR/Applications"
rm -f "$DMG_PATH"
hdiutil create \
    -volname "$APP_NAME" \
    -srcfolder "$STAGING_DIR" \
    -ov \
    -format UDZO \
    "$DMG_PATH" >/dev/null

[[ -f "$DMG_PATH" ]] || fail "Tạo DMG thất bại: $DMG_PATH"

echo
echo "Build thành công:"
echo "  $APP_PATH"
echo "  $DMG_PATH"
echo
echo "Mở ứng dụng bằng:"
echo "  open \"$APP_PATH\""
echo
echo "Cài đặt bằng cách mở file DMG rồi kéo vào thư mục Applications:"
echo "  open \"$DMG_PATH\""