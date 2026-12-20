"""
database.py
-----------
Everything that touches the SQL database lives here. The other files never
write SQL themselves; they call the functions below. That keeps the SQL in
one place, so if you later move from SQLite to another database you only
have to change this file.

THE THREE TABLES
================

1. plate_reads  (every plate the system sees)
   read_id     - unique number for each row (created automatically)
   read_time   - date and time the plate was read, "YYYY-MM-DD HH:MM:SS"
   plate_text  - the plate characters, e.g. "ABC1234"
   photo       - JPEG image of the plate, stored as raw bytes (a BLOB)
   camera_id   - which camera saw it -> points to cameras.camera_id
   is_flagged  - 1 if the plate is on the flagged list, 0 if not
   flag_id     - which flagged entry matched -> points to flagged_plates.flag_id
                 (empty/NULL when is_flagged is 0)

2. flagged_plates  (the "watch list")
   flag_id     - unique number for each row
   plate_text  - the plate to watch for. You asked for name and notes; a
                 plate column is also needed so the program knows WHICH
                 plate the name/notes belong to.
   name        - e.g. the owner's name or a short label
   notes       - free text shown in the alert pop-up
   photo       - optional picture (JPEG bytes) also shown in the pop-up

3. cameras
   camera_id     - unique number for each row (what plate_reads points at)
   camera_number - the number your organization uses for the camera
   ip_address    - the camera's IP address (or a note like "video file"
                   while we are testing with recorded video)
   description   - e.g. "North gate, inbound lane"

The automatic two-week clean-up is purge_old_reads() at the bottom.

There are also two small helper tables:
  * camera_status  - the "still live" signal each camera's reader sends
                     while it is getting pictures (the green check / red X)
  * camera_control - "Start on Viewer" / "Stop on Viewer" requests from the
                     User and Admin programs, carried out by a Viewer

SHARED DRIVE
Several PCs can use the same database file on a shared drive. SQLite lets
only one program write at a time, so the others wait their turn (up to
30 seconds). The "rollback journal" is used rather than the faster "WAL"
mode, because WAL doesn't work across a network.
"""

import re
import sqlite3
import time
from datetime import datetime, timedelta

import config


# ---------------------------------------------------------------------------
# Connection and table creation
# ---------------------------------------------------------------------------

def get_connection() -> sqlite3.Connection:
    """Open the database file (it is created if it does not exist yet)."""
    # timeout: if another PC is writing right now, wait up to 30 seconds
    # for it to finish instead of failing straight away.
    conn = sqlite3.connect(config.DATABASE_PATH, timeout=30)
    # Return rows that can be read by column name: row["plate_text"]
    conn.row_factory = sqlite3.Row
    # SQLite only enforces the links between tables when this is switched on.
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    """Create the three tables if they are not already there.

    Safe to call every time the program starts: "IF NOT EXISTS" means
    existing tables and their data are left alone.
    """
    with get_connection() as conn:
        # The safe journal mode for a database on a network drive (see top).
        conn.execute("PRAGMA journal_mode = DELETE")
        conn.executescript(
            """
            -- Table 3: cameras
            CREATE TABLE IF NOT EXISTS cameras (
                camera_id     INTEGER PRIMARY KEY AUTOINCREMENT,
                camera_number TEXT    NOT NULL UNIQUE,
                ip_address    TEXT,
                description   TEXT
            );

            -- Table 2: flagged plates (watch list)
            CREATE TABLE IF NOT EXISTS flagged_plates (
                flag_id    INTEGER PRIMARY KEY AUTOINCREMENT,
                plate_text TEXT    NOT NULL UNIQUE,
                name       TEXT,
                notes      TEXT,
                photo      BLOB
            );

            -- Table 1: every plate read
            CREATE TABLE IF NOT EXISTS plate_reads (
                read_id    INTEGER PRIMARY KEY AUTOINCREMENT,
                read_time  TEXT    NOT NULL,
                plate_text TEXT    NOT NULL,
                photo      BLOB,
                camera_id  INTEGER REFERENCES cameras(camera_id)
                                   ON DELETE SET NULL,
                is_flagged INTEGER NOT NULL DEFAULT 0
                                   CHECK (is_flagged IN (0, 1)),
                flag_id    INTEGER REFERENCES flagged_plates(flag_id)
                                   ON DELETE SET NULL
            );

            -- Indexes make searching and the clean-up fast once there
            -- are thousands of rows.
            CREATE INDEX IF NOT EXISTS idx_reads_time  ON plate_reads(read_time);
            CREATE INDEX IF NOT EXISTS idx_reads_plate ON plate_reads(plate_text);

            -- "Still live" signals from camera readers (see mark_camera_live).
            -- last_signal is in seconds since 1970 (the computer clock).
            CREATE TABLE IF NOT EXISTS camera_status (
                camera_id   INTEGER PRIMARY KEY
                            REFERENCES cameras(camera_id) ON DELETE CASCADE,
                last_signal REAL NOT NULL,
                pc_name     TEXT
            );

            -- Should a Viewer be running this camera? (see request_camera)
            --   wanted    1 = run it, 0 = don't
            --   viewer_pc the Viewer PC that has taken it on (empty = none yet)
            --   message   the last problem, e.g. "no password remembered"
            CREATE TABLE IF NOT EXISTS camera_control (
                camera_id INTEGER PRIMARY KEY
                          REFERENCES cameras(camera_id) ON DELETE CASCADE,
                wanted    INTEGER NOT NULL DEFAULT 0,
                viewer_pc TEXT,
                message   TEXT
            );
            """
        )


    # Databases made before flagged plates could have photos need the new
    # column added. Existing entries are kept, with no photo.
    with get_connection() as conn:
        columns = [c["name"] for c in conn.execute("PRAGMA table_info(flagged_plates)")]
        if "photo" not in columns:
            try:
                conn.execute("ALTER TABLE flagged_plates ADD COLUMN photo BLOB")
            except sqlite3.OperationalError as exc:
                # Fine if another copy of the program added it just now.
                if "duplicate column" not in str(exc):
                    raise


def normalize_plate(text: str) -> str:
    """Make plate text comparable: uppercase, letters and digits only.

    "abc-123", "ABC 123" and "ABC123" all become "ABC123", so a flagged
    plate typed with a dash still matches a camera reading without one.
    """
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


def _now_text() -> str:
    """Current local time in the format stored in read_time."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------------------
# Table 3: cameras
# ---------------------------------------------------------------------------

def add_camera(camera_number: str, ip_address: str, description: str) -> int:
    """Add a camera and return its new camera_id."""
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO cameras (camera_number, ip_address, description) "
            "VALUES (?, ?, ?)",
            (camera_number.strip(), ip_address.strip(), description.strip()),
        )
        return cur.lastrowid


def update_camera(camera_id: int, camera_number: str, ip_address: str,
                  description: str) -> None:
    """Change an existing camera's details."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE cameras SET camera_number = ?, ip_address = ?, "
            "description = ? WHERE camera_id = ?",
            (camera_number.strip(), ip_address.strip(), description.strip(),
             camera_id),
        )


def delete_camera(camera_id: int) -> None:
    """Remove a camera. Old reads from it are kept; their camera becomes blank."""
    with get_connection() as conn:
        conn.execute("DELETE FROM cameras WHERE camera_id = ?", (camera_id,))


def list_cameras() -> list:
    """All cameras, ordered by camera number."""
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM cameras ORDER BY camera_number").fetchall()


def get_camera_by_number(camera_number: str):
    """Look up one camera by its camera number (or None if not found)."""
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM cameras WHERE camera_number = ?",
            (camera_number.strip(),)).fetchone()


# ---------------------------------------------------------------------------
# Table 2: flagged plates
# ---------------------------------------------------------------------------

def add_flagged_plate(plate_text: str, name: str, notes: str) -> int:
    """Put a plate on the watch list and return its new flag_id."""
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO flagged_plates (plate_text, name, notes) VALUES (?, ?, ?)",
            (normalize_plate(plate_text), name.strip(), notes.strip()),
        )
        return cur.lastrowid


def update_flagged_plate(flag_id: int, plate_text: str, name: str,
                         notes: str) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE flagged_plates SET plate_text = ?, name = ?, notes = ? "
            "WHERE flag_id = ?",
            (normalize_plate(plate_text), name.strip(), notes.strip(), flag_id),
        )


def delete_flagged_plate(flag_id: int) -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM flagged_plates WHERE flag_id = ?", (flag_id,))


def list_flagged_plates() -> list:
    """The whole watch list. has_photo is 1 or 0; the photos themselves are
    left out because they are large (use get_flagged_photo for those)."""
    with get_connection() as conn:
        return conn.execute(
            "SELECT flag_id, plate_text, name, notes, photo IS NOT NULL AS has_photo "
            "FROM flagged_plates ORDER BY plate_text").fetchall()


def get_flagged_photo(flag_id: int):
    """The JPEG bytes of a flagged plate's photo (or None)."""
    with get_connection() as conn:
        row = conn.execute("SELECT photo FROM flagged_plates WHERE flag_id = ?",
                           (flag_id,)).fetchone()
        return row["photo"] if row else None


def set_flagged_photo(flag_id: int, photo_jpeg) -> None:
    """Save a flagged plate's photo, or remove it by passing None."""
    with get_connection() as conn:
        conn.execute("UPDATE flagged_plates SET photo = ? WHERE flag_id = ?",
                     (photo_jpeg, flag_id))


def find_flagged_plate(plate_text: str):
    """Return the watch-list row for this plate, or None if it is not flagged."""
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM flagged_plates WHERE plate_text = ?",
            (normalize_plate(plate_text),)).fetchone()


def find_flagged_plate_near(candidates: list):
    """Check several readings of one car against the watch list.

    candidates - the voted plate first, then every individual reading.
    Returns (flag_row, exact):
      * an exact match of any candidate  -> (row, True)
      * otherwise a candidate within FLAG_MATCH_MAX_DISTANCE characters of
        a flagged plate (5+ characters long) -> (row, False), a
        "possible match" caused by an OCR misread
      * nothing close -> (None, False)
    """
    from plate_matching import edit_distance   # imported here to keep this file standalone

    candidates = [normalize_plate(c) for c in candidates if c]
    flagged = list_flagged_plates()             # the watch list is small

    for cand in candidates:                     # exact matches first
        for row in flagged:
            if row["plate_text"] == cand:
                return row, True

    best, best_distance = None, None
    for cand in candidates:
        for row in flagged:
            plate = row["plate_text"]
            if len(plate) < 5:
                continue
            d = edit_distance(cand, plate)
            if d <= config.FLAG_MATCH_MAX_DISTANCE and (best is None or d < best_distance):
                best, best_distance = row, d
    return best, False


# ---------------------------------------------------------------------------
# Table 1: plate reads
# ---------------------------------------------------------------------------

def insert_plate_read(plate_text: str, photo_jpeg: bytes, camera_id,
                      flag_row=None, read_time: str = None) -> int:
    """Save one plate read. flag_row is the watch-list row if it matched."""
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO plate_reads "
            "(read_time, plate_text, photo, camera_id, is_flagged, flag_id) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                read_time or _now_text(),
                normalize_plate(plate_text),
                photo_jpeg,
                camera_id,
                1 if flag_row else 0,
                flag_row["flag_id"] if flag_row else None,
            ),
        )
        return cur.lastrowid


def search_reads(text: str = "", start_date: str = "", end_date: str = "",
                 sort_by: str = "date", descending: bool = True,
                 flagged_only: bool = False, limit: int = 1000) -> list:
    """Search the plate reads for the user UI.

    text        - matches part of the plate OR the flagged name/notes
    start_date  - "YYYY-MM-DD" (optional) earliest day to include
    end_date    - "YYYY-MM-DD" (optional) last day to include
    sort_by     - "date" or "plate"
    descending  - True for newest-first / Z-to-A
    flagged_only- only show reads that matched the watch list

    The photo column is NOT loaded here (it can be large); use get_photo()
    for the one row the user clicks on.
    """
    sql = """
        SELECT r.read_id, r.read_time, r.plate_text, r.is_flagged,
               c.camera_number, c.description AS camera_description,
               f.name AS flag_name, f.notes AS flag_notes
        FROM plate_reads r
        LEFT JOIN cameras        c ON c.camera_id = r.camera_id
        LEFT JOIN flagged_plates f ON f.flag_id   = r.flag_id
        WHERE 1 = 1
    """
    params = []

    if text.strip():
        # "?" placeholders keep user input from being run as SQL
        # (protects against SQL injection).
        like = f"%{text.strip()}%"
        sql += (" AND (r.plate_text LIKE ? OR f.notes LIKE ? OR f.name LIKE ?)")
        params += [f"%{normalize_plate(text)}%", like, like]
    if start_date.strip():
        sql += " AND r.read_time >= ?"
        params.append(start_date.strip() + " 00:00:00")
    if end_date.strip():
        sql += " AND r.read_time <= ?"
        params.append(end_date.strip() + " 23:59:59")
    if flagged_only:
        sql += " AND r.is_flagged = 1"

    # Column names can't use "?" placeholders, so only allow known values.
    order_column = {"date": "r.read_time", "plate": "r.plate_text"}.get(
        sort_by, "r.read_time")
    sql += f" ORDER BY {order_column} {'DESC' if descending else 'ASC'} LIMIT ?"
    params.append(limit)

    with get_connection() as conn:
        return conn.execute(sql, params).fetchall()


def reads_since(camera_number: str, since: str) -> list:
    """Reads saved by one camera at or after a given time, oldest first.

    Used by the video results window to list the plates found in the
    video it just started: same camera, saved after processing began.
    since - "YYYY-MM-DD HH:MM:SS"
    """
    with get_connection() as conn:
        return conn.execute(
            """
            SELECT r.read_id, r.read_time, r.plate_text, r.is_flagged,
                   f.name AS flag_name, f.notes AS flag_notes
            FROM plate_reads r
            JOIN cameras             c ON c.camera_id = r.camera_id
            LEFT JOIN flagged_plates f ON f.flag_id   = r.flag_id
            WHERE c.camera_number = ? AND r.read_time >= ?
            ORDER BY r.read_time, r.read_id
            """,
            (camera_number.strip(), since)).fetchall()


def flagged_reads() -> list:
    """Every flagged read, oldest first. Used by the backup (backup.py)."""
    with get_connection() as conn:
        return conn.execute(
            """
            SELECT r.read_id, r.read_time, r.plate_text,
                   c.camera_number, c.description AS camera_description,
                   f.name AS flag_name, f.notes AS flag_notes
            FROM plate_reads r
            LEFT JOIN cameras        c ON c.camera_id = r.camera_id
            LEFT JOIN flagged_plates f ON f.flag_id   = r.flag_id
            WHERE r.is_flagged = 1
            ORDER BY r.read_id
            """).fetchall()


def mark_camera_live(camera_id: int, pc_name: str) -> None:
    """A reader saying "I'm getting pictures from this camera right now"."""
    with get_connection() as conn:
        conn.execute("INSERT OR REPLACE INTO camera_status (camera_id, last_signal, pc_name) "
                     "VALUES (?, ?, ?)", (camera_id, time.time(), pc_name))


def mark_camera_stopped(camera_id: int) -> None:
    """A reader saying "I've stopped" (so the red X shows straight away)."""
    with get_connection() as conn:
        conn.execute("DELETE FROM camera_status WHERE camera_id = ?", (camera_id,))


def live_cameras() -> dict:
    """Cameras whose reader is live right now: {camera_id: PC name}."""
    fresh = time.time() - config.LIVE_SIGNAL_STALE_SECONDS
    with get_connection() as conn:
        return {r["camera_id"]: r["pc_name"] for r in conn.execute(
            "SELECT camera_id, pc_name FROM camera_status WHERE last_signal > ?", (fresh,))}


def request_camera(camera_id: int, run: bool, message: str = None) -> None:
    """Ask the Viewer(s) to start (run=True) or stop (run=False) a camera."""
    with get_connection() as conn:
        conn.execute("INSERT OR IGNORE INTO camera_control (camera_id) VALUES (?)",
                     (camera_id,))
        conn.execute("UPDATE camera_control SET wanted = ?, message = ? "
                     "WHERE camera_id = ?", (1 if run else 0, message, camera_id))


def camera_controls() -> dict:
    """Every camera's start/stop request: {camera_id: row}."""
    with get_connection() as conn:
        return {r["camera_id"]: r for r in conn.execute("SELECT * FROM camera_control")}


def claim_camera(camera_id: int, pc_name: str) -> bool:
    """A Viewer taking on a camera that should run. Only one Viewer can win:
    the change only happens if no other Viewer has it already."""
    with get_connection() as conn:
        return conn.execute(
            "UPDATE camera_control SET viewer_pc = ?, message = NULL "
            "WHERE camera_id = ? AND wanted = 1 AND (viewer_pc IS NULL OR viewer_pc = ?)",
            (pc_name, camera_id, pc_name)).rowcount == 1


def release_camera(camera_id: int, pc_name: str, message: str = None,
                   stop: bool = False) -> None:
    """A Viewer letting go of a camera. stop=True also cancels the request
    (so no Viewer starts it again); message records a problem, if any."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE camera_control SET viewer_pc = NULL, message = ?, "
            "wanted = CASE WHEN ? THEN 0 ELSE wanted END "
            "WHERE camera_id = ? AND (viewer_pc = ? OR viewer_pc IS NULL)",
            (message, 1 if stop else 0, camera_id, pc_name))


def latest_read_id() -> int:
    """The number of the newest plate read (0 if there are none yet)."""
    with get_connection() as conn:
        return conn.execute("SELECT COALESCE(MAX(read_id), 0) FROM plate_reads").fetchone()[0]


def flagged_reads_after(read_id: int) -> list:
    """Flagged reads newer than read_id, oldest first. Used by the alert
    watcher (alert_watcher.py) to spot new flagged plates from any PC."""
    with get_connection() as conn:
        return conn.execute(
            """
            SELECT r.read_id, r.read_time, r.plate_text, r.flag_id,
                   f.plate_text AS flag_plate, f.name AS flag_name,
                   f.notes AS flag_notes,
                   c.camera_number, c.description AS camera_description
            FROM plate_reads r
            LEFT JOIN flagged_plates f ON f.flag_id   = r.flag_id
            LEFT JOIN cameras        c ON c.camera_id = r.camera_id
            WHERE r.read_id > ? AND r.is_flagged = 1
            ORDER BY r.read_id
            """, (read_id,)).fetchall()


def get_photo(read_id: int):
    """Return the JPEG bytes for one read (or None)."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT photo FROM plate_reads WHERE read_id = ?",
            (read_id,)).fetchone()
        return row["photo"] if row else None


# ---------------------------------------------------------------------------
# Automatic data retention (the two-week clean-up)
# ---------------------------------------------------------------------------

def purge_old_reads(retention_days: int = None) -> int:
    """Delete plate reads older than the retention period.

    Only Table 1 (plate_reads) is cleaned. The watch list and the cameras
    are permanent until an administrator changes them.

    If flagged-plate backups are switched on, one is made first. If it
    fails (e.g. the drive is unplugged), old FLAGGED reads are kept until a
    backup works; everything else is still deleted.
    Returns how many rows were deleted.
    """
    if retention_days is None:
        retention_days = config.get_retention_days()
    cutoff = (datetime.now() - timedelta(days=retention_days)).strftime(
        "%Y-%m-%d %H:%M:%S")
    import backup   # imported here because backup.py also imports this file
    keep_flagged = "" if backup.run_if_enabled() else " AND is_flagged = 0"
    with get_connection() as conn:
        cur = conn.execute(
            "DELETE FROM plate_reads WHERE read_time < ?" + keep_flagged, (cutoff,))
        deleted = cur.rowcount
    # Deleting rows leaves empty space in the file; VACUUM gives it back
    # to the disk. Photos make this file grow quickly, so it's worth doing.
    if deleted:
        conn = get_connection()
        conn.execute("VACUUM")
        conn.close()
    return deleted


# Running "python database.py" on its own just creates the empty tables.
if __name__ == "__main__":
    init_db()
    print(f"Database ready at {config.DATABASE_PATH}")
