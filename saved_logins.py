"""
saved_logins.py
---------------
Remembers camera logins when "Remember password" is ticked in the
"Live camera..." window.

WHERE THEY ARE KEPT
In Windows Credential Manager, the place Windows itself uses for saved
passwords. Windows encrypts them and ties them to your Windows account, so
other users of this PC can't read them. They are never written to the
project folder, the database or settings.json, so they can't end up on
GitHub or in a backup.

To see or remove them by hand: Start menu -> "Credential Manager" ->
"Windows Credentials". They are listed as
"License plate project: camera <number>".

Uses Windows' own functions (through ctypes), so nothing extra to install.
On other systems nothing is remembered.
"""

import ctypes
import sys
from ctypes import wintypes

PREFIX = "License plate project: camera "    # name shown in Credential Manager
CRED_TYPE_GENERIC = 1                         # a plain username + password
CRED_PERSIST_LOCAL_MACHINE = 2                # kept after restarting the PC
ERROR_NOT_FOUND = 1168


class _CREDENTIAL(ctypes.Structure):
    """The layout Windows uses for one saved login."""
    _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
                ("UserName", wintypes.LPWSTR)]


if sys.platform == "win32":
    _api = ctypes.WinDLL("advapi32", use_last_error=True)
    _api.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIAL), wintypes.DWORD]
    _api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                               ctypes.POINTER(ctypes.POINTER(_CREDENTIAL))]
    _api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    _api.CredFree.argtypes = [ctypes.c_void_p]
else:
    _api = None


def _name(camera_number) -> str:
    return f"{PREFIX}{camera_number}"


def save(camera_number, user: str, password: str) -> None:
    """Remember a camera's login (replacing any saved before)."""
    if not _api:
        return
    secret = password.encode("utf-16-le")
    blob = (ctypes.c_ubyte * max(1, len(secret))).from_buffer_copy(secret or b"\0")
    cred = _CREDENTIAL(Type=CRED_TYPE_GENERIC, TargetName=_name(camera_number),
                       CredentialBlobSize=len(secret), CredentialBlob=blob,
                       Persist=CRED_PERSIST_LOCAL_MACHINE, UserName=user,
                       Comment="Camera login for the license plate program")
    if not _api.CredWriteW(ctypes.byref(cred), 0):
        raise OSError(ctypes.get_last_error(), "Windows couldn't save the password.")


def load(camera_number):
    """The saved (username, password) for a camera, or None."""
    if not _api:
        return None
    found = ctypes.POINTER(_CREDENTIAL)()
    if not _api.CredReadW(_name(camera_number), CRED_TYPE_GENERIC, 0, ctypes.byref(found)):
        return None
    try:
        c = found.contents
        secret = ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize)
        return c.UserName or "", secret.decode("utf-16-le")
    finally:
        _api.CredFree(found)       # hand the memory back to Windows


def forget(camera_number) -> None:
    """Remove a camera's saved login, if there is one."""
    if _api and not _api.CredDeleteW(_name(camera_number), CRED_TYPE_GENERIC, 0):
        if ctypes.get_last_error() != ERROR_NOT_FOUND:
            raise OSError(ctypes.get_last_error(), "Windows couldn't remove the password.")


def rename(old_number, new_number) -> None:
    """Move a saved login when a camera's number is changed."""
    login = load(old_number)
    if login and str(old_number) != str(new_number):
        save(new_number, *login)
        forget(old_number)
