"""
viewer_ui.py
------------
The Viewer program: only for running live cameras.

  * A list of cameras, with the green check / red X showing which ones a
    plate reader is running for right now (on any PC).
  * Double-click a camera to start it (or, if it's running here, to stop
    it). Or select it and use Start / Stop / Show or hide video.
  * "Show live video when starting" (unticked by default): whether the
    camera's picture is shown. Cameras run in the background either way.
  * A camera with no password remembered on this PC opens the usual Live
    camera window to ask for it (tick "Remember password" there, so it can
    start by itself next time).

The User and Admin programs can also start and stop cameras here, with
"Start on Viewer" / "Stop on Viewer" on their Cameras tab. Those requests go
through the shared database; a running Viewer carries them out (using the
password remembered on its PC). If Viewers are open on several PCs, only
one of them takes on each camera.

The plates read are saved to the database as usual, and the User and Admin
programs raise the flagged-plate alerts. The Viewer never shows plates or
alerts.

Run with:   python viewer_ui.py
"""

import os
import threading
import tkinter as tk
from tkinter import ttk, messagebox

import config
import database
import saved_logins
import video_launcher
from admin_ui import _status_icon, reader_status

ME = os.environ.get("COMPUTERNAME", "this PC")
CHECK_EVERY_MS = 2000


class ViewerApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("License Plate Viewer")
        self.geometry("880x440")
        database.init_db()

        self.running = {}        # camera_id -> its (hidden) reader window, on this PC
        self.starting = {}       # camera_id -> {"answer": ...} while connecting
        self.closing = False
        self._cameras, self._live, self._controls = database.list_cameras(), {}, {}
        self._fetching = False

        top = ttk.Frame(self, padding=(10, 10, 10, 0))
        top.pack(fill="x")
        ttk.Button(top, text="Start a camera...",
                   command=lambda: self.start_with_window(None)).pack(side="left")
        self.show_video = tk.BooleanVar(value=False)      # off by default
        ttk.Checkbutton(top, text="Show live video when starting",
                        variable=self.show_video).pack(side="left", padx=12)

        body = ttk.Frame(self, padding=10)
        body.pack(fill="both", expand=True)
        columns = (("camera_number", "Camera #", 80), ("ip_address", "IP address", 160),
                   ("description", "Description", 220), ("status", "Reader", 300))
        self.tree = ttk.Treeview(body, columns=[c[0] for c in columns],
                                 show=("tree", "headings"), selectmode="browse")
        self.tree.heading("#0", text="Live")
        self.tree.column("#0", width=50, stretch=False, anchor="center")
        for key, heading, width in columns:
            self.tree.heading(key, text=heading)
            self.tree.column(key, width=width, anchor="w")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", self.double_click)

        buttons = ttk.Frame(body, padding=(0, 8, 0, 0))
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Start", command=self.start_selected).pack(side="left")
        ttk.Button(buttons, text="Stop", command=self.stop_selected).pack(side="left", padx=6)
        ttk.Button(buttons, text="Show / hide video",
                   command=self.toggle_video_selected).pack(side="left")
        ttk.Label(body, foreground="gray", wraplength=840, justify="left", text=(
            "Double-click a camera to start or stop it. \u2714 = a plate reader is "
            "getting pictures from it right now (on any PC). Plates are saved to the "
            "database; alerts appear in the User and Admin programs, not here.")
        ).pack(anchor="w", pady=(6, 0))

        self._icons = {True: _status_icon(True, self), False: _status_icon(False, self)}
        self.protocol("WM_DELETE_WINDOW", self.close)
        self._draw()
        self._tick()

    # ---- The regular check (every 2 seconds) ------------------------------

    def _tick(self):
        """Read the database in the background (so a slow network can't
        freeze the window), act on Start/Stop requests, redraw the list."""
        if not self._fetching:
            self._fetching = True
            threading.Thread(target=self._fetch, daemon=True).start()
        try:
            self._carry_out_requests()
        except Exception as exc:         # e.g. shared drive briefly unreachable
            print(f"Couldn't check camera requests ({exc}).")
        self._draw()
        self.after(CHECK_EVERY_MS, self._tick)

    def _fetch(self):
        try:
            self._cameras = database.list_cameras()
            self._live = database.live_cameras()
            self._controls = database.camera_controls()
        except Exception:
            pass                         # keep the last answer
        finally:
            self._fetching = False

    def _carry_out_requests(self):
        for camera in self._cameras:
            cid, number = camera["camera_id"], camera["camera_number"]
            control = self._controls.get(cid)
            wanted = bool(control and control["wanted"])
            if cid in self.running:
                if control is not None and not wanted:
                    self.running[cid].stop()          # asked to stop
            elif cid in self.starting:
                self._finish_starting(cid, number)
            elif wanted and control["viewer_pc"] in (None, ME):
                live_pc = self._live.get(cid)
                if live_pc and live_pc != ME:
                    database.release_camera(cid, ME, stop=True,
                                            message=f"Already being read on {live_pc}.")
                elif database.claim_camera(cid, ME):
                    self._begin_starting(cid, number)

    def _begin_starting(self, cid, number):
        """Connect using the remembered password, in the background."""
        state = self.starting[cid] = {"answer": None}

        def connect():
            try:
                state["answer"] = ("ok", video_launcher.saved_start_details(number))
            except Exception as exc:
                state["answer"] = ("problem", str(exc))
        threading.Thread(target=connect, daemon=True).start()

    def _finish_starting(self, cid, number):
        answer = self.starting[cid]["answer"]
        if answer is None:
            return                       # still connecting
        del self.starting[cid]
        if answer[0] == "problem":
            database.release_camera(cid, ME, message=answer[1], stop=True)
            return
        url, user, password = answer[1]
        window = video_launcher.start_camera_now(
            self, number, url, user, password, self.show_video.get(),
            show_results=False, hidden=True)
        self._adopt(cid, window)

    def _adopt(self, cid, window):
        """Keep track of a reader started here."""
        if window is None:
            database.release_camera(cid, ME, message="Couldn't start the reader.", stop=True)
            return
        self.running[cid] = window
        window.on_finished = lambda: self._reader_ended(cid, window)

    def _reader_ended(self, cid, window):
        """A reader started here has stopped (asked to, or with a problem)."""
        self.running.pop(cid, None)
        problem = window.error_message()
        try:
            if self.closing:
                database.release_camera(cid, ME)          # keep the request
            else:
                database.release_camera(cid, ME, message=problem or None, stop=True)
        except Exception:
            pass
        window.destroy()

    # ---- Drawing the list ----------------------------------------------------

    def _draw(self):
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for c in self._cameras:
            cid = c["camera_id"]
            live_pc = self._live.get(cid)
            status = reader_status(live_pc, self._controls.get(cid))
            if cid in self.starting:
                status = "Connecting..."
            elif cid in self.running:
                hidden = self.running[cid].hide_file and os.path.exists(self.running[cid].hide_file)
                status = (f"Live (on {live_pc})" if live_pc else "Running here, waiting for pictures...") + \
                         (", video hidden" if hidden else ", video shown")
            self.tree.insert("", "end", iid=str(cid), image=self._icons[live_pc is not None],
                             values=(c["camera_number"], c["ip_address"], c["description"], status))
        for item in selected:
            if self.tree.exists(item):
                self.tree.selection_set(item)

    # ---- Buttons and double-click ------------------------------------------

    def _selected(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("Nothing selected", "Click a camera in the list first.",
                                   parent=self)
            return None
        return int(sel[0])

    def _number(self, cid):
        return next((c["camera_number"] for c in self._cameras if c["camera_id"] == cid), None)

    def double_click(self, event):
        item = self.tree.identify_row(event.y)
        if not item:
            return
        cid = int(item)
        if cid in self.running or cid in self.starting:
            if messagebox.askyesno("Stop camera", f"Stop reading camera #{self._number(cid)}?",
                                   parent=self):
                self.stop(cid)
        else:
            self.start(cid)

    def start_selected(self):
        cid = self._selected()
        if cid is not None:
            self.start(cid)

    def stop_selected(self):
        cid = self._selected()
        if cid is not None:
            self.stop(cid)

    def toggle_video_selected(self):
        cid = self._selected()
        if cid is None:
            return
        if cid not in self.running:
            messagebox.showinfo("Not running here", "That camera isn't running in this "
                                "Viewer.", parent=self)
            return
        self.running[cid].toggle_video()
        self._draw()

    def start(self, cid):
        """Start a camera: straight away with the password remembered on this
        PC, otherwise via the Live camera window (which asks for it)."""
        if cid in self.running or cid in self.starting:
            return
        number = self._number(cid)
        live_pc = self._live.get(cid)
        if live_pc:
            messagebox.showinfo("Already live", f"Camera #{number} is already being read "
                                f"on {live_pc}.", parent=self)
            return
        try:
            remembered = saved_logins.load(number) is not None
        except OSError:
            remembered = False
        if remembered:
            database.request_camera(cid, True)
            if database.claim_camera(cid, ME):
                self._begin_starting(cid, number)
            self._controls = database.camera_controls()
            self._draw()
        else:
            self.start_with_window(number)

    def start_with_window(self, number):
        """The Live camera window (pick camera, type, login), then start."""
        video_launcher.set_show_video_default(self.show_video.get())
        window = video_launcher.choose_and_watch_camera(
            self, preselect=number, show_results=False, hidden=True)
        if window is None:
            return
        camera = database.get_camera_by_number(window.camera_number)
        cid = camera["camera_id"]
        if cid in self.running:          # already running here: don't double up
            window.stop()
            return
        database.request_camera(cid, True)
        database.claim_camera(cid, ME)
        self._adopt(cid, window)
        self._draw()

    def stop(self, cid):
        database.request_camera(cid, False)
        if cid in self.running:
            self.running[cid].stop()
        self._controls = database.camera_controls()
        self._draw()

    # ---- Closing ---------------------------------------------------------------

    def close(self):
        """Closing the Viewer stops its cameras, after asking. Cameras that
        were asked for by the User/Admin programs are still wanted, so they
        start again when a Viewer is next open (here or on another PC)."""
        if self.running and not messagebox.askyesno(
                "Cameras running", f"{len(self.running)} camera(s) are running in this "
                "Viewer. Stop them and close?\n\nThey will start again automatically "
                "the next time a Viewer is open.", parent=self):
            return
        self.closing = True
        for cid, window in list(self.running.items()):
            window.stop()                # asks each reader to finish and save
            try:
                database.release_camera(cid, ME)          # keep the request
            except Exception:
                pass
        self.destroy()


if __name__ == "__main__":
    ViewerApp().mainloop()
