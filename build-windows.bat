@echo off
setlocal EnableDelayedExpansion
chcp 65001 >nul

rem Build DzExporter.exe (va DzExporter-<ver>-x64.msi) cho Windows.
rem Chay truc tiep bang Command Prompt hoac PowerShell tren may Windows
rem (khong can Git Bash/MSYS2). PyInstaller khong ho tro cross-compile,
rem nen khong the build .exe tu macOS/Linux.
rem Co the chon Python khac bang:
rem   set PYTHON=C:\path\to\python.exe
rem   build-windows.bat
rem
rem Buoc dong goi MSI can WiX v3; make_msi.py tu tai ve .wix\ neu chua co.
rem Bo qua buoc nay bang:  build-windows.bat --no-msi

set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"

if not defined PYTHON set "PYTHON=python"
set "SPEC_FILE=%ROOT_DIR%\exporter.spec"

set "BUILD_MSI=1"
if /i "%~1"=="--no-msi" set "BUILD_MSI=0"

echo ==^> Dang build DzExporter cho Windows
echo     Thu muc du an: %ROOT_DIR%

where %PYTHON% >nul 2>nul
if errorlevel 1 (
    echo Loi: Khong tim thay Python: %PYTHON%
    exit /b 1
)

if not exist "%SPEC_FILE%" (
    echo Loi: Khong tim thay %SPEC_FILE%
    exit /b 1
)
if not exist "%ROOT_DIR%\exporter.py" (
    echo Loi: Khong tim thay exporter.py
    exit /b 1
)
if not exist "%ROOT_DIR%\icon.ico" (
    echo Loi: Khong tim thay icon.ico
    exit /b 1
)

"%PYTHON%" -c "import tkinter" >nul 2>nul
if errorlevel 1 (
    echo Loi: Python hien tai khong co tkinter. Hay dung ban Python cai tu python.org ^(co san tkinter^).
    exit /b 1
)

"%PYTHON%" -m PyInstaller --version >nul 2>nul
if errorlevel 1 (
    echo Loi: Chua cai PyInstaller cho Python nay. Cai bang: %PYTHON% -m pip install pyinstaller
    exit /b 1
)

echo ==^> Xoa artifact build cu
if exist "%ROOT_DIR%\build" rd /s /q "%ROOT_DIR%\build"
if exist "%ROOT_DIR%\dist" rd /s /q "%ROOT_DIR%\dist"

echo ==^> Chay PyInstaller
"%PYTHON%" -m PyInstaller ^
    --noconfirm ^
    --clean ^
    --distpath "%ROOT_DIR%\dist" ^
    --workpath "%ROOT_DIR%\build" ^
    "%SPEC_FILE%"
if errorlevel 1 (
    echo Loi: PyInstaller that bai.
    exit /b 1
)

set "EXE_PATH=%ROOT_DIR%\dist\DzExporter\DzExporter.exe"
if not exist "%EXE_PATH%" (
    echo Loi: Build hoan tat nhung khong tim thay: %EXE_PATH%
    exit /b 1
)

if "%BUILD_MSI%"=="0" (
    echo ==^> Bo qua buoc dong goi MSI ^(--no-msi^)
) else (
    echo ==^> Dong goi MSI
    "%PYTHON%" "%ROOT_DIR%\make_msi.py"
    if errorlevel 1 (
        echo Loi: Dong goi MSI that bai.
        exit /b 1
    )
)

echo.
echo Build thanh cong:
echo   %EXE_PATH%
echo.
echo Chay ung dung bang cach mo:
echo   dist\DzExporter\DzExporter.exe

endlocal
exit /b 0
