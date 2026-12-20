# License Plate Reader: starter project

Reads license plates from video files (and later live IP cameras), saves the
plate text and a photo to a SQL database, alerts on flagged plates, and
deletes old data automatically.

## Files

| File | What it is |
|---|---|
| `config.py` | All settings in one place (retention period, OCR tuning) |
| `database.py` | Creates the 3 tables; every database read/write; the auto clean-up |
| `plate_reader.py` | Finds and reads plates in a single video frame |
| `process_video.py` | **Main program**: runs a video through the reader and saves results |
| `plate_matching.py` | Compares readings and votes on the most likely plate |
| `alerts.py` | MP3 alarm + pop-up when a flagged plate is seen |
| `alert_window.py` | The pop-up itself: notes, the flagged plate's photo, and the photo just taken |
| `alert_sound.mp3` | The alarm sound. Change it in the admin screen's **Alert sound** tab (if it can't be played, alerts beep instead) |
| `user_ui.py` | User program: search, flagged plates, cameras (view only), process video, live camera. Also holds the search screen both programs use |
| `admin_ui.py` | Admin program: everything the user program has, plus retention and backups, editing cameras, and the alert sound |
| `video_launcher.py` | The "Process video..." and "Live camera..." buttons shared by both screens |
| `live_camera.py` | Connects to a live IP camera, checks the login, reconnects if it drops out |
| `video_results_window.py` | Live table of the plates found in the video being processed |
| `pdf_export.py` | Makes the PDF report for the search screen's **Export PDF...** button |
| `backup.py` | Automatic backup of flagged plates to a folder you choose |
| `saved_logins.py` | Remembers camera logins in Windows Credential Manager |
| `admin_password.py` | Checks and changes the admin program's password (default `admin`) |
| `viewer_ui.py` | Viewer program: only starts live cameras (video hidden by default), no alerts |
| `alert_watcher.py` | Shows flagged-plate alerts on every PC, from the shared database |
| `Set up this PC.bat` | One-time setup for each PC that runs the program from the shared drive |
| `purge_old_data.py` | Runs the clean-up on its own (for Task Scheduler) |
| `plates.db` | The database file (created on first run) |
| `settings.json` | Admin settings (created when first saved) |

## Database layout

```
cameras (Table 3)              flagged_plates (Table 2)
-----------------              ------------------------
camera_id   (PK) <---+         flag_id    (PK) <---+
camera_number        |         plate_text          |
ip_address           |         name                |
description          |         notes               |
                     |         photo               |
                     |                             |
        plate_reads (Table 1)                      |
        ---------------------                      |
        read_id     (PK)                           |
        read_time                                  |
        plate_text                                 |
        photo       (JPEG bytes)                   |
        camera_id   -------------------------------+-- points to cameras
        is_flagged  (0 or 1)                       |
        flag_id     -------------------------------+  points to flagged_plates
```

`flagged_plates` has a `plate_text` column in addition to name and notes,
because the program needs to know which plate each name/notes entry is for.

## One-time setup (Windows)

**Use Python 3.12, not 3.15.** Python 3.15 is very new and some libraries
don't support it yet. Both Pythons can be installed side by side.

On this PC this is already done:
- Python 3.12 was installed with `pymanager install 3.12`.
- The project has its own "virtual environment" (a private copy of Python
  3.12 plus the libraries) at `C:\Users\Shinl\.venvs\license-plate`.
  It's kept **outside OneDrive** so OneDrive doesn't upload the libraries.

To rebuild it on another PC (PowerShell):
```
pymanager install 3.12
& "$env:LOCALAPPDATA\Python\pythoncore-3.12-64\python.exe" -m venv "$env:USERPROFILE\.venvs\license-plate"
& "$env:USERPROFILE\.venvs\license-plate\Scripts\python.exe" -m pip install -r requirements.txt
```

**Running commands by hand:** plain `python` runs Python 3.15, which lacks
the libraries. Use the environment's Python instead, e.g.
```
& "$env:USERPROFILE\.venvs\license-plate\Scripts\python.exe" process_video.py "C:\path\to\video.mp4" --camera 1 --show
```

## Everyday use

The desktop shortcuts **License Plate Admin**, **License Plate User** and
**License Plate Viewer** open the three programs. The **Viewer** only starts
live cameras: its **Show live video** box starts unticked, the plates it
reads are saved as usual, and it never shows alerts (the User and Admin
programs do). Closing it stops the cameras it started, after asking. The user program can search, edit flagged plates, view
(not change) cameras, process videos and watch live cameras; it has no
Retention or Alert sound tabs.

The admin program asks for a password when it opens. The default is
**admin**: change it with **Change password...** at the top left of the
admin program (it reminds you while the default is in use). Only a scrambled
fingerprint of the password is stored, in settings.json. Deleting that entry
brings back the default, so this stops casual access, not someone who can edit
the program's files.

**Start Admin.bat** also opens the admin program with the right Python.

1. **Admin**: open the admin screen. Add a camera (e.g. number `1`, IP
   `video file`, description `Test footage`) and add some flagged plates.
2. **Process a video**: in either screen, click **Process video...**
   (top right), pick a video file, then pick the camera number. The video
   opens with plates boxed, and a **results window** lists every plate
   from the video as it is added to the database (flagged ones in red;
   click a row for its photo and notes). Press Q in the video window, or
   **Stop processing** in the results window, to stop early. When the
   video ends, the results window says "Finished" and the search screen
   refreshes itself. (Or run it by hand, as shown above.)
   The first run downloads fast-alpr's two small models (~13 MB) once.
   Each saved plate is printed in the terminal; a flagged plate plays
   the alert sound and pops up its notes. Clicking OK stops the sound.
3. **Search**: open the search screen. **Export PDF...** (bottom right) saves
   the results being shown, with photos. Exported PDFs are not removed by the
   automatic clean-up.

Tip: to try an alert, look at a plate the reader printed, add that exact
plate in the admin screen under *Flagged plates*, and run the video again.
**Choose photo...** there adds a picture that is shown in the alert.

## Running on several PCs (shared drive)

The whole project folder, including `plates.db` and `settings.json`, lives on
the shared drive, and every PC runs that one copy. Updates to the program
then reach every PC at once, and everyone sees the same reads, cameras,
flagged plates and settings.

**Setting up:**
1. Copy the whole project folder to the shared drive, and close the program
   on every PC while copying.
2. On each PC, open the project folder on the shared drive and double-click
   **Set up this PC.bat**. It checks for Python 3.12, installs the libraries
   into this PC's own Python environment, and puts a **License Plate User**
   shortcut on the desktop (and **License Plate Admin** if you say yes).
   Run it again after the program's requirements change.

**Alerts on every PC:**
- Every open **user program** shows the flagged-plate pop-up and plays the
  sound within about 2 seconds of a flagged plate being saved by ANY PC
  (`alert_watcher.py`).
- The **admin program** does the same only while **Pop-up and sound alerts
  on this PC** (top left) is ticked. That choice is saved per PC.
- If both programs are open on one PC, it still alerts once.
- The camera reader itself no longer shows a pop-up, so if no program is
  open on any PC, nobody is alerted (the read is still saved and flagged).

**Things to know:**
- Each camera should be read by **one** PC at a time.
- SQLite lets one PC write at a time; the others wait (up to 30 seconds).
  This suits a handful of PCs on a steady office network. A network drop in
  the middle of saving can, rarely, damage the database, so keep backups
  (see below). With many PCs, a database server would be more reliable.
- Per-PC things stay on each PC: remembered camera passwords (Windows
  Credential Manager) and the admin alerts choice (`%LOCALAPPDATA%\License
  plate project`).
- The backup folder must be reachable from every PC (a shared folder), since
  the clean-up, and so the backup, can run on any of them.

## Automatic two-week deletion

Reads older than the retention period (14 days by default; change it in
the admin screen) are deleted whenever the reader, search screen, or admin
screen starts, and every hour while the reader runs. To make sure it also
happens when nothing is open, schedule it daily with Task Scheduler:

1. Open **Task Scheduler**, then **Create Basic Task**, then **Daily**.
2. Action: **Start a program**.
   - Program: `C:\Users\Shinl\.venvs\license-plate\Scripts\python.exe`
   - Arguments: `purge_old_data.py`
   - Start in: this project folder's full path

## Backing up flagged plates

On the admin screen's **Retention** tab, tick **Automatically back up flagged
plates** and choose a folder, ideally on another drive. The program makes a
`License plate backup` folder there with `flagged_reads.csv` (opens in
Excel), the plate photos, and dated copies of the flagged plates list.

- Backups run when a flagged plate is saved and before every clean-up.
- Backups are never deleted automatically. Delete old ones yourself.
- If a backup fails, old flagged reads stay in the database until one works.
- Changing the location leaves earlier backups where they were.

## Live IP cameras

**Starting cameras from the User and Admin programs:** select a camera on
the **Cameras** tab and click **Start on Viewer** or **Stop on Viewer**. A
Viewer that is open on any PC picks the request up within a few seconds and
runs the camera in the background, using the password remembered on its PC
(tick **Remember password** the first time you start that camera in the
Viewer). The **Reader** column shows what's happening, including problems
such as "No password is remembered...". Cameras asked for this way start
again by themselves whenever a Viewer is next opened.

**Live indicator:** the **Cameras** tab (admin and user programs, on every
PC) shows a green check next to each camera whose plate reader is getting
pictures right now, with the PC it's running on, and a red X otherwise. It
updates every few seconds; a reader that crashes or loses the camera turns
red within about 20 seconds.

1. In the admin screen's **Cameras** tab, enter the camera's number and IP
   address (for example `10.34.192.86`).
2. Click **Live camera...** in either screen, pick the camera and its
   **camera type**, and enter the camera's own username and password.
   Each camera remembers its type.
   - **Samsung / Wisenet**: profile2 or profile1 (the camera's two streams).
   - **GeoVision**: models differ, so the program tries the usual GeoVision
     video addresses (port 8554 `/CH001.sdp`, port 554 `/CH001.sdp`, port
     554 `/media/video1`) and uses the first that works. It stops at once if
     the password is refused, so a wrong password can't lock the camera.
   - **Axis**: tries `/axis-media/media.amp`, then `/mpeg4/media.amp` (very
     old models). For a camera with several views, put the full address,
     e.g. `rtsp://<IP>/axis-media/media.amp?camera=2`, on the Cameras tab.
   - **Avigilon**: tries `/defaultPrimary?streamType=u`, then
     `/defaultPrimary-0?streamType=u` (first view of a multi-sensor camera).
     Some Avigilon models need RTSP switched on in their web page first.
   - **Any other brand**: put the camera's full `rtsp://...` address in its
     IP address box on the Cameras tab.
3. The live picture and results window open. Press Q in the video window or
   click **Stop processing** to stop.

- To monitor without showing the video, untick **Show live video** when
  starting, or press **V** (in the video or results window) to switch while
  running. Plates are still saved and alerts still sound.
- Tick **Remember password for this camera** to have it filled in next time.
  It is kept in Windows Credential Manager (protected by your Windows
  account), never in the project folder. Untick it and click Start to forget
  it. Otherwise the password is kept in memory only, until you close the
  program.
- If the camera drops out, the program keeps trying to reconnect.
- A car is saved after about 3 seconds in view (or when it leaves, if that's
  sooner), so parked cars are saved once too.
- For two cameras, click **Live camera...** once for each.
- Video addresses are set up for Samsung / Wisenet cameras. For another
  brand, enter its full `rtsp://...` address as the IP address, without the
  username and password.

## Known limitations and next steps

- **Plate reading** uses [fast-alpr](https://github.com/ankandrew/fast-alpr):
  a YOLO model that finds plates, plus an OCR model trained only on plates.
  Both are chosen in `config.py`. On the 30-second demo video `vid1.mov`
  it found 6 plates (all read correctly) in 17 seconds on this PC's
  processor. The earlier EasyOCR version took 13 minutes, saved 27 reads
  for the same plates, and missed 2 of them. Only `plate_reader.py` talks
  to fast-alpr, so swapping readers again would only change that file.
- **Misreads and merging**: OCR confuses look-alike characters (Y/X, 0/O,
  8/B, 1/I). While a car is in view, its readings are grouped (readings
  that differ by 2 or fewer characters, or share 4+ characters in a row)
  and the car is saved **once**, using a per-character vote. The console
  shows the other readings ("also read as ..."). Flagged-plate alerts also
  go off for a reading 1 character away from a watch-list plate; these
  show as **POSSIBLE FLAGGED PLATE**, so check the photo. All of these
  thresholds are in `config.py`.
  A car is never saved only on readings cut off by the edge of the picture.
- **Read time**: for video files, `read_time` is the time the video was
  processed, not when it was recorded.
- **Speed**: less than 0.1 s per processed frame on this PC, fast enough for
  a live camera. Raise `--frame-skip` if processing falls behind; lower it
  (e.g. 2) to catch fast-moving cars.
- **Admin security**: the admin screen has no login yet.
- **Bigger database**: SQLite works well for a single PC. For several
  cameras or users on a network, move to SQL Server, PostgreSQL or MySQL.
  All SQL is in `database.py`, so that is the only file to change.
- **Privacy/legal**: check the local rules on how long plate data may be
  kept and who may view it.
