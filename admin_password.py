"""
admin_password.py
-----------------
The password asked for when the admin program opens.

The default password is "admin". Change it with the "Change password..."
button at the top of the admin program.

HOW IT IS STORED
Not as the password itself. settings.json holds a "hash": a fingerprint
made by scrambling the password with a random "salt" 200,000 times. The
same password always gives the same fingerprint, so it can be checked, but
the password can't be worked back out of it.

LIMITS
This keeps everyday users out of the admin settings. Someone who can edit
the program's files (or delete the "admin_password" entry in settings.json,
which brings back the default) can get around it. For stronger protection,
also limit who can change the project folder with Windows file permissions.
"""

import hashlib
import hmac
import os

import config

DEFAULT_PASSWORD = "admin"
MIN_LENGTH = 6
_ROUNDS = 200_000          # more rounds = slower to guess by trial and error


def _fingerprint(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _ROUNDS)


def is_default() -> bool:
    """True while no password of your own has been set."""
    return "admin_password" not in config.load_settings()


def check(password: str) -> bool:
    """Is this the admin password?"""
    saved = config.load_settings().get("admin_password")
    if not saved:
        return hmac.compare_digest(password, DEFAULT_PASSWORD)
    try:
        salt, expected = bytes.fromhex(saved["salt"]), bytes.fromhex(saved["hash"])
    except (KeyError, TypeError, ValueError):
        return False        # damaged entry: refuse rather than let anyone in
    # compare_digest takes the same time whatever matches, so the timing
    # gives nothing away.
    return hmac.compare_digest(_fingerprint(password, salt), expected)


def problem_with(new_password: str):
    """Why a new password isn't allowed, or None if it's fine."""
    if len(new_password) < MIN_LENGTH:
        return f"Use at least {MIN_LENGTH} characters."
    if new_password.strip().lower() == DEFAULT_PASSWORD:
        return 'Choose something other than "admin".'
    return None


def set_password(new_password: str) -> None:
    """Save a new admin password (as its fingerprint)."""
    salt = os.urandom(16)
    settings = config.load_settings()
    settings["admin_password"] = {"salt": salt.hex(),
                                  "hash": _fingerprint(new_password, salt).hex()}
    config.save_settings(settings)
