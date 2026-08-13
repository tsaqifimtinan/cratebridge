#!/usr/bin/env python3
"""Tkinter front end for serato2rekordbox — pick crates, click Convert.

All conversion logic lives in serato2rekordbox.py; this file only draws widgets.

    python3 app.py
"""

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import serato2rekordbox as s2r

CHECKED, UNCHECKED = "☑", "☐"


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

        self.folder = tk.StringVar(value=str(Path.home() / "Music/_Serato_"))
        bar = ttk.Frame(self)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        bar.columnconfigure(1, weight=1)
        ttk.Label(bar, text="Serato folder").grid(row=0, column=0, padx=(0, 8))
        ttk.Entry(bar, textvariable=self.folder, state="readonly").grid(row=0, column=1, sticky="ew")
        ttk.Button(bar, text="Choose…", command=self.choose_folder).grid(row=0, column=2, padx=(8, 0))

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
        self.convert_btn = ttk.Button(foot, text="Convert…", command=self.start_convert)
        self.convert_btn.grid(row=0, column=1)

        self.load()

    # ------------------------------------------------------------ crate list

    def choose_folder(self):
        d = filedialog.askdirectory(initialdir=self.folder.get(), title="Choose your _Serato_ folder")
        if d:
            self.folder.set(d)
            self.load()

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
        out = filedialog.asksaveasfilename(defaultextension=".xml", initialfile="rekordbox.xml",
                                           filetypes=[("XML", "*.xml")], title="Save rekordbox XML")
        if not out:
            return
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


def main():
    root = tk.Tk()
    root.title("Serato → rekordbox")
    root.geometry("640x480")
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
