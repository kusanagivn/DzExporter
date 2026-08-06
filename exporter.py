import os
import re
import sys
import shutil
import threading
import queue
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import time
from PIL import Image

import rawprev

# Single source of truth for the app version: shown in the footer below and
# read by make_msi.py (which normalizes it to the numeric form MSI requires).
__version__ = "0.1-beta"

RAW_EXTENSIONS = {
    ".arw", ".cr2", ".cr3", ".nef", ".raf",
    ".rw2", ".orf", ".dng", ".pef", ".srw"
}

# Accepted separators between file names in the "File list" textarea:
# ";", ",", "|", "/", whitespace (spaces, tabs, newlines/Enter).
FILE_LIST_SEPARATOR_PATTERN = re.compile(r"[;,|/\s]+")

def is_apple_double(path):
    """AppleDouble sidecar files (e.g. "._IMG_1234.CR2") created by macOS."""
    return path.name.startswith("._")


def format_time(seconds):
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    seconds = int(seconds % 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


class ExporterApp:
    def __init__(self, root):
        self.root = root
        self.root.title("DzExporter")
        self.root.geometry("800x650")

        self.input_dir = tk.StringVar()
        self.output_dir = tk.StringVar()
        self.embed_exif = tk.BooleanVar(value=True)
        self.only_raw_file = tk.BooleanVar(value=True)
        self.log_queue = queue.Queue()

        self.build_ui()
        self.root.after(50, self.flush_logs)

    def build_ui(self):
        header = tk.Frame(self.root)
        header.pack(fill="x", padx=10, pady=(10, 6))

        self.logo_image = self.load_logo()
        if self.logo_image:
            tk.Label(header, image=self.logo_image).pack(side="left", padx=(180, 10))
        tk.Label(
            header,
            text="Dz RAW Exporter",
            font=("TkDefaultFont", 18, "bold"),
        ).pack(side="left", anchor="center")

        tk.Label(self.root, text="Input Folder").pack(anchor="w", padx=10, pady=(4, 0))
        row = tk.Frame(self.root)
        row.pack(fill="x", padx=10)
        tk.Entry(row, textvariable=self.input_dir).pack(side="left", fill="x", expand=True)
        tk.Button(row, text="Browse", command=self.pick_input).pack(side="left", padx=5)

        tk.Label(self.root, text="Output Folder").pack(anchor="w", padx=10, pady=(10, 0))
        row2 = tk.Frame(self.root)
        row2.pack(fill="x", padx=10)
        tk.Entry(row2, textvariable=self.output_dir).pack(side="left", fill="x", expand=True)
        tk.Button(row2, text="Browse", command=self.pick_output).pack(side="left", padx=5)

        notebook = ttk.Notebook(self.root)
        notebook.pack(fill="x", padx=10, pady=10)

        step1 = tk.Frame(notebook)
        tk.Label(
            step1,
            text="Extract the embedded JPEG from each RAW file in Input Folder "
                 "and save it to Output Folder.",
            wraplength=700,
            justify="left",
        ).pack(anchor="w", padx=10, pady=(10, 6))
        tk.Checkbutton(
            step1,
            text="Attach EXIF metadata to exported JPEGs",
            variable=self.embed_exif,
        ).pack(anchor="w", padx=10, pady=(0, 6))
        self.btn = tk.Button(
            step1,
            text="Export Embedded JPEG",
            height=2,
            command=self.start
        )
        self.btn.pack(fill="x", padx=10, pady=10)
        notebook.add(step1, text="Step 1: Export")

        step2 = tk.Frame(notebook)
        tk.Label(
            step2,
            text="After rating the JPEGs in Output Folder, move the matching "
                 "RAW files (Rating >= 3) into Input Folder/Selected.",
            wraplength=700,
            justify="left",
        ).pack(anchor="w", padx=10, pady=(10, 6))
        self.move_btn = tk.Button(
            step2,
            text="Move Rating Photo",
            height=2,
            command=self.move_rating_photos
        )
        self.move_btn.pack(fill="x", padx=10, pady=10)
        notebook.add(step2, text="Step 2: Move Rated")

        step3 = tk.Frame(notebook)
        tk.Label(
            step3,
            text="Nhập tên các file muốn chọn (đúng tên, kèm đuôi file), cách nhau bằng "
                 "\";\", \",\", \"|\", \"/\", dấu cách hoặc xuống dòng, "
                 "sau đó move các file khớp tên trong Input Folder vào Input Folder/Selected.",
            wraplength=700,
            justify="left",
        ).pack(anchor="w", padx=10, pady=(10, 6))

        tk.Label(step3, text="File list").pack(anchor="w", padx=10, pady=(0, 2))
        self.file_list_text = tk.Text(step3, height=6)
        self.file_list_text.pack(fill="x", padx=10, pady=(0, 6))

        tk.Checkbutton(
            step3,
            text="Only Raw File",
            variable=self.only_raw_file,
        ).pack(anchor="w", padx=10, pady=(0, 6))

        self.move_file_list_btn = tk.Button(
            step3,
            text="Move File List",
            height=2,
            command=self.move_file_list
        )
        self.move_file_list_btn.pack(fill="x", padx=10, pady=10)
        notebook.add(step3, text="Step 3: Move File List")

        log_frame = tk.Frame(self.root)
        log_frame.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        self.log = tk.Text(log_frame, height=12)
        self.log.pack(side="left", fill="both", expand=True)

        scrollbar = tk.Scrollbar(log_frame, command=self.log.yview)
        scrollbar.pack(side="right", fill="y")
        self.log.configure(yscrollcommand=scrollbar.set)

        footer = tk.Frame(self.root)
        footer.pack(fill="x", side="bottom", padx=10, pady=(0, 8))
        tk.Label(
            footer,
            text=f"Created by Dzung Tran Photography - Version {__version__}",
            fg="gray",
        ).pack()

    def load_logo(self):
        """Load the application icon for the centered header."""
        base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        icon_path = base_dir / "dz_logo.png"
        if not icon_path.is_file():
            self.write("WARNING: dz_logo.png not found; continuing without logo.")
            return None
        try:
            # Load the exact PNG bytes instead of relying on Tcl/Tk path lookup.
            # This prevents any stale resource with a matching image name/path from
            # being used when the app is relaunched.
            # Resize with a high-quality filter before handing the image to Tk.
            # PhotoImage.subsample() uses basic pixel skipping and makes the logo
            # look jagged when a 1024px source is reduced for the header.
            with Image.open(icon_path) as source:
                resized = source.convert("RGBA").resize(
                    (96, 96),
                    Image.Resampling.LANCZOS,
                )
                encoded = BytesIO()
                resized.save(encoded, format="PNG", optimize=True)

            return tk.PhotoImage(
                master=self.root,
                data=encoded.getvalue(),
                format="png",
            )
        except tk.TclError as error:
            self.write(f"WARNING: Cannot load dz_logo.png: {error}")
            return None

    def write(self, msg):
        """Queue a message so only the Tkinter main thread updates the UI."""
        self.log_queue.put(str(msg))

    def flush_logs(self):
        """Append queued messages from the Tkinter main thread."""
        try:
            while True:
                msg = self.log_queue.get_nowait()
                self.log.insert("end", msg + "\n")
                self.log.see("end")
        except queue.Empty:
            pass
        finally:
            self.root.after(50, self.flush_logs)

    def pick_input(self):
        p = filedialog.askdirectory()
        if p:
            self.input_dir.set(p)

    def pick_output(self):
        p = filedialog.askdirectory()
        if p:
            self.output_dir.set(p)

    def start(self):
        input_dir = self.input_dir.get().strip()
        output_dir = self.output_dir.get().strip()
        embed_exif = self.embed_exif.get()
        self.write("Starting export...")
        threading.Thread(
            target=self.export,
            args=(input_dir, output_dir, embed_exif),
            daemon=True,
        ).start()

    def get_exiftool(self):
        """Use the exiftool binary bundled in exiftool/ (exiftool.exe on Windows)."""
        base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        binary_name = "exiftool.exe" if sys.platform.startswith("win") else "exiftool"
        exiftool_path = base_dir / "exiftool" / binary_name
        return str(exiftool_path) if exiftool_path.is_file() else None

    def extract(self, raw_file, out_folder, embed_exif=False):
        """Extract the embedded preview JPEG via rawprev (no exiftool needed):
        direct pread() of the metadata section + kernel-side copy_file_range(),
        far faster than shelling out to exiftool per file."""
        _, written, error, exif_status = rawprev.process(
            str(raw_file), str(out_folder), 1, False, False, embed_exif=embed_exif
        )
        return written, error, exif_status

    def export(self, input_dir, output_dir, embed_exif=False):
        self.root.after(0, lambda: self.btn.config(state="disabled"))

        start_time = time.time()
        src = Path(input_dir).expanduser()
        dst = Path(output_dir).expanduser()

        if not input_dir or not src.is_dir():
            self.write("ERROR: Input folder not found.")
            self.root.after(0, lambda: messagebox.showerror("Error", "Input folder not found."))
            self.root.after(0, lambda: self.btn.config(state="normal"))
            return

        if not output_dir:
            self.write("ERROR: Please select an output folder.")
            self.root.after(0, lambda: messagebox.showerror("Error", "Please select an output folder."))
            self.root.after(0, lambda: self.btn.config(state="normal"))
            return

        try:
            dst.mkdir(parents=True, exist_ok=True)
            files = [
                p for p in src.rglob("*")
                if p.suffix.lower() in RAW_EXTENSIONS and not is_apple_double(p)
            ]

            self.write(f"Found {len(files)} RAW files")
            ok = 0
            fail = 0

            EXIF_STATUS_LABEL = {
                "attached": "EXIF attached",
                "already_present": "EXIF already present",
                "unavailable": "EXIF unavailable",
            }

            def process_one(raw):
                try:
                    rel = raw.relative_to(src)
                    out_folder = dst / rel.parent
                    out_folder.mkdir(parents=True, exist_ok=True)
                    written, error, exif_status = self.extract(raw, out_folder, embed_exif)
                    return raw, written, error, exif_status
                except Exception as error:
                    return raw, None, str(error), None

            jobs = min(16, (os.cpu_count() or 4) * 2)
            with ThreadPoolExecutor(max_workers=jobs) as pool:
                for index, (raw, written, error, exif_status) in enumerate(
                    pool.map(process_one, files), start=1
                ):
                    if error:
                        fail += 1
                        self.write(f"[{index}/{len(files)}] FAIL {raw.name}: {error}")
                    else:
                        ok += 1
                        suffix = ""
                        if embed_exif:
                            label = EXIF_STATUS_LABEL.get(exif_status, "EXIF unavailable")
                            suffix = f" ({label})"
                        self.write(f"[{index}/{len(files)}] OK   {raw.name}{suffix}")

            total_time = time.time() - start_time
            self.write("")
            self.write("========== DONE ==========")
            self.write(f"Success : {ok}")
            self.write(f"Failed  : {fail}")
            self.write(f"Total time: {format_time(total_time)}")
            self.write("==========================")
        except Exception as error:
            self.write(f"EXPORT ERROR: {error}")
            self.root.after(
                0,
                lambda error_message=str(error): messagebox.showerror(
                    "Export error", error_message
                ),
            )
        finally:
            self.root.after(0, lambda: self.btn.config(state="normal"))

    def move_rating_photos(self):
        input_dir = self.input_dir.get().strip()
        output_dir = self.output_dir.get().strip()

        if not input_dir or not os.path.isdir(input_dir):
            self.write("ERROR: Please select a valid input folder.")
            self.root.after(0, lambda: messagebox.showerror("Error", "Please select a valid input folder."))
            return

        if not output_dir:
            self.write("ERROR: Please select an output folder.")
            self.root.after(0, lambda: messagebox.showerror("Error", "Please select an output folder."))
            return

        try:
            threading.Thread(
                target=self._move_rating_photos_worker,
                args=(Path(input_dir).expanduser(), Path(output_dir).expanduser()),
                daemon=True,
            ).start()
        except Exception as error:
            self.write(f"ERROR starting move: {error}")

    def move_file_list(self):
        input_dir = self.input_dir.get().strip()

        if not input_dir or not os.path.isdir(input_dir):
            self.write("ERROR: Please select a valid input folder.")
            self.root.after(0, lambda: messagebox.showerror("Error", "Please select a valid input folder."))
            return

        raw_text = self.file_list_text.get("1.0", "end").strip()
        file_names = [name for name in FILE_LIST_SEPARATOR_PATTERN.split(raw_text) if name]

        if not file_names:
            self.write("ERROR: Please enter at least one file name.")
            self.root.after(0, lambda: messagebox.showerror("Error", "Please enter at least one file name."))
            return

        only_raw_file = self.only_raw_file.get()

        try:
            threading.Thread(
                target=self._move_file_list_worker,
                args=(Path(input_dir).expanduser(), file_names, only_raw_file),
                daemon=True,
            ).start()
        except Exception as error:
            self.write(f"ERROR starting move: {error}")

    def _move_rating_photos_worker(self, src, dst):
        start_time = time.time()
        try:
            if not dst.is_dir():
                raise FileNotFoundError(f"Output folder not found: {dst}")

            selected_dir = src / "Selected"
            selected_dir.mkdir(parents=True, exist_ok=True)

            # Build the input index once. Do not scan Selected again.
            input_files = {}
            for path in src.rglob("*"):
                if (
                    path.is_file()
                    and path.parent != selected_dir
                    and path.suffix.lower() in RAW_EXTENSIONS
                    and not is_apple_double(path)
                ):
                    input_files.setdefault(path.stem.casefold(), []).append(path)

            # Files already moved by a previous run — still valid, not an error.
            moved_files = {}
            for path in selected_dir.rglob("*"):
                if (
                    path.is_file()
                    and path.suffix.lower() in RAW_EXTENSIONS
                    and not is_apple_double(path)
                ):
                    moved_files.setdefault(path.stem.casefold(), []).append(path)

            # Covers both JPEGs with an embedded Rating and .xmp sidecars,
            # scanned concurrently via rawprev (no exiftool dependency).
            ranked_names = rawprev.find_rated_files(dst, min_rating=3)
            self.write(f"Found {len(ranked_names)} rated files (JPEG + XMP) in output folder")

            moved = 0
            already_moved = 0
            missing = 0
            failed = 0
            for name in sorted(ranked_names):
                matches = input_files.get(name, [])
                if not matches:
                    previously_moved = moved_files.get(name, [])
                    if previously_moved:
                        already_moved += len(previously_moved)
                        for path in previously_moved:
                            self.write(f"Already moved: {path.name}")
                    else:
                        missing += 1
                        self.write(f"Not found in input: {name}")
                    continue
                for source in matches:
                    destination = selected_dir / source.name
                    if destination.exists():
                        destination = selected_dir / f"{source.stem}_{source.suffix.lstrip('.')}{source.suffix}"
                    try:
                        shutil.move(str(source), str(destination))
                        moved += 1
                        self.write(f"Moved: {source.name}")
                    except OSError as error:
                        failed += 1
                        self.write(f"ERROR moving {source.name}: {error}")

            self.write("========== MOVE RATING PHOTO DONE ==========")
            self.write(f"Rating >= 3: {len(ranked_names)}")
            self.write(f"Moved: {moved}")
            self.write(f"Already moved: {already_moved}")
            self.write(f"Not found: {missing}")
            self.write(f"Failed: {failed}")
            self.write(f"Total time: {format_time(time.time() - start_time)}")
            self.write("============================================")
        except Exception as error:
            self.write(f"MOVE ERROR: {error}")
            self.root.after(
                0,
                lambda error_message=str(error): messagebox.showerror(
                    "Error", error_message
                ),
            )

    def _move_file_list_worker(self, src, file_names, only_raw_file=True):
        start_time = time.time()
        try:
            selected_dir = src / "Selected"
            selected_dir.mkdir(parents=True, exist_ok=True)

            # Build the input index once. Do not scan Selected again.
            input_files = {}
            for path in src.rglob("*"):
                if (
                    path.is_file()
                    and path.parent != selected_dir
                    and (not only_raw_file or path.suffix.lower() in RAW_EXTENSIONS)
                    and not is_apple_double(path)
                ):
                    input_files.setdefault(path.name.casefold(), []).append(path)

            # Files already moved by a previous run — still valid, not an error.
            moved_files = {}
            for path in selected_dir.rglob("*"):
                if (
                    path.is_file()
                    and (not only_raw_file or path.suffix.lower() in RAW_EXTENSIONS)
                    and not is_apple_double(path)
                ):
                    moved_files.setdefault(path.name.casefold(), []).append(path)

            self.write(f"Requested {len(file_names)} file name(s)")

            moved = 0
            already_moved = 0
            missing = 0
            failed = 0
            for name in file_names:
                key = name.casefold()
                matches = input_files.get(key, [])
                if not matches:
                    previously_moved = moved_files.get(key, [])
                    if previously_moved:
                        already_moved += len(previously_moved)
                        for path in previously_moved:
                            self.write(f"Already moved: {path.name}")
                    else:
                        missing += 1
                        self.write(f"Not found in input: {name}")
                    continue
                for source in matches:
                    destination = selected_dir / source.name
                    if destination.exists():
                        destination = selected_dir / f"{source.stem}_{source.suffix.lstrip('.')}{source.suffix}"
                    try:
                        shutil.move(str(source), str(destination))
                        moved += 1
                        self.write(f"Moved: {source.name}")
                    except OSError as error:
                        failed += 1
                        self.write(f"ERROR moving {source.name}: {error}")

            self.write("========== MOVE FILE LIST DONE ==========")
            self.write(f"Requested: {len(file_names)}")
            self.write(f"Moved: {moved}")
            self.write(f"Already moved: {already_moved}")
            self.write(f"Not found: {missing}")
            self.write(f"Failed: {failed}")
            self.write(f"Total time: {format_time(time.time() - start_time)}")
            self.write("==========================================")
        except Exception as error:
            self.write(f"MOVE ERROR: {error}")
            self.root.after(
                0,
                lambda error_message=str(error): messagebox.showerror(
                    "Error", error_message
                ),
            )


if __name__ == "__main__":
    root = tk.Tk()
    ExporterApp(root)
    root.mainloop()