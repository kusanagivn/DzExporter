#!/usr/bin/env bash

# Build Embedded JPEG Exporter.app bằng PyInstaller.
# Có thể chọn Python khác bằng: PYTHON=/path/to/python ./build.sh

set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PYTHON:-python3}"
SPEC_FILE="$ROOT_DIR/exporter.spec"

fail() {
    echo "Lỗi: $*" >&2
    exit 1
}

echo "==> Đang build Embedded JPEG Exporter"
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

echo "==> Xóa artifact build cũ"
rm -rf "$ROOT_DIR/build" "$ROOT_DIR/dist"

echo "==> Chạy PyInstaller"
"$PYTHON" -m PyInstaller \
    --noconfirm \
    --clean \
    --distpath "$ROOT_DIR/dist" \
    --workpath "$ROOT_DIR/build" \
    "$SPEC_FILE"

APP_PATH="$ROOT_DIR/dist/Embedded JPEG Exporter.app"
[[ -d "$APP_PATH" ]] || fail "Build hoàn tất nhưng không tìm thấy: $APP_PATH"

echo
echo "Build thành công:"
echo "  $APP_PATH"
echo
echo "Mở ứng dụng bằng:"
echo "  open \"$APP_PATH\""