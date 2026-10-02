from __future__ import annotations

import threading
import time
import tkinter as tk
from dataclasses import dataclass, replace
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from transcript_cleaner.config import (
    CLEANING_LEVELS,
    DEFAULT_CLEANING_LEVEL,
    DEFAULT_TRANSCRIPTION_SOURCE,
    TRANSCRIPTION_SOURCES,
    load_config,
    save_config,
)
from transcript_cleaner.services.claude_client import ClaudeClient, UsageReport, get_selected_model
from transcript_cleaner.services.custom_terms import CustomTerms, load_custom_terms, save_custom_terms
from transcript_cleaner.services.dictionary_learn import infer_term_updates
from transcript_cleaner.services.dictionary_store import (
    copy_all_dictionaries,
    dictionary_path,
    ensure_dictionary_folder,
    list_dictionary_stems,
    validate_dictionary_stem,
)
from transcript_cleaner.services.file_extract import extract_text
from transcript_cleaner.services.file_save import save_text
from transcript_cleaner.services.round1_cleaning import build_round1_prompt
from transcript_cleaner.services.vtt_zoom_merge import (
    should_use_zoom_vtt_premerge,
    zoom_vtt_to_merged_plaintext,
)
from transcript_cleaner.services.changes_report import build_changes_report
from transcript_cleaner.services.review_edits import build_filler_review_changes
from transcript_cleaner.services.time_estimator import (
    TimingSample,
    TimeEstimate,
    append_timing_sample,
    estimate_duration,
    load_timing_samples,
)
from transcript_cleaner.ui.dialogs.approve_inferred_terms_dialog import ApproveInferredTermsDialog
from transcript_cleaner.ui.dialogs.custom_dict_dialog import CustomDictionaryDialog
from transcript_cleaner.ui.dialogs.changes_report_dialog import ChangesReportDialog
from transcript_cleaner.ui.dialogs.review_edits_dialog import ReviewEditsDialog


@dataclass
class Round1State:
    loaded_path: str | None = None
    loaded_text: str | None = None
    cleaned_text: str | None = None
    last_usage: UsageReport | None = None


class _CleaningCancelled(Exception):
    pass


@dataclass(frozen=True)
class OtherSourceContext:
    interviewer_name: str
    participant_name: str
    interview_context: str


class Round1Tab(ttk.Frame):
    SINGLE_PASS_CHAR_LIMIT = 48_000
    CHUNK_TARGET_CHARS = 20_000

    def _round1_effective_raw_text(self, transcription_source: str) -> str:
        base = self._state.loaded_text or ""
        path = self._state.loaded_path
        if should_use_zoom_vtt_premerge(path, transcription_source):
            return zoom_vtt_to_merged_plaintext(path)
        return base

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, style="App.TFrame", padding=6)
        self._state = Round1State()
        self._cfg = load_config()
        self._terms = load_custom_terms(self._current_dictionary_path())
        self._cleaning_animation_job: str | None = None
        self._cleaning_started_at: float | None = None
        self._cleaning_in_progress = False
        self._clean_cancel_event: threading.Event | None = None
        self._active_run_id = 0
        self._active_client: ClaudeClient | None = None
        self._time_estimate: TimeEstimate | None = None
        self._timing_samples = load_timing_samples()

        self.columnconfigure(0, weight=1)
        self.rowconfigure(5, weight=1)
        self.rowconfigure(9, weight=2)

        top = ttk.Frame(self, style="App.TFrame")
        top.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 8))
        top.columnconfigure(1, weight=1)

        self._browse_btn = ttk.Button(top, text="Browse file…", style="Primary.TButton", command=self._browse)
        self._browse_btn.grid(row=0, column=0, padx=(0, 10))

        self._file_label = ttk.Label(top, text="No file selected", style="App.TLabel")
        self._file_label.grid(row=0, column=1, sticky="w")

        dict_switch = ttk.Frame(self, style="App.TFrame")
        dict_switch.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 6))
        dict_switch.columnconfigure(1, weight=1)

        ttk.Label(dict_switch, text="Dictionary:", style="App.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self._dict_combo = ttk.Combobox(dict_switch, state="readonly", width=28, font=("Helvetica", 12))
        self._dict_combo.grid(row=0, column=1, sticky="ew")
        self._dict_combo.bind("<<ComboboxSelected>>", self._on_dictionary_combo_selected)

        btnf = ttk.Frame(dict_switch, style="App.TFrame")
        btnf.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        ttk.Button(btnf, text="New Dictionary", style="Secondary.TButton", command=self._new_dictionary).grid(
            row=0, column=0, padx=(0, 6)
        )
        ttk.Button(btnf, text="Rename Dictionary", style="Secondary.TButton", command=self._rename_dictionary).grid(
            row=0, column=1, padx=(0, 6)
        )
        ttk.Button(btnf, text="Delete Dictionary", style="Secondary.TButton", command=self._delete_dictionary).grid(
            row=0, column=2, padx=(0, 6)
        )
        ttk.Button(
            btnf,
            text="Change Dictionary Location…",
            style="Secondary.TButton",
            command=self._change_dictionary_location,
        ).grid(row=0, column=3, sticky="w")

        self._refresh_dictionary_combo_values()

        ttk.Label(self, text="Preview (first 1000 characters)", style="AppHeader.TLabel").grid(
            row=2, column=0, sticky="w", padx=12, pady=(6, 4)
        )
        self._preview = tk.Text(
            self,
            height=6,
            wrap="word",
            bg="#FFFFFF",
            fg="#1F1F1F",
            font=("Helvetica", 12),
            relief="solid",
            borderwidth=1,
            highlightthickness=1,
            highlightbackground="#C8C8C8",
            highlightcolor="#A8A8A8",
            padx=8,
            pady=8,
        )
        self._preview.grid(row=3, column=0, sticky="nsew", padx=12)
        self._preview.configure(state="disabled")

        dict_row = ttk.Frame(self, style="App.TFrame")
        dict_row.grid(row=4, column=0, sticky="ew", padx=12, pady=(10, 6))
        dict_row.columnconfigure(0, weight=1)

        ttk.Label(dict_row, text="Custom dictionary", style="AppHeader.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Button(dict_row, text="Manage Custom Dictionary", style="Secondary.TButton", command=self._open_dict).grid(
            row=0, column=1, sticky="e"
        )

        self._dict_display = tk.Text(
            self,
            height=5,
            wrap="word",
            bg="#FFFFFF",
            fg="#1F1F1F",
            font=("Helvetica", 12),
            relief="solid",
            borderwidth=1,
            highlightthickness=1,
            highlightbackground="#C8C8C8",
            highlightcolor="#A8A8A8",
            padx=8,
            pady=8,
        )
        self._dict_display.grid(row=5, column=0, sticky="nw", padx=12, pady=(0, 10))
        self._dict_display.configure(state="disabled")
        self._refresh_dict_display()

        actions = ttk.Frame(self, style="App.TFrame")
        actions.grid(row=6, column=0, sticky="ew", padx=12, pady=(0, 8))
        actions.columnconfigure(4, weight=1)

        self._clean_btn = ttk.Button(
            actions, text="Clean Transcript", style="Primary.TButton", command=self._clean_clicked
        )
        self._clean_btn.grid(row=0, column=0, sticky="w")
        self._clean_btn.configure(state="disabled")

        self._cleaning_level_combo = ttk.Combobox(
            actions,
            state="readonly",
            width=14,
            font=("Helvetica", 12),
            values=CLEANING_LEVELS,
        )
        self._cleaning_level_combo.grid(row=0, column=1, sticky="w", padx=(8, 0))
        initial_cleaning_level = (
            self._cfg.cleaning_level if self._cfg.cleaning_level in CLEANING_LEVELS else DEFAULT_CLEANING_LEVEL
        )
        self._cleaning_level_combo.set(initial_cleaning_level)
        self._cleaning_level_combo.bind("<<ComboboxSelected>>", self._on_cleaning_level_selected)

        self._transcription_source_combo = ttk.Combobox(
            actions,
            state="readonly",
            width=10,
            font=("Helvetica", 12),
            values=TRANSCRIPTION_SOURCES,
        )
        self._transcription_source_combo.grid(row=0, column=2, sticky="w", padx=(8, 0))
        initial_source = (
            self._cfg.transcription_source
            if self._cfg.transcription_source in TRANSCRIPTION_SOURCES
            else DEFAULT_TRANSCRIPTION_SOURCE
        )
        self._transcription_source_combo.set(initial_source)
        self._transcription_source_combo.bind("<<ComboboxSelected>>", self._on_transcription_source_selected)

        self._stop_btn = ttk.Button(actions, text="Stop", style="Secondary.TButton", command=self._stop_cleaning_clicked)
        self._stop_btn.grid(row=0, column=3, sticky="w", padx=(8, 0))
        self._stop_btn.configure(state="disabled")

        self._status = ttk.Label(actions, text="", style="AppHeader.TLabel")
        self._status.grid(row=0, column=4, sticky="e")
        self._status_icon = ttk.Label(actions, text="○", style="AppHeader.TLabel")
        self._status_icon.grid(row=0, column=5, sticky="e", padx=(8, 0))
        self._selected_model_label = ttk.Label(
            actions, text=f"Using model: {get_selected_model()}", style="App.TLabel"
        )
        self._selected_model_label.grid(row=1, column=0, columnspan=4, sticky="w", pady=(6, 0))

        self._timing_status = ttk.Label(self, text="", style="App.TLabel")
        self._timing_status.grid(row=7, column=0, sticky="w", padx=12, pady=(0, 4))

        ttk.Label(self, text="Cleaned output", style="AppHeader.TLabel").grid(
            row=8, column=0, sticky="w", padx=12, pady=(0, 4)
        )
        self._results = tk.Text(
            self,
            height=14,
            wrap="word",
            bg="#FFFFFF",
            fg="#1F1F1F",
            font=("Helvetica", 12),
            relief="solid",
            borderwidth=1,
            highlightthickness=1,
            highlightbackground="#C8C8C8",
            highlightcolor="#A8A8A8",
            padx=8,
            pady=8,
        )
        self._results.grid(row=9, column=0, sticky="nsew", padx=12)

        bottom = ttk.Frame(self, style="App.TFrame")
        bottom.grid(row=10, column=0, sticky="ew", padx=12, pady=(8, 12))
        bottom.columnconfigure(0, weight=1)

        self._review_btn = ttk.Button(
            bottom, text="Review Edits", style="Secondary.TButton", command=self._review_edits_clicked
        )
        self._review_btn.grid(row=0, column=1, sticky="e", padx=(0, 8))
        self._review_btn.configure(state="disabled")

        self._report_btn = ttk.Button(
            bottom, text="Show Changes Report", style="Secondary.TButton", command=self._show_changes_report
        )
        self._report_btn.grid(row=0, column=2, sticky="e", padx=(0, 8))
        self._report_btn.configure(state="disabled")

        self._save_btn = ttk.Button(
            bottom, text="Save Cleaned Transcript", style="Secondary.TButton", command=self._save_clicked
        )
        self._save_btn.grid(row=0, column=3, sticky="e")
        self._save_btn.configure(state="disabled")

    def _dictionaries_folder(self) -> Path:
        p = self._cfg.dictionaries_folder
        if not p:
            raise RuntimeError("dictionaries_folder is not configured")
        folder = Path(p)
        try:
            ensure_dictionary_folder(folder)
        except OSError:
            # Keep going with an empty in-memory dictionary if the folder cannot be created.
            pass
        return folder.resolve()

    def _current_dictionary_path(self) -> Path:
        name = self._cfg.current_dictionary or "Default"
        return dictionary_path(self._dictionaries_folder(), name)

    def _refresh_dictionary_combo_values(self) -> None:
        self._dict_combo.unbind("<<ComboboxSelected>>")
        try:
            stems = list_dictionary_stems(self._dictionaries_folder())
            self._dict_combo["values"] = stems
            cur = self._cfg.current_dictionary
            if cur and cur in stems:
                self._dict_combo.set(cur)
            elif stems:
                self._dict_combo.set(stems[0])
            else:
                self._dict_combo.set("")
        finally:
            self._dict_combo.bind("<<ComboboxSelected>>", self._on_dictionary_combo_selected)

    def _on_dictionary_combo_selected(self, _event: tk.Event | None = None) -> None:
        name = (self._dict_combo.get() or "").strip()
        if not name:
            return
        if name == self._cfg.current_dictionary:
            return
        self._cfg = replace(self._cfg, current_dictionary=name)
        try:
            save_config(self._cfg)
        except OSError as e:
            messagebox.showerror("Could not save config", str(e), parent=self.winfo_toplevel())
            return
        self._terms = load_custom_terms(self._current_dictionary_path())
        self._refresh_dict_display()

    def _current_cleaning_level(self) -> str:
        selected = (self._cleaning_level_combo.get() or "").strip()
        return selected if selected in CLEANING_LEVELS else DEFAULT_CLEANING_LEVEL

    def _set_cleaning_level_combo_state(self, enabled: bool) -> None:
        self._cleaning_level_combo.configure(state="readonly" if enabled else "disabled")

    def _current_transcription_source(self) -> str:
        selected = (self._transcription_source_combo.get() or "").strip()
        return selected if selected in TRANSCRIPTION_SOURCES else DEFAULT_TRANSCRIPTION_SOURCE

    def _set_transcription_source_combo_state(self, enabled: bool) -> None:
        self._transcription_source_combo.configure(state="readonly" if enabled else "disabled")

    def _set_selected_model_label(self, model_name: str) -> None:
        self._selected_model_label.configure(text=f"Using model: {model_name}")

    def _on_cleaning_level_selected(self, _event: tk.Event | None = None) -> None:
        selected = self._current_cleaning_level()
        prior = self._cfg.cleaning_level if self._cfg.cleaning_level in CLEANING_LEVELS else DEFAULT_CLEANING_LEVEL
        if selected == prior:
            return
        self._cfg = replace(self._cfg, cleaning_level=selected)
        try:
            save_config(self._cfg)
        except OSError as e:
            self._cfg = replace(self._cfg, cleaning_level=prior)
            self._cleaning_level_combo.set(prior)
            messagebox.showerror("Could not save config", str(e), parent=self.winfo_toplevel())
            return

    def _on_transcription_source_selected(self, _event: tk.Event | None = None) -> None:
        selected = self._current_transcription_source()
        prior = (
            self._cfg.transcription_source
            if self._cfg.transcription_source in TRANSCRIPTION_SOURCES
            else DEFAULT_TRANSCRIPTION_SOURCE
        )
        if selected == prior:
            return
        self._cfg = replace(self._cfg, transcription_source=selected)
        try:
            save_config(self._cfg)
        except OSError as e:
            self._cfg = replace(self._cfg, transcription_source=prior)
            self._transcription_source_combo.set(prior)
            messagebox.showerror("Could not save config", str(e), parent=self.winfo_toplevel())
            return

    def _prompt_other_source_context(self) -> OtherSourceContext | None:
        top = tk.Toplevel(self.winfo_toplevel())
        top.title("Other transcription source")
        top.transient(self.winfo_toplevel())
        top.grab_set()
        top.resizable(False, False)

        frame = ttk.Frame(top, padding=12)
        frame.grid(row=0, column=0, sticky="nsew")
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text="Your name as it appears in the transcript:", style="App.TLabel").grid(
            row=0, column=0, sticky="w", pady=(0, 6)
        )
        interviewer_var = tk.StringVar(value=self._cfg.other_interviewer_name or "")
        interviewer_entry = ttk.Entry(frame, textvariable=interviewer_var, width=48)
        interviewer_entry.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 10))

        ttk.Label(frame, text="Other speaker's name or pseudonym:", style="App.TLabel").grid(
            row=2, column=0, sticky="w", pady=(0, 6)
        )
        participant_var = tk.StringVar(value=self._cfg.other_participant_name or "")
        participant_entry = ttk.Entry(frame, textvariable=participant_var, width=48)
        participant_entry.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 10))

        ttk.Label(frame, text="Briefly describe the context of this interview (optional):", style="App.TLabel").grid(
            row=4, column=0, sticky="w", pady=(0, 6)
        )
        context_var = tk.StringVar(value=self._cfg.other_interview_context or "")
        context_entry = ttk.Entry(frame, textvariable=context_var, width=48)
        context_entry.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(0, 12))

        result: OtherSourceContext | None = None

        def cancel() -> None:
            top.destroy()

        def submit() -> None:
            nonlocal result
            interviewer_name = interviewer_var.get().strip()
            participant_name = participant_var.get().strip()
            interview_context = context_var.get().strip()
            if not interviewer_name:
                messagebox.showerror("Missing name", "Please enter your name as it appears in the transcript.", parent=top)
                interviewer_entry.focus_set()
                return
            if not participant_name:
                messagebox.showerror("Missing name", "Please enter the other speaker's name or pseudonym.", parent=top)
                participant_entry.focus_set()
                return
            result = OtherSourceContext(
                interviewer_name=interviewer_name,
                participant_name=participant_name,
                interview_context=interview_context,
            )
            top.destroy()

        buttons = ttk.Frame(frame, style="App.TFrame")
        buttons.grid(row=6, column=0, columnspan=2, sticky="e")
        ttk.Button(buttons, text="Cancel", style="Secondary.TButton", command=cancel).grid(row=0, column=0, padx=(0, 8))
        ttk.Button(buttons, text="Continue", style="Primary.TButton", command=submit).grid(row=0, column=1)

        top.protocol("WM_DELETE_WINDOW", cancel)
        interviewer_entry.focus_set()
        self.wait_window(top)
        return result

    def _new_dictionary(self) -> None:
        name = simpledialog.askstring("New dictionary", "Dictionary name:", parent=self.winfo_toplevel())
        if name is None:
            return
        name = name.strip()
        if name.lower().endswith(".json"):
            name = name[:-5].strip()
        err = validate_dictionary_stem(name)
        if err:
            messagebox.showerror("Invalid name", err, parent=self.winfo_toplevel())
            return
        folder = self._dictionaries_folder()
        dest = dictionary_path(folder, name)
        if dest.exists():
            messagebox.showerror("Already exists", f"A dictionary named “{name}” already exists.", parent=self)
            return
        try:
            dest.write_text("{}", encoding="utf-8")
        except OSError as e:
            messagebox.showerror("Could not create dictionary", str(e), parent=self)
            return
        self._cfg = replace(self._cfg, current_dictionary=name)
        try:
            save_config(self._cfg)
        except OSError as e:
            messagebox.showerror("Could not save config", str(e), parent=self)
            return
        self._refresh_dictionary_combo_values()
        self._terms = load_custom_terms(dest)
        self._refresh_dict_display()

    def _rename_dictionary(self) -> None:
        cur = self._cfg.current_dictionary
        if not cur:
            messagebox.showinfo("Rename", "No dictionary is selected.", parent=self)
            return
        new_name = simpledialog.askstring(
            "Rename dictionary",
            f'New name for “{cur}”:',
            initialvalue=cur,
            parent=self.winfo_toplevel(),
        )
        if new_name is None:
            return
        new_name = new_name.strip()
        if new_name.lower().endswith(".json"):
            new_name = new_name[:-5].strip()
        err = validate_dictionary_stem(new_name)
        if err:
            messagebox.showerror("Invalid name", err, parent=self)
            return
        if new_name == cur:
            return
        folder = self._dictionaries_folder()
        src = dictionary_path(folder, cur)
        dst = dictionary_path(folder, new_name)
        if dst.exists():
            messagebox.showerror("Already exists", f"A dictionary named “{new_name}” already exists.", parent=self)
            return
        try:
            src.rename(dst)
        except OSError as e:
            messagebox.showerror("Rename failed", str(e), parent=self)
            return
        self._cfg = replace(self._cfg, current_dictionary=new_name)
        try:
            save_config(self._cfg)
        except OSError as e:
            messagebox.showerror("Could not save config", str(e), parent=self)
            return
        self._refresh_dictionary_combo_values()
        self._terms = load_custom_terms(dst)
        self._refresh_dict_display()

    def _delete_dictionary(self) -> None:
        folder = self._dictionaries_folder()
        stems = list_dictionary_stems(folder)
        if len(stems) <= 1:
            messagebox.showinfo(
                "Cannot delete",
                "You must keep at least one dictionary file.",
                parent=self.winfo_toplevel(),
            )
            return
        cur = self._cfg.current_dictionary
        if not cur or cur not in stems:
            return
        if not messagebox.askyesno(
            "Delete dictionary",
            f'Delete dictionary “{cur}”?\nThis removes the file permanently.',
            parent=self.winfo_toplevel(),
        ):
            return
        path = dictionary_path(folder, cur)
        try:
            path.unlink()
        except OSError as e:
            messagebox.showerror("Delete failed", str(e), parent=self)
            return
        stems = list_dictionary_stems(folder)
        nxt = stems[0] if stems else "Default"
        self._cfg = replace(self._cfg, current_dictionary=nxt)
        try:
            save_config(self._cfg)
        except OSError as e:
            messagebox.showerror("Could not save config", str(e), parent=self)
            return
        self._refresh_dictionary_combo_values()
        self._terms = load_custom_terms(self._current_dictionary_path())
        self._refresh_dict_display()

    def _change_dictionary_location(self) -> None:
        chosen = filedialog.askdirectory(title="Choose new folder for dictionaries", parent=self.winfo_toplevel())
        if not chosen:
            return
        new_folder = Path(chosen).resolve()
        if new_folder.resolve() == self._dictionaries_folder().resolve():
            messagebox.showinfo("Same folder", "That folder is already in use.", parent=self.winfo_toplevel())
            return
        try:
            new_folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            messagebox.showerror("Could not use folder", str(e), parent=self)
            return
        old_folder = self._dictionaries_folder()
        move = messagebox.askyesno(
            "Move dictionaries?",
            "Move existing dictionary (.json) files to the new location?",
            parent=self.winfo_toplevel(),
        )
        try:
            if move:
                copy_all_dictionaries(old_folder, new_folder)
            ensure_dictionary_folder(new_folder)
        except OSError as e:
            messagebox.showerror("Could not update folder", str(e), parent=self)
            return
        stems = list_dictionary_stems(new_folder)
        if not stems:
            messagebox.showerror("No dictionaries", "The new folder has no dictionary files.", parent=self)
            return
        cur = self._cfg.current_dictionary
        next_cur = cur if cur and cur in stems else stems[0]
        self._cfg = replace(
            self._cfg,
            dictionaries_folder=str(new_folder),
            current_dictionary=next_cur,
        )
        try:
            save_config(self._cfg)
        except OSError as e:
            messagebox.showerror("Could not save config", str(e), parent=self)
            return
        self._refresh_dictionary_combo_values()
        self._terms = load_custom_terms(self._current_dictionary_path())
        self._refresh_dict_display()

    def _set_status(self, text: str) -> None:
        self._status.configure(text=text)

    @staticmethod
    def _format_duration(seconds: int | float) -> str:
        s = max(0, int(round(seconds)))
        minutes, rem = divmod(s, 60)
        hours, minutes = divmod(minutes, 60)
        if hours > 0:
            return f"{hours}h {minutes}m {rem}s"
        if minutes > 0:
            return f"{minutes}m {rem}s"
        return f"{rem}s"

    def _set_status_icon(self, state: str) -> None:
        if state == "working":
            self._status_icon.configure(text="◔")
        elif state == "success":
            self._status_icon.configure(text="●")
        elif state == "error":
            self._status_icon.configure(text="◉")
        else:
            self._status_icon.configure(text="○")

    def _refresh_dict_display(self) -> None:
        mapping = self._terms.normalized().mapping
        self._dict_display.configure(state="normal")
        self._dict_display.delete("1.0", tk.END)
        if not mapping:
            self._dict_display.insert(tk.END, "(none)")
            self._dict_display.configure(state="disabled")
            return
        lines = [f"{k} → {v}" for k, v in sorted(mapping.items(), key=lambda kv: kv[0].lower())]
        self._dict_display.insert(tk.END, "\n".join(lines))
        self._dict_display.configure(state="disabled")

    def _set_preview(self, text: str) -> None:
        self._preview.configure(state="normal")
        self._preview.delete("1.0", tk.END)
        self._preview.insert(tk.END, text)
        self._preview.configure(state="disabled")

    def _browse(self) -> None:
        path = filedialog.askopenfilename(
            title="Select transcript",
            filetypes=[
                ("Transcripts", "*.vtt *.txt *.docx *.pdf"),
                ("VTT", "*.vtt"),
                ("Text", "*.txt"),
                ("Word", "*.docx"),
                ("PDF", "*.pdf"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return

        try:
            text = extract_text(path)
        except Exception as e:
            messagebox.showerror("Failed to read file", str(e))
            return

        self._state.loaded_path = path
        self._state.loaded_text = text
        self._state.cleaned_text = None
        self._state.last_usage = None

        self._file_label.configure(text=path)
        self._set_preview((text or "")[:1000])
        self._results.delete("1.0", tk.END)
        self._set_status("")
        self._set_status_icon("idle")
        self._timing_status.configure(text="")
        self._clean_btn.configure(state="normal")
        self._stop_btn.configure(state="disabled")
        self._save_btn.configure(state="disabled")
        self._report_btn.configure(state="disabled")
        self._review_btn.configure(state="disabled")

    def _open_dict(self) -> None:
        def on_save(terms: CustomTerms) -> None:
            try:
                save_custom_terms(terms, self._current_dictionary_path())
            except Exception as e:
                messagebox.showerror("Failed to save dictionary", str(e))
                return
            self._terms = terms
            self._refresh_dict_display()

        CustomDictionaryDialog(self, initial_terms=self._terms, on_save=on_save)

    def _ensure_api_key(self) -> str | None:
        cfg = self._cfg
        if cfg.anthropic_api_key and cfg.anthropic_api_key.strip():
            return cfg.anthropic_api_key.strip()

        key = simpledialog.askstring(
            "Anthropic API key",
            "Enter your Anthropic API key:",
            show="*",
            parent=self.winfo_toplevel(),
        )
        if not key:
            return None
        key = key.strip()
        self._cfg = replace(self._cfg, anthropic_api_key=key)
        try:
            save_config(self._cfg)
        except Exception as e:
            messagebox.showerror("Failed to save config", str(e))
        return key

    def _clean_clicked(self) -> None:
        if self._cleaning_in_progress:
            return
        if not self._state.loaded_text:
            messagebox.showinfo("No file", "Please browse and select a transcript file first.")
            return

        api_key = self._ensure_api_key()
        if not api_key:
            return

        transcription_source = self._current_transcription_source()
        other_context: OtherSourceContext | None = None
        if transcription_source == "Other":
            other_context = self._prompt_other_source_context()
            if other_context is None:
                return
            self._cfg = replace(
                self._cfg,
                other_interviewer_name=other_context.interviewer_name,
                other_participant_name=other_context.participant_name,
                other_interview_context=other_context.interview_context,
            )
            try:
                save_config(self._cfg)
            except OSError as e:
                messagebox.showerror("Could not save config", str(e), parent=self.winfo_toplevel())
                return

        self._browse_btn.configure(state="disabled")
        self._clean_btn.configure(state="disabled")
        self._set_cleaning_level_combo_state(enabled=False)
        self._set_transcription_source_combo_state(enabled=False)
        self._stop_btn.configure(state="normal")
        self._save_btn.configure(state="disabled")
        self._report_btn.configure(state="disabled")
        self._review_btn.configure(state="disabled")
        self._cleaning_in_progress = True
        self._active_run_id += 1
        run_id = self._active_run_id
        cancel_event = threading.Event()
        self._clean_cancel_event = cancel_event
        cleaning_level = self._current_cleaning_level()
        self._set_selected_model_label(get_selected_model())
        effective_raw = self._round1_effective_raw_text(transcription_source)
        prompt = build_round1_prompt(
            effective_raw,
            self._terms,
            cleaning_level=cleaning_level,
            transcription_source=transcription_source,
            interviewer_name=other_context.interviewer_name if other_context else "",
            participant_name=other_context.participant_name if other_context else "",
            interview_context=other_context.interview_context if other_context else "",
        )
        self._time_estimate = estimate_duration(
            input_char_count=len(effective_raw),
            prompt_char_count=len(prompt.system) + len(prompt.user),
            samples=self._timing_samples,
        )
        self._start_cleaning_feedback()

        def worker() -> None:
            client: ClaudeClient | None = None
            try:
                client = ClaudeClient(api_key=api_key)
                self._active_client = client
                raw_text = effective_raw or ""
                if cancel_event.is_set():
                    raise _CleaningCancelled()
                if len(raw_text) < self.SINGLE_PASS_CHAR_LIMIT:
                    cleaned, usage = client.clean_round1(system=prompt.system, user=prompt.user)
                else:
                    cleaned, usage = self._clean_with_chunk_fallback(
                        client=client,
                        raw_text=raw_text,
                        cancel_event=cancel_event,
                        cleaning_level=cleaning_level,
                        transcription_source=transcription_source,
                        other_context=other_context,
                    )
                if cancel_event.is_set():
                    raise _CleaningCancelled()
                self.after(0, lambda c=cleaned, u=usage, rid=run_id: self._on_clean_success(c, u, rid))
            except _CleaningCancelled:
                self.after(0, lambda rid=run_id: self._on_clean_cancelled(rid))
            except Exception as e:
                if cancel_event.is_set():
                    self.after(0, lambda rid=run_id: self._on_clean_cancelled(rid))
                else:
                    self.after(0, lambda err=e, rid=run_id: self._on_clean_error(err, rid))
            finally:
                if self._active_client is client:
                    self._active_client = None

        threading.Thread(target=worker, daemon=True).start()

    def _start_cleaning_feedback(self) -> None:
        self._cleaning_started_at = time.monotonic()
        self._set_status_icon("working")
        self._set_status("Cleaning.")
        if self._time_estimate is not None:
            self._timing_status.configure(
                text=(
                    f"Estimated total time: {self._format_duration(self._time_estimate.low_seconds)}-"
                    f"{self._format_duration(self._time_estimate.high_seconds)} "
                    f"({self._time_estimate.source})"
                )
            )
        else:
            self._timing_status.configure(text="Estimating total time...")
        self._schedule_cleaning_feedback(0)

    def _schedule_cleaning_feedback(self, tick: int) -> None:
        if self._cleaning_started_at is None:
            return
        elapsed = int(time.monotonic() - self._cleaning_started_at)
        dot_cycle = [".", "..", "..."]
        if tick < 2:
            phase = "Sending to API"
        else:
            phase = "Cleaning transcript"
        self._set_status(f"{phase}{dot_cycle[tick % len(dot_cycle)]}")
        if self._time_estimate is not None:
            remaining_low = max(0, self._time_estimate.low_seconds - elapsed)
            remaining_high = max(0, self._time_estimate.high_seconds - elapsed)
            self._timing_status.configure(
                text=(
                    f"Elapsed: {self._format_duration(elapsed)} | "
                    f"Likely remaining: {self._format_duration(remaining_low)}-"
                    f"{self._format_duration(remaining_high)} "
                    f"(estimate)"
                )
            )
        else:
            self._timing_status.configure(
                text=f"Processing... ({self._format_duration(elapsed)} elapsed)"
            )
        self._cleaning_animation_job = self.after(500, lambda: self._schedule_cleaning_feedback(tick + 1))

    def _clean_with_chunk_fallback(
        self,
        client: ClaudeClient,
        raw_text: str,
        cancel_event: threading.Event,
        cleaning_level: str,
        transcription_source: str,
        other_context: OtherSourceContext | None,
    ) -> tuple[str, UsageReport]:
        chunks = self._split_text_into_chunks(raw_text, target_chars=self.CHUNK_TARGET_CHARS)
        outputs: list[str] = []
        total_input = 0
        total_output = 0
        total_cost = 0.0
        saw_cost = False
        saw_max_tokens_stop = False
        model_name = client.model

        for idx, chunk in enumerate(chunks, start=1):
            if cancel_event.is_set():
                raise _CleaningCancelled()
            self.after(
                0,
                lambda i=idx, n=len(chunks): self._set_status(
                    f"Cleaning transcript... chunk {i}/{n}"
                ),
            )
            chunk_prompt = build_round1_prompt(
                chunk,
                self._terms,
                cleaning_level=cleaning_level,
                transcription_source=transcription_source,
                interviewer_name=other_context.interviewer_name if other_context else "",
                participant_name=other_context.participant_name if other_context else "",
                interview_context=other_context.interview_context if other_context else "",
            )
            chunk_cleaned, chunk_usage = client.clean_round1(
                system=chunk_prompt.system,
                user=chunk_prompt.user,
            )
            if cancel_event.is_set():
                raise _CleaningCancelled()
            outputs.append(chunk_cleaned.strip())

            if chunk_usage.input_tokens is not None:
                total_input += chunk_usage.input_tokens
            if chunk_usage.output_tokens is not None:
                total_output += chunk_usage.output_tokens
            if chunk_usage.estimated_cost_usd is not None:
                total_cost += chunk_usage.estimated_cost_usd
                saw_cost = True
            if chunk_usage.stop_reason == "max_tokens":
                saw_max_tokens_stop = True
            model_name = chunk_usage.model or model_name

        combined = "\n\n".join([x for x in outputs if x])
        usage = UsageReport(
            model=model_name,
            input_tokens=total_input,
            output_tokens=total_output,
            total_tokens=total_input + total_output,
            estimated_cost_usd=total_cost if saw_cost else None,
            stop_reason="max_tokens" if saw_max_tokens_stop else None,
        )
        return combined, usage

    @staticmethod
    def _split_text_into_chunks(text: str, target_chars: int) -> list[str]:
        normalized = (text or "").strip()
        if not normalized:
            return [""]

        paragraphs = [p.strip() for p in normalized.split("\n\n") if p.strip()]
        if not paragraphs:
            return [normalized]

        chunks: list[str] = []
        current: list[str] = []
        current_len = 0

        for para in paragraphs:
            para_len = len(para) + 2
            if current and (current_len + para_len > target_chars):
                chunks.append("\n\n".join(current))
                current = [para]
                current_len = para_len
            else:
                current.append(para)
                current_len += para_len

        if current:
            chunks.append("\n\n".join(current))

        return chunks if chunks else [normalized]

    def _stop_cleaning_feedback(self) -> None:
        if self._cleaning_animation_job is not None:
            self.after_cancel(self._cleaning_animation_job)
            self._cleaning_animation_job = None
        self._cleaning_started_at = None

    def _on_clean_success(self, cleaned: str, usage: UsageReport, run_id: int | None = None) -> None:
        if run_id is not None and run_id != self._active_run_id:
            return
        self._stop_btn.configure(state="disabled")
        started_at = self._cleaning_started_at
        elapsed = 0.0
        if started_at is not None:
            elapsed = max(0.0, time.monotonic() - started_at)
        self._stop_cleaning_feedback()
        self._cleaning_in_progress = False
        self._clean_cancel_event = None
        self._state.cleaned_text = cleaned
        self._state.last_usage = usage
        self._results.delete("1.0", tk.END)
        self._results.insert(tk.END, cleaned)

        parts: list[str] = []
        if usage.input_tokens is not None and usage.output_tokens is not None:
            parts.append(f"In: {usage.input_tokens}  Out: {usage.output_tokens}")
        if usage.estimated_cost_usd is not None:
            parts.append(f"Est: ${usage.estimated_cost_usd:.4f}")
        if parts:
            self._set_status(" | ".join(parts))
        else:
            self._set_status("Done")
        self._set_status_icon("success")
        self._timing_status.configure(text=f"Time: {self._format_duration(elapsed)} | Completed")
        if usage.total_tokens is not None and usage.total_tokens > 0 and elapsed > 0:
            try:
                sample = TimingSample(total_tokens=usage.total_tokens, duration_seconds=elapsed)
                append_timing_sample(sample)
                self._timing_samples = load_timing_samples()
            except Exception:
                # Timing history is non-critical and should never break the UI flow.
                pass

        self._browse_btn.configure(state="normal")
        self._clean_btn.configure(state="normal")
        self._set_cleaning_level_combo_state(enabled=True)
        self._set_transcription_source_combo_state(enabled=True)
        self._save_btn.configure(state="normal" if cleaned.strip() else "disabled")
        self._report_btn.configure(state="normal" if cleaned.strip() else "disabled")
        self._review_btn.configure(state="normal" if cleaned.strip() else "disabled")

        if usage.stop_reason == "max_tokens":
            messagebox.showwarning(
                "Possible truncation",
                "Warning: Output may be truncated. The transcript might be too long for a single cleaning pass.",
            )

        original = self._state.loaded_text or ""
        inferred = infer_term_updates(original, cleaned, self._terms)
        if inferred:
            dlg = ApproveInferredTermsDialog(self.winfo_toplevel(), inferred)
            self.wait_window(dlg)
            if dlg.result is not None and dlg.result:
                merged_map = dict(self._terms.normalized().mapping)
                merged_map.update(dlg.result)
                merged = CustomTerms(mapping=merged_map).normalized()
                try:
                    save_custom_terms(merged, self._current_dictionary_path())
                    self._terms = merged
                    self._refresh_dict_display()
                    messagebox.showinfo(
                        "Dictionary updated",
                        f"Added {len(dlg.result)} term pair(s) to the current dictionary.",
                        parent=self.winfo_toplevel(),
                    )
                except OSError as e:
                    messagebox.showwarning(
                        "Dictionary update",
                        f"Could not save terms to disk: {e}",
                        parent=self.winfo_toplevel(),
                    )

    def _on_clean_error(self, err: Exception, run_id: int | None = None) -> None:
        if run_id is not None and run_id != self._active_run_id:
            return
        self._stop_cleaning_feedback()
        self._cleaning_in_progress = False
        self._clean_cancel_event = None
        self._browse_btn.configure(state="normal")
        self._clean_btn.configure(state="normal")
        self._set_cleaning_level_combo_state(enabled=True)
        self._set_transcription_source_combo_state(enabled=True)
        self._stop_btn.configure(state="disabled")
        self._save_btn.configure(state="disabled")
        self._report_btn.configure(state="disabled")
        self._review_btn.configure(state="disabled")
        self._set_status("")
        self._set_status_icon("error")
        self._timing_status.configure(text="")
        messagebox.showerror("Cleaning failed", str(err))

    def _on_clean_cancelled(self, run_id: int) -> None:
        if run_id != self._active_run_id:
            return
        self._stop_cleaning_feedback()
        self._cleaning_in_progress = False
        self._clean_cancel_event = None
        self._browse_btn.configure(state="normal")
        self._clean_btn.configure(state="normal")
        self._set_cleaning_level_combo_state(enabled=True)
        self._set_transcription_source_combo_state(enabled=True)
        self._stop_btn.configure(state="disabled")
        cleaned = (self._state.cleaned_text or "").strip()
        self._save_btn.configure(state="normal" if cleaned else "disabled")
        self._report_btn.configure(state="normal" if cleaned else "disabled")
        self._review_btn.configure(state="normal" if cleaned else "disabled")
        self._set_status("Cleaning stopped by user")
        self._set_status_icon("idle")
        self._timing_status.configure(text="")

    def _stop_cleaning_clicked(self) -> None:
        if not self._cleaning_in_progress:
            return
        # Invalidate callbacks from the current run immediately.
        self._active_run_id += 1
        self._cleaning_in_progress = False
        self._stop_cleaning_feedback()
        self._stop_btn.configure(state="disabled")
        self._set_status("Cleaning stopped by user")
        self._set_status_icon("idle")
        self._timing_status.configure(text="")
        self._clean_btn.configure(state="normal")
        self._set_cleaning_level_combo_state(enabled=True)
        self._set_transcription_source_combo_state(enabled=True)
        self._browse_btn.configure(state="normal")
        cleaned = (self._state.cleaned_text or "").strip()
        self._save_btn.configure(state="normal" if cleaned else "disabled")
        self._report_btn.configure(state="normal" if cleaned else "disabled")
        self._review_btn.configure(state="normal" if cleaned else "disabled")
        if self._clean_cancel_event is not None:
            self._clean_cancel_event.set()
            self._clean_cancel_event = None
        if self._active_client is not None:
            self._active_client.close()
            self._active_client = None

    def _show_changes_report(self) -> None:
        original = self._state.loaded_text or ""
        cleaned = self._state.cleaned_text or ""
        if not original.strip() or not cleaned.strip():
            messagebox.showinfo("No report data", "Load and clean a transcript first.")
            return
        report = build_changes_report(original, cleaned)
        ChangesReportDialog(self, report_text=report)

    def _review_edits_clicked(self) -> None:
        original = self._state.loaded_text or ""
        cleaned = self._state.cleaned_text or ""
        if not original.strip() or not cleaned.strip():
            messagebox.showinfo("Nothing to review", "Load and clean a transcript first.")
            return
        changes = build_filler_review_changes(original, cleaned)

        def on_saved(text: str) -> None:
            self._state.cleaned_text = text
            self._results.delete("1.0", tk.END)
            self._results.insert(tk.END, text)

        ReviewEditsDialog(self, base_cleaned=cleaned, changes=changes, on_saved=on_saved)

    def _save_clicked(self) -> None:
        text = self._state.cleaned_text or ""
        if not text.strip():
            messagebox.showinfo("Nothing to save", "Clean the transcript first.")
            return

        out_path = filedialog.asksaveasfilename(
            title="Save cleaned transcript",
            defaultextension=".txt",
            filetypes=[
                ("Text", "*.txt"),
                ("Word", "*.docx"),
                ("PDF", "*.pdf"),
            ],
        )
        if not out_path:
            return

        try:
            save_text(out_path, text)
        except Exception as e:
            messagebox.showerror("Failed to save", str(e))
            return

        messagebox.showinfo("Saved", "Cleaned transcript saved successfully.")

