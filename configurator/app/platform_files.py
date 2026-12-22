"""Everything that depends on the operating system: where files live, who may read them, and how ports are opened.

Private files. Linux: mode 0600 in folders with mode 0700. Windows ignores these modes, so files and folders are created with an
access control list that names only the current user, SYSTEM and Administrators (the counterpart of "owner and root").
The list is handed over in the call that creates the file (Windows API, no helper program), so there is no moment at which
somebody else could open it. If the disk cannot store such a list (FAT, exFAT, some network drives) nothing is written and the
caller gets an OSError: a signing key must never end up in a file everybody can read.
"""
from __future__ import annotations

import errno
import mimetypes
import os
import re
import signal
import socket
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path

WINDOWS = os.name == "nt"
APP_DIR = Path(__file__).resolve().parent.parent
NAME = "gcs-configurator"


# ================================================================= places
def config_dir(windows: bool | None = None, env=None) -> Path:
    """Settings and signing keys. On Windows the local profile, not the roaming one: roaming files are copied to servers."""
    env = os.environ if env is None else env
    if WINDOWS if windows is None else windows:
        return Path(env.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / NAME
    return Path.home() / ".config" / NAME


def data_dir(windows: bool | None = None, env=None, packaged: bool | None = None) -> Path:
    """Builds, logs, recordings and backups. From source: the configurator folder. Packaged program: a folder of the user,
    because the program folder may be read-only and is replaced by an update."""
    env = os.environ if env is None else env
    if env.get("GCS_DATA_DIR"):
        return Path(env["GCS_DATA_DIR"]).absolute()
    if not (getattr(sys, "frozen", False) if packaged is None else packaged):
        return APP_DIR
    if WINDOWS if windows is None else windows:
        return config_dir(True, env)
    xdg = env.get("XDG_DATA_HOME", "")
    return (Path(xdg) if xdg.startswith("/") else Path.home() / ".local" / "share") / NAME


CONFIG_DIR = config_dir()
DATA_DIR = data_dir()
LOG_DIR = Path(os.environ.get("GCS_LOG_DIR") or DATA_DIR / "logs")


def child_env() -> dict[str, str]:
    """Environment for other programs we start. The packaged Linux program runs with LD_LIBRARY_PATH pointing at its own
    libraries; a browser or simulator must use those of the system."""
    env = dict(os.environ)
    if getattr(sys, "frozen", False) and not WINDOWS:
        env.pop("LD_LIBRARY_PATH", None)
        if env.get("LD_LIBRARY_PATH_ORIG"):
            env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
    return env


def end_with_us(pid_handle: int):
    """Windows: the program and everything it starts ends when we end, however that happens (window closed, Task Manager, crash).
    The job object has one owner, this process: when Windows closes our handles it ends the programs in the job.
    Returns the handle to keep; None if Windows refuses (the program then only ends with a normal stop)."""
    ctypes, w, k, _a = _api()

    class Basic(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64), ("flags", w.DWORD), ("min_set", ctypes.c_size_t),
                    ("max_set", ctypes.c_size_t), ("processes", w.DWORD), ("affinity", ctypes.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]
    k.CreateJobObjectW.restype, k.CreateJobObjectW.argtypes = w.HANDLE, [ctypes.c_void_p, w.LPCWSTR]
    k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    job = k.CreateJobObjectW(None, None)
    if not job:
        return None
    info = Extended()
    info.basic.flags = 0x2000                    # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)) and k.AssignProcessToJobObject(job, pid_handle):
        return job
    k.CloseHandle(job)
    return None


def close_job(job) -> None:
    if job:
        _api()[2].CloseHandle(job)


def stop_when_terminal_closes() -> None:
    """Linux: closing the terminal window ends us like Ctrl+C, so that the simulator is stopped as well. nohup is respected."""
    if hasattr(signal, "SIGHUP") and threading.current_thread() is threading.main_thread() and signal.getsignal(signal.SIGHUP) == signal.SIG_DFL:
        signal.signal(signal.SIGHUP, lambda *_: signal.raise_signal(signal.SIGTERM))


# ================================================================= names
_RESERVED = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9\u00b9\u00b2\u00b3])", re.I)


def reserved_name(name: str) -> bool:
    """Names Windows does not treat as a normal file: devices ("NUL", "com1.json"), streams ("a:b"), a dot or space at the end."""
    return bool(_RESERVED.fullmatch(name.split(".")[0].rstrip(" "))) or ":" in name or name[-1:] in (".", " ")


def portable_stem(stem: str) -> str:
    """A file name without extension that works on this system ("NUL" -> "NUL_" on Windows)."""
    return stem + "_" if WINDOWS and reserved_name(stem.split(".")[0]) else stem


# ================================================================= private files
def private_dir(path: Path) -> None:
    """Creates the folder (and missing parents) for this user only. An existing folder keeps its rights: it may be shared on
    purpose, and every file we write carries its own protection."""
    if path.is_dir():
        return
    if not path.parent.exists():
        private_dir(path.parent)
    try:
        if WINDOWS:
            _win_create(path, directory=True)
        else:
            path.mkdir(mode=0o700)
    except FileExistsError:
        if not path.is_dir():
            raise


def create_private(path: Path) -> int:
    """New file, readable and writable by this user only; a descriptor open for writing. FileExistsError if the name is taken."""
    if WINDOWS:
        return _win_create(path, directory=False)
    return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)


def make_executable(path: Path) -> None:
    """Only this user may change or start it."""
    if not WINDOWS:
        path.chmod(0o700)


def write_private(path: Path, data: str | bytes) -> None:
    """Writes the whole file or nothing: a new private file takes the place of the old one."""
    private_dir(path.parent)
    tmp = path.with_name(path.name + ".tmp")
    unlink(tmp)
    try:
        with os.fdopen(create_private(tmp), "wb") as f:
            f.write(data.encode("utf-8") if isinstance(data, str) else data)
        _patiently(os.replace, tmp, path)
    except OSError:
        try:
            unlink(tmp)
        except OSError:
            pass
        raise


def unlink(path: Path) -> None:
    """Deletes the file if it exists."""
    try:
        _patiently(os.unlink, path)
    except FileNotFoundError:
        pass


def _patiently(fn, *args) -> None:
    """Windows refuses to rename or delete a file somebody has open (another thread, a virus scanner): try for half a second."""
    for left in range(10, -1, -1):
        try:
            return fn(*args)
        except PermissionError:
            if not WINDOWS or not left:
                raise
            time.sleep(0.05)


def is_private(path: Path) -> bool:
    """Can only this user (and the administrator of the computer) open it?"""
    if WINDOWS:
        return only_trusted(_win_sddl(path), _win_trusted())
    return os.stat(path).st_mode & 0o077 == 0


# ================================================================= Windows access control lists
def private_sddl(user_sid: str, directory: bool) -> str:
    """Protected list (nothing inherited from above): full access for the user, SYSTEM and Administrators, nobody else.
    What is created inside a folder gets the same rights (OICI)."""
    flags = "OICI" if directory else ""
    return "D:P" + "".join(f"(A;{flags};FA;;;{who})" for who in (user_sid, "SY", "BA"))


def dacl(sddl: str) -> list[tuple[str, str]] | None:
    """[(type, trustee)] of the access list, None if there is none (then everybody has access) or it is not a plain one."""
    m = re.fullmatch(r"D:([A-Z_]*)((?:\([^()]*\))*)", sddl)      # anything we do not understand counts as "no protection"
    if not m or "NO_ACCESS_CONTROL" in m[1]:
        return None
    entries = [e.split(";") for e in re.findall(r"\(([^)]*)\)", m[2])]
    return [(e[0], e[5] if len(e) > 5 else "") for e in entries]


def only_trusted(sddl: str, trusted: set[str]) -> bool:
    entries = dacl(sddl)
    return entries is not None and all(kind == "D" or who in trusted for kind, who in entries)


@lru_cache(maxsize=1)
def _api():
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    p, pp = ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
    for fn, res, args in (
            (k.GetCurrentProcess, w.HANDLE, []),
            (k.CloseHandle, w.BOOL, [w.HANDLE]),
            (k.LocalFree, p, [p]),
            (k.CreateDirectoryW, w.BOOL, [w.LPCWSTR, p]),
            (k.CreateFileW, w.HANDLE, [w.LPCWSTR, w.DWORD, w.DWORD, p, w.DWORD, w.DWORD, w.HANDLE]),
            (a.OpenProcessToken, w.BOOL, [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]),
            (a.GetTokenInformation, w.BOOL, [w.HANDLE, ctypes.c_int, p, w.DWORD, ctypes.POINTER(w.DWORD)]),
            (a.ConvertSidToStringSidW, w.BOOL, [p, pp]),
            (a.ConvertStringSecurityDescriptorToSecurityDescriptorW, w.BOOL, [w.LPCWSTR, w.DWORD, pp, p]),
            (a.ConvertSecurityDescriptorToStringSecurityDescriptorW, w.BOOL, [p, w.DWORD, w.DWORD, pp, p]),
            (a.GetNamedSecurityInfoW, w.DWORD, [w.LPCWSTR, ctypes.c_int, w.DWORD, p, p, p, p, pp])):
        fn.restype, fn.argtypes = res, args
    return ctypes, w, k, a


def _win_fail(path: Path | None = None, code: int | None = None):
    ctypes = _api()[0]
    code = ctypes.get_last_error() if code is None else code
    raise OSError(None, ctypes.FormatError(code), str(path) if path else None, code)      # Python picks the matching subclass


def _win_take_text(pointer) -> str:
    ctypes, _w, k, _a = _api()
    try:
        return ctypes.wstring_at(pointer.value)
    finally:
        k.LocalFree(pointer)


@lru_cache(maxsize=1)
def _win_user_sid() -> str:
    ctypes, w, k, a = _api()
    token = w.HANDLE()
    if not a.OpenProcessToken(k.GetCurrentProcess(), 0x0008, ctypes.byref(token)):                 # TOKEN_QUERY
        _win_fail()
    try:
        size = w.DWORD()
        a.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))                               # 1 = TokenUser
        buf = ctypes.create_string_buffer(size.value)
        if not a.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
            _win_fail()
        text = ctypes.c_void_p()
        if not a.ConvertSidToStringSidW(ctypes.c_void_p.from_buffer(buf), ctypes.byref(text)):     # first field: pointer to the SID
            _win_fail()
        return _win_take_text(text)
    finally:
        k.CloseHandle(token)


def _win_descriptor(directory: bool):
    """Security descriptor in memory of the system; free it with LocalFree."""
    ctypes, _w, _k, a = _api()
    sd = ctypes.c_void_p()
    if not a.ConvertStringSecurityDescriptorToSecurityDescriptorW(private_sddl(_win_user_sid(), directory), 1, ctypes.byref(sd), None):
        _win_fail()
    return sd


def _win_to_sddl(sd) -> str:
    ctypes, _w, _k, a = _api()
    text = ctypes.c_void_p()
    if not a.ConvertSecurityDescriptorToStringSecurityDescriptorW(sd, 1, 4, ctypes.byref(text), None):      # 4 = the access list
        _win_fail()
    return _win_take_text(text)


@lru_cache(maxsize=1)
def _win_trusted() -> set[str]:
    """The trustees of our own list, spelled the way Windows prints them (it shortens some accounts to two letters)."""
    k = _api()[2]
    sd = _win_descriptor(False)
    try:
        return {who for _kind, who in dacl(_win_to_sddl(sd)) or []}
    finally:
        k.LocalFree(sd)


def _win_sddl(path: Path) -> str:
    ctypes, _w, k, a = _api()
    sd = ctypes.c_void_p()
    code = a.GetNamedSecurityInfoW(str(path), 1, 4, None, None, None, None, ctypes.byref(sd))      # 1 = file object
    if code:
        _win_fail(path, code)
    try:
        return _win_to_sddl(sd)
    finally:
        k.LocalFree(sd)


def _win_create(path: Path, directory: bool) -> int | None:
    ctypes, w, k, _a = _api()

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("length", w.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", w.BOOL)]

    name, handle = str(path.absolute()), None
    sd = _win_descriptor(directory)
    try:
        attrs = SecurityAttributes(ctypes.sizeof(SecurityAttributes), sd, False)
        if directory:
            if not k.CreateDirectoryW(name, ctypes.byref(attrs)):
                _win_fail(path)
        else:      # GENERIC_WRITE, others may read / write / delete (as os.open does), CREATE_NEW, FILE_ATTRIBUTE_NORMAL
            handle = k.CreateFileW(name, 0x40000000, 7, ctypes.byref(attrs), 1, 0x80, None)
            if handle is None or handle == ctypes.c_void_p(-1).value:
                _win_fail(path)
    finally:
        k.LocalFree(sd)
    try:
        if not is_private(path):
            raise PermissionError(errno.EACCES, "this drive cannot protect files from other users", str(path))
        if directory:
            return None
        import msvcrt
        return msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY | os.O_NOINHERIT)
    except OSError:
        if not directory:
            k.CloseHandle(handle)
        (os.rmdir if directory else os.unlink)(path)
        raise


# ================================================================= network
# On Windows an "ICMP port unreachable" answer to something we sent surfaces in the next recvfrom of a UDP socket (10054, 10052):
# it says nothing about our socket and must not end the link.
UDP_RESET = frozenset({errno.ECONNRESET, errno.ENETRESET, 10054, 10052})
UDP_EMPTY = frozenset({errno.EAGAIN, errno.EWOULDBLOCK, errno.ECONNREFUSED, 10035})
SO_EXCLUSIVEADDRUSE = getattr(socket, "SO_EXCLUSIVEADDRUSE", ~socket.SO_REUSEADDR)


def listen_option(s: socket.socket) -> None:
    """Before bind(). Linux: reopen the port right after closing it. On Windows SO_REUSEADDR would mean "share a port that
    is in use", so another program could take over ours: there we ask for exclusive use, which also reports a busy port."""
    s.setsockopt(socket.SOL_SOCKET, SO_EXCLUSIVEADDRUSE if WINDOWS else socket.SO_REUSEADDR, 1)


# ================================================================= web files
def fix_mime_types() -> None:
    """Python asks the Windows registry, where other programs often register .js as text/plain; with "nosniff" the browser
    would then refuse to run our pages."""
    for ext, kind in ((".js", "text/javascript"), (".css", "text/css"), (".html", "text/html"), (".svg", "image/svg+xml"),
                      (".json", "application/json"), (".png", "image/png"), (".wasm", "application/wasm")):
        mimetypes.add_type(kind, ext)
