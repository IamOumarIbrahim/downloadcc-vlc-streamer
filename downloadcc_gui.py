#!/usr/bin/env python3
"""
downloadcc_gui.py - Responsive, classic Tkinter (ttk) GUI for downloadcc.
Reuses search_engine.py and downloadcc.py directly with background threads
so the interface never freezes during searches, downloads, or VLC transfers.
"""

import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import requests

import downloadcc
import search_engine


VIDEO_EXTENSIONS = {".mp4", ".mkv", ".avi", ".m4v", ".mov"}
ACCEL_BIN = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "rust_accel",
    "target",
    "release",
    "downloadcc-accel" + (".exe" if os.name == "nt" else ""),
)


def get_lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def open_folder_in_file_manager(path):
    if not path or not os.path.exists(path):
        messagebox.showwarning("Folder Not Found", f"Folder does not exist:\n{path}")
        return
    try:
        if sys.platform.startswith("linux"):
            subprocess.Popen(["xdg-open", path])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        elif os.name == "nt":
            os.startfile(path)
    except Exception as e:
        messagebox.showerror("Error", f"Could not open folder:\n{e}")


class DownloadCCApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"downloadcc v{downloadcc.VERSION} - Media Downloader & VLC Transfer")
        self.geometry("980x640")
        self.minsize(820, 520)

        # Classic, crisp legacy ttk styling
        self.style = ttk.Style(self)
        available_themes = self.style.theme_names()
        if "clam" in available_themes:
            self.style.theme_use("clam")
        elif "vista" in available_themes:
            self.style.theme_use("vista")

        self.style.configure("Header.TLabel", font=("TkDefaultFont", 12, "bold"))
        self.style.configure("Subtle.TLabel", foreground="#555555")
        self.style.configure("Treeview", rowheight=24)

        # Thread-safe UI event queue
        self.ui_queue = queue.Queue()

        # App state
        downloadcc.init_queue_dir()
        self.config_data = downloadcc.load_config()
        default_dir = self.config_data.get("output_dir") or downloadcc.WORKSPACE_DIR
        self.output_dir_var = tk.StringVar(value=default_dir)

        self.search_results = []
        self.search_sort_col = None
        self.search_sort_rev = False
        self.selected_show_episodes = {}  # show_id -> list of episodes
        self.active_threads = {}          # item_id -> Thread
        self.cancel_events = {}           # item_id -> threading.Event
        self.queue_running = False
        self.vlc_uploading = False
        self.stream_proc = None

        self._build_ui()
        self._refresh_queue_view()
        self._refresh_vlc_retry_state()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        # Start periodic UI pump & progress poller
        self.after(100, self._process_ui_queue)
        self.after(350, self._poll_downloads)
        self.after(500, self._maybe_probe_trackers_bg)

    # ------------------------------------------------------------------
    # UI Layout
    # ------------------------------------------------------------------
    def _build_ui(self):
        # Top bar: Title + Output folder selector
        top_bar = ttk.Frame(self, padding=(10, 8))
        top_bar.pack(fill=tk.X)

        ttk.Label(top_bar, text="downloadcc", style="Header.TLabel").pack(side=tk.LEFT)
        ttk.Label(
            top_bar,
            text="  Search, download, and transfer to VLC",
            style="Subtle.TLabel",
        ).pack(side=tk.LEFT)

        out_frame = ttk.Frame(top_bar)
        out_frame.pack(side=tk.RIGHT)
        ttk.Label(out_frame, text="Save to:").pack(side=tk.LEFT, padx=(0, 4))
        out_entry = ttk.Entry(out_frame, textvariable=self.output_dir_var, width=34)
        out_entry.pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(out_frame, text="Browse...", command=self._choose_output_dir).pack(side=tk.LEFT)

        ttk.Separator(self, orient=tk.HORIZONTAL).pack(fill=tk.X)

        # Main Notebook
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        self.search_tab = ttk.Frame(self.notebook, padding=8)
        self.queue_tab = ttk.Frame(self.notebook, padding=8)
        self.vlc_tab = ttk.Frame(self.notebook, padding=8)

        self.notebook.add(self.search_tab, text="  1. Search & Add  ")
        self.notebook.add(self.queue_tab, text="  2. Queue & Downloads  ")
        self.notebook.add(self.vlc_tab, text="  3. VLC Transfer  ")

        self._build_search_tab()
        self._build_queue_tab()
        self._build_vlc_tab()

        # Bottom status bar
        status_bar = ttk.Frame(self, padding=(10, 4))
        status_bar.pack(fill=tk.X, side=tk.BOTTOM)
        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(status_bar, textvariable=self.status_var, style="Subtle.TLabel").pack(side=tk.LEFT)

    # ------------------------------------------------------------------
    # Tab 1: Search & Add
    # ------------------------------------------------------------------
    def _build_search_tab(self):
        bar = ttk.Frame(self.search_tab)
        bar.pack(fill=tk.X, pady=(0, 8))

        ttk.Label(bar, text="Title:").pack(side=tk.LEFT, padx=(0, 6))
        self.search_var = tk.StringVar()
        self.search_entry = ttk.Entry(bar, textvariable=self.search_var)
        self.search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self.search_entry.bind("<Return>", lambda _e: self._start_search())
        self.search_entry.focus_set()

        self.filter_var = tk.StringVar(value="all")
        ttk.Radiobutton(bar, text="All", variable=self.filter_var, value="all").pack(side=tk.LEFT, padx=3)
        ttk.Radiobutton(bar, text="TV Shows", variable=self.filter_var, value="show").pack(side=tk.LEFT, padx=3)
        ttk.Radiobutton(bar, text="Movies", variable=self.filter_var, value="movie").pack(side=tk.LEFT, padx=3)

        self.search_btn = ttk.Button(bar, text="Search", command=self._start_search)
        self.search_btn.pack(side=tk.LEFT, padx=(6, 0))

        # Results Treeview
        tree_frame = ttk.Frame(self.search_tab)
        tree_frame.pack(fill=tk.BOTH, expand=True)

        cols = ("type", "title", "info", "compat")
        self.search_tree = ttk.Treeview(tree_frame, columns=cols, show="headings", selectmode="browse")
        self.search_tree.heading("type", text="Type", command=lambda: self._sort_search_tree("type"))
        self.search_tree.heading("title", text="Title", command=lambda: self._sort_search_tree("title"))
        self.search_tree.heading("info", text="Year / Size / Seeders", command=lambda: self._sort_search_tree("info"))
        self.search_tree.heading("compat", text="iOS Compatibility", command=lambda: self._sort_search_tree("compat"))

        self.search_tree.column("type", width=85, anchor=tk.CENTER, stretch=False)
        self.search_tree.column("title", width=440, anchor=tk.W)
        self.search_tree.column("info", width=180, anchor=tk.CENTER)
        self.search_tree.column("compat", width=170, anchor=tk.CENTER)

        vsb = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.search_tree.yview)
        self.search_tree.configure(yscrollcommand=vsb.set)
        self.search_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        self.search_tree.bind("<<TreeviewSelect>>", self._on_search_select)
        self.search_tree.bind("<Double-1>", lambda _e: self._add_selected_to_queue(start_now=True))

        # Action bar below results
        action_bar = ttk.Frame(self.search_tab, padding=(0, 8, 0, 0))
        action_bar.pack(fill=tk.X)

        ttk.Label(action_bar, text="Season (TV):").pack(side=tk.LEFT, padx=(0, 4))
        self.season_var = tk.StringVar(value="All Seasons")
        self.season_combo = ttk.Combobox(
            action_bar, textvariable=self.season_var, state="disabled", width=18
        )
        self.season_combo.pack(side=tk.LEFT, padx=(0, 10))

        self.search_progress = ttk.Progressbar(action_bar, mode="indeterminate", length=140)
        self.search_progress.pack(side=tk.LEFT, padx=(0, 10))

        self.stream_now_btn = ttk.Button(
            action_bar,
            text="Stream While Downloading",
            command=lambda: self._add_selected_to_queue(start_now=True, sequential=True),
        )
        self.stream_now_btn.pack(side=tk.RIGHT, padx=(6, 0))

        self.add_start_btn = ttk.Button(
            action_bar,
            text="Add & Download Now",
            command=lambda: self._add_selected_to_queue(start_now=True, sequential=False),
        )
        self.add_start_btn.pack(side=tk.RIGHT, padx=(6, 0))

        self.add_only_btn = ttk.Button(
            action_bar,
            text="Add to Queue",
            command=lambda: self._add_selected_to_queue(start_now=False),
        )
        self.add_only_btn.pack(side=tk.RIGHT)

    # ------------------------------------------------------------------
    # Tab 2: Queue & Downloads
    # ------------------------------------------------------------------
    def _build_queue_tab(self):
        toolbar = ttk.Frame(self.queue_tab)
        toolbar.pack(fill=tk.X, pady=(0, 8))

        self.start_queue_btn = ttk.Button(toolbar, text="Start Queue", command=self._start_queue_downloads)
        self.start_queue_btn.pack(side=tk.LEFT, padx=(0, 6))

        ttk.Button(toolbar, text="Cancel Selected", command=self._cancel_selected_queue_item).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(toolbar, text="Retry Failed", command=self._retry_failed_queue_items).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(toolbar, text="Remove Selected", command=self._remove_selected_queue_item).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(toolbar, text="Clear Completed", command=self._clear_completed_queue).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(toolbar, text="Clear All", command=self._clear_all_queue).pack(
            side=tk.LEFT, padx=(0, 6)
        )

        ttk.Button(
            toolbar,
            text="Open Save Folder",
            command=lambda: open_folder_in_file_manager(self.output_dir_var.get().strip()),
        ).pack(side=tk.RIGHT)
        ttk.Button(
            toolbar,
            text="Send to VLC / Stream",
            command=self._send_selected_queue_to_vlc,
        ).pack(side=tk.RIGHT, padx=(0, 6))

        # Queue Treeview
        tree_frame = ttk.Frame(self.queue_tab)
        tree_frame.pack(fill=tk.BOTH, expand=True)

        cols = ("title", "type", "status", "progress", "speed", "peers", "eta")
        self.queue_tree = ttk.Treeview(tree_frame, columns=cols, show="headings", selectmode="browse")
        self.queue_tree.heading("title", text="Title")
        self.queue_tree.heading("type", text="Type")
        self.queue_tree.heading("status", text="Status")
        self.queue_tree.heading("progress", text="Progress")
        self.queue_tree.heading("speed", text="Speed")
        self.queue_tree.heading("peers", text="Peers")
        self.queue_tree.heading("eta", text="ETA")

        self.queue_tree.column("title", width=290, anchor=tk.W)
        self.queue_tree.column("type", width=70, anchor=tk.CENTER, stretch=False)
        self.queue_tree.column("status", width=200, anchor=tk.W)
        self.queue_tree.column("progress", width=80, anchor=tk.CENTER, stretch=False)
        self.queue_tree.column("speed", width=95, anchor=tk.CENTER, stretch=False)
        self.queue_tree.column("peers", width=60, anchor=tk.CENTER, stretch=False)
        self.queue_tree.column("eta", width=85, anchor=tk.CENTER, stretch=False)

        vsb = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.queue_tree.yview)
        self.queue_tree.configure(yscrollcommand=vsb.set)
        self.queue_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        # Log area
        log_frame = ttk.LabelFrame(self.queue_tab, text="Activity Log", padding=4)
        log_frame.pack(fill=tk.X, pady=(8, 0))
        self.log_text = tk.Text(log_frame, height=6, state="disabled", wrap=tk.WORD, font=("TkFixedFont", 9))
        self.log_text.pack(fill=tk.X)

    # ------------------------------------------------------------------
    # Tab 3: VLC Transfer
    # ------------------------------------------------------------------
    def _build_vlc_tab(self):
        dev_frame = ttk.LabelFrame(self.vlc_tab, text="1. VLC Device (Wi-Fi Sharing)", padding=8)
        dev_frame.pack(fill=tk.X, pady=(0, 8))

        self.vlc_device_var = tk.StringVar(value="ipad")
        self.vlc_ip_var = tk.StringVar(value=self.config_data.get("ipad_ip", "http://ipad.local"))

        row1 = ttk.Frame(dev_frame)
        row1.pack(fill=tk.X, pady=(0, 6))
        ttk.Radiobutton(
            row1, text="iPad", variable=self.vlc_device_var, value="ipad", command=self._on_vlc_device_change
        ).pack(side=tk.LEFT, padx=(0, 10))
        ttk.Radiobutton(
            row1, text="iPhone", variable=self.vlc_device_var, value="iphone", command=self._on_vlc_device_change
        ).pack(side=tk.LEFT, padx=(0, 10))

        ttk.Label(row1, text="URL / IP:").pack(side=tk.LEFT, padx=(10, 4))
        ttk.Entry(row1, textvariable=self.vlc_ip_var, width=26).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(row1, text="Save IP", command=self._save_vlc_ip).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(row1, text="Test Connection", command=self._test_vlc_connection).pack(side=tk.LEFT, padx=(0, 6))
        self.find_vlc_btn = ttk.Button(row1, text="Auto-Find VLC", command=self._auto_find_vlc)
        self.find_vlc_btn.pack(side=tk.LEFT)

        # File / Folder picker
        src_frame = ttk.LabelFrame(self.vlc_tab, text="2. Select Video File or Folder", padding=8)
        src_frame.pack(fill=tk.X, pady=(0, 8))

        self.vlc_target_var = tk.StringVar(value=self.output_dir_var.get())
        row2 = ttk.Frame(src_frame)
        row2.pack(fill=tk.X)
        ttk.Entry(row2, textvariable=self.vlc_target_var).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        ttk.Button(row2, text="Choose Folder...", command=self._choose_vlc_folder).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(row2, text="Choose File...", command=self._choose_vlc_file).pack(side=tk.LEFT)

        # Upload controls & progress
        up_frame = ttk.LabelFrame(self.vlc_tab, text="3. Upload Progress", padding=8)
        up_frame.pack(fill=tk.BOTH, expand=True)

        btn_row = ttk.Frame(up_frame)
        btn_row.pack(fill=tk.X, pady=(0, 8))
        self.vlc_upload_btn = ttk.Button(btn_row, text="Upload to VLC", command=self._start_vlc_upload)
        self.vlc_upload_btn.pack(side=tk.LEFT, padx=(0, 6))
        self.vlc_retry_btn = ttk.Button(btn_row, text="Retry Failed Uploads", command=self._start_vlc_retry)
        self.vlc_retry_btn.pack(side=tk.LEFT, padx=(0, 12))

        self.lan_stream_btn = ttk.Button(
            btn_row, text="Start LAN Stream (No Upload)", command=self._toggle_lan_stream
        )
        self.lan_stream_btn.pack(side=tk.LEFT, padx=(0, 6))

        stream_row = ttk.Frame(up_frame)
        stream_row.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(stream_row, text="Stream URL:").pack(side=tk.LEFT, padx=(0, 4))
        self.lan_url_var = tk.StringVar(value="(Not streaming)")
        ttk.Entry(stream_row, textvariable=self.lan_url_var, state="readonly").pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6)
        )
        ttk.Button(stream_row, text="Copy URL", command=self._copy_stream_url).pack(side=tk.LEFT)

        self.vlc_current_var = tk.StringVar(value="Idle.")
        ttk.Label(up_frame, textvariable=self.vlc_current_var).pack(anchor=tk.W, pady=(0, 4))

        self.vlc_progress = ttk.Progressbar(up_frame, mode="determinate", maximum=100)
        self.vlc_progress.pack(fill=tk.X, pady=(0, 8))

        self.vlc_log = tk.Text(up_frame, height=10, state="disabled", wrap=tk.WORD, font=("TkFixedFont", 9))
        self.vlc_log.pack(fill=tk.BOTH, expand=True)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _set_status(self, text):
        self.status_var.set(text)

    def _append_log(self, widget, msg):
        timestamp = time.strftime("%H:%M:%S")
        widget.configure(state="normal")
        widget.insert(tk.END, f"[{timestamp}] {msg}\n")
        widget.see(tk.END)
        widget.configure(state="disabled")

    def _log(self, msg):
        self._append_log(self.log_text, msg)

    def _log_vlc(self, msg):
        self._append_log(self.vlc_log, msg)

    def _choose_output_dir(self):
        chosen = filedialog.askdirectory(initialdir=self.output_dir_var.get() or os.path.expanduser("~"))
        if chosen:
            self.output_dir_var.set(chosen)
            self.config_data["output_dir"] = chosen
            downloadcc.save_config(self.config_data)
            self._set_status(f"Save folder set to: {chosen}")

    def _process_ui_queue(self):
        try:
            while True:
                fn, args, kwargs = self.ui_queue.get_nowait()
                fn(*args, **kwargs)
        except queue.Empty:
            pass
        self.after(100, self._process_ui_queue)

    def _post_ui(self, fn, *args, **kwargs):
        self.ui_queue.put((fn, args, kwargs))

    # ------------------------------------------------------------------
    # Search Logic
    # ------------------------------------------------------------------
    def _start_search(self):
        query = self.search_var.get().strip()
        if not query:
            messagebox.showinfo("Search", "Enter a movie or TV show name first.")
            return

        self.search_btn.configure(state="disabled")
        self.search_progress.start(10)
        self._set_status(f"Searching for '{query}'...")
        for row in self.search_tree.get_children():
            self.search_tree.delete(row)
        self.search_results = []
        self.season_combo.configure(state="disabled", values=[])
        self.season_var.set("All Seasons")

        mode = self.filter_var.get()

        def worker():
            results = []
            try:
                if mode in ("all", "show"):
                    shows = search_engine.search_tv_shows(query) or []
                    for s in shows[:15]:
                        results.append({"kind": "show", "data": s})
                if mode in ("all", "movie"):
                    movies = search_engine.search_movies(query) or []
                    for m in movies[:25]:
                        results.append({"kind": "movie", "data": m})
            except Exception as e:
                self._post_ui(self._on_search_error, str(e))
                return
            self._post_ui(self._on_search_done, query, results)

        threading.Thread(target=worker, daemon=True).start()

    def _on_search_error(self, err):
        self.search_progress.stop()
        self.search_btn.configure(state="normal")
        self._set_status("Search failed.")
        messagebox.showerror("Search Error", err)

    def _on_search_done(self, query, results):
        self.search_progress.stop()
        self.search_btn.configure(state="normal")
        self.search_results = results

        for idx, entry in enumerate(results):
            d = entry["data"]
            if entry["kind"] == "show":
                kind_label = "TV Show"
                title = d.get("title", "Unknown")
                info = f"Year: {d.get('year', 'N/A')}"
                compat = d.get("genres", "") or "TVmaze"
            else:
                kind_label = "Movie"
                title = d.get("title", "Unknown")
                size_str = downloadcc.format_size(d.get("size", 0))
                seeders = d.get("seeders", 0)
                info = f"{size_str}  |  {seeders} seeds"
                # Strip ANSI escape codes from compatibility badge
                badge_res = downloadcc.get_compatibility_badge(d)
                badge_text = badge_res[0] if isinstance(badge_res, tuple) else str(badge_res)
                compat = re.sub(r"\x1b\[[0-9;]*m", "", badge_text).strip()

            self.search_tree.insert("", tk.END, iid=str(idx), values=(kind_label, title, info, compat))

        self._set_status(f"Found {len(results)} result(s) for '{query}'.")

    def _sort_search_tree(self, col):
        if not self.search_results:
            return
        if self.search_sort_col == col:
            self.search_sort_rev = not self.search_sort_rev
        else:
            self.search_sort_col = col
            self.search_sort_rev = (col == "info")  # Default descending for seeders/year

        def sort_key(iid):
            idx = int(iid)
            entry = self.search_results[idx]
            d = entry["data"]
            if col == "type":
                return entry["kind"]
            if col == "title":
                return (d.get("title") or "").lower()
            if col == "info":
                if entry["kind"] == "movie":
                    return (1, int(d.get("seeders", 0)), int(d.get("size", 0)))
                try:
                    yr = int(str(d.get("year", "0")).split("-")[0])
                except ValueError:
                    yr = 0
                return (0, yr, 0)
            if col == "compat":
                vals = self.search_tree.item(iid, "values")
                return vals[3].lower() if len(vals) > 3 else ""
            return ""

        items = list(self.search_tree.get_children(""))
        items.sort(key=sort_key, reverse=self.search_sort_rev)
        for pos, iid in enumerate(items):
            self.search_tree.move(iid, "", pos)

    def _on_search_select(self, _event=None):
        sel = self.search_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        entry = self.search_results[idx]
        if entry["kind"] != "show":
            self.season_combo.configure(state="disabled", values=[])
            self.season_var.set("N/A (Movie)")
            return

        show = entry["data"]
        show_id = show["id"]
        if show_id in self.selected_show_episodes:
            self._populate_seasons(self.selected_show_episodes[show_id])
            return

        self.season_combo.configure(state="disabled", values=[])
        self.season_var.set("Loading seasons...")

        def fetch_eps():
            eps = search_engine.get_show_episodes(show_id) or []
            self.selected_show_episodes[show_id] = eps
            self._post_ui(self._populate_seasons, eps)

        threading.Thread(target=fetch_eps, daemon=True).start()

    def _populate_seasons(self, episodes):
        seasons = sorted({ep["season"] for ep in episodes})
        values = ["All Seasons"] + [f"Season {s}" for s in seasons]
        self.season_combo.configure(state="readonly", values=values)
        self.season_var.set("All Seasons")

    def _add_selected_to_queue(self, start_now=False, sequential=False):
        sel = self.search_tree.selection()
        if not sel:
            messagebox.showinfo("Select an Item", "Please select a movie or TV show from the search results.")
            return

        idx = int(sel[0])
        entry = self.search_results[idx]
        dest_workspace = self.output_dir_var.get().strip() or downloadcc.WORKSPACE_DIR
        os.makedirs(dest_workspace, exist_ok=True)

        self.add_only_btn.configure(state="disabled")
        self.add_start_btn.configure(state="disabled")
        self.stream_now_btn.configure(state="disabled")
        self.search_progress.start(10)
        self._set_status("Resolving torrent and adding to queue...")

        season_choice = self.season_var.get()

        def worker():
            try:
                item_id = str(int(time.time() * 1000))
                if entry["kind"] == "movie":
                    m = entry["data"]
                    movie_title = m["title"]
                    folder = re.sub(r'[\\/*?:"<>|]', "", movie_title)
                    # Attach up to 2 backup movie torrents for automatic failover
                    backups = []
                    for other_idx, other in enumerate(self.search_results):
                        if other_idx == idx or other["kind"] != "movie":
                            continue
                        om = other["data"]
                        if om.get("info_hash") and om["info_hash"] != m["info_hash"]:
                            backups.append({
                                "info_hash": om["info_hash"],
                                "name": om["title"],
                                "trackers": om.get("trackers") or [],
                            })
                        if len(backups) >= 2:
                            break
                    new_item = {
                        "id": item_id,
                        "title": movie_title,
                        "type": "movie",
                        "status": "pending",
                        "added_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "dest_workspace": dest_workspace,
                        "dest_dir": os.path.join(dest_workspace, folder),
                        "torrent_name": movie_title,
                        "info_hash": m["info_hash"],
                        "trackers": m.get("trackers") or [],
                        "candidates": backups,
                        "sequential": sequential,
                        "is_movie": True,
                        "staging_dir": downloadcc.get_staging_dir(dest_workspace, m["info_hash"], item_id),
                    }
                else:
                    show = entry["data"]
                    show_title = show["title"]
                    show_id = show["id"]
                    episodes = self.selected_show_episodes.get(show_id)
                    if episodes is None:
                        episodes = search_engine.get_show_episodes(show_id) or []
                        self.selected_show_episodes[show_id] = episodes
                    seasons = sorted({ep["season"] for ep in episodes})

                    target_season = None
                    if season_choice.startswith("Season "):
                        try:
                            target_season = int(season_choice.split()[1])
                        except ValueError:
                            target_season = None

                    folder = re.sub(r'[\\/*?:"<>|]', "", show_title)
                    dest_dir = os.path.join(dest_workspace, folder)

                    new_item = {
                        "id": item_id,
                        "title": show_title,
                        "type": "show",
                        "status": "pending",
                        "added_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "target_season": target_season,
                        "max_season": seasons[-1] if seasons else None,
                        "imdb_id": show.get("imdb_id", ""),
                        "dest_workspace": dest_workspace,
                        "dest_dir": dest_dir,
                    }

                    torrent_pack = downloadcc.search_season_pack(
                        show_title, target_season, max_season=new_item["max_season"]
                    )
                    if torrent_pack:
                        new_item["torrent_name"] = torrent_pack["name"]
                        new_item["info_hash"] = torrent_pack["info_hash"]
                        new_item["staging_dir"] = downloadcc.get_staging_dir(
                            dest_workspace, torrent_pack["info_hash"], item_id
                        )
                    elif target_season is None and seasons:
                        found_packs = []
                        for s_num in seasons:
                            spack = downloadcc.search_season_pack(show_title, s_num)
                            if spack:
                                found_packs.append(
                                    {"season": s_num, "name": spack["name"], "info_hash": spack["info_hash"]}
                                )
                        if len(found_packs) == len(seasons):
                            new_item["season_packs"] = found_packs
                            new_item["torrent_name"] = f"{show_title} Complete (Seasons 1-{len(seasons)} Packs)"
                            new_item["info_hash"] = "multi_season_pack"
                        else:
                            new_item["episodes"] = episodes
                            new_item["torrent_name"] = f"{show_title} (Individual Episodes)"
                            new_item["info_hash"] = "fallback"
                    else:
                        target_eps = [
                            ep for ep in episodes if target_season is None or ep["season"] == target_season
                        ]
                        new_item["episodes"] = target_eps
                        new_item["torrent_name"] = f"{show_title} (Individual Episodes)"
                        new_item["info_hash"] = "fallback"

                q_data = downloadcc.load_queue()
                q_data["queue"].append(new_item)
                downloadcc.save_queue(q_data)
                self._post_ui(self._on_item_added, new_item["title"], start_now)
            except Exception as e:
                self._post_ui(self._on_add_error, str(e))

        threading.Thread(target=worker, daemon=True).start()

    def _on_add_error(self, err):
        self.search_progress.stop()
        self.add_only_btn.configure(state="normal")
        self.add_start_btn.configure(state="normal")
        self.stream_now_btn.configure(state="normal")
        self._set_status("Failed to add item.")
        messagebox.showerror("Queue Error", err)

    def _on_item_added(self, title, start_now):
        self.search_progress.stop()
        self.add_only_btn.configure(state="normal")
        self.add_start_btn.configure(state="normal")
        self.stream_now_btn.configure(state="normal")
        self._log(f"Added to queue: {title}")
        self._set_status(f"Added '{title}' to queue.")
        self._refresh_queue_view()
        if start_now:
            self.notebook.select(self.queue_tab)
            self._start_queue_downloads()

    # ------------------------------------------------------------------
    # Queue & Download Logic
    # ------------------------------------------------------------------
    def _refresh_queue_view(self):
        try:
            q_data = downloadcc.load_queue()
        except Exception as e:
            self._set_status(f"Could not read queue: {e}")
            return

        selected = self.queue_tree.selection()
        selected_id = selected[0] if selected else None

        for row in self.queue_tree.get_children():
            self.queue_tree.delete(row)

        for item in q_data.get("queue", []):
            iid = str(item.get("id"))
            status = item.get("status", "pending")
            with downloadcc._state_lock:
                prog = dict(downloadcc.global_progress.get(iid, {}))

            msg = prog.get("status_msg") or prog.get("msg") or status.capitalize()
            pct = f"{prog['progress']:.1f}%" if prog.get("progress") is not None else ("100%" if status == "completed" else "-")
            raw_speed = prog.get("speed_mb") if prog.get("speed_mb") is not None else prog.get("speed")
            if isinstance(raw_speed, (int, float)):
                speed = f"{raw_speed:.2f} MB/s"
            else:
                speed = raw_speed or "-"
            peers = str(prog["peers"]) if prog.get("peers") is not None else "-"
            eta = prog.get("eta") or "-"

            self.queue_tree.insert(
                "",
                tk.END,
                iid=iid,
                values=(
                    item.get("title", "Unknown"),
                    item.get("type", "").upper(),
                    msg,
                    pct,
                    speed,
                    peers,
                    eta,
                ),
            )

        if selected_id and self.queue_tree.exists(selected_id):
            self.queue_tree.selection_set(selected_id)

    def _start_queue_downloads(self):
        self.queue_running = True
        self._launch_pending_workers()
        self._set_status("Queue downloader active.")

    def _launch_pending_workers(self):
        if not self.queue_running:
            return
        try:
            q_data = downloadcc.load_queue()
        except Exception:
            return

        changed = False
        for item in q_data.get("queue", []):
            if len(self.active_threads) >= downloadcc.MAX_PARALLEL_DOWNLOADS:
                break
            iid = str(item.get("id"))
            if item.get("status") in ("pending", "downloading") and iid not in self.active_threads:
                item["status"] = "downloading"
                changed = True
                self._log(f"Starting download: {item.get('title')}")
                ev = threading.Event()
                self.cancel_events[iid] = ev
                on_ready = (lambda vp: self._post_ui(self._start_stream_for_file, vp)) if item.get("sequential") else None
                t = threading.Thread(
                    target=downloadcc.download_queue_item_thread,
                    args=(item,),
                    kwargs={"cancel_event": ev, "on_video_ready": on_ready},
                    daemon=True,
                )
                self.active_threads[iid] = t
                t.start()

        if changed:
            downloadcc.save_queue(q_data)
            self._refresh_queue_view()

    def _poll_downloads(self):
        finished_ids = []
        for iid, t in list(self.active_threads.items()):
            if not t.is_alive():
                finished_ids.append(iid)

        if finished_ids:
            try:
                q_data = downloadcc.load_queue()
                for iid in finished_ids:
                    self.active_threads.pop(iid, None)
                    ev = self.cancel_events.pop(iid, None)
                    was_cancelled = ev is not None and ev.is_set()
                    with downloadcc._state_lock:
                        ok = downloadcc.global_results.get(iid, False)
                        err = downloadcc.global_errors.get(iid)
                    for item in q_data.get("queue", []):
                        if str(item.get("id")) == iid:
                            if was_cancelled:
                                item["status"] = "cancelled"
                                self._log(f"Cancelled: {item.get('title')}")
                            elif ok:
                                item["status"] = "completed"
                                self._log(f"Completed: {item.get('title')}")
                            else:
                                item["status"] = "failed"
                                self._log(f"Failed: {item.get('title')} ({err or 'unknown error'})")
                            break
                downloadcc.save_queue(q_data)
            except Exception as e:
                self._log(f"Queue update error: {e}")

            if self.queue_running:
                self._launch_pending_workers()

        if self.active_threads or finished_ids:
            self._refresh_queue_view()

        self.after(400, self._poll_downloads)

    def _cancel_selected_queue_item(self):
        sel = self.queue_tree.selection()
        if not sel:
            messagebox.showinfo("Cancel", "Select an active download in the queue to cancel.")
            return
        iid = sel[0]
        ev = self.cancel_events.get(iid)
        if ev is not None:
            ev.set()
            self._log(f"Cancelling download {iid}...")
            self._set_status("Cancelling selected download...")
        else:
            messagebox.showinfo("Cancel", "Selected item is not currently downloading.")

    def _retry_failed_queue_items(self):
        q_data = downloadcc.load_queue()
        count = 0
        for item in q_data.get("queue", []):
            if item.get("status") in ("failed", "cancelled"):
                item["status"] = "pending"
                with downloadcc._state_lock:
                    downloadcc.global_progress.pop(str(item.get("id")), None)
                    downloadcc.global_errors.pop(str(item.get("id")), None)
                count += 1
        if count == 0:
            messagebox.showinfo("Retry Failed", "No failed or cancelled items to retry.")
            return
        downloadcc.save_queue(q_data)
        self._log(f"Reset {count} item(s) to pending for retry.")
        self._refresh_queue_view()
        self._start_queue_downloads()

    def _send_selected_queue_to_vlc(self):
        sel = self.queue_tree.selection()
        if not sel:
            messagebox.showinfo("Send to VLC", "Select an item in the queue first.")
            return
        iid = sel[0]
        q_data = downloadcc.load_queue()
        target_dir = None
        for item in q_data.get("queue", []):
            if str(item.get("id")) == iid:
                target_dir = item.get("dest_dir")
                break
        if not target_dir or not os.path.exists(target_dir):
            messagebox.showwarning("Not Downloaded Yet", "Download folder does not exist on disk yet.")
            return
        self.vlc_target_var.set(target_dir)
        self.notebook.select(self.vlc_tab)
        self._set_status(f"Selected '{target_dir}' for VLC transfer / streaming.")

    def _remove_selected_queue_item(self):
        sel = self.queue_tree.selection()
        if not sel:
            return
        iid = sel[0]
        if iid in self.active_threads:
            messagebox.showwarning("Active Download", "Cannot remove an item while it is actively downloading.")
            return
        q_data = downloadcc.load_queue()
        q_data["queue"] = [it for it in q_data.get("queue", []) if str(it.get("id")) != iid]
        downloadcc.save_queue(q_data)
        self._refresh_queue_view()
        self._set_status("Removed selected item from queue.")

    def _clear_completed_queue(self):
        q_data = downloadcc.load_queue()
        q_data["queue"] = [it for it in q_data.get("queue", []) if it.get("status") != "completed"]
        downloadcc.save_queue(q_data)
        self._refresh_queue_view()
        self._set_status("Cleared completed items.")

    def _clear_all_queue(self):
        if self.active_threads:
            messagebox.showwarning("Active Downloads", "Wait for active downloads to finish before clearing all.")
            return
        if not messagebox.askyesno("Clear Queue", "Remove all items from the queue?"):
            return
        downloadcc.save_queue({"queue": []})
        self._refresh_queue_view()
        self._set_status("Queue cleared.")

    # ------------------------------------------------------------------
    # VLC Transfer Logic
    # ------------------------------------------------------------------
    def _on_vlc_device_change(self):
        dev = self.vlc_device_var.get()
        key = "ipad_ip" if dev == "ipad" else "iphone_ip"
        default = "http://ipad.local" if dev == "ipad" else "http://iphone.local"
        self.vlc_ip_var.set(self.config_data.get(key, default))

    def _normalize_vlc_url(self):
        url = self.vlc_ip_var.get().strip()
        if url and not url.startswith(("http://", "https://")):
            url = "http://" + url
        self.vlc_ip_var.set(url)
        return url

    def _save_vlc_ip(self):
        url = self._normalize_vlc_url()
        key = "ipad_ip" if self.vlc_device_var.get() == "ipad" else "iphone_ip"
        self.config_data[key] = url
        downloadcc.save_config(self.config_data)
        self._set_status(f"Saved {key} = {url}")
        self._log_vlc(f"Saved {key}: {url}")

    def _test_vlc_connection(self):
        url = self._normalize_vlc_url()
        if not url:
            messagebox.showwarning("VLC URL", "Enter the VLC Wi-Fi Sharing URL or IP first.")
            return
        self._set_status(f"Testing connection to {url}...")

        def worker():
            try:
                r = requests.get(url, timeout=4)
                self._post_ui(
                    self._on_vlc_test_result,
                    True,
                    f"Connected to VLC at {url} (HTTP {r.status_code}).",
                )
            except Exception as e:
                self._post_ui(
                    self._on_vlc_test_result,
                    False,
                    f"Could not reach {url}: {e}\nMake sure VLC is open and Wi-Fi Sharing is enabled.",
                )

        threading.Thread(target=worker, daemon=True).start()

    def _on_vlc_test_result(self, ok, msg):
        self._log_vlc(msg)
        self._set_status("VLC connection OK." if ok else "VLC connection failed.")
        if ok:
            messagebox.showinfo("VLC Connection", msg)
        else:
            messagebox.showerror("VLC Connection", msg)

    def _auto_find_vlc(self):
        if not (os.path.isfile(ACCEL_BIN) and os.access(ACCEL_BIN, os.X_OK)):
            messagebox.showerror("Accelerator Missing", f"Rust accelerator not found at:\n{ACCEL_BIN}")
            return
        self.find_vlc_btn.configure(state="disabled")
        self._set_status("Scanning local Wi-Fi for VLC...")
        self._log_vlc("Scanning local network for VLC Wi-Fi Sharing...")

        def worker():
            try:
                res = subprocess.run(
                    [ACCEL_BIN, "find-vlc"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                urls = json.loads(res.stdout.strip()) if res.returncode == 0 and res.stdout.strip() else []
                self._post_ui(self._on_auto_find_vlc_done, urls)
            except Exception as e:
                self._post_ui(self._on_auto_find_vlc_done, [], str(e))

        threading.Thread(target=worker, daemon=True).start()

    def _on_auto_find_vlc_done(self, urls, err=None):
        self.find_vlc_btn.configure(state="normal")
        if err:
            self._log_vlc(f"VLC scan error: {err}")
            self._set_status("VLC scan failed.")
            return
        if urls:
            chosen = urls[0]
            self.vlc_ip_var.set(chosen)
            self._save_vlc_ip()
            self._log_vlc(f"Found VLC device(s): {', '.join(urls)}")
            self._set_status(f"Found VLC at {chosen}")
            messagebox.showinfo("VLC Found", f"Discovered VLC at:\n{chosen}")
        else:
            self._log_vlc("No VLC Wi-Fi Sharing server found on local network.")
            self._set_status("No VLC device found.")
            messagebox.showinfo(
                "No VLC Found",
                "Could not find VLC on your Wi-Fi.\nMake sure VLC is open on your iPad/iPhone with 'Sharing via Wi-Fi' turned on.",
            )

    def _choose_vlc_folder(self):
        chosen = filedialog.askdirectory(initialdir=self.vlc_target_var.get() or self.output_dir_var.get())
        if chosen:
            self.vlc_target_var.set(chosen)

    def _choose_vlc_file(self):
        chosen = filedialog.askopenfilename(
            initialdir=self.output_dir_var.get() or os.path.expanduser("~"),
            filetypes=[("Video files", "*.mp4 *.mkv *.avi *.m4v *.mov"), ("All files", "*.*")],
        )
        if chosen:
            self.vlc_target_var.set(chosen)

    def _refresh_vlc_retry_state(self):
        failed_log = os.path.join(downloadcc.QUEUE_DIR, "failed_uploads.json")
        state = "normal" if os.path.exists(failed_log) and not self.vlc_uploading else "disabled"
        self.vlc_retry_btn.configure(state=state)

    def _collect_video_files(self, target):
        files = []
        if os.path.isdir(target):
            for root, _dirs, names in os.walk(target):
                for name in sorted(names):
                    if os.path.splitext(name)[1].lower() in VIDEO_EXTENSIONS:
                        files.append(os.path.join(root, name))
        elif os.path.isfile(target):
            if os.path.splitext(target)[1].lower() in VIDEO_EXTENSIONS:
                files.append(target)
        return files

    def _start_vlc_upload(self):
        if self.vlc_uploading:
            return
        url = self._normalize_vlc_url()
        target = self.vlc_target_var.get().strip()
        if not url:
            messagebox.showwarning("VLC URL", "Enter the VLC URL or IP first.")
            return
        files = self._collect_video_files(target)
        if not files:
            messagebox.showwarning("No Videos Found", f"No compatible video files found in:\n{target}")
            return
        self._save_vlc_ip()
        self._run_vlc_batch(url, files)

    def _start_vlc_retry(self):
        if self.vlc_uploading:
            return
        failed_log = os.path.join(downloadcc.QUEUE_DIR, "failed_uploads.json")
        if not os.path.exists(failed_log):
            self._refresh_vlc_retry_state()
            return
        try:
            with open(failed_log, "r") as f:
                data = json.load(f)
        except Exception as e:
            messagebox.showerror("Error", f"Could not read failed_uploads.json: {e}")
            return
        url = self._normalize_vlc_url() or data.get("vlc_ip", "")
        files = [p for p in data.get("files", []) if os.path.exists(p)]
        if not files:
            messagebox.showinfo("Retry", "No existing files left to retry.")
            return
        self._run_vlc_batch(url, files)

    def _run_vlc_batch(self, vlc_url, files):
        self.vlc_uploading = True
        self.vlc_upload_btn.configure(state="disabled")
        self.vlc_retry_btn.configure(state="disabled")
        self.vlc_progress["value"] = 0
        self._log_vlc(f"Starting upload of {len(files)} file(s) to {vlc_url}...")

        def worker():
            use_rust = os.path.isfile(ACCEL_BIN) and os.access(ACCEL_BIN, os.X_OK)
            if use_rust:
                self._post_ui(self._log_vlc, "Using Rust accelerator (downloadcc-accel) for high-speed upload.")
            upload_url = f"{vlc_url.rstrip('/')}/upload.json"
            failed = []
            for idx, filepath in enumerate(files, 1):
                filename = os.path.basename(filepath)
                size_str = downloadcc.format_size(os.path.getsize(filepath))
                self._post_ui(
                    self.vlc_current_var.set,
                    f"[{idx}/{len(files)}] Uploading {filename} ({size_str})...",
                )
                self._post_ui(self._log_vlc, f"[{idx}/{len(files)}] {filename} ({size_str})")

                if use_rust:
                    try:
                        proc = subprocess.Popen(
                            [ACCEL_BIN, "vlc-upload", vlc_url, filepath],
                            stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE,
                            text=True,
                            bufsize=1,
                        )
                        for line in proc.stdout:
                            line = line.strip()
                            if not line:
                                continue
                            try:
                                ev = json.loads(line)
                                if "pct" in ev:
                                    self._post_ui(self.vlc_progress.configure, value=float(ev["pct"]))
                            except ValueError:
                                pass
                        err_out = proc.stderr.read().strip() if proc.stderr else ""
                        rc = proc.wait()
                        if rc == 0:
                            self._post_ui(self._log_vlc, f"  OK: {filename}")
                        else:
                            self._post_ui(self._log_vlc, f"  FAILED ({err_out or f'exit {rc}'}): {filename}")
                            failed.append(filepath)
                    except Exception as e:
                        self._post_ui(self._log_vlc, f"  ERROR: {filename} - {e}")
                        failed.append(filepath)
                else:
                    def on_prog(read_bytes, total_bytes):
                        pct = (read_bytes / total_bytes) * 100 if total_bytes > 0 else 0
                        self._post_ui(self.vlc_progress.configure, value=pct)

                    try:
                        wrapped = downloadcc.ProgressFileWrapper(filepath, on_prog)
                        resp = requests.post(
                            upload_url,
                            files={"files[]": (filename, wrapped, "video/mp4")},
                            timeout=600,
                        )
                        wrapped.close()
                        if resp.status_code in (200, 201, 204):
                            self._post_ui(self._log_vlc, f"  OK: {filename}")
                        else:
                            self._post_ui(self._log_vlc, f"  FAILED ({resp.status_code}): {filename}")
                            failed.append(filepath)
                    except Exception as e:
                        self._post_ui(self._log_vlc, f"  ERROR: {filename} - {e}")
                        failed.append(filepath)

            failed_log = os.path.join(downloadcc.QUEUE_DIR, "failed_uploads.json")
            if failed:
                try:
                    with open(failed_log, "w") as f:
                        json.dump({"vlc_ip": vlc_url, "files": failed}, f, indent=2)
                except Exception:
                    pass
            elif os.path.exists(failed_log):
                try:
                    os.remove(failed_log)
                except Exception:
                    pass

            self._post_ui(self._on_vlc_batch_done, len(files), len(failed))

        threading.Thread(target=worker, daemon=True).start()

    def _on_vlc_batch_done(self, total, failed_count):
        self.vlc_uploading = False
        self.vlc_upload_btn.configure(state="normal")
        self._refresh_vlc_retry_state()
        if failed_count == 0:
            self.vlc_progress["value"] = 100
            self.vlc_current_var.set(f"Done! Uploaded all {total} file(s).")
            self._log_vlc(f"All {total} file(s) uploaded successfully.")
            self._set_status("VLC upload complete.")
        else:
            self.vlc_current_var.set(f"Finished with {failed_count} failed file(s). Click Retry Failed.")
            self._log_vlc(f"Finished with {failed_count} failed file(s).")
            self._set_status(f"VLC upload finished with {failed_count} failure(s).")

    # ------------------------------------------------------------------
    # Rust Accelerator: Background Tracker Probe & Instant LAN Streaming
    # ------------------------------------------------------------------
    def _maybe_probe_trackers_bg(self):
        if not (os.path.isfile(ACCEL_BIN) and os.access(ACCEL_BIN, os.X_OK)):
            return
        cache_path = os.path.join(downloadcc.QUEUE_DIR, "live_trackers.json")
        if os.path.exists(cache_path):
            age_sec = time.time() - os.path.getmtime(cache_path)
            if age_sec < 6 * 3600:
                return

        def worker():
            try:
                res = subprocess.run(
                    [ACCEL_BIN, "probe-trackers", "--out", cache_path],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if res.returncode == 0 and res.stdout.strip():
                    info = json.loads(res.stdout.strip().splitlines()[-1])
                    self._post_ui(
                        self._log,
                        f"Probed {info.get('live', 0)}/{info.get('total', 0)} live fast trackers (Rust).",
                    )
            except Exception:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _toggle_lan_stream(self):
        if self.stream_proc is not None and self.stream_proc.poll() is None:
            self._stop_lan_stream()
            return

        if not (os.path.isfile(ACCEL_BIN) and os.access(ACCEL_BIN, os.X_OK)):
            messagebox.showerror(
                "Accelerator Missing",
                f"Rust accelerator binary not found at:\n{ACCEL_BIN}",
            )
            return

        target = self.vlc_target_var.get().strip()
        if os.path.isdir(target):
            files = self._collect_video_files(target)
            if not files:
                messagebox.showwarning("No Video", f"No video file found in:\n{target}")
                return
            filepath = files[0]
        elif os.path.isfile(target):
            filepath = target
        else:
            messagebox.showwarning("Select a Video", "Choose a video file first.")
            return

        port = 8899
        try:
            self.stream_proc = subprocess.Popen(
                [ACCEL_BIN, "serve", filepath, "--port", str(port)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            lan_ip = get_lan_ip()
            url = f"http://{lan_ip}:{port}/video"
            self.lan_url_var.set(url)
            self.lan_stream_btn.configure(text="Stop LAN Stream")
            self._log_vlc(f"LAN Stream active for '{os.path.basename(filepath)}'")
            self._log_vlc(f"Open in VLC -> Network -> Open Network Stream: {url}")
            self._set_status(f"Streaming on {url}")
        except Exception as e:
            messagebox.showerror("Stream Error", f"Could not start LAN stream:\n{e}")

    def _stop_lan_stream(self):
        if self.stream_proc is not None:
            try:
                self.stream_proc.terminate()
                self.stream_proc.wait(timeout=2)
            except Exception:
                try:
                    self.stream_proc.kill()
                except Exception:
                    pass
            self.stream_proc = None
        self.lan_url_var.set("(Not streaming)")
        self.lan_stream_btn.configure(text="Start LAN Stream (No Upload)")
        self._log_vlc("LAN Stream stopped.")
        self._set_status("LAN Stream stopped.")

    def _copy_stream_url(self):
        url = self.lan_url_var.get()
        if url.startswith("http://"):
            self.clipboard_clear()
            self.clipboard_append(url)
            self._set_status(f"Copied {url} to clipboard.")

    def _start_stream_for_file(self, filepath):
        """Auto-start Rust LAN HTTP 206 stream once a sequential download's video file appears."""
        def _wait_and_serve():
            for _ in range(30):
                if os.path.isfile(filepath) and os.path.getsize(filepath) > 0:
                    self._post_ui(self._launch_stream_proc, filepath)
                    return
                time.sleep(0.5)
        threading.Thread(target=_wait_and_serve, daemon=True).start()

    def _launch_stream_proc(self, filepath):
        if self.stream_proc is not None and self.stream_proc.poll() is None:
            self._stop_lan_stream()
        self.vlc_target_var.set(filepath)
        self._toggle_lan_stream()
        self._log(f"Stream ready! Open in VLC: {self.lan_url_var.get()}")

    def _on_close(self):
        self._stop_lan_stream()
        downloadcc.save_session_state()
        self.destroy()


def main():
    app = DownloadCCApp()
    app.mainloop()


if __name__ == "__main__":
    main()
