from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from transcript_cleaner.services.custom_terms import CustomTerms


class CustomDictionaryDialog(tk.Toplevel):
    def __init__(
        self,
        master: tk.Misc,
        *,
        initial_terms: CustomTerms,
        on_save: callable,
    ) -> None:
        super().__init__(master)
        self.title("Manage Custom Dictionary")
        self.resizable(True, True)
        self.transient(master.winfo_toplevel())
        self.grab_set()
        self.configure(bg="#F0F0F0")

        self._on_save = on_save
        self._mapping: dict[str, str] = dict(initial_terms.mapping)

        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        header = ttk.Label(
            self,
            text='Custom term corrections (e.g., "dow" → "DAO")',
            style="AppHeader.TLabel",
        )
        header.grid(row=0, column=0, sticky="w", padx=12, pady=(12, 6))

        frame = ttk.Frame(self, style="App.TFrame")
        frame.grid(row=1, column=0, sticky="nsew", padx=12, pady=6)
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)

        self._list = tk.Listbox(
            frame,
            height=10,
            bg="#FFFFFF",
            fg="#1F1F1F",
            font=("Helvetica", 12),
            highlightthickness=1,
            highlightbackground="#C8C8C8",
            highlightcolor="#A8A8A8",
            relief="solid",
            borderwidth=1,
            selectbackground="#DCE4EF",
            selectforeground="#1F1F1F",
        )
        self._list.grid(row=0, column=0, sticky="nsew")

        scroll = ttk.Scrollbar(frame, orient="vertical", command=self._list.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self._list.configure(yscrollcommand=scroll.set)

        btns = ttk.Frame(self, style="App.TFrame")
        btns.grid(row=2, column=0, sticky="ew", padx=12, pady=(6, 12))
        btns.columnconfigure(0, weight=1)

        left = ttk.Frame(btns, style="App.TFrame")
        left.grid(row=0, column=0, sticky="w")

        ttk.Button(left, text="Add", style="Secondary.TButton", command=self._add).grid(
            row=0, column=0, padx=(0, 6)
        )
        ttk.Button(left, text="Edit", style="Secondary.TButton", command=self._edit).grid(
            row=0, column=1, padx=(0, 6)
        )
        ttk.Button(left, text="Remove", style="Secondary.TButton", command=self._remove).grid(
            row=0, column=2
        )

        right = ttk.Frame(btns, style="App.TFrame")
        right.grid(row=0, column=1, sticky="e")
        ttk.Button(right, text="Cancel", style="Secondary.TButton", command=self._cancel).grid(
            row=0, column=0, padx=(0, 6)
        )
        ttk.Button(right, text="Save", style="Primary.TButton", command=self._save).grid(row=0, column=1)

        self._refresh()
        self.protocol("WM_DELETE_WINDOW", self._cancel)

    def _refresh(self) -> None:
        self._list.delete(0, tk.END)
        for k in sorted(self._mapping.keys(), key=lambda s: s.lower()):
            self._list.insert(tk.END, f"{k} → {self._mapping[k]}")

    def _selected_key(self) -> str | None:
        sel = self._list.curselection()
        if not sel:
            return None
        idx = sel[0]
        display = self._list.get(idx)
        if "→" not in display:
            return None
        k = display.split("→", 1)[0].strip()
        return k or None

    def _add(self) -> None:
        incorrect = simpledialog.askstring("Add term", "Incorrect term:", parent=self)
        if incorrect is None:
            return
        incorrect = incorrect.strip()
        if not incorrect:
            messagebox.showerror("Invalid", "Incorrect term cannot be empty.", parent=self)
            return

        correct = simpledialog.askstring("Add term", "Correct term:", parent=self)
        if correct is None:
            return
        correct = correct.strip()
        if not correct:
            messagebox.showerror("Invalid", "Correct term cannot be empty.", parent=self)
            return

        self._mapping[incorrect] = correct
        self._refresh()

    def _edit(self) -> None:
        k = self._selected_key()
        if not k:
            messagebox.showinfo("Edit", "Select an entry to edit.", parent=self)
            return
        current = self._mapping.get(k, "")
        new_val = simpledialog.askstring("Edit term", f'Correct term for "{k}":', initialvalue=current, parent=self)
        if new_val is None:
            return
        new_val = new_val.strip()
        if not new_val:
            messagebox.showerror("Invalid", "Correct term cannot be empty.", parent=self)
            return
        self._mapping[k] = new_val
        self._refresh()

    def _remove(self) -> None:
        k = self._selected_key()
        if not k:
            messagebox.showinfo("Remove", "Select an entry to remove.", parent=self)
            return
        if not messagebox.askyesno("Remove", f'Remove "{k}"?', parent=self):
            return
        self._mapping.pop(k, None)
        self._refresh()

    def _cancel(self) -> None:
        self.grab_release()
        self.destroy()

    def _save(self) -> None:
        terms = CustomTerms(mapping=self._mapping).normalized()
        self._on_save(terms)
        self.grab_release()
        self.destroy()

