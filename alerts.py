"""
alerts.py
---------
What happens when a flagged plate is seen: an MP3 alarm plus a pop-up
window (alert_window.py) that shows the notes and photo from the
flagged_plates table and the photo just taken. Clicking OK
on the pop-up also stops the sound.

The sound is alert_sound.mp3 in the project folder. Change it on the
"Alert sound" tab of the admin screen.

The alert is raised by the user and admin programs on every PC when a
new flagged read appears in the shared database (see alert_watcher.py).

Both run in a background thread so the video keeps being processed while
the pop-up is open (otherwise the program would freeze until someone
clicked OK).
"""

import base64
import json
import subprocess
import sys
import threading
import time
import uuid

import config


def play_mp3(path, stop_event=None) -> bool:
    """Play an MP3 and wait until it ends. Returns False if it can't play.

    Uses the media player built into Windows (called MCI), so no extra
    library is needed. MCI is controlled by sending it short text commands
    such as "open", "play" and "close".

    stop_event - optional threading.Event; playback stops early once it is
                 set (used to silence the alarm when OK is clicked).
    """
    if sys.platform != "win32":
        return False
    import ctypes

    def mci(command):
        """Send one command. Returns (worked?, reply text)."""
        reply = ctypes.create_unicode_buffer(256)
        error = ctypes.windll.winmm.mciSendStringW(command, reply, 255, 0)
        return error == 0, reply.value

    # Each playback gets its own name, so two alerts can't clash.
    name = "alert_" + uuid.uuid4().hex
    if not mci(f'open "{path}" type mpegvideo alias {name}')[0]:
        return False                     # missing or not a playable file
    try:
        if not mci(f"play {name}")[0]:
            return False
        while mci(f"status {name} mode")[1] == "playing":
            if stop_event is not None and stop_event.is_set():
                break
            time.sleep(0.1)
        return True
    finally:
        mci(f"close {name}")             # always release the file


def _beep() -> None:
    """Backup sound: three beeps, or the terminal bell outside Windows."""
    try:
        import winsound
        for _ in range(3):
            winsound.Beep(1200, 300)   # 1200 Hz tone for 300 milliseconds
    except (ImportError, RuntimeError):
        print("\a", end="", flush=True)


def _play_sound(stop_event=None) -> None:
    """Play the alert MP3. If it is missing or damaged, beep instead, so a
    flagged plate is never silent."""
    if not play_mp3(config.ALERT_SOUND_PATH, stop_event):
        print(f"Could not play {config.ALERT_SOUND_PATH.name}; beeping instead.")
        _beep()


def _show_popup(title: str, message: str, flag_photo=None, read_photo=None) -> None:
    """Show the alert window, and wait until OK is clicked."""
    def encode(photo):               # JSON can only carry text, not raw bytes
        return base64.b64encode(photo).decode() if photo else None
    alert = {"title": title, "message": message,
             "flag_photo": encode(flag_photo), "read_photo": encode(read_photo)}
    try:
        result = subprocess.run(
            [sys.executable, str(config.PROJECT_DIR / "alert_window.py")],
            input=json.dumps(alert).encode("utf-8"),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode == 0:
            return
    except OSError:
        pass

    # Backup: if that window can't be shown, use a plain Windows message
    # box without photos, so a flagged plate is never missed.
    if sys.platform == "win32":
        import ctypes
        MB_ICONWARNING = 0x30
        MB_TOPMOST = 0x40000
        MB_SETFOREGROUND = 0x10000
        ctypes.windll.user32.MessageBoxW(
            0, message, title, MB_ICONWARNING | MB_TOPMOST | MB_SETFOREGROUND)
    else:
        # Non-Windows fallback: just print it.
        print(f"\n*** {title} ***\n{message}\n")


def flagged_plate_alert(plate_text: str, flag_row, camera_label: str,
                        read_time: str, exact: bool = True,
                        flag_photo: bytes = None, read_photo: bytes = None) -> None:
    """Sound the alarm and show the notes for a flagged plate.

    flag_row is the row from the flagged_plates table that matched.
    exact is False when the reading was only CLOSE to the flagged plate
    (probably an OCR misread), so the operator should check the photo.
    flag_photo is the photo saved with the flagged plate, and read_photo is
    the one the camera just took (JPEG bytes; either can be None).
    """
    if exact:
        title = f"FLAGGED PLATE: {plate_text}"
        plate_line = f"Plate:   {plate_text}\n"
    else:
        title = f"POSSIBLE FLAGGED PLATE: {flag_row['plate_text']}"
        plate_line = (f"Read as: {plate_text}\n"
                      f"Close to watch-list plate {flag_row['plate_text']}; "
                      f"check the photo.\n")
    message = (
        plate_line +
        f"Name:    {flag_row['name'] or '(none)'}\n"
        f"Camera:  {camera_label}\n"
        f"Time:    {read_time}\n\n"
        f"Notes:\n{flag_row['notes'] or '(no notes)'}"
    )

    # Always print to the console too, so there's a record on screen.
    print("\n" + "!" * 60 + f"\n{title}\n{message}\n" + "!" * 60 + "\n")

    # The sound is a "daemon" thread: it won't keep the program open.
    # The pop-up is NOT a daemon, so if the video ends while a pop-up is
    # showing, the program waits for someone to click OK instead of
    # closing the alert before anyone sees it.
    popup_closed = threading.Event()     # a flag the two threads share

    def popup():
        # This waits here until OK is clicked.
        _show_popup(title, message, flag_photo, read_photo)
        if sys.platform == "win32":
            popup_closed.set()           # tells the sound to stop

    threading.Thread(target=_play_sound, args=(popup_closed,),
                     daemon=True).start()
    threading.Thread(target=popup, daemon=False).start()
