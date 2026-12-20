"""
backup.py
---------
Copies flagged plate data to a folder chosen on the admin screen's
Retention tab, so it is kept after the automatic clean-up deletes it from
the database.

Inside the chosen folder it makes a "License plate backup" folder with:

  flagged_reads.csv  - one line per flagged plate read (opens in Excel)
  photos/            - the plate photo for each of those lines
  watch_list/        - copies of the flagged plates list (plate, name,
                       notes and photo). A new copy is added whenever it changes, so
                       an entry deleted by mistake can still be found.

WHEN IT RUNS (if switched on)
  * as soon as a flagged plate is saved
  * before every clean-up, so nothing flagged is deleted without a copy
  * when "Back up now" is clicked

Only reads that aren't in the backup yet are added, and nothing in the
backup is ever deleted by this program.
"""

import csv
import hashlib
import io
import os
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import config
import database

READ_COLUMNS = ["read_id", "read_time", "plate", "camera_number",
                "camera_description", "name", "notes", "photo"]


def is_enabled() -> bool:
    return bool(config.load_settings().get("backup_enabled"))


def chosen_folder() -> str:
    return config.load_settings().get("backup_folder", "")


def save_choices(enabled: bool, folder: str) -> None:
    settings = config.load_settings()
    settings["backup_enabled"] = bool(enabled)
    settings["backup_folder"] = folder
    config.save_settings(settings)


@contextmanager
def _one_at_a_time(lock_folder: Path):
    """Make other copies of the program wait their turn.

    The screens and each camera's reader are separate programs, and several
    PCs may share one backup folder. If two backed up at the same moment,
    they could write the same line twice. The lock file sits in the backup
    folder itself, so every PC sees it. Windows releases the lock by itself
    if a program crashes.
    """
    try:
        import msvcrt
    except ImportError:              # not Windows
        yield
        return
    with open(lock_folder / "backup.lock", "a") as lock:
        give_up = time.monotonic() + 15
        while True:
            try:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() > give_up:
                    raise OSError("Another backup is still running.")
                time.sleep(0.2)
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def run_backup(folder: str = None) -> int:
    """Back up now. Returns how many reads were added.

    Raises OSError if it can't be done, e.g. the drive is unplugged.
    """
    folder = folder or chosen_folder()
    # The chosen folder must already exist. If it doesn't, the drive is
    # probably unplugged, and we should say so instead of making a new one.
    if not folder or not Path(folder).is_dir():
        raise OSError(f"The backup location can't be found: {folder or '(none chosen)'}")

    target = Path(folder) / "License plate backup"
    target.mkdir(exist_ok=True)
    with _one_at_a_time(target):
        (target / "photos").mkdir(parents=True, exist_ok=True)
        (target / "watch_list").mkdir(exist_ok=True)
        added = _back_up_reads(target)
        _back_up_watch_list(target)
        (target / "last_backup.txt").write_text(
            f"{datetime.now():%Y-%m-%d %H:%M:%S}", encoding="utf-8")
    return added


def _back_up_reads(target: Path) -> int:
    """Add flagged reads that aren't in flagged_reads.csv yet."""
    file = target / "flagged_reads.csv"
    done = set()
    new_file = not file.exists() or file.stat().st_size == 0
    if not new_file:
        # "utf-8-sig" adds a hidden mark that tells Excel how to show accents.
        with open(file, newline="", encoding="utf-8-sig") as f:
            done = {(r["read_id"], r["read_time"]) for r in csv.DictReader(f)}

    rows = [r for r in database.flagged_reads()
            if (str(r["read_id"]), r["read_time"]) not in done]
    if not rows and not new_file:
        return 0

    with open(file, "a", newline="", encoding="utf-8-sig" if new_file else "utf-8") as f:
        writer = csv.writer(f)
        if new_file:
            writer.writerow(READ_COLUMNS)
        for r in rows:
            photo_name = ""
            jpeg = database.get_photo(r["read_id"])
            if jpeg:
                when = r["read_time"].replace(":", "").replace(" ", "_")
                photo_name = f"photos/{when}_{r['plate_text']}_{r['read_id']}.jpg"
                (target / photo_name).write_bytes(jpeg)
            # The line is written after its photo, so a listed read is
            # always a complete one.
            writer.writerow([r["read_id"], r["read_time"], r["plate_text"],
                             r["camera_number"], r["camera_description"],
                             r["flag_name"], r["flag_notes"], photo_name])
            f.flush()
    return len(rows)


def _back_up_watch_list(target: Path) -> None:
    """Save the flagged plates list, if it changed since the last copy."""
    text = io.StringIO(newline="")
    writer = csv.writer(text)
    writer.writerow(["plate", "name", "notes", "photo"])
    for r in database.list_flagged_plates():
        photo_name = ""
        jpeg = database.get_flagged_photo(r["flag_id"]) if r["has_photo"] else None
        if jpeg:
            # The code in the file name depends on the picture itself, so a
            # changed photo gets a new file and the old one is kept.
            code = hashlib.sha256(jpeg).hexdigest()[:10]
            photo_name = f"photos/{r['plate_text']}_{code}.jpg"
            photo_file = target / "watch_list" / photo_name
            photo_file.parent.mkdir(exist_ok=True)
            if not photo_file.exists() or photo_file.stat().st_size != len(jpeg):
                photo_file.write_bytes(jpeg)
        writer.writerow([r["plate_text"], r["name"], r["notes"], photo_name])
    content = text.getvalue().encode("utf-8-sig")

    copies = sorted((target / "watch_list").glob("flagged_plates_*.csv"))
    if not copies or copies[-1].read_bytes() != content:
        (target / "watch_list" / f"flagged_plates_{datetime.now():%Y-%m-%d_%H%M%S}.csv"
         ).write_bytes(content)


def run_if_enabled() -> bool:
    """The automatic backup. Never stops the program if something is wrong.

    Returns False only if backups are switched on but this one failed.
    """
    if not is_enabled():
        return True
    try:
        run_backup()
        return True
    except Exception as exc:
        print(f"BACKUP FAILED: {exc}")
        return False


def last_backup_time() -> str:
    """When the last successful backup was made, or "" if unknown."""
    try:
        return (Path(chosen_folder()) / "License plate backup" / "last_backup.txt"
                ).read_text(encoding="utf-8").strip()
    except OSError:
        return ""
