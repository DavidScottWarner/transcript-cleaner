from __future__ import annotations

import tkinter as tk
from tkinter import ttk


class ApproveInferredTermsDialog(tk.Toplevel):
    """
    Modal review of inferred term pairs. ``result`` is ``None`` if cancelled, otherwise
    a dict of approved incorrect→correct pairs (may be empty if OK with none checked).
    """

    def __init__(self, master: tk.Misc, inferred: dict[str, str]) -> None:
        super().__init__(master)
        self.title("Review suggested dictionary terms")
        self.minsize(440, 320)
        self.resizable(True, True)
        self.transient(master.winfo_toplevel())
        self.grab_set()
        self.configure(bg="#F0F0F0")
        self.result: dict[str, str] | None = None

        self._pairs: list[tuple[str, str]] = sorted(inferred.items(), key=lambda kv: kv[0].lower())

        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        intro = (
            "The following term pairs were guessed from differences between your original "
            "and cleaned text. Check the ones you want to add to the current dictionary, "
            "then click “Add to dictionary”. Unchecked pairs are discarded."
        )
        ttk.Label(self, text=intro, style="App.TLabel", wraplength=520, justify="left").grid(
            row=0, column=0, sticky="ew", padx=12, pady=(12, 8)
        )

        outer = ttk.Frame(self, style="App.TFrame")
        outer.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 8))
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(0, weight=1)

        canvas = tk.Canvas(outer, highlightthickness=0, bg="#F0F0F0")
        canvas.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=scroll.set)

        inner = ttk.Frame(canvas, style="App.TFrame")
        inner_id = canvas.create_window((0, 0), window=inner, anchor="nw")

        def _scroll_inner(_event: tk.Event) -> None:
            canvas.configure(scrollregion=canvas.bbox("all"))

        def _stretch_inner(event: tk.Event) -> None:
            canvas.itemconfigure(inner_id, width=max(1, event.width))

        inner.bind("<Configure>", _scroll_inner)
        canvas.bind("<Configure>", _stretch_inner)

        self._vars: list[tk.BooleanVar] = []
        for i, (wrong, right) in enumerate(self._pairs):
            var = tk.BooleanVar(value=False)
            self._vars.append(var)
            row = ttk.Frame(inner, style="App.TFrame")
            row.grid(row=i, column=0, sticky="ew", pady=2)
            ttk.Checkbutton(row, text=f'"{wrong}" → "{right}"', variable=var).grid(
                row=0, column=0, sticky="w"
            )

        btns = ttk.Frame(self, style="App.TFrame")
        btns.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 12))
        btns.columnconfigure(0, weight=1)
        ttk.Button(btns, text="Cancel", style="Secondary.TButton", command=self._cancel).grid(
            row=0, column=1, sticky="e", padx=(0, 8)
        )
        ttk.Button(btns, text="Add to dictionary", style="Primary.TButton", command=self._ok).grid(
            row=0, column=2, sticky="e"
        )

        self.protocol("WM_DELETE_WINDOW", self._cancel)

    def _ok(self) -> None:
        approved: dict[str, str] = {}
        for (wrong, right), var in zip(self._pairs, self._vars):
            if var.get():
                approved[wrong] = right
        self.result = approved
        self.grab_release()
        self.destroy()

    def _cancel(self) -> None:
        self.result = None
        self.grab_release()
        self.destroy()
