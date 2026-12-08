# DzExporter

DzExporter is a desktop tool for culling RAW photos. It extracts the JPEG previews that cameras embed in RAW files, then lets you move the matching originals based on star ratings or a list of filenames. Preview pixels are copied without re-encoding. All processing happens locally.

## Install

Download the package for your system from [GitHub Releases](https://github.com/kusanagivn/DzExporter/releases).

| Platform | Installation |
| --- | --- |
| macOS | Open the `.dmg` and drag **DzExporter** into **Applications**. Choose a release asset for your Mac's processor if both Apple Silicon and Intel builds are available. |
| Windows x64 | Launch the standalone `.exe` directly. If the release includes an `.msi`, run it to install **DzExporter** and add a Start menu shortcut. |

The downloads bundle the runtime. The workflow works with any photo browser that saves ratings to supported JPEG metadata or XMP sidecars.

## Cull a shoot

Choose an **Input Folder** containing your RAW originals. For export and rating-based selection, choose a separate **Output Folder** for the JPEG previews. Use copies of your RAW files for your first run. Both move actions relocate originals to `Input Folder/Selected`.

1. **Export previews.** Open **Step 1: Export** and click **Export Embedded JPEG**. DzExporter scans subfolders and keeps their relative paths in the output. A RAW such as `IMG_1001.CR3` is exported as `IMG_1001.jpg`, replacing any existing JPEG at that path. **Attach EXIF metadata to exported JPEGs** is on by default. It adds available camera, exposure, date, and GPS metadata from the RAW file while keeping the preview's existing metadata.
2. **Move rated originals.** Open the exported JPEGs in a photo browser such as Adobe Bridge. Give the keepers at least three stars and save the ratings to the files or their XMP sidecars in the output folder. In **Step 2: Move Rated**, click **Move Rating Photo**. It reads `.jpg`, `.jpeg`, and `.xmp` files and matches RAWs by filename without the extension, ignoring case. A rating of three or higher matches every RAW with that base name, even across subfolders.
3. **Move originals by filename.** In **Step 3: Move File List**, paste full filenames such as `IMG_1001.CR3` and `IMG_1002.CR3`, then click **Move File List**. This is an independent action and uses the input folder alone. Separate entries with newlines, spaces, tabs, commas, semicolons, vertical bars, or slashes. Matching ignores case and supports filenames that contain none of those separators. **Only Raw File** is on by default. Clear it to allow other file types.

Both move actions place matches directly in `Selected`, so use unique filenames across the input subfolders. Review the app log for export failures and missing matches.

## Supported RAW formats

The desktop app looks for `.arw`, `.cr2`, `.cr3`, `.dng`, `.nef`, `.orf`, `.pef`, `.raf`, `.rw2`, and `.srw`. Preview resolution and metadata availability depend on the camera and file. A RAW without a readable embedded JPEG is reported in the log.

## Run from source

Use Python 3.12 with Tk support and Git. Check Tk support with `python3 -m tkinter` on macOS or `py -3.12 -m tkinter` on Windows. The command opens a test window when Tk is available.

### macOS

```sh
git clone https://github.com/kusanagivn/DzExporter.git
cd DzExporter
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python exporter.py
```

### Windows

Run these commands in Command Prompt.

```bat
git clone https://github.com/kusanagivn/DzExporter.git
cd DzExporter
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe exporter.py
```

### Command-line export

`rawprev.py` extracts embedded previews using Python's standard library. Run the examples from the repository root with the virtual environment active, or use its Python executable directly.

```sh
python rawprev.py photo.CR3 --list
python rawprev.py photo.CR3 previews
python rawprev.py raw-photos previews --recursive
python rawprev.py --help
```

The command-line folder export writes all previews into one output directory. Give the input files unique base names when exporting subfolders.

## Project information

See the [changelog](CHANGELOG.md) for release notes and the [release guide](docs/RELEASING.md) for build and publishing instructions. To report a problem, include the DzExporter version, operating system, camera model, file extension, and relevant app log. [GitHub Issues](https://github.com/kusanagivn/DzExporter/issues)

DzExporter is licensed under the [MIT License](LICENSE).
