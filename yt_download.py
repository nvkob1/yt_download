#!/usr/bin/env python3
"""
YouTube Downloader GUI (tkinter)
- Paste a link + choose quality + choose folder
- Progress bar, speed, ETA, log
- Cancel button
- Embeds chapters + metadata + thumbnail
"""

import os
import queue
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import yt_dlp
from yt_dlp.utils import DownloadCancelled

QUALITIES = ["best", "1080", "720", "480", "360"]


def get_format_string(quality: str) -> str:
    quality = quality.lower().strip()
    if quality in ("best", "highest", "max", ""):
        return (
            "bv*[vcodec^=avc1][ext=mp4]+ba[ext=m4a]/"
            "b[vcodec^=avc1][ext=mp4]/"
            "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b"
        )
    height = int(quality.replace("p", ""))
    return (
        f"bv*[height<={height}][vcodec^=avc1][ext=mp4]+ba[ext=m4a]/"
        f"b[height<={height}][vcodec^=avc1][ext=mp4]/"
        f"bv*[height<={height}][ext=mp4]+ba[ext=m4a]/"
        f"b[height<={height}][ext=mp4]/bv*[height<={height}]+ba/b"
    )


def fmt_bytes(n):
    if not n:
        return "-"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


class QLogger:
    """Send yt-dlp logs into a queue so the GUI thread can display them."""

    def __init__(self, q):
        self.q = q

    def debug(self, msg):
        if msg.startswith("[debug]"):
            return
        self.q.put(("log", msg))

    def info(self, msg):
        self.q.put(("log", msg))

    def warning(self, msg):
        self.q.put(("log", f"⚠ {msg}"))

    def error(self, msg):
        self.q.put(("log", f"✗ {msg}"))


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.q = queue.Queue()
        self.cancel_event = threading.Event()
        self.worker = None

        root.title("YouTube Downloader")
        root.geometry("640x520")
        root.minsize(560, 460)

        self.url_var = tk.StringVar()
        self.quality_var = tk.StringVar(value="best")
        self.dir_var = tk.StringVar(value=str(Path("./downloads").resolve()))
        self.status_var = tk.StringVar(value="Ready to download")

        self.build_ui()
        self.root.after(100, self.poll_queue)

    def build_ui(self):
        pad = {"padx": 12, "pady": 6}
        frm = ttk.Frame(self.root)
        frm.pack(fill="both", expand=True, padx=4, pady=4)
        frm.columnconfigure(1, weight=1)
        frm.rowconfigure(5, weight=1)

        # Link
        ttk.Label(frm, text="YouTube link").grid(row=0, column=0, sticky="w", **pad)
        self.url_entry = ttk.Entry(frm, textvariable=self.url_var)
        self.url_entry.grid(row=0, column=1, sticky="ew", **pad)
        self.url_entry.bind("<Return>", lambda e: self.start())
        ttk.Button(frm, text="Paste", width=8, command=self.paste).grid(row=0, column=2, **pad)

        # Quality
        ttk.Label(frm, text="Quality").grid(row=1, column=0, sticky="w", **pad)
        ttk.Combobox(
            frm, textvariable=self.quality_var, values=QUALITIES, width=10
        ).grid(row=1, column=1, sticky="w", **pad)

        # Folder
        ttk.Label(frm, text="Save to").grid(row=2, column=0, sticky="w", **pad)
        ttk.Entry(frm, textvariable=self.dir_var).grid(row=2, column=1, sticky="ew", **pad)
        ttk.Button(frm, text="Browse...", width=8, command=self.choose_dir).grid(row=2, column=2, **pad)

        # Buttons
        btns = ttk.Frame(frm)
        btns.grid(row=3, column=0, columnspan=3, sticky="ew", **pad)
        self.start_btn = ttk.Button(btns, text="Download", command=self.start)
        self.start_btn.pack(side="left")
        self.cancel_btn = ttk.Button(btns, text="Cancel", command=self.cancel, state="disabled")
        self.cancel_btn.pack(side="left", padx=8)
        ttk.Button(btns, text="Open folder", command=self.open_dir).pack(side="right")

        # Progress
        prog = ttk.Frame(frm)
        prog.grid(row=4, column=0, columnspan=3, sticky="ew", **pad)
        prog.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(prog, maximum=100)
        self.progress.grid(row=0, column=0, sticky="ew")
        ttk.Label(prog, textvariable=self.status_var).grid(row=1, column=0, sticky="w", pady=(4, 0))

        # Log
        logf = ttk.Frame(frm)
        logf.grid(row=5, column=0, columnspan=3, sticky="nsew", padx=12, pady=(6, 12))
        logf.rowconfigure(0, weight=1)
        logf.columnconfigure(0, weight=1)
        self.log = tk.Text(logf, height=10, wrap="word", state="disabled")
        sb = ttk.Scrollbar(logf, command=self.log.yview)
        self.log.configure(yscrollcommand=sb.set)
        self.log.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")

        self.url_entry.focus_set()

    # ---------- helpers ----------
    def write_log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def paste(self):
        try:
            self.url_var.set(self.root.clipboard_get().strip())
        except tk.TclError:
            pass

    def choose_dir(self):
        d = filedialog.askdirectory(initialdir=self.dir_var.get() or ".")
        if d:
            self.dir_var.set(d)

    def open_dir(self):
        d = Path(self.dir_var.get())
        d.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(d))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(d)])
        else:
            subprocess.Popen(["xdg-open", str(d)])

    def set_busy(self, busy):
        self.start_btn.configure(state="disabled" if busy else "normal")
        self.cancel_btn.configure(state="normal" if busy else "disabled")

    # ---------- actions ----------
    def start(self):
        if self.worker and self.worker.is_alive():
            return
        url = self.url_var.get().strip()
        if not url:
            messagebox.showwarning("Missing input", "Please enter a YouTube link.")
            return
        if shutil.which("ffmpeg") is None:
            messagebox.showerror(
                "ffmpeg not found",
                "ffmpeg must be in your PATH to merge files and embed chapters.\n"
                "Windows: winget install ffmpeg",
            )
            return
        try:
            fmt = get_format_string(self.quality_var.get())
        except ValueError:
            messagebox.showerror("Error", f"Unsupported quality: {self.quality_var.get()}")
            return

        outdir = Path(self.dir_var.get())
        outdir.mkdir(parents=True, exist_ok=True)

        self.cancel_event.clear()
        self.progress["value"] = 0
        self.status_var.set("Starting...")
        self.set_busy(True)
        self.write_log(f"→ {url}  ({self.quality_var.get()})")

        self.worker = threading.Thread(
            target=self.run_download, args=(url, fmt, outdir), daemon=True
        )
        self.worker.start()

    def cancel(self):
        self.cancel_event.set()
        self.status_var.set("Cancelling...")

    # ---------- worker thread ----------
    def run_download(self, url, fmt, outdir):
        q = self.q

        def progress_hook(d):
            if self.cancel_event.is_set():
                raise DownloadCancelled()
            if d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                done = d.get("downloaded_bytes") or 0
                pct = done / total * 100 if total else 0
                speed = d.get("speed")
                eta = d.get("eta")
                text = f"{pct:.1f}%  {fmt_bytes(done)} / {fmt_bytes(total)}"
                if speed:
                    text += f"  •  {fmt_bytes(speed)}/s"
                if eta is not None:
                    text += f"  •  {int(eta)}s remaining"
                q.put(("progress", pct, text))
            elif d["status"] == "finished":
                q.put(("progress", 100, "Download finished, processing..."))

        def pp_hook(d):
            if d["status"] == "started":
                q.put(("log", f"  Processing: {d['postprocessor']}"))

        opts = {
            "format": fmt,
            "merge_output_format": "mp4",
            "outtmpl": str(outdir / "%(title)s.%(ext)s"),
            "noplaylist": True,
            "writethumbnail": True,
            "postprocessors": [
                {"key": "FFmpegMetadata", "add_chapters": True, "add_metadata": True},
                {"key": "EmbedThumbnail"},
            ],
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [pp_hook],
            "logger": QLogger(q),
            "noprogress": True,
        }

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
            n = len((info or {}).get("chapters") or [])
            q.put(("done", n))
        except DownloadCancelled:
            q.put(("cancelled",))
        except Exception as e:
            if self.cancel_event.is_set():
                q.put(("cancelled",))
            else:
                q.put(("error", str(e)))

    # ---------- GUI thread: read results from the queue ----------
    def poll_queue(self):
        try:
            while True:
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == "log":
                    self.write_log(msg[1])
                elif kind == "progress":
                    self.progress["value"] = msg[1]
                    self.status_var.set(msg[2])
                elif kind == "done":
                    self.progress["value"] = 100
                    n = msg[1]
                    self.status_var.set("✓ Done")
                    self.write_log(
                        f"✓ Done — embedded {n} chapters" if n
                        else "✓ Done — this video has no chapters to embed"
                    )
                    self.set_busy(False)
                elif kind == "cancelled":
                    self.progress["value"] = 0
                    self.status_var.set("Cancelled")
                    self.write_log("✗ Cancelled (a .part file may remain in the folder)")
                    self.set_busy(False)
                elif kind == "error":
                    self.status_var.set("An error occurred")
                    self.write_log(f"✗ {msg[1]}")
                    self.set_busy(False)
        except queue.Empty:
            pass
        self.root.after(100, self.poll_queue)


def main():
    root = tk.Tk()
    try:
        ttk.Style().theme_use("vista" if sys.platform == "win32" else "clam")
    except tk.TclError:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
