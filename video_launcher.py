"""
video_launcher.py
-----------------
The "Process video..." and "Live camera..." buttons used by BOTH the user
and admin screens.

"Process video..." does this:
  1. Opens a normal Windows "Open file" window to pick a video.
  2. Asks which camera the reads should be saved under.
  3. Starts   python process_video.py <video> --camera <number> --show
     as a SEPARATE program, in its own console window.
  4. Opens a results window (video_results_window.py) listing every plate
     from the video as it is added to the database.

"Live camera..." does the same, but asks which camera to watch and for its
login instead of asking for a file.

Why a separate program? Reading plates is heavy work. If it ran inside the
search/admin window, that window would freeze until the video finished.
Running it separately keeps the screens usable. It runs without a console
window; its messages go to a log file in this PC's own folder
(the "logs" folder in %LOCALAPPDATA%, "License plate project"), and if it stops with a
problem, its results window shows the error. Stop it with the results
window's Stop button, or Q in the video window.
"""

import os
import subprocess
import sys
import tempfile
import tkinter as tk
import uuid
from datetime import datetime
from tkinter import ttk, filedialog, messagebox

import config
import database
import saved_logins
from alert_watcher import LOCAL_DIR
from live_camera import find_stream, split_login, stream_urls
from video_results_window import VideoResultsWindow

# Video types offered in the file picker. OpenCV can read all of these.
VIDEO_TYPES = [
    ("Video files", "*.mp4 *.avi *.mov *.mkv *.wmv *.m4v *.mpg *.mpeg"),
    ("All files", "*.*"),
]

# Camera logins entered since this program was opened (memory only).
_logins = {}     # camera number -> (username, password)
# The last choice for "Show live video" (also memory only).
_last_choice = {"show_video": True}


def _ask_camera(parent, allow_new_camera: bool = True) -> str:
    """Small pop-up window with a drop-down list of cameras.

    Returns the chosen camera number, or None if the user cancels.
    If allow_new_camera is True (the admin program), a new number may also
    be typed and process_video.py creates it. Otherwise (the user program)
    only existing cameras can be picked.
    """
    numbers = [c["camera_number"] for c in database.list_cameras()]
    if not numbers and not allow_new_camera:
        messagebox.showinfo("No cameras", "There are no cameras yet. Ask an "
                            "administrator to add one.", parent=parent)
        return None
    numbers = numbers or ["1"]

    dialog = tk.Toplevel(parent)
    dialog.title("Choose camera")
    dialog.resizable(False, False)
    dialog.transient(parent)        # keep it on top of the main window
    dialog.grab_set()               # block the main window until answered

    ttk.Label(dialog, padding=(12, 12, 12, 4), text=(
        "Save the reads from this video under which camera number?\n" +
        ("(Pick one, or type a new number to create it.)" if allow_new_camera
         else "(Pick one from the list.)")
    )).pack()
    choice = tk.StringVar(value=numbers[0])
    # "readonly" = pick from the list only, no typing.
    ttk.Combobox(dialog, textvariable=choice, values=numbers, width=20,
                 state="normal" if allow_new_camera else "readonly"
                 ).pack(padx=12, pady=6)

    result = {"camera": None}

    def ok():
        result["camera"] = choice.get().strip() or None
        dialog.destroy()

    buttons = ttk.Frame(dialog, padding=12)
    buttons.pack()
    ttk.Button(buttons, text="Start", command=ok).pack(side="left", padx=4)
    ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="left")
    dialog.bind("<Return>", lambda e: ok())

    parent.wait_window(dialog)      # pause here until the pop-up closes
    return result["camera"]


def choose_and_process_video(parent, on_finished=None, video_path=None,
                             camera_number=None, allow_new_camera=True):
    """Run the whole "pick a video and process it" flow.

    parent        - the main window (the pop-ups appear over it)
    on_finished   - optional function to call when processing ends,
                    e.g. the search screen uses it to refresh its results.
    video_path    - optional: skip the file picker and use this video
    camera_number - optional: skip the camera question and use this camera
    allow_new_camera - False in the user program: only existing cameras
    """
    if not video_path:
        video_path = filedialog.askopenfilename(
            parent=parent, title="Choose a video to process", filetypes=VIDEO_TYPES)
    if not video_path:
        return                      # user pressed Cancel

    if not camera_number:
        camera_number = _ask_camera(parent, allow_new_camera)
    if not camera_number:
        return

    _start_reader(parent, video_path, camera_number, on_finished)


def _ask_live_camera(parent, preselect=None):
    """Window asking which camera to watch, and for its login.

    preselect - optional camera number to have chosen already.
    The login is tested before the window closes. Returns a dictionary of
    the answers, or None if the user cancels.
    """
    # Cameras that have a network address (not ones made for video files).
    cameras = {}
    for c in database.list_cameras():
        address = (c["ip_address"] or "").strip()
        if address and address.lower() != "video file":
            label = f"#{c['camera_number']}  {split_login(address)[0]}  {c['description'] or ''}"
            cameras[label.strip()] = (c["camera_number"], address)
    if not cameras:
        messagebox.showinfo(
            "No cameras", "Add the camera and its IP address on the Cameras "
                          "tab of the admin screen first.", parent=parent)
        return None

    dialog = tk.Toplevel(parent)
    dialog.title("Live camera")
    dialog.resizable(False, False)
    dialog.transient(parent)
    dialog.grab_set()
    form = ttk.Frame(dialog, padding=12)
    form.pack()

    first = next((label for label, (number, _) in cameras.items()
                  if str(number) == str(preselect)), next(iter(cameras)))
    camera = tk.StringVar(value=first)
    camera_type = tk.StringVar()
    user, password = tk.StringVar(), tk.StringVar()
    problem = tk.StringVar()
    show_video = tk.BooleanVar(value=_last_choice["show_video"])
    remember = tk.BooleanVar()
    result = {}

    def fill_login(*_):
        """Fill in the login: one entered since this program was opened, or
        one saved with "Remember password" (see saved_logins.py)."""
        number = cameras[camera.get()][0]
        try:
            saved = saved_logins.load(number)
        except OSError:
            saved = None
        remember.set(saved is not None)
        login = _logins.get(number) or saved or ("admin", "")
        user.set(login[0])
        password.set(login[1])
    camera.trace_add("write", fill_login)
    fill_login()

    def fill_type(*_):
        """Each camera remembers its type (saved in settings.json)."""
        saved = config.load_settings().get("camera_types", {})
        choice = saved.get(cameras[camera.get()][0])
        camera_type.set(choice if choice in config.LIVE_STREAM_TYPES
                        else next(iter(config.LIVE_STREAM_TYPES)))
    camera.trace_add("write", fill_type)
    fill_type()

    password_box = ttk.Entry(form, textvariable=password, width=43, show="\u2022")
    rows = [
        ("Camera:", ttk.Combobox(form, textvariable=camera, values=list(cameras),
                                 state="readonly", width=40)),
        ("Camera type:", ttk.Combobox(form, textvariable=camera_type, state="readonly",
                                      values=list(config.LIVE_STREAM_TYPES), width=40)),
        ("Username:", ttk.Entry(form, textvariable=user, width=43)),
        ("Password:", password_box),
    ]
    for row, (label, widget) in enumerate(rows):
        ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", pady=3)
        widget.grid(row=row, column=1, padx=(8, 0), pady=3, sticky="w")
    password_box.focus_set()

    ttk.Checkbutton(form, variable=remember, text="Remember password for this camera"
                    ).grid(row=4, column=1, sticky="w", padx=(8, 0), pady=3)
    ttk.Checkbutton(form, variable=show_video, text=(
        "Show live video (press V to switch while running)")
    ).grid(row=5, column=1, sticky="w", padx=(8, 0), pady=3)

    ttk.Label(form, foreground="gray", wraplength=370, text=(
        "The login is the camera's own. If \"Remember password\" is ticked, it "
        "is kept in Windows Credential Manager, protected by your Windows "
        "account. Otherwise it is forgotten when you close this program.")
    ).grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 0))
    ttk.Label(form, textvariable=problem, foreground="#b00020", wraplength=370
              ).grid(row=7, column=0, columnspan=2, sticky="w", pady=(6, 0))

    def start():
        number, address = cameras[camera.get()]
        if not remember.get():
            # Unticked: forget any saved login straight away, whether or
            # not this connection works.
            try:
                saved_logins.forget(number)
            except OSError:
                pass
        urls = [split_login(u)[0] for u in stream_urls(address, camera_type.get())]
        problem.set("Connecting..." if len(urls) == 1 else
                    "Looking for the camera's video. This can take a few seconds...")
        dialog.update_idletasks()
        status, url = find_stream(urls, user.get().strip(), password.get())
        if status != "ok":
            problem.set({
                "denied": "The camera refused that username or password. Some "
                          "cameras lock after several wrong tries.",
                "not found": "The camera answered, but has no video where this "
                             "camera type keeps it. Check the camera type, or "
                             "put its full rtsp:// address on the Cameras tab.",
                "unreachable": "Can't reach the camera. Check its address and "
                               "cable, and that any VPN is disconnected.",
            }[status])
            return
        _logins[number] = (user.get().strip(), password.get())
        # Only a login the camera has just accepted is remembered.
        if remember.get():
            try:
                saved_logins.save(number, user.get().strip(), password.get())
            except OSError:
                messagebox.showwarning(
                    "Password not saved", "Windows couldn't save the password, "
                    "so you'll need to type it next time.", parent=dialog)
        settings = config.load_settings()
        settings.setdefault("camera_types", {})[number] = camera_type.get()
        config.save_settings(settings)
        result.update(number=number, url=url, user=user.get().strip(),
                      password=password.get(), show_video=show_video.get())
        _last_choice["show_video"] = show_video.get()
        dialog.destroy()

    buttons = ttk.Frame(form)
    buttons.grid(row=8, column=0, columnspan=2, pady=(12, 0))
    ttk.Button(buttons, text="Start", command=start).pack(side="left", padx=4)
    ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="left")
    dialog.bind("<Return>", lambda e: start())

    parent.wait_window(dialog)
    return result or None


def set_show_video_default(show: bool) -> None:
    """Set whether "Show live video" starts ticked (the Viewer program starts
    it unticked). After that, the window remembers the last choice."""
    _last_choice["show_video"] = bool(show)


def choose_and_watch_camera(parent, on_finished=None, preselect=None, **window_options):
    """The "Live camera..." button: pick a camera, log in and start reading.
    Returns the results window, or None if cancelled. window_options are
    passed on to VideoResultsWindow (the Viewer uses them to run it hidden)."""
    answer = _ask_live_camera(parent, preselect)
    if answer:
        return _start_reader(parent, answer["url"], answer["number"], on_finished,
                             title=f"Live camera #{answer['number']}",
                             login=(answer["user"], answer["password"]),
                             show_video=answer["show_video"], **window_options)
    return None


def saved_start_details(camera_number):
    """For starting a camera WITHOUT asking (the Viewer: double-click, or a
    request from the User/Admin programs). Uses the camera's address and
    type, and the password remembered on THIS PC.

    Returns (video address, user, password). Raises ValueError with a
    message saying what's missing. This talks to the camera, so it can take
    a few seconds: run it in the background.
    """
    from live_camera import find_stream
    camera = database.get_camera_by_number(camera_number)
    address = ((camera["ip_address"] if camera else "") or "").strip()
    if not address or address.lower() == "video file":
        raise ValueError(f"Camera #{camera_number} has no IP address.")
    login = saved_logins.load(camera_number)
    if not login:
        raise ValueError(
            f"No password is remembered for camera #{camera_number} on "
            f"{os.environ.get('COMPUTERNAME', 'this PC')}. Start it once in the "
            "Viewer there with \"Remember password\" ticked.")
    camera_type = config.load_settings().get("camera_types", {}).get(str(camera_number))
    urls = [split_login(u)[0] for u in stream_urls(address, camera_type)]
    status, url = find_stream(urls, *login)
    if status != "ok":
        raise ValueError({
            "denied": f"Camera #{camera_number} refused the remembered password.",
            "not found": f"Camera #{camera_number} has no video where its camera type keeps it.",
            "unreachable": f"Can't reach camera #{camera_number}.",
        }[status])
    return url, login[0], login[1]


def start_camera_now(parent, camera_number, url, user, password, show_video,
                     on_finished=None, **window_options):
    """Start reading a live camera whose address and login are known."""
    return _start_reader(parent, url, str(camera_number), on_finished,
                         title=f"Live camera #{camera_number}",
                         login=(user, password), show_video=show_video,
                         **window_options)


def _start_reader(parent, source, camera_number, on_finished, title=None,
                  login=None, show_video=True, **window_options):
    """Start process_video.py and open the results window. Used for both
    video files and live cameras. Returns the results window (or None)."""
    # Use the same Python that is running this UI ("python.exe", which can
    # write messages to the log file even though no console is shown).
    python_exe = sys.executable
    if python_exe.lower().endswith("pythonw.exe"):
        python_exe = python_exe[:-len("pythonw.exe")] + "python.exe"

    command = [
        python_exe,
        str(config.PROJECT_DIR / "process_video.py"),
        source,
        "--camera", camera_number,
        "--show",
    ]

    # Note the time BEFORE starting, so the results window can find every
    # read this run saves (see video_results_window.py).
    started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # No console window: the reader's messages go to a log file instead
    # (shown by the results window if it stops with a problem). Old logs
    # are tidied away after a week.
    logs = LOCAL_DIR / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    for old in logs.glob("*.log"):
        try:
            if old.stat().st_mtime < datetime.now().timestamp() - 7 * 24 * 3600:
                old.unlink()
        except OSError:
            pass
    log_file = logs / f"camera {camera_number} {datetime.now():%Y-%m-%d %H%M%S}.log"
    extra = {}
    if sys.platform == "win32":
        extra["creationflags"] = subprocess.CREATE_NO_WINDOW

    # Private notes for the reader, passed through its "environment". A login
    # in the command itself would be visible in Task Manager.
    # The two files are signals: creating one means "stop" or "hide the video".
    run_id = uuid.uuid4().hex
    stop_file = os.path.join(tempfile.gettempdir(), f"plate_stop_{run_id}")
    hide_file = os.path.join(tempfile.gettempdir(), f"plate_hide_{run_id}")
    if not show_video:
        open(hide_file, "w").close()
    env = dict(os.environ, PLATE_STOP_FILE=stop_file, PLATE_HIDE_FILE=hide_file,
               PYTHONUNBUFFERED="1",          # write to the log straight away
               PYTHONIOENCODING="utf-8")
    if login:
        env["PLATE_CAMERA_USER"], env["PLATE_CAMERA_PASSWORD"] = login

    try:
        with open(log_file, "w", encoding="utf-8") as log:
            process = subprocess.Popen(command, cwd=config.PROJECT_DIR, env=env,
                                       stdin=subprocess.DEVNULL, stdout=log,
                                       stderr=subprocess.STDOUT, **extra)
    except OSError as exc:
        messagebox.showerror("Could not start", str(exc), parent=parent)
        return None

    # Open the live results table. It lists each plate as it is saved and
    # calls on_finished when processing ends.
    return VideoResultsWindow(parent, process, source, camera_number, started_at,
                              on_finished=on_finished, stop_file=stop_file,
                              title=title, hide_file=hide_file, log_file=log_file,
                              **window_options)
