from __future__ import annotations

import tkinter as tk
from collections import defaultdict
import math
from tkinter import filedialog, messagebox, ttk
from typing import Callable

from transcript_cleaner.services.file_save import save_text
from transcript_cleaner.services.review_edits import FillerReviewChange, apply_restores


class ReviewEditsDialog(tk.Toplevel):
    def __init__(
        self,
        master: tk.Misc,
        *,
        base_cleaned: str,
        changes: list[FillerReviewChange],
        on_saved: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(master)
        self.title("Review Edits")
        self.geometry("1040x720")
        self.minsize(880, 560)
        self.transient(master.winfo_toplevel())
        self.grab_set()

        self._base_cleaned = base_cleaned
        self._changes = list(changes)
        self._on_saved = on_saved
        self._accept: dict[int, bool] = {c.change_id: True for c in self._changes}
        self._change_index_by_id: dict[int, int] = {c.change_id: idx for idx, c in enumerate(self._changes)}
        self._selection_by_index: dict[int, str] = {}
        self._style_refreshers: list[Callable[[], None]] = []
        self._wheel_remainder = 0.0
        self._setup_review_button_styles()

        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        top_bar = ttk.Frame(self, style="App.TFrame")
        top_bar.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 8))
        top_bar.columnconfigure(2, weight=1)

        ttk.Label(
            top_bar,
            text="Review filler removals between your original upload and the cleaned output.",
            style="AppHeader.TLabel",
        ).grid(row=0, column=0, columnspan=3, sticky="w")

        bulk = ttk.Frame(top_bar, style="App.TFrame")
        bulk.grid(row=1, column=0, columnspan=3, sticky="w", pady=(10, 0))
        ttk.Button(bulk, text="Accept All", style="Secondary.TButton", command=self._accept_all).grid(
            row=0, column=0, padx=(0, 8)
        )
        ttk.Button(bulk, text="Restore All", style="Secondary.TButton", command=self._restore_all).grid(
            row=0, column=1
        )

        canvas = tk.Canvas(self, highlightthickness=0, bg="#F7F7F7")
        canvas.grid(row=2, column=0, sticky="nsew", padx=(12, 0), pady=(0, 8))
        scroll = ttk.Scrollbar(self, orient="vertical", command=canvas.yview)
        scroll.grid(row=2, column=1, sticky="ns", padx=(0, 12), pady=(0, 8))
        canvas.configure(yscrollcommand=scroll.set)

        inner = ttk.Frame(canvas, style="App.TFrame")
        inner_win = canvas.create_window((0, 0), window=inner, anchor="nw")

        def _on_inner_configure(_event: tk.Event) -> None:
            canvas.configure(scrollregion=canvas.bbox("all"))

        inner.bind("<Configure>", _on_inner_configure)

        def _on_canvas_configure(event: tk.Event) -> None:
            canvas.itemconfigure(inner_win, width=event.width)

        canvas.bind("<Configure>", _on_canvas_configure)

        self._inner = inner
        self._canvas = canvas

        if not self._changes:
            ttk.Label(
                inner,
                text="No filler-word removals were detected by local alignment (known filler list). "
                "You can still save the cleaned transcript unchanged.",
                style="App.TLabel",
                wraplength=880,
            ).grid(row=0, column=0, sticky="w", padx=8, pady=12)
        else:
            self._build_grouped(inner)

        bottom = ttk.Frame(self, style="App.TFrame")
        bottom.grid(row=3, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 12))
        bottom.columnconfigure(0, weight=1)

        ttk.Button(
            bottom,
            text="Save Reviewed Version",
            style="Primary.TButton",
            command=self._save_reviewed,
        ).grid(row=0, column=1, sticky="e")
        ttk.Button(bottom, text="Close", style="Secondary.TButton", command=self._close).grid(
            row=0, column=2, sticky="e", padx=(8, 0)
        )

        self.protocol("WM_DELETE_WINDOW", self._close)

        self._bind_mousewheel_to_descendants(self)

    def _scroll_canvas_from_wheel(self, event: tk.Event) -> str:
        d = getattr(event, "delta", 0) or 0
        if d == 0:
            return "break"
        # Normalize wheel/trackpad deltas across platforms and speed up
        # movement for dense review lists.
        norm = (-d / 120.0) if abs(d) >= 120 else float(-d)
        self._wheel_remainder += norm * 3.0
        units = math.trunc(self._wheel_remainder)
        if units == 0:
            units = 1 if self._wheel_remainder > 0 else -1
        self._wheel_remainder -= units
        self._canvas.yview_scroll(units, "units")
        return "break"

    def _scroll_canvas_linux(self, event: tk.Event) -> str:
        n = getattr(event, "num", 0) or 0
        if n == 4:
            self._canvas.yview_scroll(-1, "units")
        elif n == 5:
            self._canvas.yview_scroll(1, "units")
        return "break"

    def _bind_mousewheel_to_descendants(self, widget: tk.Misc) -> None:
        """Scroll the main list when the pointer is over any child (Text widgets otherwise eat the wheel)."""
        for seq, handler in (
            ("<MouseWheel>", self._scroll_canvas_from_wheel),
            ("<Button-4>", self._scroll_canvas_linux),
            ("<Button-5>", self._scroll_canvas_linux),
        ):
            try:
                widget.bind(seq, handler)
            except tk.TclError:
                pass
        try:
            for child in widget.winfo_children():
                self._bind_mousewheel_to_descendants(child)
        except tk.TclError:
            pass

    def _setup_review_button_styles(self) -> None:
        style = ttk.Style(self)
        # Keep geometry identical across all states/styles and only color text/border.
        _neutral_text = "#1F1F1F"
        _neutral_border = "#C8CDD6"
        _blue = "#2176d4"
        _red = "#d63030"

        try:
            style.configure("ReviewDefault.TButton", parent="Secondary.TButton")
            style.configure(
                "AcceptChoice.TButton",
                parent="ReviewDefault.TButton",
                foreground=_neutral_text,
                borderwidth=1,
                bordercolor=_neutral_border,
                lightcolor=_neutral_border,
                darkcolor=_neutral_border,
                focusthickness=0,
            )
            style.map(
                "AcceptChoice.TButton",
                foreground=[
                    ("selected", _blue),
                    ("active", "#195A9F"),
                    ("pressed", "#154E87"),
                    ("disabled", "#7D848E"),
                ],
                bordercolor=[
                    ("selected", _blue),
                    ("active", _neutral_border),
                    ("pressed", _neutral_border),
                    ("disabled", _neutral_border),
                ],
                lightcolor=[
                    ("selected", _blue),
                    ("active", _neutral_border),
                    ("pressed", _neutral_border),
                ],
                darkcolor=[
                    ("selected", _blue),
                    ("active", _neutral_border),
                    ("pressed", _neutral_border),
                ],
            )
            style.configure(
                "RestoreChoice.TButton",
                parent="ReviewDefault.TButton",
                foreground=_neutral_text,
                borderwidth=1,
                bordercolor=_neutral_border,
                lightcolor=_neutral_border,
                darkcolor=_neutral_border,
                focusthickness=0,
            )
            style.map(
                "RestoreChoice.TButton",
                foreground=[
                    ("selected", _red),
                    ("active", "#B02828"),
                    ("pressed", "#9A2222"),
                    ("disabled", "#7D848E"),
                ],
                bordercolor=[
                    ("selected", _red),
                    ("active", _neutral_border),
                    ("pressed", _neutral_border),
                    ("disabled", _neutral_border),
                ],
                lightcolor=[
                    ("selected", _red),
                    ("active", _neutral_border),
                    ("pressed", _neutral_border),
                ],
                darkcolor=[
                    ("selected", _red),
                    ("active", _neutral_border),
                    ("pressed", _neutral_border),
                ],
            )
        except tk.TclError:
            style.configure(
                "ReviewDefault.TButton",
                font=("Helvetica", 12),
                padding=(13, 9),
                background="#ECEFF3",
                foreground=_neutral_text,
                borderwidth=1,
                relief="raised",
                bordercolor=_neutral_border,
                lightcolor=_neutral_border,
                darkcolor=_neutral_border,
                focusthickness=0,
            )
            style.map(
                "ReviewDefault.TButton",
                background=[("active", "#E3E8F0"), ("disabled", "#F3F5F8")],
                foreground=[("disabled", "#7D848E")],
            )
            style.configure(
                "AcceptChoice.TButton",
                parent="ReviewDefault.TButton",
            )
            style.map(
                "AcceptChoice.TButton",
                foreground=[
                    ("selected", _blue),
                    ("active", "#195A9F"),
                    ("pressed", "#154E87"),
                    ("disabled", "#7D848E"),
                ],
                bordercolor=[
                    ("selected", _blue),
                    ("active", _neutral_border),
                    ("pressed", _neutral_border),
                    ("disabled", _neutral_border),
                ],
                lightcolor=[
                    ("selected", _blue),
                    ("active", _neutral_border),
                    ("pressed", _neutral_border),
                ],
                darkcolor=[
                    ("selected", _blue),
                    ("active", _neutral_border),
                    ("pressed", _neutral_border),
                ],
            )
            style.configure(
                "RestoreChoice.TButton",
                parent="ReviewDefault.TButton",
            )
            style.map(
                "RestoreChoice.TButton",
                foreground=[
                    ("selected", _red),
                    ("active", "#B02828"),
                    ("pressed", "#9A2222"),
                    ("disabled", "#7D848E"),
                ],
                bordercolor=[
                    ("selected", _red),
                    ("active", _neutral_border),
                    ("pressed", _neutral_border),
                    ("disabled", _neutral_border),
                ],
                lightcolor=[
                    ("selected", _red),
                    ("active", _neutral_border),
                    ("pressed", _neutral_border),
                ],
                darkcolor=[
                    ("selected", _red),
                    ("active", _neutral_border),
                    ("pressed", _neutral_border),
                ],
            )
    def _build_grouped(self, inner: ttk.Frame) -> None:
        self._style_refreshers.clear()
        groups: dict[str, list[FillerReviewChange]] = defaultdict(list)
        for ch in self._changes:
            groups[ch.group_key].append(ch)

        ordered = sorted(groups.keys(), key=lambda k: (-len(groups[k]), k.lower()))
        row = 0
        for key in ordered:
            items = sorted(groups[key], key=lambda c: c.change_id)
            header = ttk.Label(
                inner,
                text=f'{key} — {len(items)} instance{"s" if len(items) != 1 else ""} changed',
                style="AppHeader.TLabel",
            )
            header.grid(row=row, column=0, sticky="w", padx=8, pady=(16, 6))
            row += 1

            for ch in items:
                self._add_change_row(inner, ch, row)
                row += 1

    @staticmethod
    def _highlight_range(widget: tk.Text, start_c: int, end_c: int, tag: str) -> None:
        if start_c >= end_c:
            return
        try:
            s = widget.index(f"1.0+{start_c}c")
            e = widget.index(f"1.0+{end_c}c")
            widget.tag_add(tag, s, e)
        except tk.TclError:
            pass

    def _add_change_row(self, parent: ttk.Frame, ch: FillerReviewChange, row: int) -> None:
        frame = ttk.Frame(parent, style="App.TFrame", padding=(8, 6))
        frame.grid(row=row, column=0, sticky="ew", padx=4, pady=4)
        frame.columnconfigure(0, weight=1)
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text=ch.label, style="App.TLabel", font=("Helvetica", 11, "italic")).grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 6)
        )

        ttk.Label(frame, text="Original", style="App.TLabel").grid(row=1, column=0, sticky="w")
        ttk.Label(frame, text="Cleaned", style="App.TLabel").grid(row=1, column=1, sticky="w")

        orig = tk.Text(
            frame,
            height=4,
            wrap="word",
            bg="#FFFFFF",
            fg="#1F1F1F",
            font=("Helvetica", 12),
            relief="solid",
            borderwidth=1,
            highlightthickness=1,
            highlightbackground="#C8C8C8",
            padx=8,
            pady=8,
        )
        orig.grid(row=2, column=0, sticky="nsew", padx=(0, 6), pady=(2, 0))
        orig.tag_configure("hi", background="#FFCCCC")
        orig.insert("1.0", ch.orig_sentence)
        self._highlight_range(orig, ch.orig_highlight_start, ch.orig_highlight_end, "hi")
        orig.configure(state="disabled")

        clean = tk.Text(
            frame,
            height=4,
            wrap="word",
            bg="#FFFFFF",
            fg="#1F1F1F",
            font=("Helvetica", 12),
            relief="solid",
            borderwidth=1,
            highlightthickness=1,
            highlightbackground="#C8C8C8",
            padx=8,
            pady=8,
        )
        clean.grid(row=2, column=1, sticky="nsew", pady=(2, 0))
        clean.tag_configure("hi", background="#C8F5C8")
        clean.insert("1.0", ch.clean_sentence)
        self._highlight_range(clean, ch.clean_highlight_start, ch.clean_highlight_end, "hi")
        clean.configure(state="disabled")

        btnf = ttk.Frame(frame, style="App.TFrame")
        btnf.grid(row=2, column=2, sticky="ne", padx=(8, 0))

        change_index = self._change_index_by_id.get(ch.change_id, ch.change_id)
        accept_btn = ttk.Button(btnf, text="Accept", width=10, style="AcceptChoice.TButton")
        restore_btn = ttk.Button(btnf, text="Restore", width=10, style="RestoreChoice.TButton")

        def refresh_styles() -> None:
            choice = self._selection_by_index.get(change_index)
            if choice == "accept":
                accept_btn.state(["selected"])
                restore_btn.state(["!selected"])
            elif choice == "restore":
                accept_btn.state(["!selected"])
                restore_btn.state(["selected"])
            else:
                accept_btn.state(["!selected"])
                restore_btn.state(["!selected"])

        def do_accept() -> None:
            self._accept[ch.change_id] = True
            self._selection_by_index[change_index] = "accept"
            refresh_styles()

        def do_restore() -> None:
            self._accept[ch.change_id] = False
            self._selection_by_index[change_index] = "restore"
            refresh_styles()

        accept_btn.configure(command=do_accept)
        restore_btn.configure(command=do_restore)
        accept_btn.pack(pady=(0, 6))
        restore_btn.pack()
        refresh_styles()
        self._style_refreshers.append(refresh_styles)

    def _accept_all(self) -> None:
        for c in self._changes:
            self._accept[c.change_id] = True
            idx = self._change_index_by_id.get(c.change_id, c.change_id)
            self._selection_by_index[idx] = "accept"
        for fn in self._style_refreshers:
            fn()

    def _restore_all(self) -> None:
        for c in self._changes:
            self._accept[c.change_id] = False
            idx = self._change_index_by_id.get(c.change_id, c.change_id)
            self._selection_by_index[idx] = "restore"
        for fn in self._style_refreshers:
            fn()

    def _final_text(self) -> str:
        restore_ids = {cid for cid, ok in self._accept.items() if not ok}
        return apply_restores(self._base_cleaned, self._changes, restore_ids)

    def _save_reviewed(self) -> None:
        text = self._final_text()
        out_path = filedialog.asksaveasfilename(
            title="Save reviewed transcript",
            defaultextension=".txt",
            filetypes=[
                ("Text", "*.txt"),
                ("Word", "*.docx"),
                ("PDF", "*.pdf"),
            ],
            parent=self,
        )
        if not out_path:
            return
        try:
            save_text(out_path, text)
        except Exception as e:
            messagebox.showerror("Failed to save", str(e), parent=self)
            return
        if self._on_saved is not None:
            self._on_saved(text)
        messagebox.showinfo("Saved", "Reviewed transcript saved successfully.", parent=self)

    def _close(self) -> None:
        self.grab_release()
        self.destroy()
