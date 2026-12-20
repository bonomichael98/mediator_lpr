"""
config.py
---------
One place for all the settings the rest of the program uses.

Settings that an administrator can change while the program is in use
(right now just the retention period) are stored in "settings.json" so
they survive restarts. Everything else is a constant you can edit here.
"""

import json
from pathlib import Path

# The folder this file lives in. All other paths are built from it, so
# the project works no matter where you copy the folder.
PROJECT_DIR = Path(__file__).resolve().parent

# The SQLite database file. SQLite is a full SQL database stored in one
# file, so there is no server to install. (See README for moving to
# SQL Server / MySQL / PostgreSQL later.)
DATABASE_PATH = PROJECT_DIR / "plates.db"

# Where the admin-editable settings are saved.
SETTINGS_PATH = PROJECT_DIR / "settings.json"

# The sound played when a flagged plate is seen. The admin screen replaces
# this file when you choose a different MP3.
ALERT_SOUND_PATH = PROJECT_DIR / "alert_sound.mp3"

# Defaults used the first time the program runs (before settings.json exists).
DEFAULT_SETTINGS = {
    "retention_days": 14,   # two weeks, as requested
    "backup_enabled": False,  # automatic backup of flagged plates (backup.py)
    "backup_folder": "",      # where those backups go
}

# ---- Plate-reading tuning knobs -------------------------------------------

# Only look at every Nth video frame. Video is usually 30 frames/second and
# a car is visible for several seconds, so checking every frame is wasted work.
FRAME_SKIP = 5

# fast-alpr models (see plate_reader.py). Other choices are listed at
# https://github.com/ankandrew/fast-alpr
# Detector: finds plates in the frame. "t" = tiny (fast); 384 = image size.
ALPR_DETECTOR_MODEL = "yolo-v9-t-384-license-plate-end2end"
# How sure the detector must be that a box is a plate (0.0 - 1.0).
ALPR_DETECTOR_MIN_CONFIDENCE = 0.4
# OCR: reads the plate characters. "cct-s" is the small model, a little
# more accurate than the default extra-small "cct-xs" model.
ALPR_OCR_MODEL = "cct-s-v2-global-model"

# The OCR gives each reading a confidence from 0.0 to 1.0. Readings below
# this are thrown away as probable mistakes.
MIN_OCR_CONFIDENCE = 0.40

# A real plate has roughly this many characters (after removing spaces/dashes).
MIN_PLATE_LENGTH = 4
MAX_PLATE_LENGTH = 8

# Plates this close (pixels) to the edge of the picture are probably cut
# off, and half a plate can be misread very confidently. They still help the
# vote, but a car is never saved on such readings alone.
EDGE_MARGIN = 3

# Largest size (pixels) of the --show video window. Bigger videos are
# shrunk on screen to fit; the saved plate photos stay full quality.
SHOW_MAX_WIDTH = 1200
SHOW_MAX_HEIGHT = 800

# ---- Merging readings of the same car (see plate_matching.py) -----------
# While a car is in view it is read many times, often with small mistakes
# (GUY9878, GUX9878, CUX9878...). These readings are grouped and voted on,
# and the car is saved ONCE.

# Two readings are treated as the same plate if they differ by at most
# this many characters...
MERGE_MAX_EDIT_DISTANCE = 2
# ...or share a run of at least this many characters in a row
# (catches partial readings, e.g. "64724" vs "KYC6472").
MERGE_MIN_COMMON_RUN = 4

# A car is considered gone (and is saved) once it hasn't been read for
# this many seconds AND this many processed frames.
TRACK_TIMEOUT_SECONDS = 2.0
TRACK_MISSED_FRAMES = 3

# A plate read only once is usually a mistake (a sign, a sticker), so it
# is only saved if that single reading was very confident.
MIN_READINGS_PER_PLATE = 2
SINGLE_READING_MIN_CONFIDENCE = 0.90

# Flagged-plate alerts also go off for a reading this many characters away
# from a watch-list plate, so a misread doesn't miss a flagged car.
# (Only for plates of 5+ characters, to avoid false alarms on short ones.)
FLAG_MATCH_MAX_DISTANCE = 1

# If the same plate is saved again from the same camera within this many
# seconds (e.g. the car stopped and moved again), the repeat is skipped.
DUPLICATE_WINDOW_SECONDS = 30

# ---- Live cameras (see live_camera.py) ------------------------------------

# The camera types offered by "Live camera...", and where each publishes
# its video. {address} is replaced by the camera's IP address.
#
# When a type lists several addresses, they are tried in order and the
# first one the camera answers is used. GeoVision, Axis and Avigilon models
# differ, so the usual addresses for each are listed.
#   Axis:     newer models first; very old ones use /mpeg4/media.amp.
#   Avigilon: single-view cameras first; multi-sensor cameras answer at
#             defaultPrimary-0 (the first view).
#
# Samsung cameras have two video streams ("profiles"), which can differ in
# picture size and quality (set on the camera's own web page).
#
# For any other brand, put the camera's full "rtsp://..." address in its IP
# address box on the Cameras tab instead; the type is then ignored.
LIVE_STREAM_TYPES = {
    "Samsung / Wisenet (profile2)": ["rtsp://{address}:554/profile2/media.smp"],
    "Samsung / Wisenet (profile1)": ["rtsp://{address}:554/profile1/media.smp"],
    "GeoVision": ["rtsp://{address}:8554/CH001.sdp",
                  "rtsp://{address}:554/CH001.sdp",
                  "rtsp://{address}:554/media/video1"],
    "Axis": ["rtsp://{address}:554/axis-media/media.amp",
             "rtsp://{address}:554/mpeg4/media.amp"],
    "Avigilon": ["rtsp://{address}:554/defaultPrimary?streamType=u",
                 "rtsp://{address}:554/defaultPrimary-0?streamType=u"],
}

# Most pictures checked per second. Higher catches faster cars but works
# the PC harder.
LIVE_MAX_FPS = 10

# With a live camera a car is saved (and any alert raised) after being in
# view this long, rather than waiting for it to leave. Otherwise a parked
# car would never be saved.
LIVE_SAVE_AFTER_SECONDS = 3.0

# The green check / red X on the Cameras tab. While a camera's reader is
# getting pictures, it tells the shared database "still live" this often:
LIVE_SIGNAL_SECONDS = 5
# ...and the Cameras tab shows the red X once it hasn't heard that for this
# long (e.g. the reader was closed, crashed, or lost the camera). The PCs'
# clocks should agree to within a few seconds (Windows sets them itself).
LIVE_SIGNAL_STALE_SECONDS = 20

# Live cameras give more readings per second than files do here, so ask for
# a little more evidence before saving. (A very confident single reading,
# see SINGLE_READING_MIN_CONFIDENCE, is still accepted.)
LIVE_MIN_READINGS_PER_PLATE = 3

# First wait before reconnecting to a lost camera (doubles up to 60).
LIVE_RECONNECT_SECONDS = 5

# How often (in seconds) the video processor re-runs the retention clean-up
# while it is running for a long time.
PURGE_INTERVAL_SECONDS = 60 * 60   # once an hour


def load_settings() -> dict:
    """Read settings.json, filling in defaults for anything missing."""
    settings = dict(DEFAULT_SETTINGS)
    if SETTINGS_PATH.exists():
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            settings.update(json.load(f))
    return settings


def save_settings(settings: dict) -> None:
    """Write the settings dictionary to settings.json."""
    with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(settings, f, indent=4)


def get_retention_days() -> int:
    """How many days plate reads are kept before automatic deletion."""
    return int(load_settings()["retention_days"])


def set_retention_days(days: int) -> None:
    """Change the retention period (used by the admin UI)."""
    if days < 1:
        raise ValueError("Retention period must be at least 1 day.")
    settings = load_settings()
    settings["retention_days"] = int(days)
    save_settings(settings)
