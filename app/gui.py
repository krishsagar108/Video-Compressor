"""
gui.py

The CustomTkinter desktop interface for Lecture Compressor.

Threading / responsiveness
---------------------------
All ffmpeg work happens on background threads (see app.compressor and
app.ffmpeg). Those threads never touch Tkinter widgets directly — they
push events onto a plain `queue.Queue`, and the GUI drains that queue
every 80ms on the main thread via `self.after(...)`. This is the
standard safe pattern for combining threads with Tkinter and is what
keeps the window responsive (draggable, resizable, buttons clickable)
while a multi-hour compression queue runs in the background.
"""

import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Dict, List, Optional

import customtkinter as ctk

from .compressor import CompressionEngine, CompressionJob, JobStatus, RunSummary
from .ffmpeg import (
    EncodeSettings, FFmpegConfig, detect_hardware_encoders,
)
from .presets import (
    CODEC_CHOICES, DEFAULT_PRESET_KEY, PRESET_ORDER, PRESETS,
    RESOLUTION_CHOICES, SPEED_CHOICES, get_preset,
)
from .utils import (
    VIDEO_EXTENSIONS, compression_ratio, format_percent, format_size,
    format_time, is_video_file,
)
from .video_info import get_video_info, sensible_resolution_choices

# Optional drag & drop support. tkinterdnd2 is not a hard requirement —
# if it isn't installed the app works fully via the Add Files/Folder
# buttons, it just skips drag-and-drop.
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    DND_AVAILABLE = True
except ImportError:
    DND_AVAILABLE = False


ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


def _base_class():
    """Pick the correct root window base class depending on DnD availability."""
    if DND_AVAILABLE:
        class _DnDCTk(ctk.CTk, TkinterDnD.DnDWrapper):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.TkdndVersion = TkinterDnD._require(self)
        return _DnDCTk
    return ctk.CTk


AppBase = _base_class()


STATUS_COLORS = {
    JobStatus.QUEUED: "#8a8a8a",
    JobStatus.PROBING: "#e0a030",
    JobStatus.RUNNING: "#3a8fdb",
    JobStatus.DONE: "#3ab54a",
    JobStatus.FAILED: "#d9453d",
    JobStatus.CANCELLED: "#b06fd6",
    JobStatus.SKIPPED: "#8a8a8a",
}


class LectureCompressorApp(AppBase):
    def __init__(self):
        super().__init__()

        self.title("Lecture Compressor")
        self.geometry("1180x740")
        self.minsize(980, 620)

        self.config_ffmpeg = FFmpegConfig()
        self.engine = CompressionEngine(self.config_ffmpeg)
        self.engine.set_callbacks(
            on_job_update=self._on_job_update_threadsafe,
            on_all_done=self._on_all_done_threadsafe,
        )

        self.event_queue: "queue.Queue" = queue.Queue()

        self.jobs: List[CompressionJob] = []
        self.job_rows: Dict[str, str] = {}   # source_path -> treeview item id
        self.output_dir: str = os.path.join(os.path.expanduser("~"), "Compressed Lectures")
        self.hw_encoders = {"h264": {}, "h265": {}}

        self._build_layout()
        self._detect_hardware_async()
        self._check_ffmpeg_on_startup()

        self.after(80, self._drain_event_queue)

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------

    def _build_layout(self):
        self.grid_columnconfigure(0, weight=3)
        self.grid_columnconfigure(1, weight=2)
        self.grid_rowconfigure(1, weight=1)

        self._build_toolbar()
        self._build_queue_panel()
        self._build_settings_panel()
        self._build_bottom_bar()

    def _build_toolbar(self):
        bar = ctk.CTkFrame(self, corner_radius=0)
        bar.grid(row=0, column=0, columnspan=2, sticky="ew", padx=0, pady=0)

        ctk.CTkButton(bar, text="Add Files", width=110,
                      command=self._add_files).pack(side="left", padx=(10, 5), pady=10)
        ctk.CTkButton(bar, text="Add Folder", width=110,
                      command=self._add_folder).pack(side="left", padx=5, pady=10)
        ctk.CTkButton(bar, text="Remove Selected", width=140, fg_color="#5a5a5a",
                      hover_color="#454545",
                      command=self._remove_selected).pack(side="left", padx=5, pady=10)
        ctk.CTkButton(bar, text="Clear Queue", width=110, fg_color="#5a5a5a",
                      hover_color="#454545",
                      command=self._clear_queue).pack(side="left", padx=5, pady=10)

        self.appearance_switch = ctk.CTkSegmentedButton(
            bar, values=["Dark", "Light"], command=self._toggle_appearance)
        self.appearance_switch.set("Dark")
        self.appearance_switch.pack(side="right", padx=10, pady=10)

    def _build_queue_panel(self):
        panel = ctk.CTkFrame(self)
        panel.grid(row=1, column=0, sticky="nsew", padx=(10, 5), pady=10)
        panel.grid_rowconfigure(1, weight=1)
        panel.grid_columnconfigure(0, weight=1)

        header = ctk.CTkLabel(panel, text="Compression Queue",
                               font=ctk.CTkFont(size=15, weight="bold"))
        header.grid(row=0, column=0, sticky="w", padx=10, pady=(10, 5))

        columns = ("file", "original", "output", "ratio", "progress", "eta", "speed", "status")
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", background="#2b2b2b", fieldbackground="#2b2b2b",
                         foreground="white", rowheight=26, borderwidth=0)
        style.configure("Treeview.Heading", background="#1f1f1f", foreground="white",
                         relief="flat")
        style.map("Treeview", background=[("selected", "#3a6ea5")])

        self.tree = ttk.Treeview(panel, columns=columns, show="headings", selectmode="extended")
        headings = {
            "file": ("File", 220), "original": ("Original", 90), "output": ("Output", 90),
            "ratio": ("Saved", 70), "progress": ("Progress", 90), "eta": ("ETA", 80),
            "speed": ("Speed", 70), "status": ("Status", 110),
        }
        for col, (text, width) in headings.items():
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, anchor="w", stretch=(col == "file"))

        vsb = ttk.Scrollbar(panel, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.grid(row=1, column=0, sticky="nsew", padx=(10, 0), pady=(0, 10))
        vsb.grid(row=1, column=1, sticky="ns", pady=(0, 10))
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        if DND_AVAILABLE:
            self.tree.drop_target_register(DND_FILES)
            self.tree.dnd_bind("<<Drop>>", self._on_drop)
            hint = "Drag & drop video files here, or use Add Files / Add Folder above."
        else:
            hint = ("Use Add Files / Add Folder above to build your queue. "
                    "(Install 'tkinterdnd2' to enable drag & drop.)")
        ctk.CTkLabel(panel, text=hint, text_color="#8a8a8a",
                     font=ctk.CTkFont(size=11)).grid(row=2, column=0, sticky="w", padx=10, pady=(0, 8))

        # Selected-file info box
        info_frame = ctk.CTkFrame(panel)
        info_frame.grid(row=3, column=0, columnspan=2, sticky="ew", padx=10, pady=(0, 10))
        self.info_label = ctk.CTkLabel(
            info_frame, text="Select a file in the queue to see its details.",
            justify="left", anchor="w", font=ctk.CTkFont(size=12))
        self.info_label.pack(fill="x", padx=10, pady=8)

    def _build_settings_panel(self):
        panel = ctk.CTkScrollableFrame(self, label_text="Compression Settings")
        panel.grid(row=1, column=1, sticky="nsew", padx=(5, 10), pady=10)

        ctk.CTkLabel(panel, text="Preset", font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=5, pady=(5, 0))
        self.preset_var = tk.StringVar(value=PRESETS[DEFAULT_PRESET_KEY].label)
        preset_labels = [PRESETS[k].label for k in PRESET_ORDER]
        self.preset_menu = ctk.CTkOptionMenu(panel, values=preset_labels,
                                              variable=self.preset_var,
                                              command=self._on_preset_change)
        self.preset_menu.pack(fill="x", padx=5, pady=(2, 5))

        self.preset_desc_label = ctk.CTkLabel(
            panel, text=get_preset(DEFAULT_PRESET_KEY).description,
            wraplength=300, justify="left", text_color="#a0a0a0", font=ctk.CTkFont(size=11))
        self.preset_desc_label.pack(anchor="w", padx=5, pady=(0, 10))

        # ---- Advanced settings (collapsible) ----
        self.advanced_visible = tk.BooleanVar(value=False)
        self.advanced_toggle_btn = ctk.CTkButton(
            panel, text="▸ Advanced Settings", anchor="w", fg_color="transparent",
            text_color=("black", "white"), hover_color="#3a3a3a",
            command=self._toggle_advanced)
        self.advanced_toggle_btn.pack(fill="x", padx=5, pady=(5, 0))

        self.advanced_frame = ctk.CTkFrame(panel)
        # not packed initially (collapsed)

        self._build_advanced_controls(self.advanced_frame)

        # ---- Output folder ----
        ctk.CTkLabel(panel, text="Output Folder", font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=5, pady=(20, 0))
        out_row = ctk.CTkFrame(panel, fg_color="transparent")
        out_row.pack(fill="x", padx=5, pady=(2, 5))
        self.output_dir_label = ctk.CTkLabel(out_row, text=self._short_path(self.output_dir),
                                              anchor="w")
        self.output_dir_label.pack(side="left", fill="x", expand=True)
        ctk.CTkButton(out_row, text="Choose…", width=80,
                      command=self._choose_output_dir).pack(side="right")

        ctk.CTkLabel(
            panel,
            text="Compressed files are saved with '_compressed' added to the "
                 "name. Your original files are never modified or overwritten.",
            wraplength=300, justify="left", text_color="#a0a0a0",
            font=ctk.CTkFont(size=11),
        ).pack(anchor="w", padx=5, pady=(0, 15))

        # ---- Hardware acceleration ----
        ctk.CTkLabel(panel, text="Hardware Acceleration",
                     font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=5, pady=(5, 0))
        self.hw_var = tk.StringVar(value="Detecting…")
        self.hw_menu = ctk.CTkOptionMenu(panel, values=["Detecting…"], variable=self.hw_var)
        self.hw_menu.pack(fill="x", padx=5, pady=(2, 5))
        self.hw_menu.configure(state="disabled")

    def _build_advanced_controls(self, parent):
        pad = dict(padx=8, pady=4)

        def row_label(text):
            ctk.CTkLabel(parent, text=text, anchor="w").pack(fill="x", **pad)

        row_label("Codec")
        self.codec_var = tk.StringVar(value="h264")
        codec_menu = ctk.CTkOptionMenu(
            parent, values=list(CODEC_CHOICES.values()), command=self._on_codec_change)
        codec_menu.set(CODEC_CHOICES["h264"])
        codec_menu.pack(fill="x", **pad)
        self._codec_menu = codec_menu

        row_label("CRF (lower = higher quality, larger file)")
        self.crf_var = tk.IntVar(value=get_preset(DEFAULT_PRESET_KEY).crf_h264)
        self.crf_slider = ctk.CTkSlider(parent, from_=14, to=36, number_of_steps=22,
                                         command=self._on_crf_slider)
        self.crf_slider.set(self.crf_var.get())
        self.crf_slider.pack(fill="x", **pad)
        self.crf_value_label = ctk.CTkLabel(parent, text=str(self.crf_var.get()))
        self.crf_value_label.pack(anchor="e", padx=8)

        row_label("Resolution")
        self.resolution_var = tk.StringVar(value="source")
        self.resolution_menu = ctk.CTkOptionMenu(
            parent, values=list(RESOLUTION_CHOICES.values()),
            command=self._on_resolution_change)
        self.resolution_menu.set(RESOLUTION_CHOICES["source"])
        self.resolution_menu.pack(fill="x", **pad)

        row_label("FPS (leave as Source to keep original)")
        self.fps_var = tk.StringVar(value="Source")
        self.fps_menu = ctk.CTkOptionMenu(
            parent, values=["Source", "15", "24", "30", "60"], variable=self.fps_var)
        self.fps_menu.pack(fill="x", **pad)

        row_label("Audio Bitrate (kbps)")
        self.audio_bitrate_var = tk.IntVar(value=get_preset(DEFAULT_PRESET_KEY).audio_bitrate_kbps)
        self.audio_slider = ctk.CTkSlider(parent, from_=64, to=256, number_of_steps=24,
                                           command=self._on_audio_slider)
        self.audio_slider.set(self.audio_bitrate_var.get())
        self.audio_slider.pack(fill="x", **pad)
        self.audio_value_label = ctk.CTkLabel(parent, text=f"{self.audio_bitrate_var.get()} kbps")
        self.audio_value_label.pack(anchor="e", padx=8)

        row_label("Encoder Speed (software encoding only)")
        self.speed_var = tk.StringVar(value=get_preset(DEFAULT_PRESET_KEY).encode_speed)
        self.speed_menu = ctk.CTkOptionMenu(parent, values=SPEED_CHOICES,
                                             variable=self.speed_var)
        self.speed_menu.pack(fill="x", **pad)

    def _build_bottom_bar(self):
        bar = ctk.CTkFrame(self, corner_radius=0)
        bar.grid(row=2, column=0, columnspan=2, sticky="ew")
        bar.grid_columnconfigure(1, weight=1)

        self.status_label = ctk.CTkLabel(bar, text="Ready.", anchor="w")
        self.status_label.grid(row=0, column=0, sticky="w", padx=10, pady=(8, 0))

        self.overall_progress = ctk.CTkProgressBar(bar)
        self.overall_progress.set(0)
        self.overall_progress.grid(row=1, column=0, columnspan=2, sticky="ew", padx=10, pady=(2, 8))

        btn_frame = ctk.CTkFrame(bar, fg_color="transparent")
        btn_frame.grid(row=0, column=2, rowspan=2, sticky="e", padx=10, pady=8)

        self.start_button = ctk.CTkButton(btn_frame, text="Start Compression", width=160,
                                           fg_color="#2f8f46", hover_color="#256e36",
                                           command=self._start_compression)
        self.start_button.pack(side="left", padx=5)

        self.cancel_button = ctk.CTkButton(btn_frame, text="Cancel", width=100,
                                            fg_color="#a83232", hover_color="#832727",
                                            command=self._cancel_compression, state="disabled")
        self.cancel_button.pack(side="left", padx=5)

    # ------------------------------------------------------------------
    # File management
    # ------------------------------------------------------------------

    def _add_files(self):
        paths = filedialog.askopenfilenames(
            title="Select lecture videos",
            filetypes=[("Video files", " ".join(f"*{e}" for e in VIDEO_EXTENSIONS)),
                       ("All files", "*.*")],
        )
        self._add_paths(paths)

    def _add_folder(self):
        folder = filedialog.askdirectory(title="Select a folder of lecture videos")
        if not folder:
            return
        found = []
        for root, _dirs, files in os.walk(folder):
            for f in files:
                full = os.path.join(root, f)
                if is_video_file(full):
                    found.append(full)
        if not found:
            messagebox.showinfo("No videos found", "No supported video files were found in that folder.")
            return
        self._add_paths(found)

    def _on_drop(self, event):
        # tkinterdnd2 gives a Tcl-list-like string; splitlist handles quoting/spaces.
        paths = self.tk.splitlist(event.data)
        valid = [p for p in paths if is_video_file(p)]
        self._add_paths(valid)

    def _add_paths(self, paths):
        added = 0
        existing = {j.source_path for j in self.jobs}
        for p in paths:
            if not p or p in existing or not is_video_file(p):
                continue
            job = CompressionJob(source_path=p, output_dir=self.output_dir,
                                  settings=self._current_settings())
            self.jobs.append(job)
            existing.add(p)
            item_id = self.tree.insert("", "end", values=(
                job.display_name(), format_size(self._safe_size(p)), "—", "—", "0%", "—", "—",
                JobStatus.QUEUED.value,
            ))
            self.job_rows[p] = item_id
            added += 1
        if added:
            self._set_status(f"{added} file(s) added. {len(self.jobs)} in queue.")

    @staticmethod
    def _safe_size(path):
        try:
            return os.path.getsize(path)
        except OSError:
            return 0

    def _remove_selected(self):
        if self.engine.is_running:
            messagebox.showwarning("Busy", "Cannot edit the queue while compression is running.")
            return
        selected = self.tree.selection()
        for item_id in selected:
            source_path = next((p for p, iid in self.job_rows.items() if iid == item_id), None)
            if source_path:
                self.jobs = [j for j in self.jobs if j.source_path != source_path]
                del self.job_rows[source_path]
            self.tree.delete(item_id)

    def _clear_queue(self):
        if self.engine.is_running:
            messagebox.showwarning("Busy", "Cannot clear the queue while compression is running.")
            return
        self.tree.delete(*self.tree.get_children())
        self.jobs = []
        self.job_rows = {}
        self.info_label.configure(text="Select a file in the queue to see its details.")

    def _on_tree_select(self, _event=None):
        selected = self.tree.selection()
        if not selected:
            return
        item_id = selected[-1]
        source_path = next((p for p, iid in self.job_rows.items() if iid == item_id), None)
        if not source_path:
            return
        self.info_label.configure(text="Reading video info…")
        threading.Thread(target=self._probe_and_show_info, args=(source_path,), daemon=True).start()

    def _probe_and_show_info(self, source_path):
        try:
            info = get_video_info(self.config_ffmpeg, source_path)
            text = (
                f"{os.path.basename(source_path)}\n"
                f"Duration: {info.duration_str}   Resolution: {info.resolution_str}   "
                f"FPS: {info.fps_str}\n"
                f"Video codec: {info.video_codec}   Audio codec: {info.audio_codec}\n"
                f"Size: {info.size_str}   Bitrate: {info.bitrate_str}"
            )
            job = next((j for j in self.jobs if j.source_path == source_path), None)
            if job:
                job.duration_sec = info.raw.duration_sec
            choices = sensible_resolution_choices(info.raw)
            self.event_queue.put(("info", (text, choices)))
        except Exception as e:  # noqa: BLE001
            self.event_queue.put(("info", (f"Could not read video info: {e}", None)))

    # ------------------------------------------------------------------
    # Settings handlers
    # ------------------------------------------------------------------

    def _on_preset_change(self, label):
        key = next((k for k in PRESET_ORDER if PRESETS[k].label == label), DEFAULT_PRESET_KEY)
        preset = get_preset(key)
        self.preset_desc_label.configure(text=preset.description)
        crf = preset.crf_h264 if self.codec_var.get() == "h264" else preset.crf_h265
        self.crf_slider.set(crf)
        self.crf_value_label.configure(text=str(crf))
        self.audio_slider.set(preset.audio_bitrate_kbps)
        self.audio_value_label.configure(text=f"{preset.audio_bitrate_kbps} kbps")
        self.speed_var.set(preset.encode_speed)

    def _on_codec_change(self, label):
        codec = "h264" if label == CODEC_CHOICES["h264"] else "h265"
        self.codec_var.set(codec)
        # Re-apply current preset's CRF for the newly selected codec family.
        key = next((k for k in PRESET_ORDER if PRESETS[k].label == self.preset_var.get()),
                   DEFAULT_PRESET_KEY)
        preset = get_preset(key)
        crf = preset.crf_h264 if codec == "h264" else preset.crf_h265
        self.crf_slider.set(crf)
        self.crf_value_label.configure(text=str(crf))
        self._refresh_hw_menu_for_codec(codec)

    def _on_crf_slider(self, value):
        self.crf_value_label.configure(text=str(int(value)))

    def _on_audio_slider(self, value):
        self.audio_value_label.configure(text=f"{int(value)} kbps")

    def _on_resolution_change(self, label):
        key = next((k for k, v in RESOLUTION_CHOICES.items() if v == label), "source")
        self.resolution_var.set(key)

    def _toggle_advanced(self):
        visible = not self.advanced_visible.get()
        self.advanced_visible.set(visible)
        if visible:
            self.advanced_frame.pack(fill="x", padx=5, pady=(4, 5))
            self.advanced_toggle_btn.configure(text="▾ Advanced Settings")
        else:
            self.advanced_frame.pack_forget()
            self.advanced_toggle_btn.configure(text="▸ Advanced Settings")

    def _choose_output_dir(self):
        folder = filedialog.askdirectory(title="Choose output folder")
        if folder:
            self.output_dir = folder
            self.output_dir_label.configure(text=self._short_path(folder))

    @staticmethod
    def _short_path(path, max_len=40):
        return path if len(path) <= max_len else "…" + path[-(max_len - 1):]

    def _toggle_appearance(self, value):
        ctk.set_appearance_mode("dark" if value == "Dark" else "light")

    # ------------------------------------------------------------------
    # Hardware detection
    # ------------------------------------------------------------------

    def _detect_hardware_async(self):
        threading.Thread(target=self._detect_hardware_worker, daemon=True).start()

    def _detect_hardware_worker(self):
        try:
            encoders = detect_hardware_encoders(self.config_ffmpeg)
        except Exception:
            encoders = {"h264": {}, "h265": {}}
        self.event_queue.put(("hw_detected", encoders))

    def _refresh_hw_menu_for_codec(self, codec):
        options = ["Auto (recommended)", "Software (CPU) only"]
        options += list(self.hw_encoders.get(codec, {}).keys())
        self.hw_menu.configure(values=options, state="normal")
        if self.hw_var.get() not in options:
            self.hw_var.set(options[0])
        self.hw_menu.set(self.hw_var.get())

    # ------------------------------------------------------------------
    # FFmpeg presence check
    # ------------------------------------------------------------------

    def _check_ffmpeg_on_startup(self):
        # Always show this on startup (not just when ffmpeg is missing), so
        # you can see exactly which ffmpeg the app resolved and confirm or
        # change it every time, rather than it silently picking one up.
        self._show_ffmpeg_startup_dialog()

    def _show_ffmpeg_startup_dialog(self):
        win = ctk.CTkToplevel(self)
        win.grab_set()

        found = self.config_ffmpeg.is_ready()

        if found:
            win.title("Confirm FFmpeg Location")
            win.geometry("560x260")
            ctk.CTkLabel(win, text="FFmpeg was found at:",
                         font=ctk.CTkFont(size=15, weight="bold")).pack(padx=15, pady=(15, 5), anchor="w")

            path_box = ctk.CTkTextbox(win, height=70)
            path_box.pack(fill="x", padx=15, pady=(0, 10))
            path_box.insert(
                "1.0",
                f"ffmpeg:  {self.config_ffmpeg.ffmpeg_path}\n"
                f"ffprobe: {self.config_ffmpeg.ffprobe_path}"
            )
            path_box.configure(state="disabled")

            ctk.CTkLabel(
                win,
                text="Use this, or browse for a different copy of ffmpeg.",
                text_color="#a0a0a0",
            ).pack(padx=15, anchor="w")

            btn_row = ctk.CTkFrame(win, fg_color="transparent")
            btn_row.pack(fill="x", padx=15, pady=15)
            ctk.CTkButton(btn_row, text="Use This FFmpeg",
                          command=win.destroy).pack(side="left")
            ctk.CTkButton(btn_row, text="Browse…", fg_color="#5a5a5a",
                          command=lambda: self._manual_locate_ffmpeg(win)).pack(side="left", padx=8)
        else:
            win.title("FFmpeg Not Found")
            win.geometry("520x360")

            ctk.CTkLabel(win, text="FFmpeg is required but wasn't found",
                         font=ctk.CTkFont(size=15, weight="bold")).pack(padx=15, pady=(15, 5))

            text = ctk.CTkTextbox(win, height=220)
            text.pack(fill="both", expand=True, padx=15, pady=5)
            text.insert("1.0", self.config_ffmpeg.install_instructions())
            text.configure(state="disabled")

            btn_row = ctk.CTkFrame(win, fg_color="transparent")
            btn_row.pack(fill="x", padx=15, pady=10)
            ctk.CTkButton(btn_row, text="Locate FFmpeg…",
                          command=lambda: self._manual_locate_ffmpeg(win)).pack(side="left")
            ctk.CTkButton(btn_row, text="Close", fg_color="#5a5a5a",
                          command=win.destroy).pack(side="right")

    def _manual_locate_ffmpeg(self, dialog):
        path = filedialog.askopenfilename(title="Select ffmpeg executable (or its folder)")
        if not path:
            return
        target = path if os.path.isdir(path) else path
        if self.config_ffmpeg.set_manual_path(os.path.dirname(path) if os.path.isfile(path) else path):
            messagebox.showinfo(
                "FFmpeg found",
                "FFmpeg and ffprobe were located successfully.\n\n"
                "This app will still confirm the location with you again on next launch."
            )
            dialog.destroy()
            self._detect_hardware_async()
        else:
            messagebox.showerror("Not found", "Could not find both ffmpeg and ffprobe next to that path.")

    # ------------------------------------------------------------------
    # Compression control
    # ------------------------------------------------------------------

    def _current_settings(self) -> EncodeSettings:
        codec = self.codec_var.get() if hasattr(self, "codec_var") else "h264"
        crf = int(self.crf_slider.get()) if hasattr(self, "crf_slider") else get_preset(DEFAULT_PRESET_KEY).crf_h264
        resolution = self.resolution_var.get() if hasattr(self, "resolution_var") else "source"
        fps_choice = self.fps_var.get() if hasattr(self, "fps_var") else "Source"
        fps = None if fps_choice == "Source" else float(fps_choice)
        audio_bitrate = int(self.audio_slider.get()) if hasattr(self, "audio_slider") else 128
        speed = self.speed_var.get() if hasattr(self, "speed_var") else "medium"

        hw_choice = self.hw_var.get() if hasattr(self, "hw_var") else "Auto (recommended)"
        hw_encoder = None
        if hw_choice not in ("Auto (recommended)", "Software (CPU) only", "Detecting…"):
            hw_encoder = self.hw_encoders.get(codec, {}).get(hw_choice)
        elif hw_choice == "Auto (recommended)":
            codec_hw = self.hw_encoders.get(codec, {})
            if codec_hw:
                hw_encoder = next(iter(codec_hw.values()))

        return EncodeSettings(
            codec=codec, crf=crf, encode_speed=speed, audio_bitrate_kbps=audio_bitrate,
            resolution=resolution, fps=fps, hw_encoder=hw_encoder,
        )

    def _start_compression(self):
        if not self.jobs:
            messagebox.showinfo("Nothing to do", "Add at least one video to the queue first.")
            return
        if not self.config_ffmpeg.is_ready():
            self._show_ffmpeg_startup_dialog()
            return
        if self.engine.is_running:
            return

        settings = self._current_settings()
        # Rebuild the engine's queue from scratch each run so re-clicking
        # Start after a previous run (with new files added) never leaves
        # stale/duplicate job entries behind.
        self.engine.jobs = []
        for job in self.jobs:
            job.settings = settings
            job.output_dir = self.output_dir
            job.status = JobStatus.QUEUED
            job.percent = 0.0
            job.output_size = 0
            job.output_path = ""
            self.engine.enqueue(job)
            self._update_row(job)

        self.start_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.overall_progress.set(0)
        self._set_status(f"Compressing 0 / {len(self.jobs)}…")
        self.engine.start()

    def _cancel_compression(self):
        if not self.engine.is_running:
            return
        if messagebox.askyesno("Cancel compression",
                                "Stop compression? The current file will be cancelled and "
                                "any remaining files in the queue will be skipped."):
            self.engine.cancel_all()
            self._set_status("Cancelling…")

    # ------------------------------------------------------------------
    # Engine callbacks (called from the worker thread!) -> just queue
    # ------------------------------------------------------------------

    def _on_job_update_threadsafe(self, job: CompressionJob):
        self.event_queue.put(("job_update", job))

    def _on_all_done_threadsafe(self, summary: RunSummary):
        self.event_queue.put(("all_done", summary))

    def _drain_event_queue(self):
        try:
            while True:
                kind, payload = self.event_queue.get_nowait()
                if kind == "job_update":
                    self._update_row(payload)
                elif kind == "all_done":
                    self._handle_all_done(payload)
                elif kind == "info":
                    text, choices = payload
                    self.info_label.configure(text=text)
                    if choices:
                        self._apply_resolution_choices(choices)
                elif kind == "hw_detected":
                    self.hw_encoders = payload
                    self._refresh_hw_menu_for_codec(self.codec_var.get() if hasattr(self, "codec_var") else "h264")
        except queue.Empty:
            pass
        finally:
            self.after(80, self._drain_event_queue)

    def _apply_resolution_choices(self, choice_keys):
        labels = [RESOLUTION_CHOICES[k] for k in choice_keys]
        self.resolution_menu.configure(values=labels)

    # ------------------------------------------------------------------
    # UI update helpers
    # ------------------------------------------------------------------

    def _update_row(self, job: CompressionJob):
        item_id = self.job_rows.get(job.source_path)
        if not item_id:
            return
        ratio = compression_ratio(job.original_size, job.output_size) if job.output_size else None
        values = (
            job.display_name(),
            format_size(job.original_size) if job.original_size else "—",
            format_size(job.output_size) if job.output_size else "—",
            format_percent(ratio) if ratio is not None else "—",
            format_percent(job.percent),
            format_time(job.eta_sec) if job.status == JobStatus.RUNNING else "—",
            f"{job.speed:.2f}x" if job.speed else "—",
            job.status.value if job.status != JobStatus.FAILED else f"Failed: {job.error_message[:40]}",
        )
        self.tree.item(item_id, values=values)

        done = sum(1 for j in self.jobs if j.status in (
            JobStatus.DONE, JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.SKIPPED))
        total = len(self.jobs) or 1
        # Blend per-file percent into overall progress for smoother feedback.
        running_fraction = (job.percent / 100.0) if job.status == JobStatus.RUNNING else 0.0
        overall = (done + running_fraction) / total
        self.overall_progress.set(min(1.0, overall))

        if job.status == JobStatus.RUNNING:
            self._set_status(
                f"Compressing: {job.display_name()}  "
                f"({format_percent(job.percent)}, {job.speed:.2f}x, "
                f"ETA {format_time(job.eta_sec)})"
            )

    def _handle_all_done(self, summary: RunSummary):
        self.start_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        self._set_status(
            f"Done. {summary.succeeded} succeeded, {summary.failed} failed, "
            f"{summary.cancelled} cancelled."
        )
        self._show_summary_dialog(summary)

    def _show_summary_dialog(self, summary: RunSummary):
        win = ctk.CTkToplevel(self)
        win.title("Compression Summary")
        win.geometry("420x320")
        win.grab_set()

        ctk.CTkLabel(win, text="Compression complete",
                     font=ctk.CTkFont(size=16, weight="bold")).pack(padx=15, pady=(15, 10))

        rows = [
            ("Successfully compressed", str(summary.succeeded)),
            ("Failed", str(summary.failed)),
            ("Cancelled / skipped", str(summary.cancelled)),
            ("Total original size", format_size(summary.total_original_bytes)),
            ("Total compressed size", format_size(summary.total_compressed_bytes)),
            ("Total space saved", f"{format_size(summary.total_saved_bytes)} "
                                    f"({summary.saved_percent:.1f}%)"),
        ]
        grid = ctk.CTkFrame(win, fg_color="transparent")
        grid.pack(fill="both", expand=True, padx=20, pady=5)
        for i, (label, value) in enumerate(rows):
            ctk.CTkLabel(grid, text=label, anchor="w").grid(row=i, column=0, sticky="w", pady=4)
            ctk.CTkLabel(grid, text=value, anchor="e",
                         font=ctk.CTkFont(weight="bold")).grid(row=i, column=1, sticky="e", pady=4)
        grid.grid_columnconfigure(1, weight=1)

        ctk.CTkButton(win, text="Close", command=win.destroy).pack(pady=15)

    def _set_status(self, text):
        self.status_label.configure(text=text)


def run_app():
    app = LectureCompressorApp()
    app.mainloop()
