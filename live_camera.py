"""
live_camera.py
--------------
Everything needed to read video from a live IP camera.

  * stream_urls() - the possible video addresses for a camera's IP address
  * find_stream() - tries them and returns the one the camera answers
  * check_login() - asks the camera "is this login right?" before starting
  * LiveStream    - keeps the newest picture ready, and reconnects by
                    itself if the camera or network drops out

ABOUT THE PASSWORD
It is kept in memory while the program runs. It is never saved to the
database or settings.json, or shown in the console window. If "Remember
password" is ticked, Windows Credential Manager keeps it (saved_logins.py).
"""

import hashlib
import os
import re
import socket
import threading
import time
from urllib.parse import quote, unquote, urlsplit

import config


def stream_urls(address: str, camera_type: str = None) -> list:
    """The possible video addresses for a camera, in the order to try them.

    address     - normally just an IP such as "192.168.0.50". A full address
                  ("rtsp://...") is used as it is, whatever the type.
    camera_type - one of the names in config.LIVE_STREAM_TYPES
    """
    address = address.strip()
    if "://" in address:
        return [address]
    templates = config.LIVE_STREAM_TYPES.get(
        camera_type, next(iter(config.LIVE_STREAM_TYPES.values())))
    return [t.format(address=address) for t in templates]


def find_stream(urls: list, user: str, password: str):
    """Try each address until the camera answers. Returns (status, url).

    status is "ok" (url is the one that worked), "denied", "not found" or
    "unreachable". A refused password stops the search straight away: trying
    the same wrong password at more addresses could lock the camera.
    """
    statuses = []
    for url in urls:
        status = check_login(url, user, password)
        if status in ("ok", "denied"):
            return status, url
        statuses.append(status)
    # "not found" means at least one address reached a camera, so that is
    # the more useful thing to report.
    return ("not found" if "not found" in statuses else "unreachable"), None


def split_login(url: str):
    """Take any login out of a URL: returns (url without login, user, password)."""
    parts = urlsplit(url)
    if "@" not in parts.netloc:
        return url, None, None
    clean = parts._replace(netloc=parts.netloc.rpartition("@")[2]).geturl()
    return clean, unquote(parts.username or ""), unquote(parts.password or "")


def add_login(url: str, user: str, password: str) -> str:
    """Put the login into a URL, in the form the video library expects.
    quote() makes characters such as @ or / safe inside an address."""
    if not user:
        return url
    parts = urlsplit(url)
    login = f"{quote(user, safe='')}:{quote(password or '', safe='')}"
    return parts._replace(netloc=f"{login}@{parts.netloc}").geturl()


def check_login(url: str, user: str, password: str) -> str:
    """Try the login ONCE. Returns "ok", "denied", "not found" or "unreachable".

    Checking first gives a clear message, and stops the program from
    retrying a wrong password until the camera locks us out.
    """
    parts = urlsplit(url)
    if parts.scheme != "rtsp":
        return "ok"                     # other kinds of stream: just try it

    def ask(conn, number, login_line=""):
        conn.sendall((f"DESCRIBE {url} RTSP/1.0\r\nCSeq: {number}\r\n"
                      f"Accept: application/sdp\r\n{login_line}\r\n").encode())
        reply = b""
        while b"\r\n\r\n" not in reply:
            chunk = conn.recv(4096)
            if not chunk:
                break
            reply += chunk
        text = reply.decode(errors="replace")
        status = re.match(r"RTSP/\d\.\d (\d+)", text)
        return (int(status.group(1)) if status else 0), text

    try:
        with socket.create_connection((parts.hostname, parts.port or 554), timeout=5) as conn:
            conn.settimeout(5)
            code, text = ask(conn, 1)
            if code == 401 and user:
                realm = re.search(r'Digest.*?realm="([^"]*)"', text, re.I)
                nonce = re.search(r'nonce="([^"]*)"', text, re.I)
                if realm and nonce:
                    # "Digest" login: prove we know the password without
                    # sending it, by sending a scrambled (hashed) version.
                    md5 = lambda s: hashlib.md5(s.encode()).hexdigest()
                    answer = md5(f"{md5(f'{user}:{realm[1]}:{password}')}:{nonce[1]}:"
                                 f"{md5(f'DESCRIBE:{url}')}")
                    code, _ = ask(conn, 2, (
                        f'Authorization: Digest username="{user}", realm="{realm[1]}", '
                        f'nonce="{nonce[1]}", uri="{url}", response="{answer}"\r\n'))
                else:
                    return "ok"         # unusual login type: let the video library try
    except OSError:
        return "unreachable"
    if code == 200:
        return "ok"
    if code in (401, 403):
        return "denied"
    return "not found" if code == 404 else "unreachable"


class LiveStream:
    """Reads a camera in the background and keeps only the NEWEST picture.

    Cameras send pictures whether or not we are ready. If we read them one
    by one while also reading plates, we could fall further and further
    behind. Keeping just the newest one means we are always up to date.
    """

    def __init__(self, url: str, user: str = "", password: str = ""):
        self.url, self._user, self._password = url, user, password
        self.error = None               # set if it's pointless to keep trying
        self._frame = None
        self._last_frame_time = time.monotonic()
        self._new_frame = threading.Condition()
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._work, daemon=True)
        self._thread.start()

    def read(self, timeout: float = 1.0):
        """The newest picture not yet seen, or None if none arrived in time."""
        with self._new_frame:
            if self._frame is None:
                self._new_frame.wait(timeout)
            frame, self._frame = self._frame, None
            return frame

    def seconds_without_picture(self) -> float:
        return time.monotonic() - self._last_frame_time

    def stop(self):
        self._stopping.set()
        self._thread.join(timeout=3)

    def _work(self):
        """Background loop: connect, read pictures, reconnect when needed."""
        # TCP is slower than the default but doesn't lose parts of the picture.
        os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
        import cv2

        wait = config.LIVE_RECONNECT_SECONDS
        while not self._stopping.is_set():
            status = check_login(self.url, self._user, self._password)
            if status == "denied":
                self.error = "The camera refused the username or password."
                return
            if status == "not found":
                self.error = f"The camera has no video at {self.url}"
                return

            if status == "ok":
                capture = cv2.VideoCapture(
                    add_login(self.url, self._user, self._password), cv2.CAP_FFMPEG,
                    [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 10000,
                     cv2.CAP_PROP_READ_TIMEOUT_MSEC, 10000])
                got_picture = False
                while not self._stopping.is_set():
                    ok, frame = capture.read()
                    if not ok:
                        break                        # connection lost
                    if not got_picture:
                        got_picture = True
                        wait = config.LIVE_RECONNECT_SECONDS
                        print(f"Connected: {frame.shape[1]}x{frame.shape[0]} picture.")
                    with self._new_frame:
                        self._frame = frame
                        self._last_frame_time = time.monotonic()
                        self._new_frame.notify()
                capture.release()

            if not self._stopping.is_set():
                print(f"No picture from the camera. Trying again in {wait} seconds...")
                self._stopping.wait(wait)
                wait = min(wait * 2, 60)             # wait longer each time
