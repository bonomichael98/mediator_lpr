"""
alert_watcher.py
----------------
Raises the flagged-plate pop-up and sound on THIS PC whenever a flagged
plate is saved by ANY PC sharing the database.

HOW IT WORKS
Every 2 seconds the user program (and the admin program, if its "Pop-up
and sound alerts on this PC" box is ticked) asks the shared database:
"any flagged reads newer than the last one I saw?" Each new one gets the
usual alert (alerts.py): the pop-up with notes and photos, plus the sound.

Only reads saved after the program opened are alerted, so opening a
program doesn't replay old alerts.

ONE ALERT PER PC
If the user and admin programs are both open on one PC, only one of them
alerts. Before alerting, a program "claims" the read by creating a small
marker file in this PC's own folder (%LOCALAPPDATA%); whichever creates
it first does the alert, and the other skips it.

PER-PC SETTING
Whether the admin program alerts is saved in this PC's own folder too, not
on the shared drive, so each PC decides for itself.
"""

import json
import os
import threading
import time
from pathlib import Path

import alerts
import database

CHECK_EVERY_MS = 2000
# This PC's own folder (not shared): per-PC settings and alert markers.
LOCAL_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "License plate project"
_SETTINGS_FILE = LOCAL_DIR / "this_pc.json"
_MARKERS = LOCAL_DIR / "alerted"


def _load_local() -> dict:
    try:
        return json.loads(_SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def admin_alerts_on() -> bool:
    """Does the admin program on this PC raise alerts? (Default: yes.)"""
    return bool(_load_local().get("admin_alerts", True))


def set_admin_alerts(on: bool) -> None:
    settings = _load_local()
    settings["admin_alerts"] = bool(on)
    LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    _SETTINGS_FILE.write_text(json.dumps(settings, indent=4), encoding="utf-8")


def _claim(read_id: int) -> bool:
    """True if this program is the first on this PC to alert for read_id."""
    _MARKERS.mkdir(parents=True, exist_ok=True)
    try:
        # O_EXCL: creating the file fails if it already exists, and Windows
        # guarantees only one program can win.
        os.close(os.open(_MARKERS / f"{read_id}", os.O_CREAT | os.O_EXCL))
        return True
    except FileExistsError:
        return False


def _tidy_markers() -> None:
    """Delete marker files older than two days (they're only needed briefly)."""
    cutoff = time.time() - 2 * 24 * 3600
    for marker in _MARKERS.glob("*"):
        try:
            if marker.stat().st_mtime < cutoff:
                marker.unlink()
        except OSError:
            pass


class AlertWatcher:
    """Checks the database every few seconds, from a Tkinter window.

    window  - the program's main window (its timer drives the checks)
    enabled - function returning True if alerts are wanted right now
    """

    def __init__(self, window, enabled=lambda: True):
        self.window, self.enabled = window, enabled
        self.last_seen = None          # newest read number already handled
        self._busy = False
        try:
            _tidy_markers()
        except OSError:
            pass
        self._start_from_now()
        window.after(CHECK_EVERY_MS, self._tick)

    def _start_from_now(self):
        try:
            self.last_seen = database.latest_read_id()
        except Exception as exc:       # shared drive not reachable right now
            print(f"Alert check: database not reachable ({exc}). Will retry.")

    def _tick(self):
        """Runs every CHECK_EVERY_MS. The database is read in the background
        so a slow network can't freeze the window."""
        if not self._busy:
            self._busy = True
            threading.Thread(target=self._check, daemon=True).start()
        try:
            self.window.after(CHECK_EVERY_MS, self._tick)
        except Exception:
            pass                       # the window has been closed

    def _check(self):
        try:
            if self.last_seen is None:
                self._start_from_now()
                return
            for row in database.flagged_reads_after(self.last_seen):
                self.last_seen = row["read_id"]
                # Reads are still marked as seen while alerts are off, so
                # switching them on later doesn't replay old ones.
                if self.enabled() and _claim(row["read_id"]):
                    self._alert(row)
        except Exception as exc:
            print(f"Alert check failed ({exc}). Will retry.")
        finally:
            self._busy = False

    @staticmethod
    def _alert(row):
        """Raise the usual pop-up and sound for one flagged read."""
        flag_plate = row["flag_plate"] or row["plate_text"]
        flag_row = {"flag_id": row["flag_id"], "plate_text": flag_plate,
                    "name": row["flag_name"],
                    "notes": row["flag_notes"] if row["flag_id"] is not None
                    else "(This plate has since been removed from the flagged list.)"}
        camera = (f"#{row['camera_number']} {row['camera_description'] or ''}".strip()
                  if row["camera_number"] else "(unknown camera)")
        alerts.flagged_plate_alert(
            row["plate_text"], flag_row, camera, row["read_time"],
            # Read exactly as the flagged plate, or only close to it?
            exact=row["plate_text"] == flag_plate,
            flag_photo=database.get_flagged_photo(row["flag_id"]) if row["flag_id"] else None,
            read_photo=database.get_photo(row["read_id"]))
