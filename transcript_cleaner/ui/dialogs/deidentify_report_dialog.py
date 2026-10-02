from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from transcript_cleaner.services.file_save import save_text

_VALID_REPORT_SUFFIXES = frozenset({".txt", ".docx", ".pdf"})


def _resolve_deidentify_report_save_path(path_str: str, preferred_suffix: str) -> str:
    """If the path already ends with .txt / .docx / .pdf, use it; else append preferred (e.g. names with (5.9.26))."""
    p = Path(path_str)
    if p.suffix.lower() in _VALID_REPORT_SUFFIXES:
        return str(p)
    suf = preferred_suffix if preferred_suffix.startswith(".") else f".{preferred_suffix}"
    if suf not in _VALID_REPORT_SUFFIXES:
        suf = ".txt"
    return str(p.parent / f"{p.name}{suf}")


class DeidentifyReportDialog(tk.Toplevel):
    def __init__(self, master: tk.Misc, report_text: str) -> None:
        super().__init__(master)
        self.title("De-identification Report")
        self.geometry("900x680")
        self.minsize(760, 540)
        self.transient(master.winfo_toplevel())
        self.grab_set()
        self._report_text = report_text

        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        ttk.Label(
            self,
            text="Detailed report of de-identification decisions",
            style="AppHeader.TLabel",
        ).grid(row=0, column=0, sticky="w", padx=12, pady=(12, 8))

        body = ttk.Frame(self, style="App.TFrame")
        body.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 8))
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        self._text = tk.Text(
            body,
            wrap="word",
            bg="#FFFFFF",
            fg="#1F1F1F",
            font=("Helvetica", 12),
            relief="solid",
            borderwidth=1,
            highlightthickness=1,
            highlightbackground="#C8C8C8",
            highlightcolor="#A8A8A8",
            padx=10,
            pady=10,
        )
        self._text.grid(row=0, column=0, sticky="nsew")
        self._text.insert("1.0", report_text)
        self._text.configure(state="disabled")

        scroll = ttk.Scrollbar(body, orient="vertical", command=self._text.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self._text.configure(yscrollcommand=scroll.set)

        buttons = ttk.Frame(self, style="App.TFrame")
        buttons.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 12))
        buttons.columnconfigure(0, weight=1)

        fmt_row = ttk.Frame(buttons, style="App.TFrame")
        fmt_row.grid(row=0, column=0, sticky="w")
        ttk.Label(fmt_row, text="Save as format:").pack(side="left")
        self._save_format = tk.StringVar(value=".txt")
        ttk.Combobox(
            fmt_row,
            textvariable=self._save_format,
            state="readonly",
            width=12,
            values=(".txt", ".docx", ".pdf"),
        ).pack(side="left", padx=(8, 0))

        ttk.Button(buttons, text="Save Report", style="Secondary.TButton", command=self._save_report).grid(
            row=0, column=1, sticky="e"
        )
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _save_report(self) -> None:
        chosen_ext = self._save_format.get()
        if chosen_ext not in _VALID_REPORT_SUFFIXES:
            chosen_ext = ".txt"
        type_labels = {
            ".txt": ("Text", "*.txt"),
            ".docx": ("Word", "*.docx"),
            ".pdf": ("PDF", "*.pdf"),
        }
        label, pattern = type_labels[chosen_ext]
        out_path = filedialog.asksaveasfilename(
            title="Save de-identification report",
            defaultextension=chosen_ext,
            filetypes=[(label, pattern), ("All files", "*.*")],
        )
        if not out_path:
            return
        out_path = _resolve_deidentify_report_save_path(out_path, chosen_ext)
        try:
            save_text(out_path, self._report_text)
        except Exception as e:
            messagebox.showerror("Failed to save report", str(e), parent=self)
            return
        messagebox.showinfo("Saved", "De-identification report saved successfully.", parent=self)

    def _close(self) -> None:
        self.grab_release()
        self.destroy()
