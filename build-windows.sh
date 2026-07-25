#!/usr/bin/env bash

# Build exporter.exe cho Windows bằng PyInstaller.
# Chạy script này TRÊN MÁY WINDOWS (Git Bash / MSYS2), vì PyInstaller không
# hỗ trợ cross-compile — không thể build .exe từ macOS/Linux.
# Có thể chọn Python khác bằng: PYTHON=/path/to/python ./build-windows.sh

set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PYTHON:-python}"
SPEC_FILE="$ROOT_DIR/exporter.spec"

fail() {
    echo "Lỗi: $*" >&2
    exit 1
}

echo "==> Đang build Embedded JPEG Exporter cho Windows"
echo "    Thư mục dự án: $ROOT_DIR"

case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*) ;;
    *) fail "File build này dành cho Windows (chạy qua Git Bash/MSYS2)." ;;
esac

command -v "$PYTHON" >/dev/null 2>&1 || fail "Không tìm thấy Python: $PYTHON"
[[ -f "$SPEC_FILE" ]] || fail "Không tìm thấy $SPEC_FILE"
[[ -f "$ROOT_DIR/exporter.py" ]] || fail "Không tìm thấy exporter.py"
[[ -f "$ROOT_DIR/icon.ico" ]] || fail "Không tìm thấy icon.ico"
[[ -f "$ROOT_DIR/exiftool/exiftool.exe" ]] || fail "Không tìm thấy exiftool/exiftool.exe"
[[ -d "$ROOT_DIR/exiftool/exiftool_files" ]] || fail "Không tìm thấy exiftool/exiftool_files (bắt buộc để exiftool.exe chạy được)"

"$PYTHON" -c 'import tkinter' >/dev/null 2>&1 \
    || fail "Python hiện tại không có tkinter. Hãy dùng bản Python cài từ python.org (có sẵn tkinter)."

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

EXE_PATH="$ROOT_DIR/dist/exporter/exporter.exe"
[[ -f "$EXE_PATH" ]] || fail "Build hoàn tất nhưng không tìm thấy: $EXE_PATH"

echo
echo "Build thành công:"
echo "  $EXE_PATH"
echo
echo "Chạy ứng dụng bằng cách mở:"
echo "  dist/exporter/exporter.exe"
