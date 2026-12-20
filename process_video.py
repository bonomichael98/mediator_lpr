"""
process_video.py
----------------
The main program. Opens a video, reads plates from it, saves each plate
(text + photo) to the database, and raises an alert for flagged plates.

USAGE (from a terminal in the project folder):

    python process_video.py "C:\\path\\to\\video.mp4" --camera 1 --show

    --camera  The camera NUMBER (from the cameras table) to record the
              reads under. If it doesn't exist yet it is created
              automatically with the IP address "video file".
    --show    Opens a window showing the video with green boxes around
              plates. Press Q in that window to stop, or V to hide the
              video while monitoring continues (press V in the results
              window to bring it back).

LIVE IP CAMERAS: normally started with the "Live camera..." button. By
hand, give the camera's video address instead of a file. You are asked for
the login, so it doesn't end up in your command history:

    python process_video.py "rtsp://192.168.1.50:554/profile2/media.smp" --camera 2 --show

(The exact address depends on the camera make. See live_camera.py.)
"""

import argparse
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import backup
import config
import database
from live_camera import LiveStream, check_login, split_login
from plate_matching import consensus, edit_distance, longest_common_run

# NOTE: cv2 (OpenCV) and PlateReader (fast-alpr) are imported inside run()
# instead of here. If one of them isn't installed, the error then happens
# inside main()'s safety net, so it is shown on screen instead of the
# console window just vanishing (see the --pause option).


def is_video_file(source: str) -> bool:
    """True if source is a file on disk (rather than a camera URL)."""
    try:
        return Path(source).is_file()
    except (OSError, ValueError):
        return False   # e.g. "rtsp://..." is not a valid Windows path


def get_or_create_camera(camera_number: str, source: str):
    """Find the camera row for this number, creating it if needed."""
    camera = database.get_camera_by_number(camera_number)
    if camera is None:
        is_file = is_video_file(source)
        database.add_camera(
            camera_number,
            "video file" if is_file else source,
            f"Auto-created for {Path(source).name if is_file else source}",
        )
        camera = database.get_camera_by_number(camera_number)
        print(f"Created camera #{camera_number} in the cameras table.")
    return camera


class PlateTrack:
    """All the readings of ONE car's plate while it is in view.

    Instead of saving every reading, readings that look alike are collected
    here. When the car has left the view, best_text() votes on the most
    likely plate and it is saved once.
    """

    def __init__(self):
        self.readings = []          # list of (text, confidence)
        self.full_views = 0         # readings NOT cut off by the picture's edge
        self.photos = []            # list of (text, confidence, jpeg bytes)
        self.first_seen = None      # video/clock time of the first reading
        self.last_seen = 0.0        # video/clock time of the latest reading
        self.last_frame = 0         # processed-frame count of the latest reading
        self.saved_as = None        # live cameras: plate text once saved
        # Wall-clock time the car was first seen; this becomes read_time.
        self.first_seen_clock = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def add(self, det, now, frame_index):
        if self.first_seen is None:
            self.first_seen = now
        # Once saved, only note that the car is still here. (Collecting
        # photos of a parked car all night would fill the memory.)
        if self.saved_as is None:
            self.readings.append((det.text, det.confidence))
            self.full_views += not det.at_edge
            self.photos.append((det.text, det.confidence, det.photo_jpeg))
        self.last_seen = now
        self.last_frame = frame_index

    @property
    def best_confidence(self) -> float:
        return max(conf for _, conf in self.readings)

    def best_text(self) -> str:
        return consensus(self.readings)

    def best_photo(self) -> bytes:
        """The clearest photo: highest confidence among full-length readings."""
        length = len(self.best_text())
        full = [p for p in self.photos if len(p[0]) == length] or self.photos
        return max(full, key=lambda p: p[1])[2]

    def has_left(self, now, frame_index) -> bool:
        """True once the car hasn't been seen for a while.

        Both conditions must be true: enough TIME has passed AND enough
        processed FRAMES have gone by without it. (Checking frames too
        matters for live cameras on a slow PC, where a few seconds can pass
        between processed frames.)
        """
        return (now - self.last_seen >= config.TRACK_TIMEOUT_SECONDS and
                frame_index - self.last_frame >= config.TRACK_MISSED_FRAMES)


def find_matching_track(tracks, text):
    """Find the open track this reading belongs to (or None for a new car).

    A reading belongs to a track if it is nearly the same as one of the
    track's readings (at most MERGE_MAX_EDIT_DISTANCE characters different),
    or shares a long run of characters with one (a partial reading such as
    "64724" for "KYC6472"). If several tracks match, the closest wins.
    """
    best, best_distance = None, None
    for track in tracks:
        for other, _ in track.readings:
            distance = edit_distance(text, other)
            close = distance <= config.MERGE_MAX_EDIT_DISTANCE
            partial = longest_common_run(text, other) >= config.MERGE_MIN_COMMON_RUN
            if (close or partial) and (best_distance is None or distance < best_distance):
                best, best_distance = track, distance
    return best


def get_login(url: str, user, password):
    """Find the login for a live camera and make sure it works.

    The "Live camera..." button passes it privately through the program's
    environment. When started by hand, ask for it here.
    """
    if user is None:
        user = os.environ.pop("PLATE_CAMERA_USER", None)
        password = os.environ.pop("PLATE_CAMERA_PASSWORD", "")
    status = check_login(url, user or "", password or "")
    if status == "denied" and user is None:
        from getpass import getpass
        user = input("Camera username: ").strip()
        password = getpass("Camera password (not shown as you type): ")
        status = check_login(url, user, password)
    problems = {
        "denied": "The camera refused the username or password.",
        "not found": f"The camera has no video at {url}",
        "unreachable": f"Could not reach the camera at {url}",
    }
    if status in problems:
        raise SystemExit(problems[status])
    return user or "", password or ""


def stop_requested() -> bool:
    """True once "Stop processing" was clicked in the results window.

    The window creates a small file to ask us to stop. That lets us finish
    properly and save the cars in view, instead of being cut off."""
    path = os.environ.get("PLATE_STOP_FILE")
    return bool(path) and os.path.exists(path)


def video_hidden() -> bool:
    """True while the video should be hidden. Works like stop_requested():
    the video is hidden for as long as a small file exists, so it can be
    switched from the results window or the video window at any time."""
    path = os.environ.get("PLATE_HIDE_FILE")
    return bool(path) and os.path.exists(path)


def send_live_signal(camera_id: int, live: LiveStream, stop: threading.Event) -> None:
    """Runs in the background while reading a live camera: every few
    seconds, if pictures are arriving, tell the shared database "this
    camera is live" (the green check on the Cameras tab, on every PC)."""
    pc_name = os.environ.get("COMPUTERNAME", "this PC")
    shown_live = None
    while not stop.is_set():
        getting_pictures = live.seconds_without_picture() < config.LIVE_SIGNAL_SECONDS * 2
        try:
            if getting_pictures:
                database.mark_camera_live(camera_id, pc_name)
            elif shown_live is not False:
                # Lost the camera: show the red X now rather than waiting
                # for the last "live" signal to go out of date.
                database.mark_camera_stopped(camera_id)
            shown_live = getting_pictures
        except Exception as exc:           # shared drive busy or unreachable
            print(f"Couldn't update the camera's live status ({exc}).")
        stop.wait(config.LIVE_SIGNAL_SECONDS)


def run(source: str, camera_number: str, show: bool, frame_skip: int) -> None:
    import cv2
    from plate_reader import PlateReader

    # Make sure the tables exist and do a clean-up before starting.
    database.init_db()
    removed = database.purge_old_reads()
    print(f"Retention clean-up: removed {removed} read(s) older than "
          f"{config.get_retention_days()} days.")
    last_purge = time.monotonic()

    # Anything that isn't a video file is treated as a live camera address.
    is_file = is_video_file(source)
    if not is_file and "://" not in source:
        raise SystemExit(f"Could not find the video file: {source}")
    user = password = None
    if not is_file:
        # Remove any login from the address, so it is never saved or shown.
        source, user, password = split_login(source)

    camera = get_or_create_camera(camera_number, source)
    camera_label = f"#{camera['camera_number']} {camera['description'] or ''}".strip()

    capture = live = None
    if is_file:
        capture = cv2.VideoCapture(source)
        if not capture.isOpened():
            raise SystemExit(f"Could not open video source: {source}")
    else:
        user, password = get_login(source, user, password)

    reader = PlateReader()
    live_signal = threading.Event()      # set = stop sending the signal
    if not is_file:
        live = LiveStream(source, user, password)
        threading.Thread(target=send_live_signal, daemon=True,
                         args=(camera["camera_id"], live, live_signal)).start()

    # Plates currently in view, each collecting its readings (see PlateTrack).
    open_tracks = []
    # Remembers when each plate was last saved, so a car that leaves and
    # comes straight back isn't saved twice.
    last_saved = {}      # plate text -> time in seconds
    frame_number = 0     # every frame in the video
    processed = 0        # only the frames we actually read
    saved_count = 0

    def finish(track) -> bool:
        """Vote on a car's plate and save it once. Returns False if the
        readings aren't good enough to save (yet)."""
        nonlocal saved_count
        plate = track.best_text()
        # Seen too few times, and not confidently? Probably not a real plate.
        needed = config.LIVE_MIN_READINGS_PER_PLATE if live else config.MIN_READINGS_PER_PLATE
        if track.full_views < needed and \
                track.best_confidence < config.SINGLE_READING_MIN_CONFIDENCE:
            return False
        if not (config.MIN_PLATE_LENGTH <= len(plate) <= config.MAX_PLATE_LENGTH):
            return False
        track.saved_as = plate
        previous = last_saved.get(plate)
        if previous is not None and track.last_seen - previous < config.DUPLICATE_WINDOW_SECONDS:
            return True          # already saved a moment ago
        last_saved[plate] = track.last_seen

        # Is it on the watch list? Checks the voted plate AND every reading,
        # allowing a small difference, so a misread still raises the alert.
        flag_row, exact = database.find_flagged_plate_near(
            [plate] + [t for t, _ in track.readings])

        database.insert_plate_read(
            plate, track.best_photo(), camera["camera_id"],
            flag_row=flag_row, read_time=track.first_seen_clock)
        saved_count += 1

        variants = sorted({t for t, _ in track.readings} - {plate})
        print(f"[{track.first_seen_clock}] {plate:<10} "
              f"({len(track.readings)} reading(s)"
              f"{', also read as ' + ', '.join(variants[:4]) if variants else ''})"
              f"{'   <-- FLAGGED' if flag_row else ''}")
        if flag_row:
            # No pop-up here: every open user program (and the admin program,
            # if its alerts box is ticked) on every PC sees the new flagged
            # read in the database and raises the alert (alert_watcher.py).
            # Back it up straight away (if switched on). Done in the
            # background so a slow drive can't hold up the video.
            threading.Thread(target=backup.run_if_enabled).start()
        return True

    def finish_stale_tracks(now, final=False):
        """Save every track whose car has left the view (or all, at the end)."""
        for track in list(open_tracks):
            if final or track.has_left(now, processed):
                open_tracks.remove(track)
                if track.saved_as is None:
                    finish(track)
                else:
                    # Already saved while it was in view (live cameras).
                    # Start the 30-second duplicate rule from when it left.
                    last_saved[track.saved_as] = track.last_seen
            elif live and track.saved_as is None and \
                    now - track.first_seen >= config.LIVE_SAVE_AFTER_SECONDS:
                finish(track)    # don't wait for it to leave

    window_open = False

    def update_window(frame) -> bool:
        """Show the picture, or close the window if the video is hidden.
        frame can be None (no new picture). Returns True if Q was pressed."""
        nonlocal window_open
        if not show:
            return False
        if video_hidden():
            if window_open:
                cv2.destroyAllWindows()
                cv2.waitKey(1)           # lets Windows actually close it
                window_open = False
                print("Video hidden. Still reading plates...")
            return False
        if frame is not None:
            # Shrink the picture (only on screen, not the saved photos)
            # so tall phone videos fit on the monitor.
            scale = min(1.0, config.SHOW_MAX_WIDTH / frame.shape[1],
                        config.SHOW_MAX_HEIGHT / frame.shape[0])
            display = cv2.resize(frame, None, fx=scale, fy=scale) if scale < 1 else frame
            cv2.imshow("License plate reader (Q = quit, V = hide video)", display)
            window_open = True
        key = cv2.waitKey(1) & 0xFF if window_open else 0xFF
        if key in (ord("v"), ord("V")) and os.environ.get("PLATE_HIDE_FILE"):
            Path(os.environ["PLATE_HIDE_FILE"]).touch()
        return key in (ord("q"), ord("Q"))

    print("Processing... (press Ctrl+C in this terminal to stop)")
    now = 0.0
    try:
        while not stop_requested():
            started = time.monotonic()

            # "Now" is used for timing: position in the video for files (so
            # it works no matter how fast we process), clock time for cameras.
            if is_file:
                # grab() moves to the next frame without decoding it (fast).
                # We only fully decode ("retrieve") every Nth frame.
                if not capture.grab():
                    break                       # end of the video file
                frame_number += 1
                if frame_number % frame_skip != 0:
                    continue
                ok, frame = capture.retrieve()
                if not ok:
                    continue
                now = capture.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
            else:
                frame = live.read(timeout=1.0)
                now = time.monotonic()
                if live.error:
                    raise SystemExit(live.error)
                if frame is None:
                    # No picture right now; LiveStream is reconnecting.
                    # Save the cars we had, and keep Q working meanwhile.
                    if live.seconds_without_picture() > 5:
                        finish_stale_tracks(now, final=True)
                    if update_window(None):
                        break
                    continue
            processed += 1

            for det in reader.read_frame(frame):
                if show:
                    x1, y1, x2, y2 = det.box
                    cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
                    cv2.putText(frame, det.text, (x1, max(20, y1 - 10)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 0), 2)

                # Add this reading to the car it belongs to, or start a new one.
                track = find_matching_track(open_tracks, det.text)
                if track is None:
                    track = PlateTrack()
                    open_tracks.append(track)
                track.add(det, now, processed)

            # Any car not seen for a while has left: save it.
            finish_stale_tracks(now)

            if update_window(frame):
                break

            # Long-running (live camera) jobs: re-run the clean-up hourly.
            if time.monotonic() - last_purge > config.PURGE_INTERVAL_SECONDS:
                database.purge_old_reads()
                last_purge = time.monotonic()

            # Live cameras: don't work the PC harder than needed.
            if live:
                spare = 1 / config.LIVE_MAX_FPS - (time.monotonic() - started)
                if spare > 0:
                    time.sleep(spare)

    except KeyboardInterrupt:
        print("\nStopped by user.")
    finally:
        if live:
            live_signal.set()
            try:
                database.mark_camera_stopped(camera["camera_id"])   # red X now
            except Exception:
                pass                     # it turns red by itself shortly anyway
            live.stop()
        else:
            capture.release()
        cv2.destroyAllWindows()
        # Save the cars still in view when the video ended (or was stopped).
        finish_stale_tracks(now, final=True)

    print(f"Done. Saved {saved_count} plate read(s).")
    # (If a flagged-plate pop-up is still open, the program stays open
    #  until it is closed. See alerts.py.)


def main():
    parser = argparse.ArgumentParser(description="Read license plates from a video.")
    parser.add_argument("source", help="Video file path (or camera stream URL)")
    parser.add_argument("--camera", default="1",
                        help="Camera number to record reads under (default 1)")
    parser.add_argument("--show", action="store_true",
                        help="Show the video with detected plates boxed")
    parser.add_argument("--frame-skip", type=int, default=config.FRAME_SKIP,
                        help=f"Process every Nth frame (default {config.FRAME_SKIP})")
    parser.add_argument("--pause", action="store_true",
                        help="If an error happens, wait for Enter before "
                             "closing so the message can be read (when run by "
                             "hand in a console)")
    args = parser.parse_args()

    failed = False
    try:
        run(args.source, args.camera, args.show, max(1, args.frame_skip))
    except SystemExit as exc:
        # run() uses SystemExit for friendly errors like "could not open video".
        if exc.code not in (None, 0):
            print(exc.code)
            failed = True
    except Exception:
        # Anything unexpected: print the full error so it can be fixed.
        import traceback
        traceback.print_exc()
        failed = True

    # A normal run closes by itself (so the results window can show
    # "Finished"); after an error, keep the window open to read it.
    if failed and args.pause:
        input("\nPress Enter to close this window...")
    # Exit code 1 tells the program that started this one (the results
    # window) that something went wrong; it then shows the message above.
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
