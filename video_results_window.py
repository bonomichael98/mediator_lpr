"""
video_results_window.py
-----------------------
The window that opens when you click "Process video..." (in either the
user or admin screen). It lists every plate from that video that has been
added to the database, and fills in LIVE as plates are read.

  * Flagged plates are highlighted red.
  * Click a row to see its photo and notes on the right.
  * "Stop processing" ends the reader early; plates already read stay saved.

How it knows which reads belong to this video:
The reader runs as a separate program (see video_launcher.py), so this
window can't be told directly what it found. Instead, every 2 seconds it
asks the database for reads from the chosen camera that were saved after
the moment processing started (database.reads_since). Each new row is added
to the table.
(If two videos are processed on the SAME camera number at the same time,
their plates would appear in both windows. Use different camera numbers.)

The Viewer program uses this window too, but with show_results=False (no
list of plates) and hidden=True (never shown): the Viewer's own camera list
has the Start / Stop / Show video controls instead.
"""

import io
import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path

from PIL import Image, ImageTk

import database

REFRESH_MS = 2000   # how often to check for new plates (milliseconds)


class VideoResultsWindow(tk.Toplevel):
    def __init__(self, parent, process, video_path: str, camera_number: str,
                 started_at: str, on_finished=None, stop_file: str = None,
                 title: str = None, hide_file: str = None, log_file=None,
                 show_results: bool = True, hidden: bool = False):
        """
        process       - the running process_video.py program (subprocess.Popen)
        video_path    - the video being read (shown in the title)
        camera_number - camera the reads are saved under
        started_at    - "YYYY-MM-DD HH:MM:SS" when processing began
        on_finished   - optional function to call when processing ends
        stop_file     - creating this file asks the reader to stop neatly
        title         - window title (default: the video's file name)
        hide_file     - the video is hidden for as long as this file exists
        log_file      - where the reader writes its messages (for errors)
        show_results  - False: no list of plates (the Viewer)
        hidden        - True: never show this window (the Viewer)
        """
        super().__init__(parent)
        self.title(title or f"Plates found in: {Path(video_path).name}")
        self.show_results = show_results
        self.log_file = log_file
        if hidden:
            self.withdraw()
        self.geometry("980x520" if show_results else "520x90")

        self.process = process
        self.camera_number = camera_number
        self.started_at = started_at
        self.on_finished = on_finished
        self.stop_file = stop_file
        self.hide_file = hide_file
        self.stopping = False       # True once Stop has been clicked
        self.close_when_done = False
        self.shown_ids = set()      # read_ids already in the table
        self._photo = None          # keeps the displayed image in memory

        self._build()
        # V hides or shows the video. X (closing) asks what to do.
        self.bind("<KeyPress-v>", lambda e: self.toggle_video())
        self.bind("<KeyPress-V>", lambda e: self.toggle_video())
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh()              # starts the 2-second update loop

    # ---- Layout ---------------------------------------------------------

    def _build(self):
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        self.status = ttk.Label(top, font=("Segoe UI", 10, "bold"))
        self.status.pack(side="left")
        self.stop_button = ttk.Button(top, text="Stop processing",
                                      command=self.stop)
        self.stop_button.pack(side="right")
        self.video_button = ttk.Button(top, width=16, command=self.toggle_video)
        if self.hide_file:
            self.video_button.pack(side="right", padx=6)
        self.problem = ttk.Label(self, foreground="#b00020", wraplength=940,
                                 justify="left", padding=(8, 0))
        self.problem.pack(fill="x")
        if not self.show_results:
            return

        body = ttk.Frame(self, padding=(8, 0, 8, 8))
        body.pack(fill="both", expand=True)

        # Left: table of plates
        columns = ("time", "plate", "flagged", "name", "notes")
        self.tree = ttk.Treeview(body, columns=columns, show="headings")
        for col, label, width in [("time", "Date / Time", 150),
                                  ("plate", "Plate", 100),
                                  ("flagged", "Flagged", 60),
                                  ("name", "Name", 120),
                                  ("notes", "Notes", 200)]:
            self.tree.heading(col, text=label)
            self.tree.column(col, width=width, anchor="w")
        self.tree.tag_configure("flagged", background="#ffd6d6")

        scroll = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="left", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self.show_selected)

        # Right: photo + details of the selected plate
        detail = ttk.Frame(body, padding=(10, 0, 0, 0), width=320)
        detail.pack(side="left", fill="y")
        detail.pack_propagate(False)
        self.photo_label = ttk.Label(detail, anchor="center",
                                     text="Select a row to see the photo")
        self.photo_label.pack(fill="x", pady=(0, 10))
        self.detail_text = tk.Text(detail, height=14, wrap="word",
                                   state="disabled")
        self.detail_text.pack(fill="both", expand=True)

    # ---- Live updating --------------------------------------------------

    def refresh(self):
        """Add any newly saved plates, then schedule the next check."""
        if not self.winfo_exists():
            return                       # window was closed

        for r in (database.reads_since(self.camera_number, self.started_at)
                  if self.show_results else []):
            if r["read_id"] in self.shown_ids:
                continue                 # already listed
            self.shown_ids.add(r["read_id"])
            item = self.tree.insert(
                "", "end", iid=str(r["read_id"]),
                values=(r["read_time"], r["plate_text"],
                        "YES" if r["is_flagged"] else "",
                        r["flag_name"] or "", r["flag_notes"] or ""),
                tags=("flagged",) if r["is_flagged"] else ())
            self.tree.see(item)          # scroll so the newest is visible

        # V can also be pressed in the video window, so check each time.
        self._update_video_button()
        running = self.process.poll() is None   # None = still running
        self._update_status(running)

        if running:
            self.after(REFRESH_MS, self.refresh)
        else:
            self.stop_button.config(state="disabled")
            if self.stop_file:
                Path(self.stop_file).unlink(missing_ok=True)   # tidy up
            self.video_button.config(state="disabled")
            if self.hide_file:
                Path(self.hide_file).unlink(missing_ok=True)
            if self.error_message():
                self.problem.config(text="Stopped with a problem: " + self.error_message())
            if self.on_finished:
                self.on_finished()
            if self.close_when_done:
                self.destroy()

    def error_message(self) -> str:
        """If the reader stopped with a problem, its last message ("" if not)."""
        if self.process.poll() in (None, 0) or self.stopping:
            return ""
        try:
            lines = [l.strip() for l in Path(self.log_file).read_text(
                encoding="utf-8", errors="replace").splitlines() if l.strip()]
        except (OSError, TypeError):
            lines = []
        # Skip the library's own "INFO:" chatter; the reader's message is last.
        lines = [l for l in lines if not l.startswith(("INFO:", "WARNING:"))]
        return lines[-1] if lines else "The reader closed unexpectedly."

    def _update_status(self, running: bool):
        if not self.show_results:
            self.status.config(
                text=f"Camera #{self.camera_number}: " + ("reading plates..." if running
                                                          else "stopped."),
                foreground="black" if running else "dark green")
            return
        rows = [self.tree.item(i, "values") for i in self.tree.get_children()]
        unique = len({v[1] for v in rows})
        flagged = sum(1 for v in rows if v[2])
        summary = (f"{len(rows)} read(s), {unique} different plate(s), "
                   f"{flagged} flagged")
        if running:
            self.status.config(
                text=f"Processing on camera #{self.camera_number}...  {summary}",
                foreground="black")
        else:
            self.status.config(text=f"Finished.  {summary}",
                               foreground="dark green")

    def stop(self):
        """End the reader early. Plates already saved are kept.

        The first click asks it to finish neatly, which also saves the cars
        in view. If that doesn't work, a second click forces it to close."""
        if self.process.poll() is not None:
            return
        if self.stop_file and not self.stopping:
            self.stopping = True
            Path(self.stop_file).touch()
            self.stop_button.config(text="Force stop")
        else:
            self.process.terminate()

    def toggle_video(self):
        """Hide or show the video. Plates and alerts carry on either way."""
        if not self.hide_file or self.process.poll() is not None:
            return
        hide_file = Path(self.hide_file)
        if hide_file.exists():
            hide_file.unlink(missing_ok=True)
        else:
            hide_file.touch()
        self._update_video_button()

    def _update_video_button(self):
        hidden = bool(self.hide_file) and Path(self.hide_file).exists()
        self.video_button.config(text="Show video (V)" if hidden else "Hide video (V)")

    def close(self):
        """The window's X was clicked. With the video hidden it would be easy
        to forget the reader is still running, so ask."""
        if self.process.poll() is not None:
            self.destroy()
            return
        answer = messagebox.askyesnocancel(
            "Still monitoring", "Stop reading plates as well?\n\n"
            "Yes: stop reading and close.\n"
            "No: keep reading plates, and minimize this window (it's the only "
            "way to stop it later).", parent=self)
        if answer is None:
            return
        if answer:
            self.close_when_done = True
            if not self.stopping:
                self.stop()
        else:
            self.iconify()

    # ---- Showing one plate ----------------------------------------------

    def show_selected(self, _event=None):
        selected = self.tree.selection()
        if not selected:
            return
        values = self.tree.item(selected[0], "values")

        jpeg = database.get_photo(int(selected[0]))
        if jpeg:
            image = Image.open(io.BytesIO(jpeg))
            image.thumbnail((300, 220))     # shrink to fit the panel
            self._photo = ImageTk.PhotoImage(image)
            self.photo_label.config(image=self._photo, text="")
        else:
            self._photo = None
            self.photo_label.config(image="", text="(no photo)")

        details = (f"Plate:   {values[1]}\nTime:    {values[0]}\n"
                   f"Camera:  #{self.camera_number}\n"
                   f"Flagged: {values[2] or 'no'}\n")
        if values[2]:
            details += f"Name:    {values[3]}\n\nNotes:\n{values[4]}"
        self.detail_text.config(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.insert("1.0", details)
        self.detail_text.config(state="disabled")
