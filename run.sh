#!/bin/bash

# Script để chạy Embedded JPEG Exporter
# Đảm bảo rằng script này nằm trong cùng thư mục với exporter.py

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

echo "Kiểm tra môi trường Python..."
echo "============================"

# Ưu tiên dùng Python trong .venv của project (đã cài sẵn Pillow, ...)
if [[ -z "${PYTHON:-}" && -x "$ROOT_DIR/.venv/bin/python3" ]]; then
    PYTHON="$ROOT_DIR/.venv/bin/python3"
else
    PYTHON="${PYTHON:-python3}"
fi

# Kiểm tra xem Python có tồn tại không
if ! command -v "$PYTHON" &> /dev/null
then
    echo "Python3 không được cài đặt. Vui lòng cài đặt Python3 trước khi chạy script này."
    exit 1
fi

echo "Dùng Python: $PYTHON"

# Kiểm tra xem exporter.py có tồn tại không
if [ ! -f "exporter.py" ]; then
    echo "Lỗi: Không tìm thấy file exporter.py"
    exit 1
fi

# Kiểm tra xem có thư viện Pillow (PIL) không, tự cài nếu thiếu
echo "Kiểm tra thư viện Pillow (PIL)..."
if ! "$PYTHON" -c "import PIL" &> /dev/null; then
    echo "Chưa có Pillow, đang cài đặt..."
    if ! "$PYTHON" -m pip install --quiet Pillow; then
        echo "LỖI: Không cài được Pillow tự động."
        echo "Hãy cài thủ công bằng lệnh:"
        echo "   $PYTHON -m pip install Pillow"
        exit 1
    fi
    echo "Đã cài Pillow thành công."
fi

# Kiểm tra xem có hỗ trợ tkinter không
echo "Kiểm tra hỗ trợ tkinter..."
if ! "$PYTHON" -c "import tkinter; print('tkinter available')" &> /dev/null; then
    echo "LỖI: Môi trường Python hiện tại không hỗ trợ tkinter (module _tkinter không có sẵn)"
    echo ""
    echo "Các giải pháp:"
    echo "1. Cài đặt Python với hỗ trợ GUI (tkinter):"
    echo "   - Nếu dùng Homebrew: brew install python-tk"
    echo "   - Nếu dùng pyenv hoặc các công cụ quản lý Python khác, cài đặt lại Python với tkinter"
    echo ""
    echo "2. Sử dụng phiên bản Python khác có hỗ trợ GUI nếu có sẵn"
    echo ""
    echo "3. Chạy trực tiếp file exporter.py bằng lệnh: python3 exporter.py"
    echo ""
    echo "Để kiểm tra Python hiện tại:"
    echo "   which python3"
    echo "   python3 --version"
    exit 1
fi

echo "Môi trường hỗ trợ tkinter, đang chạy ứng dụng..."
echo "================================================"

# Chạy exporter.py
"$PYTHON" exporter.py

echo "Kết thúc chương trình."