"""
alert_window.py
---------------
The pop-up shown when a flagged plate is seen: the details and notes, plus
  * the photo saved with the flagged plate (if it has one), and
  * the photo the camera just took, so the two can be compared.

It runs as its own small program, started by alerts.py. That way an open
alert can't freeze or crash the reader, and several can be open at once.
The details arrive as one block of JSON text through "standard input", so
nothing has to be saved to disk along the way.

It closes when OK is clicked. You don't run this file yourself.
"""

import base64
import io
import json
import os
import sys
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageTk

RED = "#b00020"
PHOTO_SIZE = (380, 300)      # largest size a photo is shown at, in pixels


def make_photo(encoded):
    """Turn a photo received as text back into a picture, or None."""
    if not encoded:
        return None
    try:
        picture = Image.open(io.BytesIO(base64.b64decode(encoded))).convert("RGB")
    except OSError:
        return None
    # Fit the box: shrink large photos, enlarge small plate photos (up to 3x).
    scale = min(PHOTO_SIZE[0] / picture.width, PHOTO_SIZE[1] / picture.height, 3)
    size = (max(1, int(picture.width * scale)), max(1, int(picture.height * scale)))
    return ImageTk.PhotoImage(picture.resize(size, Image.LANCZOS))


def build(alert: dict) -> tk.Tk:
    """Create the window from the alert's details."""
    window = tk.Tk()
    window.title(alert["title"])
    window.resizable(False, False)

    tk.Label(window, text=alert["title"], bg=RED, fg="white", padx=16, pady=10,
             font=("Segoe UI", 18, "bold")).pack(fill="x")
    body = ttk.Frame(window, padding=14)
    body.pack(fill="both", expand=True)

    window.photos = []       # keeps the pictures in memory while shown
    for caption, encoded in (("Photo on file", alert.get("flag_photo")),
                             ("Seen just now", alert.get("read_photo"))):
        photo = make_photo(encoded)
        if photo:
            window.photos.append(photo)
            box = ttk.Frame(body)
            box.pack(side="left", anchor="n", padx=(0, 14))
            ttk.Label(box, text=caption, font=("Segoe UI", 10, "bold")).pack(anchor="w")
            ttk.Label(box, image=photo).pack(pady=(4, 0))

    right = ttk.Frame(body)
    right.pack(side="left", anchor="n", fill="y")
    # A text box with a scroll bar, so long notes always fit.
    scroll = ttk.Scrollbar(right, orient="vertical")
    details = tk.Text(right, width=42, height=15, wrap="word", relief="flat",
                      font=("Segoe UI", 11), yscrollcommand=scroll.set, padx=6)
    scroll.config(command=details.yview)
    details.insert("1.0", alert["message"])
    details.config(state="disabled")
    details.pack(side="left")
    scroll.pack(side="left", fill="y")

    ok = ttk.Button(window, text="OK", command=window.destroy)
    ok.pack(pady=(0, 14), ipadx=20, ipady=4)
    window.bind("<Return>", lambda e: window.destroy())

    # Centre it. Each alert is nudged a little so they don't hide each other.
    window.update_idletasks()
    nudge = (os.getpid() // 4 % 6) * 30
    x = max(0, (window.winfo_screenwidth() - window.winfo_reqwidth()) // 2 + nudge)
    y = max(0, (window.winfo_screenheight() - window.winfo_reqheight()) // 3 + nudge)
    window.geometry(f"+{x}+{y}")
    window.attributes("-topmost", True)      # stay above other windows
    window.lift()
    ok.focus_force()
    return window


if __name__ == "__main__":
    build(json.loads(sys.stdin.buffer.read().decode("utf-8"))).mainloop()
