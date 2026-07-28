#!/usr/bin/env python3
"""Package the PyInstaller output in dist/DzExporter into a Windows .msi.

Run after build-windows.bat has produced dist/DzExporter/. Harvests that
folder into a WiX source file and compiles it with candle/light:

    python make_msi.py

WiX v3 is located in this order: the WIX env var (a WiX install root, as set
by the official installer), then .wix/ beside this script, then PATH. If none
has candle.exe, the v3.14 binaries are downloaded into .wix/ -- they are
self-contained, so this needs no .NET SDK and no admin rights.

Component GUIDs are derived from each file's relative path (uuid5), not
generated fresh per build, so repair/upgrade keeps matching components across
releases instead of orphaning them.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE_DIR = ROOT / "dist" / "DzExporter"
BUILD_DIR = ROOT / "build" / "msi"
OUTPUT_DIR = ROOT / "dist"
WIX_DIR = ROOT / ".wix"

APP_NAME = "DzExporter"
APP_EXE = "DzExporter.exe"
MANUFACTURER = "Dzung Tran Photography"
DESCRIPTION = "Extract embedded JPEGs from RAW files"

# Fixed for the lifetime of the product: this is what lets a new .msi
# recognize and replace an older install rather than sitting alongside it.
UPGRADE_CODE = "8B0B0E3C-6C4E-5A73-9E2B-2A6F1D74C9A1"
# Namespace for the per-file uuid5 component GUIDs.
COMPONENT_NAMESPACE = uuid.UUID("3D9C57A4-1F2E-5B86-A4D7-0E5C93B18F62")

WIX_URL = ("https://github.com/wixtoolset/wix3/releases/download/"
           "wix3141rtm/wix314-binaries.zip")
WIX_NS = "http://schemas.microsoft.com/wix/2006/wi"


def fail(message: str):
    print(f"Loi: {message}", file=sys.stderr)
    raise SystemExit(1)


# --------------------------------------------------------------------------
# Version
# --------------------------------------------------------------------------
def read_app_version() -> str:
    """__version__ from exporter.py, read by regex rather than import so
    packaging never depends on tkinter/Pillow being importable here."""
    text = (ROOT / "exporter.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']',
                      text, re.MULTILINE)
    if not match:
        fail("khong doc duoc __version__ trong exporter.py")
    return match.group(1)


def msi_version(version: str) -> str:
    """MSI ProductVersion must be numeric x.y.z, so drop any pre-release
    suffix ("0.1-beta" -> "0.1.0"). Note that Windows compares only the
    first three fields, and each is bounded (255.255.65535)."""
    numbers = re.findall(r"\d+", version.split("-")[0].split("+")[0])
    if not numbers:
        fail(f"version khong co phan so: {version!r}")
    numbers = (numbers + ["0", "0"])[:3]
    return ".".join(numbers)


# --------------------------------------------------------------------------
# Locating WiX
# --------------------------------------------------------------------------
def _candle_in(folder: Path):
    for candidate in (folder / "candle.exe", folder / "bin" / "candle.exe"):
        if candidate.is_file():
            return candidate.parent
    return None


def find_wix(allow_download: bool = True) -> Path:
    """Directory holding candle.exe/light.exe, downloading WiX v3 if needed."""
    env_wix = os.environ.get("WIX")
    if env_wix:
        found = _candle_in(Path(env_wix))
        if found:
            return found
        print(f"    (bo qua WIX={env_wix}: khong co candle.exe)")

    found = _candle_in(WIX_DIR)
    if found:
        return found

    on_path = shutil.which("candle")
    if on_path:
        return Path(on_path).parent

    if not allow_download:
        fail("khong tim thay WiX (candle.exe). Bo --no-download de tu tai ve.")

    print(f"==> Khong tim thay WiX, dang tai v3.14 vao {WIX_DIR}")
    WIX_DIR.mkdir(parents=True, exist_ok=True)
    archive = WIX_DIR / "wix314-binaries.zip"
    try:
        urllib.request.urlretrieve(WIX_URL, archive)
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(WIX_DIR)
    except Exception as error:
        fail(f"tai WiX that bai: {error}")
    finally:
        archive.unlink(missing_ok=True)

    found = _candle_in(WIX_DIR)
    if not found:
        fail("tai xong nhung khong thay candle.exe")
    return found


# --------------------------------------------------------------------------
# Harvesting dist/DzExporter into a WiX source file
# --------------------------------------------------------------------------
def wix_id(prefix: str, text: str) -> str:
    """A WiX Id: letters/digits/underscore only, unique per path.

    The readable tail is for anyone reading the generated .wxs; the hash is
    what actually guarantees uniqueness, since sanitizing can collide
    (`PIL/_imaging.pyd` and `PIL_imaging.pyd` both flatten the same way).
    """
    digest = hashlib.sha1(text.lower().encode("utf-8")).hexdigest()[:10]
    tail = re.sub(r"[^A-Za-z0-9_]", "_", text)[-40:]
    return f"{prefix}_{tail}_{digest}"


def component_guid(relative_path: str) -> str:
    key = relative_path.replace("\\", "/").lower()
    return str(uuid.uuid5(COMPONENT_NAMESPACE, key)).upper()


def build_wxs(source_dir: Path, version: str) -> tuple[ET.ElementTree, int]:
    ET.register_namespace("", WIX_NS)
    wix = ET.Element(f"{{{WIX_NS}}}Wix")

    product = ET.SubElement(wix, "Product", {
        "Id": "*",                       # regenerated per build, as MajorUpgrade expects
        "Name": APP_NAME,
        "Language": "1033",
        "Version": version,
        "Manufacturer": MANUFACTURER,
        "UpgradeCode": UPGRADE_CODE,
    })
    ET.SubElement(product, "Package", {
        "InstallerVersion": "500",
        "Compressed": "yes",
        "InstallScope": "perMachine",
        "Description": DESCRIPTION,
        "Manufacturer": MANUFACTURER,
    })
    ET.SubElement(product, "MajorUpgrade", {
        "DowngradeErrorMessage":
            f"A newer version of {APP_NAME} is already installed.",
    })
    ET.SubElement(product, "MediaTemplate", {"EmbedCab": "yes"})

    ET.SubElement(product, "Icon", {
        "Id": "AppIcon.exe", "SourceFile": str(ROOT / "icon.ico"),
    })
    ET.SubElement(product, "Property",
                  {"Id": "ARPPRODUCTICON", "Value": "AppIcon.exe"})

    # ---- directory tree -------------------------------------------------
    target = ET.SubElement(product, "Directory",
                           {"Id": "TARGETDIR", "Name": "SourceDir"})
    program_files = ET.SubElement(target, "Directory",
                                  {"Id": "ProgramFiles64Folder"})
    install_folder = ET.SubElement(program_files, "Directory",
                                   {"Id": "INSTALLFOLDER", "Name": APP_NAME})
    menu_folder = ET.SubElement(target, "Directory",
                                {"Id": "ProgramMenuFolder"})
    ET.SubElement(menu_folder, "Directory",
                  {"Id": "AppMenuFolder", "Name": APP_NAME})
    ET.SubElement(target, "Directory", {"Id": "DesktopFolder"})

    group = ET.SubElement(product, "ComponentGroup", {"Id": "AppFiles"})
    file_count = _add_directory(source_dir, source_dir, install_folder, group)

    # ---- shortcuts ------------------------------------------------------
    # Each shortcut lives in its own component with a registry keypath: a
    # shortcut cannot be its own keypath, and pointing it at the .exe would
    # tie both shortcuts to one component.
    exe_target = f"[INSTALLFOLDER]{APP_EXE}"
    for comp_id, directory, reg_name in (
        ("StartMenuShortcut", "AppMenuFolder", "StartMenu"),
        ("DesktopShortcut", "DesktopFolder", "Desktop"),
    ):
        directory_ref = ET.SubElement(product, "DirectoryRef",
                                      {"Id": directory})
        comp = ET.SubElement(directory_ref, "Component", {
            "Id": comp_id,
            "Guid": component_guid(f"shortcut/{reg_name}"),
        })
        ET.SubElement(comp, "Shortcut", {
            "Id": f"{comp_id}Link",
            "Name": APP_NAME,
            "Description": DESCRIPTION,
            "Target": exe_target,
            "WorkingDirectory": "INSTALLFOLDER",
            "Icon": "AppIcon.exe",
        })
        if directory == "AppMenuFolder":
            ET.SubElement(comp, "RemoveFolder",
                          {"Id": f"Remove{directory}", "On": "uninstall"})
        # HKCU even though the package is perMachine: the ICE validators
        # classify ProgramMenuFolder/DesktopFolder as per-user regardless of
        # ALLUSERS, so a non-advertised shortcut there must have a per-user
        # keypath (ICE38/ICE43). This is the pattern WiX itself documents;
        # the alternative, Advertise="yes", drags in MSI self-repair.
        ET.SubElement(comp, "RegistryValue", {
            "Root": "HKCU",
            "Key": rf"Software\{MANUFACTURER}\{APP_NAME}",
            "Name": reg_name, "Type": "integer", "Value": "1",
            "KeyPath": "yes",
        })

    # ---- feature + UI ---------------------------------------------------
    feature = ET.SubElement(product, "Feature", {
        "Id": "MainFeature", "Title": APP_NAME, "Level": "1",
    })
    ET.SubElement(feature, "ComponentGroupRef", {"Id": "AppFiles"})
    ET.SubElement(feature, "ComponentRef", {"Id": "StartMenuShortcut"})
    ET.SubElement(feature, "ComponentRef", {"Id": "DesktopShortcut"})

    ET.SubElement(product, "Property",
                  {"Id": "WIXUI_INSTALLDIR", "Value": "INSTALLFOLDER"})
    ui = ET.SubElement(product, "UI")
    ET.SubElement(ui, "UIRef", {"Id": "WixUI_InstallDir"})
    # Skip the license page: WixUIExtension would otherwise show its
    # placeholder EULA, and this app ships no license text.
    for dialog, control, value, order in (
        ("WelcomeDlg", "Next", "InstallDirDlg", "2"),
        ("InstallDirDlg", "Back", "WelcomeDlg", "2"),
    ):
        publish = ET.SubElement(ui, "Publish", {
            "Dialog": dialog, "Control": control,
            "Event": "NewDialog", "Value": value, "Order": order,
        })
        publish.text = "1"

    return ET.ElementTree(wix), file_count


def _add_directory(current: Path, source_root: Path,
                   parent_element: ET.Element,
                   group: ET.Element) -> int:
    """Mirror `current` into the WiX directory tree, one Component per file.

    One file per Component is the rule MSI wants for a non-advertised app:
    it keeps each file individually repairable and keeps component GUIDs
    stable when unrelated files come and go between releases.
    """
    count = 0
    entries = sorted(current.iterdir(), key=lambda p: p.name.lower())
    files = [p for p in entries if p.is_file()]
    subdirs = [p for p in entries if p.is_dir()]

    for path in files:
        relative = path.relative_to(source_root).as_posix()
        component = ET.SubElement(group, "Component", {
            "Id": wix_id("cmp", relative),
            "Guid": component_guid(relative),
            "Directory": parent_element.get("Id"),
        })
        ET.SubElement(component, "File", {
            "Id": wix_id("fil", relative),
            "Source": str(path),
            "Name": path.name,
            "KeyPath": "yes",
        })
        count += 1

    if not files and not subdirs:
        # An empty folder still has to be created, and only a Component can
        # do that -- otherwise the Directory entry is silently dropped.
        relative = current.relative_to(source_root).as_posix()
        component = ET.SubElement(group, "Component", {
            "Id": wix_id("cmpdir", relative),
            "Guid": component_guid(f"dir/{relative}"),
            "Directory": parent_element.get("Id"),
        })
        ET.SubElement(component, "CreateFolder")

    for path in subdirs:
        relative = path.relative_to(source_root).as_posix()
        child = ET.SubElement(parent_element, "Directory", {
            "Id": wix_id("dir", relative),
            "Name": path.name,
        })
        count += _add_directory(path, source_root, child, group)

    return count


# --------------------------------------------------------------------------
# Driving candle/light
# --------------------------------------------------------------------------
def run(command: list, step: str):
    print(f"    $ {Path(command[0]).name} {' '.join(command[1:3])} ...")
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        sys.stdout.write(result.stdout)
        sys.stderr.write(result.stderr)
        fail(f"{step} that bai (exit {result.returncode})")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build DzExporter.msi from dist/DzExporter")
    parser.add_argument("--no-download", action="store_true",
                        help="khong tu tai WiX ve neu thieu")
    parser.add_argument("-o", "--output", default=None,
                        help="duong dan .msi dau ra")
    args = parser.parse_args()

    if sys.platform != "win32":
        fail("chi build duoc .msi tren Windows")
    if not (SOURCE_DIR / APP_EXE).is_file():
        fail(f"chua co {SOURCE_DIR / APP_EXE} -- chay build-windows.bat truoc")

    app_version = read_app_version()
    product_version = msi_version(app_version)
    print(f"==> Dong goi {APP_NAME} {app_version} (MSI {product_version})")

    wix_bin = find_wix(allow_download=not args.no_download)
    print(f"    WiX: {wix_bin}")

    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    wxs_path = BUILD_DIR / f"{APP_NAME}.wxs"
    wixobj_path = BUILD_DIR / f"{APP_NAME}.wixobj"
    msi_path = Path(args.output) if args.output else (
        OUTPUT_DIR / f"{APP_NAME}-{app_version}-x64.msi")

    tree, file_count = build_wxs(SOURCE_DIR, product_version)
    ET.indent(tree, space="  ")
    tree.write(wxs_path, encoding="utf-8", xml_declaration=True)
    print(f"    Harvest: {file_count} file -> {wxs_path.name}")

    run([str(wix_bin / "candle.exe"), "-nologo", "-arch", "x64",
         "-ext", "WixUIExtension",
         "-out", str(wixobj_path), str(wxs_path)], "candle")

    # ICE60 fires on the many .pyd/.dll files that carry no version
    # resource; that is expected for a PyInstaller bundle, not a defect.
    run([str(wix_bin / "light.exe"), "-nologo",
         "-ext", "WixUIExtension", "-sice:ICE60",
         "-cultures:en-us", "-out", str(msi_path), str(wixobj_path)], "light")

    size_mb = msi_path.stat().st_size / (1024 * 1024)
    print()
    print("Tao MSI thanh cong:")
    print(f"  {msi_path}  ({size_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
