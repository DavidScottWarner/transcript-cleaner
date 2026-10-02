from __future__ import annotations

import json
import re
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from transcript_cleaner.config import load_config
from transcript_cleaner.services.claude_client import ClaudeClient, UsageReport
from transcript_cleaner.services.deidentify_prompt import build_deidentify_prompt
from transcript_cleaner.services.file_extract import extract_text
from transcript_cleaner.services.file_save import save_text
from transcript_cleaner.services.time_estimator import (
    TimingSample,
    TimeEstimate,
    append_timing_sample,
    estimate_duration,
    load_timing_samples,
)
from transcript_cleaner.ui.dialogs.deidentify_report_dialog import DeidentifyReportDialog


def _format_deidentify_report_generated_line(when: datetime | None = None) -> str:
    """e.g. Generated: May 9, 2026 at 4:06 PM (12-hour clock, local time)."""
    dt = when or datetime.now()
    h = dt.hour % 12
    if h == 0:
        h = 12
    ampm = "AM" if dt.hour < 12 else "PM"
    month = dt.strftime("%B")
    return f"Generated: {month} {dt.day}, {dt.year} at {h}:{dt.minute:02d} {ampm}"


class _AnalysisCancelled(Exception):
    pass


@dataclass
class DeidFlag:
    flagged_text: str
    risk_level: str
    reason: str
    suggested_replacement: str
    action: str = "none"  # none|skip|keep|replace|delete
    replacement_text: str = ""


class DeidentifyTab(ttk.Frame):
    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, style="App.TFrame", padding=6)
        self._cfg = load_config()
        self._loaded_path: str | None = None
        self._loaded_text: str = ""
        self._flags: list[DeidFlag] = []
        self._flag_first_index: dict[int, str] = {}
        self._active_flag_index: int | None = None
        self._action_buttons_by_index: dict[int, dict[str, ttk.Button]] = {}
        self._right_panel_text_widgets: list[tk.Text] = []
        self._last_usage: UsageReport | None = None

        self._analysis_in_progress = False
        self._analysis_cancel_event: threading.Event | None = None
        self._active_run_id = 0
        self._active_client: ClaudeClient | None = None
        self._autoscroll_job: str | None = None
        self._autoscroll_speed = 0
        self._drag_select_start_idx: str | None = None
        self._analysis_animation_job: str | None = None
        self._analysis_started_at: float | None = None
        self._analysis_time_estimate: TimeEstimate | None = None
        self._timing_samples = load_timing_samples()
        self._setup_action_button_styles()
        self._transcript_font_size = 12
        self._find_matches: list[tuple[str, str]] = []
        self._find_current_idx = -1
        self._risk_filter_active = {"High": False, "Medium": False, "Low": False}
        self._filter_buttons: dict[str, tk.Button] = {}
        self._flag_card_outer: dict[int, tk.Frame] = {}

        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        top = ttk.Frame(self, style="App.TFrame")
        top.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 8))
        top.columnconfigure(4, weight=1)

        self._browse_btn = ttk.Button(top, text="Browse file...", style="Primary.TButton", command=self._browse)
        self._browse_btn.grid(row=0, column=0, padx=(0, 8), sticky="nw")

        run_stack = ttk.Frame(top, style="App.TFrame")
        run_stack.grid(row=0, column=1, padx=(0, 8), sticky="nw")
        self._run_btn = ttk.Button(
            run_stack,
            text="Run De-identification Analysis",
            style="Primary.TButton",
            command=self._run_analysis_clicked,
        )
        self._run_btn.grid(row=0, column=0, sticky="w")
        self._run_btn.configure(state="disabled")
        self._deid_disclaimer = ttk.Label(
            run_stack,
            text=(
                "AI analysis may not catch all identifying information. "
                "Always review the full transcript yourself before sharing or publishing."
            ),
            style="DeidDisclaimer.TLabel",
            justify="left",
        )
        self._deid_disclaimer.grid(row=1, column=0, sticky="w", pady=(6, 0))

        self._stop_btn = ttk.Button(top, text="Stop", style="Secondary.TButton", command=self._stop_analysis_clicked)
        self._stop_btn.grid(row=0, column=2, padx=(0, 8), sticky="nw")
        self._stop_btn.configure(state="disabled")

        self._file_label = ttk.Label(top, text="No file selected", style="App.TLabel")
        self._file_label.grid(row=0, column=3, sticky="nw", padx=(6, 8))

        self._cost_label = ttk.Label(top, text="", style="App.TLabel")
        self._cost_label.grid(row=0, column=4, sticky="ne")

        body = ttk.Frame(self, style="App.TFrame")
        body.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 8))
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2)
        body.rowconfigure(0, weight=1)

        left = ttk.Frame(body, style="App.TFrame")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=0)
        left.rowconfigure(1, weight=1)
        header = ttk.Frame(left, style="App.TFrame")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="Transcript", style="AppHeader.TLabel").grid(row=0, column=0, sticky="w")
        self._find_bar = ttk.Frame(header, style="App.TFrame")
        self._find_entry = ttk.Entry(self._find_bar, width=28)
        self._find_entry.grid(row=0, column=0, padx=(0, 6))
        self._find_prev_btn = ttk.Button(self._find_bar, text="↑", width=3, style="Secondary.TButton", command=self._find_prev)
        self._find_prev_btn.grid(row=0, column=1, padx=(0, 4))
        self._find_next_btn = ttk.Button(self._find_bar, text="↓", width=3, style="Secondary.TButton", command=self._find_next)
        self._find_next_btn.grid(row=0, column=2, padx=(0, 4))
        self._find_close_btn = ttk.Button(self._find_bar, text="Close", width=6, style="Secondary.TButton", command=self._hide_find_bar)
        self._find_close_btn.grid(row=0, column=3)
        self._find_bar.grid(row=0, column=1, sticky="e")
        self._find_bar.grid_remove()
        self._transcript = tk.Text(
            left,
            wrap="word",
            bg="#FFFFFF",
            fg="#1F1F1F",
            font=("Helvetica", self._transcript_font_size),
            relief="solid",
            borderwidth=1,
            highlightthickness=1,
            highlightbackground="#C8C8C8",
            padx=8,
            pady=8,
        )
        self._transcript.grid(row=1, column=0, sticky="nsew")
        self._transcript.tag_configure("deid_flag", background="#FFF39B")
        self._transcript.tag_configure("deid_active", background="#FF9F1C", foreground="#000000", underline=1, font=("Helvetica", 12, "bold"))
        self._transcript.tag_configure("find_match", background="#D3E7FF")
        self._transcript.tag_configure("find_current", background="#7FB3FF", foreground="#000000")
        self._transcript.bind("<Button-1>", self._on_transcript_button1)
        self._transcript.bind("<B1-Motion>", self._on_selection_drag_motion)
        self._transcript.bind("<ButtonRelease-1>", self._on_selection_drag_end)
        self._transcript.bind("<Leave>", self._on_selection_drag_motion)
        self._transcript.bind("<Key>", lambda _e: "break")
        self._transcript.bind("<Command-f>", self._show_find_bar)
        self._transcript.bind("<Control-f>", self._show_find_bar)
        self._transcript.bind("<Command-plus>", lambda _e: self._zoom_in())
        self._transcript.bind("<Command-equal>", lambda _e: self._zoom_in())  # common Cmd+'+' path
        self._transcript.bind("<Control-plus>", lambda _e: self._zoom_in())
        self._transcript.bind("<Control-equal>", lambda _e: self._zoom_in())
        self._transcript.bind("<Command-minus>", lambda _e: self._zoom_out())
        self._transcript.bind("<Control-minus>", lambda _e: self._zoom_out())
        self._transcript.bind("<Command-0>", lambda _e: self._zoom_reset())
        self._transcript.bind("<Control-0>", lambda _e: self._zoom_reset())
        self._transcript.bind("<Button-2>", self._on_transcript_context_click)
        self._transcript.bind("<Button-3>", self._on_transcript_context_click)

        self._find_entry.bind("<KeyRelease>", self._on_find_change)
        self._find_entry.bind("<Return>", lambda _e: self._find_next())
        self._find_entry.bind("<Shift-Return>", lambda _e: self._find_prev())
        self._find_entry.bind("<Escape>", lambda _e: self._hide_find_bar())

        right = ttk.Frame(body, style="App.TFrame")
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        right.rowconfigure(2, weight=0)
        ttk.Label(right, text="Flagged Items", style="AppHeader.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 4))

        self._flags_canvas = tk.Canvas(right, highlightthickness=0, bg="#F0F0F0")
        self._flags_canvas.grid(row=1, column=0, sticky="nsew")
        self._flags_scroll = ttk.Scrollbar(right, orient="vertical", command=self._flags_canvas.yview)
        self._flags_scroll.grid(row=1, column=1, sticky="ns")
        self._flags_canvas.configure(yscrollcommand=self._flags_scroll.set)
        self._flags_inner = ttk.Frame(self._flags_canvas, style="App.TFrame")
        self._flags_window = self._flags_canvas.create_window((0, 0), window=self._flags_inner, anchor="nw")
        self._flags_inner.columnconfigure(0, weight=1)
        self._flags_inner.bind("<Configure>", self._on_flags_inner_configure)
        self._flags_canvas.bind("<Configure>", self._on_flags_canvas_configure)
        self._filter_bar = ttk.Frame(right, style="App.TFrame")
        self._filter_bar.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        for col, level in enumerate(("High", "Medium", "Low")):
            b = tk.Button(
                self._filter_bar,
                text=level,
                font=("Helvetica", 11, "bold"),
                padx=12,
                pady=4,
                cursor="hand2",
                highlightthickness=0,
                command=lambda lv=level: self._toggle_risk_filter(lv),
            )
            b.grid(row=0, column=col, padx=(0, 8 if col < 2 else 0), sticky="w")
            self._filter_buttons[level] = b
        self._sync_filter_button_styles()
        self._bind_wheel_to_descendants(right)

        bottom = ttk.Frame(self, style="App.TFrame")
        bottom.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 12))
        bottom.columnconfigure(0, weight=1)
        self._status_label = ttk.Label(bottom, text="", style="AppHeader.TLabel")
        self._status_label.grid(row=0, column=0, sticky="w")
        self._apply_btn = ttk.Button(
            bottom,
            text="Apply De-identification",
            style="Secondary.TButton",
            command=self._apply_clicked,
        )
        self._apply_btn.grid(row=0, column=1, sticky="e")
        self._apply_btn.configure(state="disabled")
        self._report_btn = ttk.Button(
            bottom,
            text="Show De-identification Report",
            style="Secondary.TButton",
            command=self._show_report_clicked,
        )
        self._report_btn.grid(row=0, column=2, sticky="e", padx=(8, 0))
        self._report_btn.configure(state="disabled")
        self._progress_label = ttk.Label(self, text="", style="App.TLabel")
        self._progress_label.grid(row=3, column=0, sticky="w", padx=12, pady=(0, 8))

    def _on_flags_inner_configure(self, _event: tk.Event) -> None:
        self._flags_canvas.configure(scrollregion=self._flags_canvas.bbox("all"))

    def _on_flags_canvas_configure(self, event: tk.Event) -> None:
        self._flags_canvas.itemconfigure(self._flags_window, width=event.width)

    def _setup_action_button_styles(self) -> None:
        style = ttk.Style(self)
        _neutral_text = "#1F2A37"
        _neutral_border = "#C8CDD6"
        try:
            style.configure("DeidDefault.TButton", parent="Secondary.TButton")
        except tk.TclError:
            style.configure(
                "DeidDefault.TButton",
                font=("Helvetica", 12),
                padding=(13, 9),
                background="#ECEFF3",
                foreground=_neutral_text,
                borderwidth=1,
                relief="raised",
            )
        for name, color in (
            ("DeidReplace.TButton", "#2176D4"),
            ("DeidKeep.TButton", "#2E9E4D"),
            ("DeidSkip.TButton", "#6B7280"),
            ("DeidDelete.TButton", "#D63030"),
        ):
            style.configure(
                name,
                parent="DeidDefault.TButton",
                foreground=_neutral_text,
                borderwidth=1,
                bordercolor=_neutral_border,
                lightcolor=_neutral_border,
                darkcolor=_neutral_border,
                focusthickness=0,
            )
            style.map(
                name,
                background=[("selected", color)],
                foreground=[("selected", "#FFFFFF")],
                bordercolor=[("selected", color)],
                lightcolor=[("selected", color)],
                darkcolor=[("selected", color)],
            )
        style.configure(
            "DeidDisclaimer.TLabel",
            font=("Helvetica", 9),
            foreground="#B45309",
            wraplength=420,
        )

    def _bind_wheel_to_descendants(self, widget: tk.Misc) -> None:
        for seq, handler in (
            ("<MouseWheel>", self._on_flags_wheel),
            ("<Button-4>", self._on_flags_wheel_linux),
            ("<Button-5>", self._on_flags_wheel_linux),
        ):
            try:
                widget.bind(seq, handler, add="+")
            except tk.TclError:
                pass
        try:
            for child in widget.winfo_children():
                self._bind_wheel_to_descendants(child)
        except tk.TclError:
            pass

    def _on_flags_wheel(self, event: tk.Event) -> str:
        d = getattr(event, "delta", 0) or 0
        if d == 0:
            return "break"
        units = int(-d / 120) if abs(d) >= 120 else (-1 if d > 0 else 1)
        if units == 0:
            units = -1 if d > 0 else 1
        self._flags_canvas.yview_scroll(units, "units")
        return "break"

    def _on_flags_wheel_linux(self, event: tk.Event) -> str:
        num = getattr(event, "num", 0) or 0
        if num == 4:
            self._flags_canvas.yview_scroll(-1, "units")
        elif num == 5:
            self._flags_canvas.yview_scroll(1, "units")
        return "break"

    def _set_status(self, text: str) -> None:
        self._status_label.configure(text=text)

    def _any_risk_filter_active(self) -> bool:
        return any(self._risk_filter_active.values())

    def _flag_passes_risk_filter(self, flag: DeidFlag) -> bool:
        if not self._any_risk_filter_active():
            return True
        if flag.risk_level in self._risk_filter_active and self._risk_filter_active[flag.risk_level]:
            return True
        return False

    def _sync_filter_button_styles(self) -> None:
        _inactive_bg = "#ECECEC"
        _inactive_fg = "#1F1F1F"
        _colors = {"High": "#D63030", "Medium": "#E68619", "Low": "#C9A227"}
        for level, btn in self._filter_buttons.items():
            if self._risk_filter_active.get(level):
                btn.configure(
                    bg=_colors[level],
                    fg="#FFFFFF",
                    activebackground=_colors[level],
                    activeforeground="#FFFFFF",
                    relief="sunken",
                )
            else:
                btn.configure(
                    bg=_inactive_bg,
                    fg=_inactive_fg,
                    activebackground="#D8D8D8",
                    activeforeground=_inactive_fg,
                    relief="raised",
                )

    def _toggle_risk_filter(self, level: str) -> None:
        self._risk_filter_active[level] = not self._risk_filter_active[level]
        self._sync_filter_button_styles()
        self._render_flags()
        self._refresh_flag_status_if_idle()

    def _refresh_flag_status_if_idle(self) -> None:
        if self._analysis_in_progress or not self._flags:
            return
        total = len(self._flags)
        visible = sum(1 for f in self._flags if self._flag_passes_risk_filter(f))
        if self._any_risk_filter_active():
            self._set_status(f"Showing {visible} of {total} flagged item(s).")
        else:
            self._set_status(f"Found {total} flagged item(s).")

    def _on_transcript_button1(self, event: tk.Event) -> None:
        try:
            idx = self._transcript.index(f"@{event.x},{event.y}")
        except tk.TclError:
            self._on_selection_drag_start(event)
            return
        tags = self._transcript.tag_names(idx)
        if "deid_flag" in tags or "deid_active" in tags:
            fi = self._flag_index_at_transcript_index(idx)
            if fi is not None:
                self._focus_flag(fi)
                return
        self._on_selection_drag_start(event)

    def _flag_index_at_transcript_index(self, text_idx: str) -> int | None:
        candidates: list[tuple[int, int]] = []
        for i, flag in enumerate(self._flags):
            for start, end in self._find_flag_matches(flag.flagged_text):
                if self._transcript.compare(text_idx, ">=", start) and self._transcript.compare(text_idx, "<", end):
                    candidates.append((len(flag.flagged_text), i))
                    break
        if not candidates:
            return None
        candidates.sort(key=lambda t: (t[0], t[1]))
        return candidates[0][1]

    def _scroll_flag_card_into_view(self, flag_index: int) -> None:
        outer = self._flag_card_outer.get(flag_index)
        if outer is None:
            return
        self.update_idletasks()
        canvas = self._flags_canvas
        inner = self._flags_inner
        inner.update_idletasks()
        canvas.update_idletasks()
        y = 0
        w: tk.Misc = outer
        while w != inner:
            y += w.winfo_y()
            w = w.master
        inner_h = max(inner.winfo_reqheight(), 1)
        card_h = max(outer.winfo_height(), 1)
        top_frac = y / inner_h
        bot_frac = (y + card_h) / inner_h
        cur_top, cur_bot = canvas.yview()
        if top_frac < cur_top:
            canvas.yview_moveto(top_frac)
        elif bot_frac > cur_bot:
            span = cur_bot - cur_top
            new_top = max(0.0, bot_frac - span)
            canvas.yview_moveto(new_top)

    def _emphasize_flag_card(self, index: int | None) -> None:
        for fi, outer in self._flag_card_outer.items():
            if index is not None and fi == index:
                outer.configure(highlightthickness=3, highlightbackground="#FF9F1C")
            else:
                outer.configure(highlightthickness=0)

    def _zoom_in(self) -> str:
        self._set_transcript_font_size(self._transcript_font_size + 1)
        return "break"

    def _zoom_out(self) -> str:
        self._set_transcript_font_size(self._transcript_font_size - 1)
        return "break"

    def _zoom_reset(self) -> str:
        self._set_transcript_font_size(12)
        return "break"

    def _set_transcript_font_size(self, size: int) -> None:
        clamped = max(8, min(32, int(size)))
        if clamped == self._transcript_font_size:
            return
        self._transcript_font_size = clamped
        self._transcript.configure(font=("Helvetica", self._transcript_font_size))
        self._transcript.tag_configure(
            "deid_active",
            background="#FF9F1C",
            foreground="#000000",
            underline=1,
            font=("Helvetica", self._transcript_font_size, "bold"),
        )

    def _show_find_bar(self, _event: tk.Event | None = None) -> str:
        self._find_bar.grid()
        self._find_entry.focus_set()
        self._find_entry.selection_range(0, tk.END)
        return "break"

    def _hide_find_bar(self) -> str:
        self._find_bar.grid_remove()
        self._find_entry.delete(0, tk.END)
        self._clear_find_highlights()
        self._transcript.focus_set()
        return "break"

    def _on_find_change(self, _event: tk.Event) -> None:
        self._refresh_find_matches()

    def _clear_find_highlights(self) -> None:
        self._find_matches = []
        self._find_current_idx = -1
        self._transcript.tag_remove("find_match", "1.0", tk.END)
        self._transcript.tag_remove("find_current", "1.0", tk.END)

    def _refresh_find_matches(self) -> None:
        term = self._find_entry.get().strip()
        self._clear_find_highlights()
        if not term:
            return
        start = "1.0"
        while True:
            idx = self._transcript.search(term, start, stopindex=tk.END, nocase=True)
            if not idx:
                break
            end = f"{idx}+{len(term)}c"
            self._find_matches.append((idx, end))
            self._transcript.tag_add("find_match", idx, end)
            start = end
        if self._find_matches:
            self._find_current_idx = 0
            self._apply_find_current()

    def _apply_find_current(self) -> None:
        self._transcript.tag_remove("find_current", "1.0", tk.END)
        if not self._find_matches:
            return
        idx, end = self._find_matches[self._find_current_idx]
        self._transcript.tag_add("find_current", idx, end)
        self._transcript.see(idx)

    def _find_next(self) -> None:
        if not self._find_matches:
            self._refresh_find_matches()
            if not self._find_matches:
                return
        self._find_current_idx = (self._find_current_idx + 1) % len(self._find_matches)
        self._apply_find_current()

    def _find_prev(self) -> None:
        if not self._find_matches:
            self._refresh_find_matches()
            if not self._find_matches:
                return
        self._find_current_idx = (self._find_current_idx - 1) % len(self._find_matches)
        self._apply_find_current()

    def _show_text_context_menu(self, event: tk.Event, widget: tk.Text) -> str:
        menu = tk.Menu(widget, tearoff=0)
        menu.add_command(label="Copy", command=lambda w=widget: w.event_generate("<<Copy>>"))
        menu.add_command(
            label="Select All",
            command=lambda w=widget: (w.tag_add("sel", "1.0", "end-1c"), w.mark_set("insert", "1.0"), w.see("insert")),
        )
        menu.tk_popup(event.x_root, event.y_root)
        return "break"

    def _on_transcript_context_click(self, event: tk.Event) -> str:
        return self._show_transcript_context_menu(event)

    def _show_transcript_context_menu(self, event: tk.Event) -> str:
        menu = tk.Menu(self._transcript, tearoff=0)
        menu.add_command(label="Copy", command=lambda: self._transcript.event_generate("<<Copy>>"))
        menu.add_command(
            label="Select All",
            command=lambda: (
                self._transcript.tag_add("sel", "1.0", "end-1c"),
                self._transcript.mark_set("insert", "1.0"),
                self._transcript.see("insert"),
            ),
        )
        has_flaggable = False
        try:
            self._transcript.index("sel.first")
            has_flaggable = bool(self._transcript.get("sel.first", "sel.last").strip())
        except tk.TclError:
            pass
        menu.add_command(
            label="Flag this text for de-identification",
            command=self._flag_selection_from_transcript,
            state="normal" if has_flaggable else "disabled",
        )
        menu.tk_popup(event.x_root, event.y_root)
        return "break"

    def _flag_selection_from_transcript(self) -> None:
        if not self._loaded_text.strip():
            messagebox.showinfo("No transcript", "Load a transcript file first.", parent=self.winfo_toplevel())
            return
        try:
            self._transcript.index("sel.first")
        except tk.TclError:
            messagebox.showinfo("No selection", "Select text in the transcript first.", parent=self.winfo_toplevel())
            return
        selected = self._transcript.get("sel.first", "sel.last")
        if not selected.strip():
            messagebox.showinfo("No selection", "Select text in the transcript first.", parent=self.winfo_toplevel())
            return
        self._flags.append(
            DeidFlag(
                flagged_text=selected,
                risk_level="Manual",
                reason="Manually flagged by researcher",
                suggested_replacement="",
                replacement_text="",
            )
        )
        self._apply_btn.configure(state="normal")
        self._render_transcript()
        self._render_flags()
        self._focus_flag(len(self._flags) - 1)

    def _select_all_right_panel_text(self) -> str:
        if not self._right_panel_text_widgets:
            return "break"
        for w in self._right_panel_text_widgets:
            try:
                w.tag_add("sel", "1.0", "end-1c")
            except tk.TclError:
                pass
        self._right_panel_text_widgets[0].focus_set()
        return "break"

    def _bind_copyable_text_widget(self, widget: tk.Text) -> None:
        widget.bind("<Command-c>", lambda e, w=widget: (w.event_generate("<<Copy>>"), "break")[1])
        widget.bind("<Control-c>", lambda e, w=widget: (w.event_generate("<<Copy>>"), "break")[1])
        widget.bind("<Command-a>", lambda _e: self._select_all_right_panel_text())
        widget.bind("<Control-a>", lambda _e: self._select_all_right_panel_text())
        widget.bind("<Button-2>", lambda e, w=widget: self._show_text_context_menu(e, w))
        widget.bind("<Button-3>", lambda e, w=widget: self._show_text_context_menu(e, w))
        widget.bind("<Button-1>", self._clear_right_panel_selection, add="+")

    def _clear_right_panel_selection(self, _event: tk.Event | None = None) -> None:
        for w in self._right_panel_text_widgets:
            try:
                w.tag_remove("sel", "1.0", "end")
            except tk.TclError:
                pass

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

    def _start_analysis_feedback(self) -> None:
        self._analysis_started_at = time.monotonic()
        self._set_status("Running de-identification analysis.")
        if self._analysis_time_estimate is not None:
            self._progress_label.configure(
                text=(
                    f"Estimated total time: {self._format_duration(self._analysis_time_estimate.low_seconds)}-"
                    f"{self._format_duration(self._analysis_time_estimate.high_seconds)} "
                    f"({self._analysis_time_estimate.source})"
                )
            )
        else:
            self._progress_label.configure(text="Estimating total time...")
        self._schedule_analysis_feedback(0)

    def _schedule_analysis_feedback(self, tick: int) -> None:
        if self._analysis_started_at is None:
            return
        elapsed = int(time.monotonic() - self._analysis_started_at)
        dot_cycle = [".", "..", "..."]
        phase = "Running de-identification analysis"
        self._set_status(f"{phase}{dot_cycle[tick % len(dot_cycle)]}")
        if self._analysis_time_estimate is not None:
            remaining_low = max(0, self._analysis_time_estimate.low_seconds - elapsed)
            remaining_high = max(0, self._analysis_time_estimate.high_seconds - elapsed)
            self._progress_label.configure(
                text=(
                    f"Elapsed: {self._format_duration(elapsed)} | "
                    f"Likely remaining: {self._format_duration(remaining_low)}-"
                    f"{self._format_duration(remaining_high)} (estimate)"
                )
            )
        else:
            self._progress_label.configure(text=f"Processing... ({self._format_duration(elapsed)} elapsed)")
        self._analysis_animation_job = self.after(500, lambda: self._schedule_analysis_feedback(tick + 1))

    def _stop_analysis_feedback(self) -> None:
        if self._analysis_animation_job is not None:
            self.after_cancel(self._analysis_animation_job)
            self._analysis_animation_job = None
        self._analysis_started_at = None
        self._progress_label.configure(text="")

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
            parent=self.winfo_toplevel(),
        )
        if not path:
            return
        try:
            text = extract_text(path)
        except Exception as e:
            messagebox.showerror("Failed to read file", str(e), parent=self.winfo_toplevel())
            return

        self._loaded_path = path
        self._loaded_text = text or ""
        self._flags = []
        self._active_flag_index = None
        self._flag_first_index = {}
        self._last_usage = None
        self._risk_filter_active = {"High": False, "Medium": False, "Low": False}
        self._sync_filter_button_styles()
        self._file_label.configure(text=path)
        self._cost_label.configure(text="")
        self._set_status("")
        self._run_btn.configure(state="normal")
        self._stop_btn.configure(state="disabled")
        self._apply_btn.configure(state="disabled")
        self._report_btn.configure(state="disabled")
        self._stop_analysis_feedback()
        self._render_transcript()
        self._render_flags()

    def _ensure_api_key(self) -> str | None:
        key = (self._cfg.anthropic_api_key or "").strip()
        if key:
            return key
        messagebox.showinfo("Missing API key", "Please configure an Anthropic API key first.", parent=self.winfo_toplevel())
        return None

    def _run_analysis_clicked(self) -> None:
        if self._analysis_in_progress:
            return
        if not self._loaded_text.strip():
            messagebox.showinfo("No file", "Please browse and select a transcript file first.", parent=self.winfo_toplevel())
            return
        api_key = self._ensure_api_key()
        if not api_key:
            return

        self._analysis_in_progress = True
        self._active_run_id += 1
        run_id = self._active_run_id
        cancel_event = threading.Event()
        self._analysis_cancel_event = cancel_event

        self._browse_btn.configure(state="disabled")
        self._run_btn.configure(state="disabled")
        self._stop_btn.configure(state="normal")
        self._apply_btn.configure(state="disabled")
        prompt = build_deidentify_prompt(self._loaded_text)
        self._analysis_time_estimate = estimate_duration(
            input_char_count=len(self._loaded_text),
            prompt_char_count=len(prompt.system) + len(prompt.user),
            samples=self._timing_samples,
        )
        self._start_analysis_feedback()

        def worker() -> None:
            client: ClaudeClient | None = None
            try:
                client = ClaudeClient(api_key=api_key)
                self._active_client = client
                if cancel_event.is_set():
                    raise _AnalysisCancelled()
                raw, usage = client.clean_round1(system=prompt.system, user=prompt.user)
                if cancel_event.is_set():
                    raise _AnalysisCancelled()
                flags = self._parse_flags_json(raw)
                self.after(0, lambda f=flags, u=usage, rid=run_id: self._on_analysis_success(f, u, rid))
            except _AnalysisCancelled:
                self.after(0, lambda rid=run_id: self._on_analysis_cancelled(rid))
            except Exception as e:
                if cancel_event.is_set():
                    self.after(0, lambda rid=run_id: self._on_analysis_cancelled(rid))
                else:
                    self.after(0, lambda err=e, rid=run_id: self._on_analysis_error(err, rid))
            finally:
                if self._active_client is client:
                    self._active_client = None

        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def _parse_flags_json(raw: str) -> list[DeidFlag]:
        text = (raw or "").strip()
        if not text:
            return []
        fenced = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
        if fenced:
            text = fenced.group(1).strip()
        data = json.loads(text)
        flags_raw = data.get("flags", []) if isinstance(data, dict) else data
        if not isinstance(flags_raw, list):
            raise ValueError("Invalid JSON response: expected a list of flags.")
        out: list[DeidFlag] = []
        for item in flags_raw:
            if not isinstance(item, dict):
                continue
            flagged_text = str(item.get("flagged_text", "")).strip()
            if not flagged_text:
                continue
            risk = str(item.get("risk_level", "Low")).strip().title()
            if risk not in {"High", "Medium", "Low"}:
                risk = "Low"
            reason = str(item.get("reason", "")).strip()
            repl = str(item.get("suggested_replacement", "")).strip()
            out.append(
                DeidFlag(
                    flagged_text=flagged_text,
                    risk_level=risk,
                    reason=reason,
                    suggested_replacement=repl,
                    replacement_text=repl,
                )
            )
        return out

    def _on_analysis_success(self, flags: list[DeidFlag], usage: UsageReport, run_id: int) -> None:
        if run_id != self._active_run_id:
            return
        started_at = self._analysis_started_at
        elapsed = 0.0
        if started_at is not None:
            elapsed = max(0.0, time.monotonic() - started_at)
        self._stop_analysis_feedback()
        self._analysis_in_progress = False
        self._analysis_cancel_event = None
        self._stop_btn.configure(state="disabled")
        self._browse_btn.configure(state="normal")
        self._run_btn.configure(state="normal")
        self._flags = flags
        self._active_flag_index = None
        self._last_usage = usage
        self._render_transcript()
        self._render_flags()
        self._apply_btn.configure(state="normal" if self._flags else "disabled")
        self._report_btn.configure(state="normal")
        parts: list[str] = []
        if usage.input_tokens is not None and usage.output_tokens is not None:
            parts.append(f"In: {usage.input_tokens}  Out: {usage.output_tokens}")
        if usage.estimated_cost_usd is not None:
            parts.append(f"Est: ${usage.estimated_cost_usd:.4f}")
        self._cost_label.configure(text=" | ".join(parts))
        self._refresh_flag_status_if_idle()
        if usage.total_tokens is not None and usage.total_tokens > 0 and elapsed > 0:
            try:
                append_timing_sample(TimingSample(total_tokens=usage.total_tokens, duration_seconds=elapsed))
                self._timing_samples = load_timing_samples()
            except Exception:
                pass

    def _on_analysis_error(self, err: Exception, run_id: int) -> None:
        if run_id != self._active_run_id:
            return
        self._stop_analysis_feedback()
        self._analysis_in_progress = False
        self._analysis_cancel_event = None
        self._stop_btn.configure(state="disabled")
        self._browse_btn.configure(state="normal")
        self._run_btn.configure(state="normal")
        self._report_btn.configure(state="disabled")
        self._set_status("")
        messagebox.showerror("De-identification failed", str(err), parent=self.winfo_toplevel())

    def _on_analysis_cancelled(self, run_id: int) -> None:
        if run_id != self._active_run_id:
            return
        self._stop_analysis_feedback()
        self._analysis_in_progress = False
        self._analysis_cancel_event = None
        self._stop_btn.configure(state="disabled")
        self._browse_btn.configure(state="normal")
        self._run_btn.configure(state="normal")
        self._report_btn.configure(state="disabled")
        self._set_status("Analysis stopped by user")

    def _stop_analysis_clicked(self) -> None:
        if not self._analysis_in_progress:
            return
        self._active_run_id += 1
        self._stop_analysis_feedback()
        self._analysis_in_progress = False
        self._stop_btn.configure(state="disabled")
        self._browse_btn.configure(state="normal")
        self._run_btn.configure(state="normal")
        self._set_status("Analysis stopped by user")
        if self._analysis_cancel_event is not None:
            self._analysis_cancel_event.set()
            self._analysis_cancel_event = None
        if self._active_client is not None:
            self._active_client.close()
            self._active_client = None

    def _render_transcript(self) -> None:
        self._transcript.delete("1.0", tk.END)
        self._transcript.insert("1.0", self._loaded_text)
        self._transcript.tag_remove("deid_flag", "1.0", tk.END)
        self._transcript.tag_remove("deid_active", "1.0", tk.END)
        self._clear_find_highlights()
        self._refresh_find_matches()
        self._flag_first_index = {}
        for flag_idx, flag in enumerate(self._flags):
            matches = self._find_flag_matches(flag.flagged_text)
            first_for_flag: str | None = None
            for idx, end in matches:
                self._transcript.tag_add("deid_flag", idx, end)
                if first_for_flag is None:
                    first_for_flag = idx
            if first_for_flag is not None:
                self._flag_first_index[flag_idx] = first_for_flag
        if self._active_flag_index is not None:
            self._focus_flag(self._active_flag_index)

    def _render_flags(self) -> None:
        for child in self._flags_inner.winfo_children():
            child.destroy()
        self._action_buttons_by_index.clear()
        self._right_panel_text_widgets.clear()
        self._flag_card_outer.clear()

        if self._active_flag_index is not None:
            ai = self._active_flag_index
            if ai >= len(self._flags) or not self._flag_passes_risk_filter(self._flags[ai]):
                self._active_flag_index = None
                self._transcript.tag_remove("deid_active", "1.0", tk.END)

        if not self._flags:
            ttk.Label(self._flags_inner, text="No flagged items yet.", style="App.TLabel").grid(
                row=0, column=0, sticky="w", padx=6, pady=6
            )
            self._emphasize_flag_card(None)
            self._refresh_flag_status_if_idle()
            return

        visible_indices = [i for i, f in enumerate(self._flags) if self._flag_passes_risk_filter(f)]
        if not visible_indices:
            ttk.Label(
                self._flags_inner,
                text="No flagged items match the current filters.",
                style="App.TLabel",
            ).grid(row=0, column=0, sticky="w", padx=6, pady=6)
            self._emphasize_flag_card(None)
            self._refresh_flag_status_if_idle()
            return

        for row_i, flag_idx in enumerate(visible_indices):
            flag = self._flags[flag_idx]
            outer = tk.Frame(self._flags_inner, bg="#F0F0F0", highlightthickness=0, highlightbackground="#FF9F1C")
            outer.grid(row=row_i, column=0, sticky="ew", padx=4, pady=4)
            self._flag_card_outer[flag_idx] = outer
            card = ttk.Frame(outer, style="App.TFrame", padding=(8, 8))
            card.pack(fill="both", expand=True)
            card.columnconfigure(0, weight=1)
            num_lbl = ttk.Label(card, text=f"#{flag_idx + 1}", style="AppHeader.TLabel")
            num_lbl.grid(row=0, column=0, sticky="w", pady=(0, 4))
            text_box = tk.Text(
                card,
                height=3,
                width=1,
                wrap="word",
                bg="#FFFFFF",
                fg="#1F1F1F",
                font=("Helvetica", 12, "bold"),
                relief="solid",
                borderwidth=1,
                highlightthickness=1,
                highlightbackground="#D0D0D0",
                padx=6,
                pady=4,
            )
            text_box.grid(row=1, column=0, sticky="ew")
            text_box.insert(
                "1.0",
                f"{flag.flagged_text}",
            )
            self._bind_copyable_text_widget(text_box)
            text_box.bind("<Button-1>", lambda _e, idx=flag_idx: self._focus_flag(idx), add="+")
            text_box.bind("<Key>", lambda _e: "break")
            text_box.configure(insertwidth=0)
            self._right_panel_text_widgets.append(text_box)
            risk_bg = {
                "High": "#D63030",
                "Medium": "#E68619",
                "Low": "#C9A227",
                "Manual": "#7B2CBF",
            }.get(flag.risk_level, "#C9A227")
            risk_lbl = tk.Label(
                card,
                text=flag.risk_level,
                bg=risk_bg,
                fg="#FFFFFF",
                font=("Helvetica", 10, "bold"),
                padx=8,
                pady=2,
            )
            risk_lbl.grid(row=1, column=1, sticky="ne", padx=(8, 0))
            action_label = "None" if flag.action == "none" else flag.action.title()
            details_text = tk.Text(
                card,
                height=4,
                width=1,
                wrap="word",
                bg="#F0F0F0",
                fg="#1F1F1F",
                font=("Helvetica", 11),
                relief="flat",
                borderwidth=0,
                highlightthickness=0,
                padx=0,
                pady=0,
            )
            details_text.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 6))
            details_text.insert(
                "1.0",
                (
                    f"Reason: {flag.reason}\n"
                    f"Suggested: {flag.suggested_replacement or '(none)'}\n"
                    f"Action: {action_label}"
                ),
            )
            self._bind_copyable_text_widget(details_text)
            details_text.bind("<Button-1>", lambda _e, idx=flag_idx: self._focus_flag(idx), add="+")
            details_text.bind("<Key>", lambda _e: "break")
            details_text.configure(insertwidth=0)
            self._right_panel_text_widgets.append(details_text)

            btn_row = ttk.Frame(card, style="App.TFrame")
            btn_row.grid(row=3, column=0, columnspan=2, sticky="w", pady=(0, 0))
            replace_entry = ttk.Entry(btn_row, width=28)
            initial_replacement = (self._flags[flag_idx].suggested_replacement or "").strip()
            replace_entry.insert(0, initial_replacement)

            def choose(action: str, idx: int, entry: ttk.Entry = replace_entry) -> None:
                self._flags[idx].action = action
                if action == "replace":
                    suggested = (self._flags[idx].suggested_replacement or "").strip()
                    entry.delete(0, tk.END)
                    entry.insert(0, suggested)
                    entry.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(6, 0))
                    self._flags[idx].replacement_text = suggested
                else:
                    entry.grid_remove()
                self._update_action_buttons(idx)
                self._focus_flag(idx)
                self._render_flags()

            def on_entry_change(_event: tk.Event, idx: int = flag_idx, entry: ttk.Entry = replace_entry) -> None:
                self._flags[idx].replacement_text = entry.get().strip()
            replace_btn = ttk.Button(
                btn_row,
                text="Replace",
                width=8,
                style="DeidReplace.TButton",
                command=lambda item_idx=flag_idx: choose("replace", item_idx),
            )
            keep_btn = ttk.Button(
                btn_row,
                text="Keep",
                width=8,
                style="DeidKeep.TButton",
                command=lambda item_idx=flag_idx: choose("keep", item_idx),
            )
            skip_btn = ttk.Button(
                btn_row,
                text="Skip",
                width=8,
                style="DeidSkip.TButton",
                command=lambda item_idx=flag_idx: choose("skip", item_idx),
            )
            delete_btn = ttk.Button(
                btn_row,
                text="Delete",
                width=8,
                style="DeidDelete.TButton",
                command=lambda item_idx=flag_idx: choose("delete", item_idx),
            )
            replace_btn.grid(row=0, column=0, padx=(0, 4))
            keep_btn.grid(row=0, column=1, padx=(0, 4))
            skip_btn.grid(row=0, column=2, padx=(0, 4))
            delete_btn.grid(row=0, column=3, padx=(0, 4))
            self._action_buttons_by_index[flag_idx] = {
                "replace": replace_btn,
                "keep": keep_btn,
                "skip": skip_btn,
                "delete": delete_btn,
            }
            self._update_action_buttons(flag_idx)
            replace_entry.bind("<KeyRelease>", on_entry_change)
            if flag.action == "replace":
                replace_entry.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(6, 0))

            self._bind_wheel_to_descendants(card)
            for w in (outer, card, num_lbl, risk_lbl, btn_row):
                w.bind("<Button-1>", lambda _e, idx=flag_idx: self._focus_flag(idx))
        if self._active_flag_index is not None:
            self._focus_flag(self._active_flag_index)
        else:
            self._emphasize_flag_card(None)
        self._refresh_flag_status_if_idle()

    def _update_action_buttons(self, index: int) -> None:
        btns = self._action_buttons_by_index.get(index)
        if not btns:
            return
        choice = self._flags[index].action
        for action_name, btn in btns.items():
            btn.state(["selected"] if choice == action_name else ["!selected"])

    def _focus_flag(self, index: int) -> None:
        if index < 0 or index >= len(self._flags):
            return
        self._active_flag_index = index
        self._transcript.tag_remove("deid_active", "1.0", tk.END)
        phrase = self._flags[index].flagged_text
        matches = self._find_flag_matches(phrase)
        first_idx: str | None = None
        for idx, end in matches:
            self._transcript.tag_add("deid_active", idx, end)
            if first_idx is None:
                first_idx = idx
        first_idx = first_idx or self._flag_first_index.get(index)
        if first_idx:
            self._transcript.see(first_idx)
        self._scroll_flag_card_into_view(index)
        self._emphasize_flag_card(index)

    def _find_flag_matches(self, phrase: str) -> list[tuple[str, str]]:
        phrase = (phrase or "").strip()
        if not phrase:
            return []

        def _collect(needle: str) -> list[tuple[str, str]]:
            if not needle:
                return []
            out: list[tuple[str, str]] = []
            start = "1.0"
            while True:
                idx = self._transcript.search(needle, start, stopindex=tk.END, nocase=True)
                if not idx:
                    break
                end = f"{idx}+{len(needle)}c"
                out.append((idx, end))
                start = end
            return out

        exact_matches = _collect(phrase)
        return exact_matches

    def _on_selection_drag_start(self, event: tk.Event) -> None:
        self._stop_selection_autoscroll()
        self._drag_select_start_idx = self._transcript.index(f"@{event.x},{event.y}")
        self._transcript.tag_remove("sel", "1.0", tk.END)
        self._transcript.tag_add("sel", self._drag_select_start_idx, self._drag_select_start_idx)

    def _on_selection_drag_motion(self, event: tk.Event) -> None:
        if self._drag_select_start_idx is not None:
            cur_idx = self._transcript.index(f"@{event.x},{event.y}")
            self._transcript.tag_remove("sel", "1.0", tk.END)
            self._transcript.tag_add("sel", self._drag_select_start_idx, cur_idx)
        h = max(1, self._transcript.winfo_height())
        if event.y < 0:
            dist = abs(event.y)
            speed = -max(1, min(12, dist // 12 + 1))
        elif event.y > h:
            dist = event.y - h
            speed = max(1, min(12, dist // 12 + 1))
        else:
            speed = 0
        self._autoscroll_speed = speed
        if speed == 0:
            self._stop_selection_autoscroll()
            return
        if self._autoscroll_job is None:
            self._run_selection_autoscroll()

    def _on_selection_drag_end(self, _event: tk.Event) -> None:
        self._stop_selection_autoscroll()
        self._drag_select_start_idx = None

    def _run_selection_autoscroll(self) -> None:
        self._autoscroll_job = None
        speed = self._autoscroll_speed
        if speed == 0:
            return
        if self._drag_select_start_idx is None:
            self._autoscroll_job = self.after(30, self._run_selection_autoscroll)
            return
        self._transcript.yview_scroll(speed, "units")
        x = self._transcript.winfo_pointerx() - self._transcript.winfo_rootx()
        y = self._transcript.winfo_pointery() - self._transcript.winfo_rooty()
        idx = self._transcript.index(f"@{x},{y}")
        self._transcript.tag_remove("sel", "1.0", tk.END)
        self._transcript.tag_add("sel", self._drag_select_start_idx, idx)
        self._autoscroll_job = self.after(30, self._run_selection_autoscroll)

    def _stop_selection_autoscroll(self) -> None:
        self._autoscroll_speed = 0
        if self._autoscroll_job is not None:
            self.after_cancel(self._autoscroll_job)
            self._autoscroll_job = None

    def _apply_clicked(self) -> None:
        if not self._loaded_text.strip():
            messagebox.showinfo("No transcript", "Load a transcript first.", parent=self.winfo_toplevel())
            return
        if not self._flags:
            messagebox.showinfo(
                "No flags",
                "Run de-identification analysis or flag text manually from the transcript first.",
                parent=self.winfo_toplevel(),
            )
            return
        out_text = self._loaded_text
        for flag in sorted(self._flags, key=lambda f: len(f.flagged_text), reverse=True):
            source = flag.flagged_text
            if not source:
                continue
            if flag.action == "delete":
                out_text = out_text.replace(source, "")
            elif flag.action == "replace":
                replacement = (flag.replacement_text or "").strip()
                if not replacement:
                    messagebox.showerror(
                        "Missing replacement",
                        f"Please provide a replacement for: {source}",
                        parent=self.winfo_toplevel(),
                    )
                    return
                out_text = out_text.replace(source, replacement)

        base = Path(self._loaded_path).stem if self._loaded_path else "transcript"
        out_path = filedialog.asksaveasfilename(
            title="Save de-identified transcript",
            initialfile=f"{base}_deidentified.txt",
            defaultextension=".txt",
            filetypes=[("Text", "*.txt"), ("Word", "*.docx"), ("PDF", "*.pdf")],
            parent=self.winfo_toplevel(),
        )
        if not out_path:
            return
        try:
            save_text(out_path, out_text)
        except Exception as e:
            messagebox.showerror("Failed to save", str(e), parent=self.winfo_toplevel())
            return
        messagebox.showinfo("Saved", "De-identified transcript saved successfully.", parent=self.winfo_toplevel())

    def _show_report_clicked(self) -> None:
        if self._last_usage is None:
            messagebox.showinfo("No report data", "Run de-identification analysis first.", parent=self.winfo_toplevel())
            return
        DeidentifyReportDialog(self, report_text=self._build_deidentify_report())

    def _build_deidentify_report(self) -> str:
        lines: list[str] = []
        lines.append(_format_deidentify_report_generated_line())
        lines.append("")
        lines.append("De-identification Report")
        lines.append("=" * 80)
        total_items = len(self._flags)
        risk_counts = {"High": 0, "Medium": 0, "Low": 0, "Manual": 0}
        action_counts = {"replace": 0, "keep": 0, "skip": 0, "delete": 0}
        for flag in self._flags:
            if flag.risk_level in risk_counts:
                risk_counts[flag.risk_level] += 1
            if flag.action in action_counts:
                action_counts[flag.action] += 1

        lines.append("Summary")
        lines.append("-" * 80)
        lines.append(f"Total items flagged: {total_items}")
        lines.append(
            "By risk level: "
            f"High={risk_counts['High']}  Medium={risk_counts['Medium']}  Low={risk_counts['Low']}  "
            f"Manual={risk_counts['Manual']}"
        )
        if any(action_counts.values()):
            lines.append(
                "Actions taken: "
                f"Replaced={action_counts['replace']}  Kept={action_counts['keep']}  "
                f"Skipped={action_counts['skip']}  Deleted={action_counts['delete']}"
            )
        lines.append("")
        lines.append("Flagged Items")
        lines.append("-" * 80)

        for idx, flag in enumerate(self._flags, start=1):
            action = flag.action.title() if flag.action != "none" else "None"
            lines.extend(
                [
                    f"Item {idx}",
                    f"Risk level: {flag.risk_level}",
                    f"Flagged text: {flag.flagged_text}",
                    f"Reason: {flag.reason}",
                    f"Suggested replacement: {flag.suggested_replacement or '(none)'}",
                    "-" * 80,
                ]
            )
            if flag.action != "none":
                lines.insert(-1, f"Action: {action}")
                if flag.action == "replace":
                    final_replacement = (flag.replacement_text or "").strip()
                    lines.insert(-1, f"Final replacement: {final_replacement if final_replacement else '(none)'}")
                elif flag.action == "delete":
                    lines.insert(-1, "Final replacement: (deleted)")
        return "\n".join(lines)
