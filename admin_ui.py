"""
admin_ui.py
-----------
The administrator screen: everything in one place. Five tabs:

  0. Search     - the same plate search screen users get (from user_ui.py)
  1. Retention  - change how many days plate reads are kept (default 14),
                  and run the clean-up immediately if wanted. Also
                  switches automatic backups of flagged plates on or off.
  2. Cameras    - add / edit / delete rows in the cameras table.
  3. Flagged    - add / edit / delete plates on the watch list, each with
                  an optional photo that is shown in the alert
                  (someone has to be able to maintain the list, so it's
                  included here too).
  4. Alert sound- choose and test the MP3 played for flagged plates.

Plus two buttons at the top right: "Process video..." reads the plates in
a video file, and "Live camera..." reads them from an IP camera.

THE USER PROGRAM (user_ui.py) is this same window with fewer powers
(role="user"): Search, Flagged plates (full editing), Cameras (view only),
and the Process video / Live camera buttons. No Retention or Alert sound
tabs, and Process video can only use cameras that already exist.

How editing works on the Cameras and Flagged tabs:
  * Click a row in the list -> its values appear in the boxes below.
  * Change the boxes and press "Save changes" to update that row,
    or press "Add new" to add the boxes' contents as a new row.

PASSWORD: the admin program asks for a password when it opens (default
"admin"; see admin_password.py). Change it with "Change password..." at the
top. The user program doesn't ask for one.

Run with:   python admin_ui.py
"""

import io
import shutil
import sqlite3
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk, filedialog, messagebox

from PIL import Image, ImageOps, ImageTk

import admin_password
import alert_watcher
import alerts
import backup
import config
import database
import saved_logins
from user_ui import SearchPanel
from video_launcher import choose_and_process_video, choose_and_watch_camera
from video_results_window import VideoResultsWindow


class AdminApp(tk.Tk):
    """The main window.

    role="admin" - everything (python admin_ui.py)
    role="user"  - the restricted user program (python user_ui.py)
    """

    def __init__(self, role: str = "admin"):
        super().__init__()
        self.is_admin = role == "admin"
        self.title("License Plate System - Administration" if self.is_admin
                    else "License Plate System")
        self.geometry("1180x680")    # wide enough for the search tab
        database.init_db()
        database.purge_old_reads()   # keep the retention rule enforced

        # Top bar: pick a video and run process_video.py --show on it
        # (see video_launcher.py). When it finishes, the search results and
        # camera list refresh (a new camera number may have been created).
        top = ttk.Frame(self, padding=(8, 8, 8, 0))
        top.pack(fill="x")
        ttk.Button(top, text="Process video...",
                   command=lambda: choose_and_process_video(
                       self, on_finished=self.after_video_processed,
                       allow_new_camera=self.is_admin)
                   ).pack(side="right")
        ttk.Button(top, text="Live camera...",
                   command=lambda: choose_and_watch_camera(
                       self, on_finished=self.after_video_processed)
                   ).pack(side="right", padx=4)
        if self.is_admin:
            ttk.Button(top, text="Change password...",
                       command=self.change_password).pack(side="left")
            # Whether THIS PC's admin program raises flagged-plate alerts.
            # Saved per PC (alert_watcher.py), not on the shared drive.
            self.alerts_var = tk.BooleanVar(value=alert_watcher.admin_alerts_on())
            ttk.Checkbutton(top, text="Pop-up and sound alerts on this PC",
                            variable=self.alerts_var,
                            command=lambda: alert_watcher.set_admin_alerts(
                                self.alerts_var.get())
                            ).pack(side="left", padx=12)

        # Watch the shared database for new flagged plates from any PC. The
        # user program always alerts; the admin program only when ticked.
        self.alert_watcher = alert_watcher.AlertWatcher(
            self, enabled=(lambda: self.alerts_var.get()) if self.is_admin
            else (lambda: True))

        tabs = ttk.Notebook(self)
        tabs.pack(fill="both", expand=True, padx=8, pady=8)

        # Tab 0: the same search screen users get (SearchPanel from
        # user_ui.py), without its own Process video button since the
        # admin window has one at the top.
        self.search = SearchPanel(tabs, show_process_button=False)
        tabs.add(self.search, text="Search")

        # Users don't get the Retention and Alert sound tabs at all, and the
        # Cameras tab is view-only for them.
        if self.is_admin:
            tabs.add(self._build_retention_tab(tabs), text="Retention")
        tabs.add(self._build_camera_tab(tabs), text="Cameras")
        tabs.add(self._build_flagged_tab(tabs), text="Flagged plates")
        if self.is_admin:
            tabs.add(self._build_sound_tab(tabs), text="Alert sound")

        # Switching back to the Search tab re-runs the search, so changes
        # made on the other tabs (e.g. edited notes) show up straight away.
        tabs.bind("<<NotebookTabChanged>>", lambda e: self.search.run_search()
                  if tabs.index("current") == 0 else None)
        self.protocol("WM_DELETE_WINDOW", self.close)

    def close(self):
        """Closing the program also ends the plate readers it started (their
        windows close with it, and there's no console to stop them from)."""
        running = [w for w in self.winfo_children()
                   if isinstance(w, VideoResultsWindow) and w.process.poll() is None]
        if running and not messagebox.askyesno(
                "Still reading plates", f"{len(running)} video(s) or camera(s) started "
                "here are still being read. Stop them and close?", parent=self):
            return
        for window in running:
            window.stop()                # asks each reader to finish and save
        self.destroy()

    def change_password(self):
        """Window to change the admin password."""
        dialog = tk.Toplevel(self)
        dialog.title("Change admin password")
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()
        form = ttk.Frame(dialog, padding=14)
        form.pack()
        boxes = {}
        for row, (key, label) in enumerate([("current", "Current password:"),
                                            ("new", "New password:"),
                                            ("again", "New password again:")]):
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", pady=3)
            boxes[key] = ttk.Entry(form, show="\u2022", width=30)
            boxes[key].grid(row=row, column=1, padx=(8, 0), pady=3)
        boxes["current"].focus_set()
        problem = ttk.Label(form, foreground="#b00020", wraplength=330)
        problem.grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 0))

        def save():
            new = boxes["new"].get()
            if not admin_password.check(boxes["current"].get()):
                problem.config(text="The current password is wrong.")
            elif new != boxes["again"].get():
                problem.config(text="The two new passwords don't match.")
            elif admin_password.problem_with(new):
                problem.config(text=admin_password.problem_with(new))
            else:
                admin_password.set_password(new)
                dialog.destroy()
                messagebox.showinfo("Password changed", "The admin password has "
                                    "been changed. Use it next time you open the "
                                    "admin program.", parent=self)

        buttons = ttk.Frame(form)
        buttons.grid(row=4, column=0, columnspan=2, pady=(12, 0))
        ttk.Button(buttons, text="Save", command=save).pack(side="left", padx=4)
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="left")
        dialog.bind("<Return>", lambda e: save())

    def after_video_processed(self):
        """Called when a video finishes: refresh everything that may change."""
        self.search.run_search()
        self.refresh_cameras()

    # =====================================================================
    # Tab 1: Retention period
    # =====================================================================

    def _build_retention_tab(self, parent):
        frame = ttk.Frame(parent, padding=20)

        ttk.Label(frame, text="Keep plate reads for this many days:",
                  font=("Segoe UI", 11)).grid(row=0, column=0, sticky="w")
        self.retention_var = tk.IntVar(value=config.get_retention_days())
        ttk.Spinbox(frame, from_=1, to=3650, textvariable=self.retention_var,
                    width=8).grid(row=0, column=1, padx=10)
        ttk.Button(frame, text="Save", command=self.save_retention).grid(row=0, column=2)

        ttk.Label(frame, foreground="gray", wraplength=600, justify="left", text=(
            "Reads older than this are deleted automatically when the reader, "
            "the search screen or this screen starts, and every hour while the "
            "reader runs. Flagged plates and cameras are never auto-deleted."
        )).grid(row=1, column=0, columnspan=3, sticky="w", pady=(10, 20))

        ttk.Button(frame, text="Run clean-up now",
                   command=self.purge_now).grid(row=2, column=0, sticky="w")

        # ---- Backup of flagged plates (see backup.py) ----
        ttk.Separator(frame).grid(row=3, column=0, columnspan=3, sticky="ew", pady=20)
        self.backup_var = tk.BooleanVar(value=backup.is_enabled())
        ttk.Checkbutton(frame, text="Automatically back up flagged plates",
                        variable=self.backup_var, command=self.toggle_backup
                        ).grid(row=4, column=0, columnspan=3, sticky="w")
        self.backup_folder_label = ttk.Label(frame, wraplength=700, justify="left")
        self.backup_folder_label.grid(row=5, column=0, columnspan=3, sticky="w", pady=(10, 2))
        self.backup_status = ttk.Label(frame, wraplength=700, justify="left")
        self.backup_status.grid(row=6, column=0, columnspan=3, sticky="w", pady=(0, 10))
        buttons = ttk.Frame(frame)
        buttons.grid(row=7, column=0, columnspan=3, sticky="w")
        ttk.Button(buttons, text="Change location...",
                   command=self.change_backup_folder).pack(side="left")
        ttk.Button(buttons, text="Back up now",
                   command=self.backup_now).pack(side="left", padx=6)
        ttk.Label(frame, foreground="gray", wraplength=700, justify="left", text=(
            "Saves each flagged read with its photo, and the flagged plates list, "
            "as files you can open in Excel. A separate drive is safest. Backups "
            "are kept after the clean-up deletes the originals, so delete old ones "
            "yourself. If a backup fails, old flagged reads are not cleaned up "
            "until one works."
        )).grid(row=8, column=0, columnspan=3, sticky="w", pady=(12, 0))
        self.refresh_backup_labels()
        return frame

    def refresh_backup_labels(self, problem=""):
        folder = backup.chosen_folder()
        self.backup_folder_label.config(text=f"Location: {folder or '(none chosen yet)'}")
        if not problem and backup.is_enabled() and not Path(folder).is_dir():
            problem = "the location can't be found. Is the drive connected?"
        if problem:
            self.backup_status.config(text=f"Backup problem: {problem}", foreground="#b00020")
        else:
            self.backup_status.config(
                text=f"Last backup: {backup.last_backup_time() or 'never'}",
                foreground="black")

    def _try_backup(self, folder) -> bool:
        """Back up to a folder, showing a message if it doesn't work."""
        try:
            self.backup_added = backup.run_backup(folder)
            return True
        except PermissionError as exc:
            problem = ("a file or folder can't be written. If the backup is open in "
                       f"Excel, close it and try again. ({exc})")
        except Exception as exc:
            problem = str(exc)
        self.refresh_backup_labels(problem)
        messagebox.showerror("Backup didn't work", problem, parent=self)
        return False

    def toggle_backup(self):
        """The checkbox. Switching on makes a first backup straight away."""
        folder = backup.chosen_folder()
        if self.backup_var.get():
            if not folder:
                folder = self._ask_backup_folder()
            if not folder or not self._try_backup(folder):
                self.backup_var.set(False)      # cancelled or failed: stay off
                return
        backup.save_choices(self.backup_var.get(), folder)
        self.refresh_backup_labels()

    def _ask_backup_folder(self) -> str:
        return filedialog.askdirectory(
            parent=self, title="Choose where to save backups", mustexist=True,
            initialdir=backup.chosen_folder() or None)

    def change_backup_folder(self):
        folder = self._ask_backup_folder()
        if not folder:
            return
        # Prove the new place works before switching to it.
        if backup.is_enabled() and not self._try_backup(folder):
            return
        old = backup.chosen_folder()
        backup.save_choices(backup.is_enabled(), folder)
        self.refresh_backup_labels()
        if old and Path(old) != Path(folder):
            messagebox.showinfo(
                "Location changed", "New backups will go to:\n" + folder +
                "\n\nEarlier backups were left in:\n" + old, parent=self)

    def backup_now(self):
        folder = backup.chosen_folder()
        if not folder:
            folder = self._ask_backup_folder()
            if not folder:
                return
            backup.save_choices(backup.is_enabled(), folder)
        if self._try_backup(folder):
            self.refresh_backup_labels()
            messagebox.showinfo("Backed up", f"Added {self.backup_added} new flagged "
                                f"read(s) to the backup in:\n{folder}", parent=self)

    def save_retention(self):
        try:
            days = int(self.retention_var.get())
            config.set_retention_days(days)
        except (ValueError, tk.TclError) as exc:
            messagebox.showerror("Invalid value", f"Please enter a whole number of days.\n{exc}")
            return
        messagebox.showinfo("Saved", f"Plate reads will be kept for {days} day(s).")

    def purge_now(self):
        days = config.get_retention_days()
        if not messagebox.askyesno(
                "Confirm", f"Permanently delete all plate reads older than {days} day(s)?"):
            return
        removed = database.purge_old_reads(days)
        messagebox.showinfo("Done", f"Deleted {removed} read(s).")

    # =====================================================================
    # Shared helper: a list on top and an edit form underneath
    # =====================================================================

    def _build_editor(self, parent, columns, fields):
        """Builds the list + form layout used by the Cameras and Flagged tabs.

        columns - list of (column_key, heading, width) for the list
        fields  - list of (field_key, label, multiline?) for the form
        Returns (frame, tree, entries) where entries maps field_key -> widget.
        """
        frame = ttk.Frame(parent, padding=10)

        tree = ttk.Treeview(frame, columns=[c[0] for c in columns],
                            show="headings", height=10)
        for key, heading, width in columns:
            tree.heading(key, text=heading)
            tree.column(key, width=width, anchor="w")
        tree.pack(fill="both", expand=True)

        form = ttk.Frame(frame, padding=(0, 10, 0, 0))
        form.pack(fill="x")
        entries = {}
        for row, (key, label, multiline) in enumerate(fields):
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="nw", pady=2)
            widget = tk.Text(form, height=4, width=60, wrap="word") if multiline \
                else ttk.Entry(form, width=60)
            widget.grid(row=row, column=1, sticky="w", pady=2, padx=6)
            entries[key] = widget
        return frame, tree, entries

    @staticmethod
    def _get(widget) -> str:
        """Read text from either an Entry or a multi-line Text box."""
        if isinstance(widget, tk.Text):
            return widget.get("1.0", "end").strip()
        return widget.get().strip()

    @staticmethod
    def _set(widget, value) -> None:
        """Put text into either an Entry or a multi-line Text box."""
        if isinstance(widget, tk.Text):
            widget.delete("1.0", "end")
            widget.insert("1.0", value or "")
        else:
            widget.delete(0, "end")
            widget.insert(0, value or "")

    @staticmethod
    def _selected_id(tree):
        """The database id of the highlighted row (or None)."""
        sel = tree.selection()
        return int(sel[0]) if sel else None

    # =====================================================================
    # Tab 2: Cameras (Table 3)
    # =====================================================================

    def _build_camera_tab(self, parent):
        frame, self.cam_tree, self.cam_fields = self._build_editor(
            parent,
            columns=[("camera_number", "Camera #", 90),
                     ("ip_address", "IP address", 180),
                     ("description", "Description", 380),
                     ("status", "Reader", 200)],
            fields=[("camera_number", "Camera number:", False),
                    ("ip_address", "IP address:", False),
                    ("description", "Description:", False)],
        )
        buttons = ttk.Frame(frame, padding=(0, 8, 0, 0))
        buttons.pack(fill="x")
        # Both programs can ask a Viewer (on any PC) to start or stop the
        # selected camera.
        ttk.Button(buttons, text="Stop on Viewer",
                   command=lambda: self.viewer_request(False)).pack(side="right")
        ttk.Button(buttons, text="Start on Viewer",
                   command=lambda: self.viewer_request(True)).pack(side="right", padx=6)
        if self.is_admin:
            ttk.Button(buttons, text="Add new", command=self.camera_add).pack(side="left")
            ttk.Button(buttons, text="Save changes", command=self.camera_update).pack(side="left", padx=6)
            ttk.Button(buttons, text="Delete", command=self.camera_delete).pack(side="left")
        else:
            # View only: the boxes show the details but can't be typed in.
            for widget in self.cam_fields.values():
                widget.config(state="readonly")
            ttk.Label(buttons, foreground="gray", text=(
                "View only. Ask an administrator to add or change cameras.")
            ).pack(side="left")

        # Live indicator: a green check or red X in the first column.
        # show="tree headings" adds that narrow first column ("#0").
        self.cam_tree.configure(show=("tree", "headings"))
        self.cam_tree.heading("#0", text="Live")
        self.cam_tree.column("#0", width=50, stretch=False, anchor="center")
        self._live_icons = {True: _status_icon(True, self), False: _status_icon(False, self)}
        self._live = {}                  # camera_id -> PC name, from the database
        self._controls = {}              # camera_id -> Start/Stop on Viewer request
        ttk.Label(frame, foreground="gray", text=(
            "\u2714 = a plate reader is getting pictures from this camera right now "
            "(on any PC).  \u2716 = no reader running, or it has lost the camera. "
            "Updates every few seconds.")).pack(anchor="w", pady=(4, 0))

        self.cam_tree.bind("<<TreeviewSelect>>", self.camera_selected)
        self.refresh_cameras()
        self.after(1000, self._check_live)
        return frame

    def _check_live(self):
        """Every few seconds: ask the database which cameras are live. The
        database is read in the background so a slow network can't freeze
        the window; the answer is shown on the next tick."""
        def ask():
            try:
                self._live = database.live_cameras()
                self._controls = database.camera_controls()
            except Exception:
                pass                     # keep showing the last answer
        threading.Thread(target=ask, daemon=True).start()
        self._show_live()
        self.after(config.LIVE_SIGNAL_SECONDS * 1000 // 2, self._check_live)

    def _show_live(self):
        for item in self.cam_tree.get_children():
            pc = self._live.get(int(item))
            self.cam_tree.item(item, image=self._live_icons[pc is not None])
            self.cam_tree.set(item, "status", reader_status(pc, self._controls.get(int(item))))

    def viewer_request(self, run: bool):
        """The "Start on Viewer" / "Stop on Viewer" buttons."""
        camera_id = self._selected_id(self.cam_tree)
        if camera_id is None:
            messagebox.showwarning("Nothing selected", "Click a camera in the list first.",
                                   parent=self)
            return
        control = self._controls.get(camera_id)
        live_pc = self._live.get(camera_id)
        if not run and live_pc and not (control and control["viewer_pc"]):
            messagebox.showinfo(
                "Not run by a Viewer", f"This camera is being read on {live_pc} from "
                "a User or Admin program's Live camera window. Stop it there.",
                parent=self)
            return
        database.request_camera(camera_id, run)
        self._controls = database.camera_controls()
        self._show_live()

    def refresh_cameras(self):
        self.cam_tree.delete(*self.cam_tree.get_children())
        for cam in database.list_cameras():
            self.cam_tree.insert("", "end", iid=str(cam["camera_id"]),
                                 values=(cam["camera_number"], cam["ip_address"],
                                         cam["description"], ""))
        self._show_live()

    def camera_selected(self, _event=None):
        values = self.cam_tree.item(self.cam_tree.selection()[0], "values") \
            if self.cam_tree.selection() else None
        if values:
            for widget, value in zip(self.cam_fields.values(), values):
                # A read-only box ignores changes, so unlock it briefly.
                locked = str(widget.cget("state")) == "readonly"
                if locked:
                    widget.config(state="normal")
                self._set(widget, value)
                if locked:
                    widget.config(state="readonly")

    def _camera_form(self):
        data = {k: self._get(w) for k, w in self.cam_fields.items()}
        if not data["camera_number"]:
            messagebox.showwarning("Missing", "Camera number is required.")
            return None
        return data

    def camera_add(self):
        data = self._camera_form()
        if data:
            try:
                database.add_camera(**data)
            except sqlite3.IntegrityError:
                messagebox.showerror("Duplicate", "That camera number already exists.")
            self.refresh_cameras()

    def camera_update(self):
        camera_id = self._selected_id(self.cam_tree)
        data = self._camera_form()
        if camera_id is None:
            messagebox.showwarning("Nothing selected", "Click a camera in the list first.")
        elif data:
            old_number = next((c["camera_number"] for c in database.list_cameras()
                               if c["camera_id"] == camera_id), None)
            try:
                database.update_camera(camera_id, **data)
            except sqlite3.IntegrityError:
                messagebox.showerror("Duplicate", "That camera number already exists.")
            else:
                # A remembered password follows the camera to its new number.
                try:
                    saved_logins.rename(old_number, data["camera_number"])
                except OSError:
                    pass
            self.refresh_cameras()

    def camera_delete(self):
        camera_id = self._selected_id(self.cam_tree)
        if camera_id is not None and messagebox.askyesno(
                "Confirm", "Delete this camera? Its past reads are kept but "
                           "will no longer show a camera."):
            number = next((c["camera_number"] for c in database.list_cameras()
                           if c["camera_id"] == camera_id), None)
            database.delete_camera(camera_id)
            try:
                saved_logins.forget(number)     # its remembered password too
            except OSError:
                pass
            self.refresh_cameras()

    # =====================================================================
    # Tab 3: Flagged plates (Table 2)
    # =====================================================================

    def _build_flagged_tab(self, parent):
        frame, self.flag_tree, self.flag_fields = self._build_editor(
            parent,
            columns=[("plate_text", "Plate", 100), ("name", "Name", 160),
                     ("photo", "Photo", 60), ("notes", "Notes", 430)],
            fields=[("plate_text", "Plate:", False), ("name", "Name:", False),
                    ("notes", "Notes:", True)],
        )
        buttons = ttk.Frame(frame, padding=(0, 8, 0, 0))
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Add new", command=self.flag_add).pack(side="left")
        ttk.Button(buttons, text="Save changes", command=self.flag_update).pack(side="left", padx=6)
        ttk.Button(buttons, text="Delete", command=self.flag_delete).pack(side="left")

        ttk.Button(buttons, text="Clear form", command=self.flag_clear).pack(side="left", padx=6)

        # Photo: a preview to the right of the boxes, with its two buttons.
        # Like the boxes, changes are stored by "Add new" / "Save changes".
        self.flag_photo = None            # JPEG bytes shown in the preview
        self.flag_photo_owner = None      # which saved entry it came from
        photo_area = ttk.Frame(self.flag_fields["plate_text"].master)
        photo_area.grid(row=0, column=2, rowspan=3, sticky="nw", padx=(20, 0))
        self.flag_photo_label = ttk.Label(photo_area, anchor="center")
        self.flag_photo_label.pack(side="left", padx=(0, 10))
        photo_buttons = ttk.Frame(photo_area)
        photo_buttons.pack(side="left", anchor="n")
        ttk.Button(photo_buttons, text="Choose photo...",
                   command=self.flag_choose_photo).pack(fill="x")
        ttk.Button(photo_buttons, text="Remove photo",
                   command=lambda: self.flag_show_photo(None)).pack(fill="x", pady=4)

        self.flag_tree.bind("<<TreeviewSelect>>", self.flag_selected)
        self.flag_show_photo(None)
        self.refresh_flags()
        return frame

    def refresh_flags(self):
        self.flag_tree.delete(*self.flag_tree.get_children())
        for f in database.list_flagged_plates():
            self.flag_tree.insert("", "end", iid=str(f["flag_id"]),
                                  values=(f["plate_text"], f["name"],
                                          "Yes" if f["has_photo"] else "", f["notes"]))

    def flag_selected(self, _event=None):
        """A row was clicked: show its details in the boxes."""
        flag_id = self._selected_id(self.flag_tree)
        for f in database.list_flagged_plates():
            if f["flag_id"] == flag_id:
                for key, widget in self.flag_fields.items():
                    self._set(widget, f[key])
                self.flag_show_photo(database.get_flagged_photo(flag_id), owner=flag_id)

    def flag_clear(self):
        """Empty the boxes, ready for a new plate."""
        self.flag_tree.selection_set(())
        for widget in self.flag_fields.values():
            self._set(widget, "")
        self.flag_show_photo(None)

    def flag_show_photo(self, jpeg, owner=None):
        """Show a photo in the preview (None = no photo)."""
        self.flag_photo, self.flag_photo_owner = jpeg, owner
        if jpeg:
            picture = Image.open(io.BytesIO(jpeg))
            picture.thumbnail((200, 130))
            self._flag_preview = ImageTk.PhotoImage(picture)
            self.flag_photo_label.config(image=self._flag_preview, text="")
        else:
            self.flag_photo_label.config(image="", text="(no photo)")

    def flag_choose_photo(self):
        path = filedialog.askopenfilename(
            parent=self, title="Choose a photo",
            filetypes=[("Pictures", "*.jpg *.jpeg *.png *.bmp *.webp *.gif *.tif *.tiff"),
                       ("All files", "*.*")])
        if not path:
            return
        try:
            # Turn phone photos the right way up, and shrink large ones so
            # the database stays small. The original file isn't changed.
            picture = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
            picture.thumbnail((1000, 1000))
            small = io.BytesIO()
            picture.save(small, "JPEG", quality=88)
        except Exception:
            messagebox.showerror("Can't use that photo", "That file couldn't be opened as "
                                 "a picture. Try a JPG or PNG.", parent=self)
            return
        self.flag_show_photo(small.getvalue())

    def _flag_form(self):
        data = {k: self._get(w) for k, w in self.flag_fields.items()}
        if not database.normalize_plate(data["plate_text"]):
            messagebox.showwarning("Missing", "Plate is required.")
            return None
        return data

    def flag_add(self):
        data = self._flag_form()
        if not data:
            return
        photo = self.flag_photo
        # The preview may still show the photo of the row that was clicked.
        # Make sure it isn't attached to a different plate by accident.
        if photo and self.flag_photo_owner is not None and not messagebox.askyesno(
                "Use this photo?", "The photo shown belongs to the plate you selected. "
                "Use it for the new plate as well?", parent=self):
            photo = None
        try:
            flag_id = database.add_flagged_plate(**data)
        except sqlite3.IntegrityError:
            messagebox.showerror("Duplicate", "That plate is already flagged.")
            return
        database.set_flagged_photo(flag_id, photo)
        self.refresh_flags()
        self.flag_clear()

    def flag_update(self):
        flag_id = self._selected_id(self.flag_tree)
        if flag_id is None:
            messagebox.showwarning("Nothing selected", "Click a plate in the list first.")
            return
        data = self._flag_form()
        if not data:
            return
        try:
            database.update_flagged_plate(flag_id, **data)
        except sqlite3.IntegrityError:
            messagebox.showerror("Duplicate", "That plate is already flagged.")
            return
        database.set_flagged_photo(flag_id, self.flag_photo)
        self.refresh_flags()
        self.flag_tree.selection_set(str(flag_id))    # keep it selected

    def flag_delete(self):
        flag_id = self._selected_id(self.flag_tree)
        if flag_id is not None and messagebox.askyesno(
                "Confirm", "Remove this plate from the watch list?"):
            database.delete_flagged_plate(flag_id)
            self.refresh_flags()
            self.flag_clear()

    # =====================================================================
    # Tab 4: Alert sound
    # =====================================================================

    def _build_sound_tab(self, parent):
        frame = ttk.Frame(parent, padding=20)
        self.sound_stop = None       # signal that stops the test sound
        self.sound_thread = None     # the background test playback

        ttk.Label(frame, text="Sound played when a flagged plate is seen:",
                  font=("Segoe UI", 11)).pack(anchor="w")
        self.sound_label = ttk.Label(frame)
        self.sound_label.pack(anchor="w", pady=(6, 12))

        buttons = ttk.Frame(frame)
        buttons.pack(anchor="w")
        ttk.Button(buttons, text="Choose MP3...",
                   command=self.choose_sound).pack(side="left")
        ttk.Button(buttons, text="Test sound",
                   command=self.test_sound).pack(side="left", padx=6)
        ttk.Button(buttons, text="Stop",
                   command=self.stop_sound).pack(side="left")

        ttk.Label(frame, foreground="gray", wraplength=600, justify="left", text=(
            "The MP3 you choose is copied into the project folder, so the "
            "original can be moved or deleted. The sound stops when OK is "
            "clicked on the alert. If the MP3 can't be played, the alert "
            "beeps instead."
        )).pack(anchor="w", pady=(16, 0))
        self.refresh_sound_label()
        return frame

    def refresh_sound_label(self):
        # The copy is always called alert_sound.mp3, so the original file
        # name is remembered in settings.json just to show it here.
        if config.ALERT_SOUND_PATH.exists():
            name = config.load_settings().get("alert_sound_name", "Default alarm")
        else:
            name = "(no MP3 found - alerts will beep)"
        self.sound_label.config(text=f"Current sound: {name}")

    def choose_sound(self):
        path = filedialog.askopenfilename(
            parent=self, title="Choose an alert sound",
            filetypes=[("MP3 files", "*.mp3")])
        if path:
            self.set_sound(path)

    def set_sound(self, path):
        """Copy the chosen MP3 into the project, once we know it plays."""
        # A stop signal that is already set makes play_mp3 open the file,
        # start it, and stop at once: a quick check that it works.
        check = threading.Event()
        check.set()
        if not alerts.play_mp3(path, check):
            messagebox.showerror("Can't play that file",
                                 "Windows could not play that MP3, so the "
                                 "current sound was kept.")
            return
        self.stop_sound()
        try:
            if Path(path).resolve() != config.ALERT_SOUND_PATH.resolve():
                shutil.copyfile(path, config.ALERT_SOUND_PATH)
                settings = config.load_settings()
                settings["alert_sound_name"] = Path(path).name
                config.save_settings(settings)
        except OSError as exc:
            messagebox.showerror("Could not save the sound",
                                 f"If an alert is playing, close it and try again.\n\n{exc}")
        self.refresh_sound_label()

    def test_sound(self):
        self.stop_sound()            # don't play two at once
        self.sound_stop = threading.Event()
        # Played in the background so this window doesn't freeze.
        self.sound_thread = threading.Thread(
            target=alerts._play_sound, args=(self.sound_stop,), daemon=True)
        self.sound_thread.start()

    def stop_sound(self):
        if self.sound_stop is not None:
            self.sound_stop.set()
            # Wait a moment for the file to be released, so it can be replaced.
            self.sound_thread.join(timeout=2)


def reader_status(live_pc, control) -> str:
    """The words in the "Reader" column of a camera list."""
    if live_pc:
        return f"Live (on {live_pc})"
    if control is not None and control["wanted"]:
        return (f"Starting on {control['viewer_pc']}'s Viewer..." if control["viewer_pc"]
                else "Waiting for a Viewer to start it...")
    if control is not None and control["message"]:
        return control["message"]
    return "Not live"


def _status_icon(live: bool, window) -> ImageTk.PhotoImage:
    """A small round icon: white check on green, or white X on red.
    window - the window that will show it (an icon belongs to one window)."""
    from PIL import ImageDraw
    big = 64                             # drawn large, then shrunk, for smooth edges
    picture = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(picture)
    draw.ellipse((2, 2, big - 3, big - 3), fill="#1e9e3e" if live else "#d0262f")
    if live:
        draw.line([(17, 34), (28, 45), (48, 21)], fill="white", width=8, joint="curve")
    else:
        draw.line([(21, 21), (43, 43)], fill="white", width=8)
        draw.line([(43, 21), (21, 43)], fill="white", width=8)
    return ImageTk.PhotoImage(picture.resize((16, 16), Image.LANCZOS), master=window)


def ask_for_password() -> bool:
    """The login window shown before the admin program opens.

    Returns True once the right password is entered, False if the window
    is closed or too many wrong passwords are tried.
    """
    MAX_TRIES = 5
    window = tk.Tk()
    window.title("Administration - sign in")
    window.resizable(False, False)
    form = ttk.Frame(window, padding=16)
    form.pack()
    ttk.Label(form, text="Enter the admin password:", font=("Segoe UI", 11)
              ).pack(anchor="w")
    box = ttk.Entry(form, show="\u2022", width=32)
    box.pack(pady=(6, 4), fill="x")
    message = ttk.Label(form, foreground="#b00020", wraplength=280)
    message.pack(anchor="w")
    buttons = ttk.Frame(form)
    buttons.pack(pady=(10, 0))
    ok_button = ttk.Button(buttons, text="Sign in")
    ok_button.pack(side="left", padx=4)
    ttk.Button(buttons, text="Cancel", command=window.destroy).pack(side="left")
    state = {"ok": False, "tries": 0}

    def try_password(_event=None):
        if str(ok_button.cget("state")) == "disabled":
            return                       # still in the short wait
        if admin_password.check(box.get()):
            state["ok"] = True
            window.destroy()
            return
        state["tries"] += 1
        box.delete(0, "end")
        if state["tries"] >= MAX_TRIES:
            messagebox.showerror("Too many tries", "Too many wrong passwords. "
                                 "The admin program will close.", parent=window)
            window.destroy()
            return
        message.config(text=f"Wrong password. {MAX_TRIES - state['tries']} "
                            f"tries left.")
        # A short wait after each wrong try makes guessing slow.
        ok_button.config(state="disabled")
        window.after(1500, lambda: ok_button.config(state="normal"))

    ok_button.config(command=try_password)
    window.bind("<Return>", try_password)
    # Centre it on the screen, on top of other windows.
    window.update_idletasks()
    window.geometry(f"+{(window.winfo_screenwidth() - window.winfo_reqwidth()) // 2}"
                    f"+{(window.winfo_screenheight() - window.winfo_reqheight()) // 3}")
    window.attributes("-topmost", True)
    box.focus_force()
    window.mainloop()
    return state["ok"]


def main():
    if not ask_for_password():
        return
    app = AdminApp()
    if admin_password.is_default():
        # Nudge towards a real password: "admin" is easy to guess.
        def remind():
            if messagebox.askyesno(
                    "Default password", 'You are using the default password '
                    '"admin", which anyone could guess. Change it now?', parent=app):
                app.change_password()
        app.after(400, remind)
    app.mainloop()


if __name__ == "__main__":
    main()
