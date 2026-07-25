#!/bin/bash

# Script để chạy Embedded JPEG Exporter
# Đảm bảo rằng script này nằm trong cùng thư mục với exporter.py

echo "Kiểm tra môi trường Python..."
echo "============================"

# Kiểm tra xem Python có tồn tại không
if ! command -v python3 &> /dev/null
then
    echo "Python3 không được cài đặt. Vui lòng cài đặt Python3 trước khi chạy script này."
    exit 1
fi

# Kiểm tra xem exporter.py có tồn tại không
if [ ! -f "exporter.py" ]; then
    echo "Lỗi: Không tìm thấy file exporter.py"
    exit 1
fi

# Kiểm tra xem có hỗ trợ tkinter không
echo "Kiểm tra hỗ trợ tkinter..."
if ! python3 -c "import tkinter; print('tkinter available')" &> /dev/null; then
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
python3 exporter.py

echo "Kết thúc chương trình."