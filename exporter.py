import os
import re
import sys
import shutil
import subprocess
import threading
import queue
from io import BytesIO
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox
import time
from PIL import Image

RAW_EXTENSIONS = {
    ".arw", ".cr2", ".cr3", ".nef", ".raf",
    ".rw2", ".orf", ".dng", ".pef", ".srw"
}

def is_apple_double(path):
    """AppleDouble sidecar files (e.g. "._IMG_1234.CR2") created by macOS."""
    return path.name.startswith("._")


XMP_RATING_RE = re.compile(rb'xmp:Rating(?:="(-?\d+)"|>(-?\d+)<)')


def read_xmp_rating(xmp_path):
    """Read xmp:Rating straight out of a .xmp sidecar file's XML/RDF text."""
    try:
        data = xmp_path.read_bytes()
    except OSError:
        return None
    match = XMP_RATING_RE.search(data)
    if not match:
        return None
    try:
        return int(match.group(1) or match.group(2))
    except ValueError:
        return None


def format_time(seconds):
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    seconds = int(seconds % 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


class ExporterApp:
    def __init__(self, root):
        self.root = root
        self.root.title("DzExporter")
        self.root.geometry("760x550")

        self.input_dir = tk.StringVar()
        self.output_dir = tk.StringVar()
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
            text="DzExporter",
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

        self.btn = tk.Button(
            self.root,
            text="Export Embedded JPEG",
            height=2,
            command=self.start
        )
        self.btn.pack(fill="x", padx=10, pady=10)

        self.move_btn = tk.Button(
            self.root,
            text="Move Rating Photo",
            height=2,
            command=self.move_rating_photos
        )
        self.move_btn.pack(fill="x", padx=10, pady=10)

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
            text="Created by Dzung Tran Photography",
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
        self.write("Starting export...")
        threading.Thread(
            target=self.export,
            args=(input_dir, output_dir),
            daemon=True,
        ).start()

    def get_exiftool(self):
        """Use the exiftool binary bundled in exiftool/ (exiftool.exe on Windows)."""
        base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        binary_name = "exiftool.exe" if sys.platform.startswith("win") else "exiftool"
        exiftool_path = base_dir / "exiftool" / binary_name
        return str(exiftool_path) if exiftool_path.is_file() else None

    def find_rated_jpegs(self, exiftool, folder, min_rating=3):
        """Find JPEGs with an embedded Rating >= min_rating in one exiftool
        call, instead of spawning a subprocess per file."""
        cmd = [
            exiftool,
            "-r",
            "-ext", "jpg",
            "-ext", "jpeg",
            "-if", f"$Rating and $Rating >= {min_rating}",
            "-p", "$Directory/$FileName",
            "-q", "-q",
            str(folder),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
        names = set()
        for line in result.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            path = Path(line)
            if not is_apple_double(path):
                names.add(path.stem.casefold())
        return names

    def extract(self, raw_file, out_file):
        exiftool = self.get_exiftool()
        if not exiftool:
            raise FileNotFoundError(
                "Exiftool not found. Pls install exiftool or put it at /usr/local/bin/exiftool."
            )

        for tag in ("-JpgFromRaw", "-PreviewImage"):
            cmd = [exiftool, "-b", tag, str(raw_file)]
            result = subprocess.run(cmd, capture_output=True)
            if result.returncode == 0 and result.stdout:
                with open(out_file, "wb") as f:
                    f.write(result.stdout)
                return True
        return False

    def export(self, input_dir, output_dir):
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

            for index, raw in enumerate(files, start=1):
                rel = raw.relative_to(src)
                out_folder = dst / rel.parent
                out_folder.mkdir(parents=True, exist_ok=True)
                out_file = out_folder / (raw.stem + ".jpg")

                try:
                    if self.extract(raw, out_file):
                        ok += 1
                        self.write(f"[{index}/{len(files)}] OK   {raw.name}")
                    else:
                        fail += 1
                        self.write(f"[{index}/{len(files)}] FAIL {raw.name}")
                except Exception as error:
                    fail += 1
                    self.write(f"[{index}] ERROR {raw.name} : {error}")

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

    def _move_rating_photos_worker(self, src, dst):
        start_time = time.time()
        try:
            exiftool = self.get_exiftool()
            if not exiftool:
                raise FileNotFoundError("Exiftool not found.")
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

            xmp_files = [
                path for path in dst.rglob("*")
                if path.is_file()
                and path.suffix.lower() == ".xmp"
                and not is_apple_double(path)
            ]
            self.write(f"Found {len(xmp_files)} XMP files in output folder")

            ranked_names = set()
            for xmp in xmp_files:
                rating = read_xmp_rating(xmp)
                if rating is None:
                    self.write(f"No valid Rating: {xmp.name}")
                    continue
                if rating >= 3:
                    ranked_names.add(xmp.stem.casefold())

            # Many tools (Bridge, Lightroom, Capture One...) write the rating
            # straight into the JPEG's own metadata instead of a .xmp sidecar.
            # One batched exiftool call finds those without a per-file subprocess.
            embedded_ranked = self.find_rated_jpegs(exiftool, dst, min_rating=3)
            self.write(f"Found {len(embedded_ranked)} JPEG files with embedded Rating >= 3")
            ranked_names |= embedded_ranked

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


if __name__ == "__main__":
    root = tk.Tk()
    ExporterApp(root)
    root.mainloop()