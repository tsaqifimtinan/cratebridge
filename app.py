#!/usr/bin/env python3
"""Tkinter front end for serato2rekordbox — pick crates, click Convert.

All conversion logic lives in serato2rekordbox.py; this file only draws widgets.

    python3 app.py
"""

import queue
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import serato2rekordbox as s2r

CHECKED, UNCHECKED = "☑", "☐"
LINKS = (("GitHub", "https://github.com/tsaqifimtinan/djconversionprogram"),
         ("Instagram", "https://instagram.com/r.enno__"),
         ("SoundCloud", "https://soundcloud.com/rennomusic"))


class App(ttk.Frame):
    def __init__(self, root):
        super().__init__(root, padding=12)
        self.grid(sticky="nsew")
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        self.crates = []          # [(name_parts, [paths])], parallel to the tree rows
        self.queue = queue.Queue()

        self.settings = s2r.load_settings()
        serato, out = s2r.paths(self.settings)
        self.mode = tk.StringVar(value=self.settings["mode"])
        self.folder = tk.StringVar(value=str(serato))
        self.out = tk.StringVar(value=str(out))

        # The folders themselves live in File → Settings…; this is just the reminder
        # of where the XML is about to land.
        self.custom_widgets = []  # the Settings window's Choose… buttons, while it's open
        self.settings_win = self.about_win = None
        self.paths_label = ttk.Label(self, foreground="grey", anchor="w")
        self.paths_label.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))

        # ponytail: a ☑ glyph in a Treeview column, not a real Checkbutton per row —
        # per-row widgets need a Canvas+Frame scroll rig for the same affordance.
        self.tree = ttk.Treeview(self, columns=("sel", "crate", "tracks"),
                                 show="headings", selectmode="none")
        self.tree.heading("sel", text="")
        self.tree.heading("crate", text="Crate")
        self.tree.heading("tracks", text="Tracks")
        self.tree.column("sel", width=32, anchor="center", stretch=False)
        self.tree.column("crate", width=420)
        self.tree.column("tracks", width=70, anchor="e", stretch=False)
        self.tree.grid(row=1, column=0, sticky="nsew")
        self.tree.bind("<Button-1>", self.on_click)

        scroll = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)

        actions = ttk.Frame(self)
        actions.grid(row=2, column=0, columnspan=2, sticky="ew", pady=8)
        actions.columnconfigure(2, weight=1)
        ttk.Button(actions, text="Select all", command=lambda: self.set_all(True)).grid(row=0, column=0)
        ttk.Button(actions, text="None", command=lambda: self.set_all(False)).grid(row=0, column=1, padx=6)
        self.summary = ttk.Label(actions, text="")
        self.summary.grid(row=0, column=2, sticky="e")

        self.progress = ttk.Progressbar(self, mode="determinate")
        self.progress.grid(row=3, column=0, columnspan=2, sticky="ew")
        foot = ttk.Frame(self)
        foot.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        foot.columnconfigure(0, weight=1)
        self.status = ttk.Label(foot, text="")
        self.status.grid(row=0, column=0, sticky="w")
        self.convert_btn = ttk.Button(foot, text="Convert", command=self.start_convert)
        self.convert_btn.grid(row=0, column=1)

        self.apply_mode(save=False)

    # ---------------------------------------------------------------- folders

    def open_settings(self):
        """The Folders page — File → Settings…, or ⌘, on macOS."""
        if self.settings_win is not None and self.settings_win.winfo_exists():
            self.settings_win.lift()
            return
        win = self.settings_win = tk.Toplevel(self)
        win.title("Settings")
        win.resizable(False, False)
        win.transient(self.winfo_toplevel())

        bar = ttk.LabelFrame(win, text="Folders", padding=8)
        bar.grid(row=0, column=0, sticky="ew", padx=12, pady=12)
        bar.columnconfigure(1, weight=1)
        modes = ttk.Frame(bar)
        modes.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
        for i, (label, value) in enumerate((("Default locations", "default"), ("Custom", "custom"))):
            ttk.Radiobutton(modes, text=label, value=value, variable=self.mode,
                            command=self.apply_mode).grid(row=0, column=i, padx=(0, 12))

        self.custom_widgets = []
        for row, (label, var) in enumerate((("Serato folder", self.folder),
                                            ("rekordbox folder", self.out)), start=1):
            ttk.Label(bar, text=label).grid(row=row, column=0, padx=(0, 8), sticky="w")
            entry = ttk.Entry(bar, textvariable=var, state="readonly", width=52)
            entry.grid(row=row, column=1, sticky="ew", pady=1)
            button = ttk.Button(bar, text="Choose…",
                                command=lambda v=var: self.choose_folder(v))
            button.grid(row=row, column=2, padx=(8, 0))
            self.custom_widgets.append(button)

        ttk.Button(win, text="Done", command=win.destroy).grid(row=1, column=0, sticky="e",
                                                               padx=12, pady=(0, 12))
        self.enable_custom()

    def apply_mode(self, save=True):
        """Show the paths for the current mode, remember it, re-list the crates."""
        self.settings["mode"] = self.mode.get()
        if save:  # before touching the vars below, so the custom paths survive
            self.save()
        self.enable_custom()
        serato, out = s2r.paths(self.settings)
        self.folder.set(str(serato))
        self.out.set(str(out))
        self.refresh_paths()
        self.load()

    def enable_custom(self):
        """Choose… is only live in custom mode — and only while Settings is open."""
        for w in self.custom_widgets:
            if w.winfo_exists():
                w.state(["!disabled"] if self.mode.get() == "custom" else ["disabled"])

    def choose_folder(self, var):
        serato = var is self.folder
        current = Path(var.get())
        d = filedialog.askdirectory(
            parent=self.settings_win or self.winfo_toplevel(),
            initialdir=str(current if serato else current.parent),
            title="Choose your _Serato_ folder" if serato else "Choose where to save the XML")
        if not d:
            return
        # the rekordbox setting is a folder, but keeps the configured filename
        var.set(d if serato else str(Path(d) / current.name))
        self.settings.update(serato=self.folder.get(), output=self.out.get())
        self.save()
        self.refresh_paths()
        if serato:
            self.load()

    def refresh_paths(self):
        """The one-line reminder on the main window of where things are read and written."""
        home = str(Path.home())
        short = [p.replace(home, "~") for p in (self.folder.get(), self.out.get())]
        mode = "Default" if self.mode.get() == "default" else "Custom"
        self.paths_label.config(text=f"{mode} · {short[0]}  →  {short[1]}")

    def save(self):
        try:
            s2r.save_settings(self.settings)
        except OSError as e:
            self.status.config(text=f"Couldn't save settings: {e}")

    # ------------------------------------------------------------------ about

    def open_about(self):
        if self.about_win is not None and self.about_win.winfo_exists():
            self.about_win.lift()
            return
        win = self.about_win = tk.Toplevel(self)
        win.title("About")
        win.resizable(False, False)
        win.transient(self.winfo_toplevel())

        box = ttk.Frame(win, padding=20)
        box.grid(sticky="nsew")
        ttk.Label(box, text="Serato → rekordbox",
                  font=("TkDefaultFont", 18, "bold")).grid(sticky="w")
        for text in (f"Version {s2r.VERSION}", "by Renno",
                     "Crates, hot cues and beatgrids, converted for rekordbox."):
            ttk.Label(box, text=text, foreground="grey").grid(sticky="w", pady=(2, 0))

        links = ttk.Frame(box)
        links.grid(sticky="w", pady=(14, 0))
        for i, (name, url) in enumerate(LINKS):
            link = ttk.Label(links, text=name, foreground="#3b6fd4", cursor="hand2",
                             font=("TkDefaultFont", 12, "underline"))
            link.grid(row=0, column=i, padx=(0, 14))
            link.bind("<Button-1>", lambda _e, u=url: webbrowser.open(u))

        ttk.Button(box, text="Close", command=win.destroy).grid(sticky="e", pady=(18, 0))

    # ------------------------------------------------------------ crate list

    def load(self):
        self.tree.delete(*self.tree.get_children())
        try:
            self.crates = s2r.list_crates(self.folder.get())
        except (FileNotFoundError, OSError) as e:
            self.crates = []
            messagebox.showerror("Can't read that folder", str(e))
        for parts, paths in self.crates:
            # raw crate entries — missing files are reported after the conversion
            self.tree.insert("", "end", values=(CHECKED, " / ".join(parts), len(paths)))
        self.refresh_summary()

    def rows(self):
        return self.tree.get_children()

    def selected(self):
        return [c for row, c in zip(self.rows(), self.crates)
                if self.tree.set(row, "sel") == CHECKED]

    def set_all(self, on):
        for row in self.rows():
            self.tree.set(row, "sel", CHECKED if on else UNCHECKED)
        self.refresh_summary()

    def on_click(self, event):
        row = self.tree.identify_row(event.y)
        if row and self.tree.identify_region(event.x, event.y) == "cell":
            self.tree.set(row, "sel", UNCHECKED if self.tree.set(row, "sel") == CHECKED else CHECKED)
            self.refresh_summary()

    def refresh_summary(self):
        picked = self.selected()
        # "entries", not "tracks": a track in three crates counts three times here.
        entries = sum(len(paths) for _, paths in picked)
        self.summary.config(text=f"{len(picked)} of {len(self.crates)} crates, {entries} entries")
        self.convert_btn.state(["!disabled"] if picked else ["disabled"])

    # -------------------------------------------------------------- converting

    def start_convert(self):
        crates = self.selected()
        out = self.out.get()  # merging plus the .bak copy protect an existing file
        self.convert_btn.state(["disabled"])
        self.status.config(text="Reading tracks…")

        def work():
            # Worker thread: touches no widget, only the queue. Tk is not thread-safe.
            try:
                counts = s2r.convert(crates, out, progress=lambda d, n: self.queue.put(("p", d, n)))
                self.queue.put(("done", counts, out))
            except Exception as e:  # noqa: BLE001 — anything here belongs in the dialog
                self.queue.put(("error", e, None))

        threading.Thread(target=work, daemon=True).start()
        self.after(100, self.drain)

    def drain(self):
        """Only this (main-thread) function updates widgets during a conversion."""
        busy = True
        try:
            while True:
                kind, a, b = self.queue.get_nowait()
                if kind == "p":
                    self.progress.config(maximum=max(b, 1), value=a)
                    self.status.config(text=f"Reading tracks… {a}/{b}")
                else:
                    busy = False
                    self.progress.config(value=0)
                    self.convert_btn.state(["!disabled"])
                    if kind == "error":
                        self.status.config(text="Failed")
                        messagebox.showerror("Conversion failed", str(a))
                    else:
                        verb = "merged into" if a["merged"] else "→"
                        self.status.config(
                            text=f"{a['tracks']} tracks, {a['playlists']} playlists, "
                                 f"{a['missing']} missing {verb} {Path(b).name} "
                                 f"({a['total_tracks']} tracks in total)")
        except queue.Empty:
            pass
        if busy:
            self.after(100, self.drain)


def build_menu(root, app):
    """File → Settings…, Help → About, plus the macOS app-menu items for both."""
    menubar = tk.Menu(root)
    file_menu = tk.Menu(menubar, tearoff=0)
    file_menu.add_command(label="Settings…", accelerator="⌘,", command=app.open_settings)
    menubar.add_cascade(label="File", menu=file_menu)
    help_menu = tk.Menu(menubar, tearoff=0)
    help_menu.add_command(label="About Serato → rekordbox", command=app.open_about)
    menubar.add_cascade(label="Help", menu=help_menu)
    root.config(menu=menubar)

    # On macOS these two names are what the app menu's own Preferences (⌘,) and
    # About items call; elsewhere registering them costs nothing. No Quit item —
    # Tk already puts one there.
    root.createcommand("tk::mac::ShowPreferences", app.open_settings)
    root.createcommand("tkAboutDialog", app.open_about)


def main():
    root = tk.Tk()
    root.title("Serato → rekordbox")
    root.geometry("640x480")
    build_menu(root, App(root))
    root.mainloop()


if __name__ == "__main__":
    main()
