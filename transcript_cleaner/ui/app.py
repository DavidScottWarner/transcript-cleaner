from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from transcript_cleaner.config import AppConfig, custom_terms_path, load_config, save_config
from transcript_cleaner.services.claude_client import select_startup_model
from transcript_cleaner.services.dictionary_store import ensure_dictionary_folder, list_dictionary_stems
from transcript_cleaner.ui.tabs.deidentify_tab import DeidentifyTab
from transcript_cleaner.ui.tabs.round1_tab import Round1Tab


class TranscriptCleanerApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Transcript Cleaner")
        self.minsize(900, 700)
        self.configure(bg="#F0F0F0")

        style = ttk.Style(self)
        try:
            # Prefer native macOS rendering for softer, rounded controls.
            if "aqua" in style.theme_names():
                style.theme_use("aqua")
            elif "clam" in style.theme_names():
                style.theme_use("clam")
        except Exception:
            # keep default theme if custom theme is unavailable
            pass

        style.configure("App.TFrame", background="#F0F0F0")
        style.configure("App.TLabel", background="#F0F0F0", foreground="#222222", font=("Helvetica", 12))
        style.configure(
            "AppHeader.TLabel",
            background="#F0F0F0",
            foreground="#1F1F1F",
            font=("Helvetica", 13, "bold"),
        )
        style.configure(
            "Primary.TButton",
            font=("Helvetica", 12),
            padding=(14, 9),
            background="#E6EBF2",
            foreground="#1F2A37",
            borderwidth=1,
            focusthickness=1,
            focuscolor="#C7D2E0",
            relief="raised",
        )
        style.map(
            "Primary.TButton",
            background=[("active", "#DCE4EF"), ("disabled", "#F2F4F7")],
            foreground=[("disabled", "#7D848E")],
        )
        style.configure(
            "Secondary.TButton",
            font=("Helvetica", 12),
            padding=(13, 9),
            background="#ECEFF3",
            foreground="#1F2A37",
            borderwidth=1,
            relief="raised",
        )
        style.map(
            "Secondary.TButton",
            background=[("active", "#E3E8F0"), ("disabled", "#F3F5F8")],
            foreground=[("disabled", "#7D848E")],
        )
        style.configure(
            "TabButton.TButton",
            font=("Helvetica", 12),
            padding=(12, 8),
            background="#E8E8E8",
            foreground="#2A2A2A",
            borderwidth=1,
            relief="raised",
        )
        style.map(
            "TabButton.TButton",
            background=[("active", "#EEEEEE"), ("disabled", "#F3F5F8")],
            foreground=[("disabled", "#7D848E")],
        )
        style.configure(
            "TabButtonSelected.TButton",
            font=("Helvetica", 12),
            padding=(12, 8),
            background="#F7F7F7",
            foreground="#1F1F1F",
            borderwidth=1,
            relief="solid",
        )
        style.map(
            "TabButtonSelected.TButton",
            background=[("active", "#F7F7F7"), ("disabled", "#F7F7F7")],
        )

        cfg = load_config()
        select_startup_model(cfg.anthropic_api_key)
        self._ensure_dictionaries_folder_config()

        container = ttk.Frame(self, padding=12, style="App.TFrame")
        container.pack(fill="both", expand=True)

        tab_row = ttk.Frame(container, style="App.TFrame")
        tab_row.pack(fill="x", pady=(0, 10))

        body = ttk.Frame(container, style="App.TFrame")
        body.pack(fill="both", expand=True)
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)

        self._tabs: dict[str, ttk.Frame] = {
            "clean": Round1Tab(body),
            "deidentify": DeidentifyTab(body),
        }
        for frame in self._tabs.values():
            frame.grid(row=0, column=0, sticky="nsew")

        self._tab_buttons: dict[str, ttk.Button] = {}
        self._tab_buttons["clean"] = ttk.Button(
            tab_row,
            text="Clean Transcript",
            style="TabButtonSelected.TButton",
            command=lambda: self._show_tab("clean"),
        )
        self._tab_buttons["clean"].pack(side="left", padx=(0, 8))
        self._tab_buttons["deidentify"] = ttk.Button(
            tab_row,
            text="De-identify",
            style="TabButton.TButton",
            command=lambda: self._show_tab("deidentify"),
        )
        self._tab_buttons["deidentify"].pack(side="left")

        self._active_tab = "clean"
        self._show_tab("clean")

    def _show_tab(self, key: str) -> None:
        if key not in self._tabs:
            return
        self._active_tab = key
        self._tabs[key].tkraise()
        for tab_key, btn in self._tab_buttons.items():
            btn.configure(style="TabButtonSelected.TButton" if tab_key == key else "TabButton.TButton")

    def _ensure_dictionaries_folder_config(self) -> None:
        cfg = load_config()
        folder_s = cfg.dictionaries_folder
        if folder_s:
            p = Path(folder_s)
            if self._prepare_dictionary_folder(p):
                self._persist_dictionary_selection(p, cfg)
                return

        messagebox.showinfo(
            "Transcript Cleaner",
            "Choose where to store dictionary files.\n\n"
            "You can pick any folder (for example OneDrive or a project folder). "
            "If that folder or Default.json is missing, an empty dictionary is created.",
            parent=self,
        )
        while True:
            chosen = filedialog.askdirectory(title="Choose folder for dictionary files", parent=self)
            if not chosen:
                if messagebox.askretrycancel(
                    "Dictionary folder required",
                    "A folder is required to store dictionaries. Try again?",
                    parent=self,
                ):
                    continue
                raise SystemExit(0) from None
            path = Path(chosen).resolve()
            if not self._prepare_dictionary_folder(path):
                continue
            break

        self._persist_dictionary_selection(path, replace(cfg, dictionaries_folder=str(path)))

    def _prepare_dictionary_folder(self, folder: Path) -> bool:
        """Create the folder and an empty Default.json when either is missing."""
        try:
            ensure_dictionary_folder(folder, legacy_file=custom_terms_path())
        except OSError as e:
            messagebox.showerror(
                "Could not create dictionary folder",
                "The dictionary folder or Default.json could not be created.\n\n" + str(e),
                parent=self,
            )
            return False
        return True

    def _persist_dictionary_selection(self, folder: Path, cfg: AppConfig) -> None:
        stems = list_dictionary_stems(folder)
        resolved = str(folder.resolve())
        cur = cfg.current_dictionary
        if not cur or cur not in stems:
            cur = "Default" if "Default" in stems else (stems[0] if stems else "Default")
        stored = load_config()
        if stored.dictionaries_folder == resolved and stored.current_dictionary == cur:
            return
        save_config(replace(cfg, dictionaries_folder=resolved, current_dictionary=cur))
