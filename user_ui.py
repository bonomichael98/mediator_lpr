"""
user_ui.py
----------
The user program: the admin window (admin_ui.py) with fewer powers.
Users can search, add / edit / remove flagged plates, process videos,
watch live cameras, and VIEW camera details. They can't change cameras,
the retention period, backups or the alert sound.

This file also holds the search screen itself (the SearchPanel class),
which both programs show as their "Search" tab. Built with Tkinter, which comes
with Python, so there's nothing extra to install for the window itself.
(Pillow is used to display the plate photos.)

What it does:
  * Search box  - matches part of a plate OR words in flagged names/notes
  * From / To   - limit to a date range (YYYY-MM-DD)
  * Sort        - by date or by plate, newest/oldest or A-Z/Z-A
  * Flagged only- only show plates that were on the watch list
  * Click a row - shows the plate photo and any notes on the right
  * Click a column heading to sort by it
  * Export PDF... - save the results being shown as a PDF report
  * Process video... - pick a video file and read the plates in it
  * Live camera...   - read plates from an IP camera as they go by

Run with:   python user_ui.py
"""

import io
import os
import tkinter as tk
from datetime import datetime
from tkinter import ttk, filedialog, messagebox

from PIL import Image, ImageTk

import database
from video_launcher import choose_and_process_video, choose_and_watch_camera


class SearchPanel(ttk.Frame):
    """The whole search screen as one reusable piece ("panel").

    Because it is a Frame rather than a whole window, the SAME search
    screen can be placed in the user window (UserApp below) and as the
    "Search" tab in the admin window (admin_ui.py), so improvements to
    searching show up in both places automatically.

    show_process_button - include the "Process video..." button. The admin
    window has its own button at the top, so it passes False.
    """

    def __init__(self, parent, show_process_button: bool = True):
        super().__init__(parent)
        self.show_process_button = show_process_button

        database.init_db()
        database.purge_old_reads()   # keep the 2-week rule enforced

        self.rows = []               # the results being shown
        self.search_description = "" # the search that found them, in words
        self._photo = None           # keeps the displayed image in memory
        self._build_search_bar()
        self._build_results_area()
        self.run_search()            # show the latest reads straight away

    # ---- Layout ---------------------------------------------------------

    def _build_search_bar(self):
        bar = ttk.Frame(self, padding=8)
        bar.pack(fill="x")

        ttk.Label(bar, text="Search plate / notes:").pack(side="left")
        self.search_var = tk.StringVar()
        entry = ttk.Entry(bar, textvariable=self.search_var, width=25)
        entry.pack(side="left", padx=(4, 12))
        entry.bind("<Return>", lambda e: self.run_search())  # Enter = search

        ttk.Label(bar, text="From (YYYY-MM-DD):").pack(side="left")
        self.start_var = tk.StringVar()
        ttk.Entry(bar, textvariable=self.start_var, width=11).pack(side="left", padx=(4, 8))

        ttk.Label(bar, text="To:").pack(side="left")
        self.end_var = tk.StringVar()
        ttk.Entry(bar, textvariable=self.end_var, width=11).pack(side="left", padx=(4, 12))

        ttk.Label(bar, text="Sort by:").pack(side="left")
        self.sort_var = tk.StringVar(value="Date (newest first)")
        ttk.Combobox(
            bar, textvariable=self.sort_var, state="readonly", width=20,
            values=["Date (newest first)", "Date (oldest first)",
                    "Plate (A-Z)", "Plate (Z-A)"],
        ).pack(side="left", padx=(4, 12))

        self.flagged_var = tk.BooleanVar()
        # command= re-runs the search as soon as the box is ticked or unticked.
        ttk.Checkbutton(bar, text="Flagged only", variable=self.flagged_var,
                        command=self.run_search).pack(side="left", padx=(0, 12))

        ttk.Button(bar, text="Search", command=self.run_search).pack(side="left")
        ttk.Button(bar, text="Clear", command=self.clear).pack(side="left", padx=4)

        # Pick a video and run process_video.py --show on it (see
        # video_launcher.py). When it finishes, the results refresh.
        if self.show_process_button:
            ttk.Button(bar, text="Process video...",
                       command=lambda: choose_and_process_video(
                           self, on_finished=self.run_search)
                       ).pack(side="right")
            ttk.Button(bar, text="Live camera...",
                       command=lambda: choose_and_watch_camera(
                           self, on_finished=self.run_search)
                       ).pack(side="right", padx=4)

    def _build_results_area(self):
        body = ttk.Frame(self, padding=(8, 0, 8, 8))
        body.pack(fill="both", expand=True)

        # Left: the results table
        columns = ("time", "plate", "camera", "flagged", "name", "notes")
        self.tree = ttk.Treeview(body, columns=columns, show="headings")
        headings = {"time": ("Date / Time", 150), "plate": ("Plate", 90),
                    "camera": ("Camera", 140), "flagged": ("Flagged", 60),
                    "name": ("Name", 120), "notes": ("Notes", 220)}
        for col, (label, width) in headings.items():
            self.tree.heading(col, text=label,
                              command=lambda c=col: self._sort_by_heading(c))
            self.tree.column(col, width=width, anchor="w")
        # Flagged rows get a red background so they stand out.
        self.tree.tag_configure("flagged", background="#ffd6d6")

        scroll = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="left", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self.show_selected)

        # Right: photo + details of the selected read
        detail = ttk.Frame(body, padding=(10, 0, 0, 0), width=320)
        detail.pack(side="left", fill="y")
        detail.pack_propagate(False)
        self.photo_label = ttk.Label(detail, text="Select a row to see the photo",
                                     anchor="center")
        self.photo_label.pack(fill="x", pady=(0, 10))
        self.detail_text = tk.Text(detail, height=18, wrap="word", state="disabled")
        self.detail_text.pack(fill="both", expand=True)

        bottom = ttk.Frame(self, padding=(8, 0, 8, 6))
        bottom.pack(fill="x")
        self.status = ttk.Label(bottom)
        self.status.pack(side="left")
        ttk.Button(bottom, text="Export PDF...",
                   command=self.export_pdf).pack(side="right")

    # ---- Actions --------------------------------------------------------

    def run_search(self):
        choice = self.sort_var.get()
        sort_by = "plate" if choice.startswith("Plate") else "date"
        descending = ("newest" in choice) or ("Z-A" in choice)
        try:
            rows = database.search_reads(
                text=self.search_var.get(),
                start_date=self.start_var.get(),
                end_date=self.end_var.get(),
                sort_by=sort_by,
                descending=descending,
                flagged_only=self.flagged_var.get(),
            )
        except Exception as exc:
            messagebox.showerror("Search failed", str(exc))
            return

        # Remember these for Export PDF, so the report always matches the
        # list on screen, even if the search boxes are changed afterwards.
        self.rows = rows
        self.search_description = self._describe_search(len(rows))

        self.tree.delete(*self.tree.get_children())   # clear old results
        for r in rows:
            camera = f"#{r['camera_number']} {r['camera_description'] or ''}" \
                if r["camera_number"] else "(deleted camera)"
            self.tree.insert(
                "", "end", iid=str(r["read_id"]),
                values=(r["read_time"], r["plate_text"], camera,
                        "YES" if r["is_flagged"] else "",
                        r["flag_name"] or "", r["flag_notes"] or ""),
                tags=("flagged",) if r["is_flagged"] else (),
            )
        self.status.config(text=f"{len(rows)} result(s)"
                           + (" (showing first 1000)" if len(rows) == 1000 else ""))

    def _describe_search(self, count) -> str:
        """The current search in words, for the top of the PDF report."""
        parts = []
        if self.search_var.get().strip():
            parts.append(f'containing "{self.search_var.get().strip()}"')
        if self.start_var.get().strip():
            parts.append(f"from {self.start_var.get().strip()}")
        if self.end_var.get().strip():
            parts.append(f"to {self.end_var.get().strip()}")
        if self.flagged_var.get():
            parts.append("flagged only")
        if count == 1000:
            parts.append("first 1000 results only")
        return (", ".join(parts) or "all plates") + f". Sorted by {self.sort_var.get()}"

    def export_pdf(self):
        """The "Export PDF..." button: save the list on screen as a report."""
        if not self.rows:
            messagebox.showinfo("Nothing to export", "There are no results to export.",
                                parent=self)
            return
        path = filedialog.asksaveasfilename(
            parent=self, title="Save report as", defaultextension=".pdf",
            filetypes=[("PDF files", "*.pdf")],
            initialfile=f"Plate report {datetime.now():%Y-%m-%d %H%M}.pdf")
        if not path:
            return                       # user pressed Cancel

        window = self.winfo_toplevel()
        window.config(cursor="watch")    # show "busy"; big reports take a while
        window.update_idletasks()
        try:
            from pdf_export import export_pdf
            export_pdf(path, self.rows, self.search_description)
        except PermissionError:
            messagebox.showerror("Could not save", "That file can't be written. If it's "
                                 "open in another program, close it and try again.",
                                 parent=self)
            return
        except Exception as exc:
            messagebox.showerror("Could not create the PDF", str(exc), parent=self)
            return
        finally:
            window.config(cursor="")
        if messagebox.askyesno("Report saved", f"Saved {len(self.rows)} result(s) to:\n"
                               f"{path}\n\nOpen it now?", parent=self):
            os.startfile(path)

    def _sort_by_heading(self, column):
        """Clicking a column heading flips between the two sort orders."""
        if column == "plate":
            self.sort_var.set("Plate (Z-A)" if self.sort_var.get() == "Plate (A-Z)"
                              else "Plate (A-Z)")
        elif column == "time":
            self.sort_var.set("Date (oldest first)"
                              if self.sort_var.get() == "Date (newest first)"
                              else "Date (newest first)")
        else:
            return
        self.run_search()

    def clear(self):
        for var in (self.search_var, self.start_var, self.end_var):
            var.set("")
        self.flagged_var.set(False)
        self.sort_var.set("Date (newest first)")
        self.run_search()

    def show_selected(self, _event=None):
        selected = self.tree.selection()
        if not selected:
            return
        read_id = int(selected[0])
        values = self.tree.item(selected[0], "values")

        # Load and show the photo, shrunk to fit the panel.
        jpeg = database.get_photo(read_id)
        if jpeg:
            image = Image.open(io.BytesIO(jpeg))
            image.thumbnail((300, 220))
            self._photo = ImageTk.PhotoImage(image)
            self.photo_label.config(image=self._photo, text="")
        else:
            self._photo = None
            self.photo_label.config(image="", text="(no photo)")

        details = (f"Plate:   {values[1]}\nTime:    {values[0]}\n"
                   f"Camera:  {values[2]}\nFlagged: {values[3] or 'no'}\n")
        if values[3]:
            details += f"Name:    {values[4]}\n\nNotes:\n{values[5]}"
        self.detail_text.config(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.insert("1.0", details)
        self.detail_text.config(state="disabled")


def UserApp():
    """The user program's window: the admin window in "user" mode.

    admin_ui is imported here rather than at the top because admin_ui
    itself imports SearchPanel from this file.
    """
    from admin_ui import AdminApp
    return AdminApp(role="user")


if __name__ == "__main__":
    UserApp().mainloop()
