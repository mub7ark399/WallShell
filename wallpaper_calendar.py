"""
WallShell  -  your desktop, alive with every moment
==================================================
(In Windows, the desktop is called the "shell"; WallShell lives in the layer
right behind your icons. And like a shell holding a pearl, your desktop holds
a new picture for every day, time and occasion.)

Changes your Windows wallpaper (pictures OR videos) depending on the date and
time: a single day, a date range, an Islamic (Hijri) date, a weekday, or
every day - optionally only between certain hours.

Extras:
  * Quality boost: turn any picture or video into Full HD / 2K / 4K / 8K,
    shaped to fit your screen (AI upscaling if Real-ESRGAN is installed).
  * Built-in video wallpaper player (draws FFmpeg-decoded frames itself) - no Lively needed.
    Lively and Windows' own video wallpaper are optional alternatives.
  * Add pictures/videos from any file or from a web link.

  python wallpaper_calendar.py               -> opens the app window
  pythonw wallpaper_calendar.py --background -> silent automatic mode

Your data lives next to this file, in the "wallpaper_data" folder.
"""

import ctypes
import datetime as dt
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

# ============================================================================
# 1. PATHS AND SETTINGS
# ============================================================================
APP_NAME = "WallShell"
APP_TAGLINE = "your desktop, alive with every moment"
OLD_NAMES = ["Wallpaper Calendar"]           # cleaned up from earlier versions
FROZEN = getattr(sys, "frozen", False)                  # running as WallShell.exe
if FROZEN:
    BASE = os.path.dirname(sys.executable)
    BUNDLE = getattr(sys, "_MEIPASS", BASE)             # files packed inside the .exe build
else:                                                   # running as .py
    BASE = os.path.dirname(os.path.abspath(__file__))
    BUNDLE = BASE


def _is_packaged():
    """True when installed from the Microsoft Store (MSIX package)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        n = ctypes.c_uint32(0)
        # 15700 = APPMODEL_ERROR_NO_PACKAGE, 122 = buffer too small (= has a package)
        return ctypes.windll.kernel32.GetCurrentPackageFullName(ctypes.byref(n), None) != 15700
    except Exception:                                   # noqa: BLE001  (older Windows)
        return False


IS_PACKAGED = _is_packaged()
def _package_family():
    try:
        import ctypes
        n = ctypes.c_uint32(256)
        buf = ctypes.create_unicode_buffer(256)
        if ctypes.windll.kernel32.GetCurrentPackageFamilyName(ctypes.byref(n), buf) == 0:
            return buf.value
    except Exception:                                   # noqa: BLE001
        pass
    return ""


if FROZEN:
    # The program folder of an installed app is read-only, so personal data lives in
    # %LOCALAPPDATA%\WallShell, or for the Store version in its own real LocalCache folder
    # (Windows itself must be able to open the wallpaper files; the Store app's normal
    # AppData path is a private redirect that the desktop can't see). Windows removes it
    # when the Store app is uninstalled.
    _local = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    _fam = _package_family() if IS_PACKAGED else ""
    DATA = (os.path.join(_local, "Packages", _fam, "LocalCache", "WallShell") if _fam
            else os.path.join(_local, "WallShell"))
    _old = os.path.join(BASE, "wallpaper_data")
    if not os.path.exists(DATA) and os.path.isdir(_old):
        try:
            shutil.copytree(_old, DATA)                 # bring data over from a portable copy
        except OSError:
            pass
else:
    DATA = os.path.join(BASE, "wallpaper_data")


def _release_settings():
    """wallshell_release.json (shipped with the app): support e-mail, sign-in client IDs."""
    for folder in (BUNDLE, BASE):
        p = os.path.join(folder, "wallshell_release.json")
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, ValueError):
                pass
    return {}


RELEASE = _release_settings()
MEDIA = os.path.join(DATA, "media")
THUMBS = os.path.join(DATA, "thumbs")
RULES_FILE = os.path.join(DATA, "rules.json")
LOG_FILE = os.path.join(DATA, "log.txt")
PLAYER_PID = os.path.join(DATA, "player.pid")
for _d in (MEDIA, THUMBS):
    os.makedirs(_d, exist_ok=True)

IMAGE_TYPES = (".jpg", ".jpeg", ".jfif", ".png", ".bmp", ".webp", ".tif", ".tiff")
VIDEO_TYPES = (".mp4", ".m4v", ".webm", ".mkv", ".mov", ".avi", ".wmv", ".flv",
               ".mpg", ".mpeg", ".ts", ".gif")
IS_WINDOWS = sys.platform == "win32"
NO_WINDOW = subprocess.CREATE_NO_WINDOW if IS_WINDOWS else 0

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
HIJRI_MONTHS = ["Muharram", "Safar", "Rabi al-Awwal", "Rabi al-Thani",
                "Jumada al-Ula", "Jumada al-Akhirah", "Rajab", "Sha'ban",
                "Ramadan", "Shawwal", "Dhu al-Qadah", "Dhu al-Hijjah"]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
            "Saturday", "Sunday"]

try:                                    # Islamic calendar (pip install hijridate)
    from hijridate import Gregorian
    HAS_HIJRI = True
except ImportError:
    HAS_HIJRI = False


def log(msg):
    line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}  {msg}"
    print(line)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


# ============================================================================
# 2. SAVING AND LOADING YOUR LIST (rules.json)
# ============================================================================
def default_config():
    return {"default": None, "auto": False, "lively_path": "", "video_engine": "auto",
            "rules": [
                {"id": "uae-flag-day", "name": "UAE Flag Day", "file": None,
                 "kind": "day", "start": "11-03", "end": "11-03", "enabled": True},
                {"id": "uae-national-day", "name": "UAE National Day", "file": None,
                 "kind": "range", "start": "12-02", "end": "12-03", "enabled": True},
                {"id": "eid-fitr", "name": "Eid al-Fitr", "file": None,
                 "kind": "hijri", "start": "10-01", "end": "10-03", "enabled": True},
                {"id": "eid-adha", "name": "Eid al-Adha", "file": None,
                 "kind": "hijri", "start": "12-09", "end": "12-12", "enabled": True},
            ]}


def load_config():
    if not os.path.exists(RULES_FILE):
        cfg = default_config()
        save_config(cfg)
        return cfg
    try:
        with open(RULES_FILE, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, json.JSONDecodeError):
        cfg = default_config()
    for key, value in default_config().items():
        cfg.setdefault(key, value)
    if not cfg.get("layer_v2"):              # new numbering: start everyone on method 1
        cfg["video_layer"], cfg["layer_v2"] = 1, True
    if not cfg.get("engine_v3") or cfg.get("video_engine") not in ("auto", "builtin", "lively"):
        cfg["video_engine"], cfg["engine_v3"] = "auto", True   # "Windows video" showed black: removed
        save_config(cfg)
    return cfg


def save_config(cfg):
    tmp = RULES_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    os.replace(tmp, RULES_FILE)             # safe save: never half-written


def media_path(rel):
    return os.path.join(DATA, rel) if rel else None


def unique_media_name(name):
    stem, ext = os.path.splitext(name)
    dest = os.path.join(MEDIA, name)
    n = 1
    while os.path.exists(dest):
        dest = os.path.join(MEDIA, f"{stem} ({n}){ext}")
        n += 1
    return dest


def import_media(src):
    """Copy a picture/video into wallpaper_data/media; return its stored name."""
    if os.path.abspath(os.path.dirname(src)) == os.path.abspath(MEDIA):
        return "media/" + os.path.basename(src)
    dest = unique_media_name(os.path.basename(src))
    shutil.copy2(src, dest)
    return "media/" + os.path.basename(dest)


def is_video(path):
    return bool(path) and path.lower().endswith(VIDEO_TYPES)


# ============================================================================
# 3. THE DATE + TIME LOGIC: which wallpaper belongs to this moment?
# ============================================================================
def mmdd_key(text):
    m, d = text.split("-")
    return int(m) * 100 + int(d)


def range_length(start, end, month_len=31):
    s, e = mmdd_key(start), mmdd_key(end)
    days = lambda k: (k // 100 - 1) * month_len + (k % 100)    # noqa: E731
    span = days(e) - days(s)
    if span < 0:
        span += 12 * month_len
    return span + 1


def in_range(key, start, end):
    s, e = mmdd_key(start), mmdd_key(end)
    if s <= e:
        return s <= key <= e
    return key >= s or key <= e             # e.g. 12-31 -> 01-02 crosses New Year


def rule_matches(rule, day):
    """How specific the rule is if it matches this date (smaller wins), else None."""
    kind = rule.get("kind")
    if kind in ("day", "range"):
        end = rule["start"] if kind == "day" else rule["end"]
        if in_range(day.month * 100 + day.day, rule["start"], end):
            return range_length(rule["start"], end)
    elif kind == "hijri" and HAS_HIJRI:
        h = Gregorian(day.year, day.month, day.day).to_hijri()
        if in_range(h.month * 100 + h.day, rule["start"], rule["end"]):
            return range_length(rule["start"], rule["end"], 30)
    elif kind == "weekday":
        if day.weekday() == rule.get("weekday", 4):
            return 400
    elif kind == "daily":
        return 500
    return None


def hhmm(text):
    h, m = text.split(":")
    return int(h) * 60 + int(m)


def time_matches(rule, now):
    if not rule.get("time_on"):
        return True
    t = now.hour * 60 + now.minute
    s, e = hhmm(rule.get("time_start", "00:00")), hhmm(rule.get("time_end", "23:59"))
    if s <= e:
        return s <= t <= e
    return t >= s or t <= e                  # e.g. 20:00 -> 06:00 crosses midnight


def rule_active(rule, now):
    day = now.date() if isinstance(now, dt.datetime) else now
    span = rule_matches(rule, day)
    if span is None:
        return None
    if isinstance(now, dt.datetime):
        if not time_matches(rule, now):
            return None
        if rule.get("time_on"):
            span -= 0.5                      # a time window makes it more specific
    return span


def resolve(cfg, now):
    """Pick the rule and file for a moment. Most specific wins; ties -> higher in list."""
    best, best_span = None, None
    for rule in cfg["rules"]:
        if not rule.get("enabled", True) or not rule.get("file"):
            continue
        if not os.path.exists(media_path(rule["file"])):
            continue
        span = rule_active(rule, now)
        if span is not None and (best_span is None or span < best_span):
            best, best_span = rule, span
    if best:
        return best, media_path(best["file"])
    if cfg.get("default") and os.path.exists(media_path(cfg["default"])):
        return None, media_path(cfg["default"])
    return None, None


def next_occurrence(rule, today, horizon=400):
    for i in range(horizon):
        if rule_matches(rule, today + dt.timedelta(days=i)) is not None:
            return i
    return None


def describe(rule):
    kind = rule.get("kind")
    def g(t):
        m, d = map(int, t.split("-")); return f"{d} {MONTHS[m - 1]}"
    def h(t):
        m, d = map(int, t.split("-")); return f"{d} {HIJRI_MONTHS[m - 1]}"
    if kind == "day":
        txt = f"Every year · {g(rule['start'])}"
    elif kind == "range":
        txt = f"Every year · {g(rule['start'])} – {g(rule['end'])}"
    elif kind == "hijri":
        s, e = h(rule["start"]), h(rule["end"])
        txt = f"Islamic calendar · {s if s == e else f'{s} – {e}'}"
        if not HAS_HIJRI:
            txt += "  (needs hijridate)"
    elif kind == "weekday":
        txt = f"Every {WEEKDAYS[rule.get('weekday', 4)]}"
    elif kind == "daily":
        txt = "Every day"
    else:
        txt = ""
    if rule.get("time_on"):
        txt += f"  ·  🕘 {rule.get('time_start', '00:00')} – {rule.get('time_end', '23:59')}"
    return txt


# ============================================================================
# 4. FINDING HELPER TOOLS (FFmpeg, AI upscaler, Lively)
# ============================================================================
def _search_dirs():
    dirs = [BASE]
    try:
        for d in os.listdir(BASE):
            p = os.path.join(BASE, d)
            if os.path.isdir(p) and d != "wallpaper_data":
                dirs += [p, os.path.join(p, "bin")]
                for d2 in os.listdir(p):                 # e.g. ffmpeg-7.1-full_build/bin
                    p2 = os.path.join(p, d2)
                    if os.path.isdir(p2):
                        dirs += [p2, os.path.join(p2, "bin")]
    except OSError:
        pass
    links = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Links")
    dirs.append(links)                                    # where winget puts ffmpeg
    return dirs


_tool_cache = {}


def find_tool(name, refresh=False):
    """Find a program by name: on PATH, in the app folder, or its sub-folders."""
    if name in _tool_cache and not refresh:
        return _tool_cache[name]
    found = shutil.which(name)
    if not found:
        exe = name + (".exe" if IS_WINDOWS else "")
        for d in _search_dirs():
            p = os.path.join(d, exe)
            if os.path.isfile(p):
                found = p
                break
    _tool_cache[name] = found
    return found


_encoder_cache = {}


def h264_args():
    """Best H.264 encoder this FFmpeg has. The Store build ships the LGPL FFmpeg, which has
    no libx264, so it uses Windows' own Media Foundation encoder (h264_mf) instead."""
    ffmpeg = find_tool("ffmpeg")
    if ffmpeg not in _encoder_cache:
        try:
            out = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True,
                                 timeout=20, creationflags=NO_WINDOW).stdout
        except (OSError, subprocess.SubprocessError, TypeError):
            out = ""
        if " libx264 " in out:
            args = ["-c:v", "libx264", "-preset", "medium", "-crf", "18"]
        elif " h264_mf " in out:
            args = ["-c:v", "h264_mf", "-b:v", "40M"]       # high bitrate = near-lossless 4K
        else:
            args = ["-c:v", "mpeg4", "-q:v", "2"]
        _encoder_cache[ffmpeg] = args
    return list(_encoder_cache[ffmpeg])


def find_ai_upscaler():
    return find_tool("realesrgan-ncnn-vulkan")


def find_lively(cfg):
    local = os.environ.get("LOCALAPPDATA", "")
    pf = os.environ.get("ProgramFiles", "")
    for c in (cfg.get("lively_path", ""), find_tool("Livelycu"), find_tool("livelycu"),
              os.path.join(local, "Programs", "Lively Wallpaper", "Livelycu.exe"),
              os.path.join(pf, "Lively Wallpaper", "Livelycu.exe")):
        if c and os.path.exists(c):
            return c
    return None


def has_ytdlp():
    try:
        import yt_dlp  # noqa: F401
        return True
    except ImportError:
        return False


# ============================================================================
# 5. SETTING THE WALLPAPER
#    Pictures -> Windows directly.
#    Videos   -> built-in player (behind the desktop icons),
#                or Lively, or Windows' own video wallpaper (new builds).
# ============================================================================
PLAYER_TITLE = "WallShellVideoPlayer"

if IS_WINDOWS:
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    HWND, UINT, LPARAM, WPARAM = wintypes.HWND, wintypes.UINT, wintypes.LPARAM, wintypes.WPARAM
    LONG_PTR = ctypes.c_ssize_t
    user32.FindWindowW.restype = HWND
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowExW.restype = HWND
    user32.FindWindowExW.argtypes = [HWND, HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.SendMessageTimeoutW.restype = LPARAM
    user32.SendMessageTimeoutW.argtypes = [HWND, UINT, WPARAM, LPARAM, UINT, UINT,
                                           ctypes.POINTER(ctypes.c_size_t)]
    user32.SetParent.restype = HWND
    user32.SetParent.argtypes = [HWND, HWND]
    user32.SetWindowPos.argtypes = [HWND, HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, UINT]
    user32.GetWindowLongPtrW.restype = LONG_PTR
    user32.GetWindowLongPtrW.argtypes = [HWND, ctypes.c_int]
    user32.SetWindowLongPtrW.restype = LONG_PTR
    user32.SetWindowLongPtrW.argtypes = [HWND, ctypes.c_int, LONG_PTR]
    user32.SetLayeredWindowAttributes.argtypes = [HWND, wintypes.DWORD, wintypes.BYTE, wintypes.DWORD]
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, HWND, LPARAM)
    user32.EnumWindows.argtypes = [WNDENUMPROC, LPARAM]
    user32.GetWindowRect.argtypes = [HWND, ctypes.POINTER(wintypes.RECT)]


def screen_pixels():
    """The real (physical) size of the main screen."""
    if not IS_WINDOWS:
        return 1920, 1080
    try:
        user32.SetProcessDPIAware()
    except Exception:                       # noqa: BLE001
        pass
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def _process_alive(pid):
    if not IS_WINDOWS:
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    h = kernel32.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = wintypes.DWORD()
    kernel32.GetExitCodeProcess(h, ctypes.byref(code))
    kernel32.CloseHandle(h)
    return code.value == 259                             # STILL_ACTIVE


def player_info():
    try:
        with open(PLAYER_PID, encoding="utf-8") as f:
            text = f.read().strip()
        return json.loads(text) if text.startswith("{") else {"host": int(text)}
    except (OSError, ValueError):
        return {}


def player_running():
    pid = player_info().get("host")
    return bool(pid) and _process_alive(pid)


def _kill(pid):
    if not pid:
        return
    if IS_WINDOWS:
        subprocess.run(["taskkill", "/pid", str(pid), "/f"], creationflags=NO_WINDOW,
                       capture_output=True)
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def _kill_leftover_players():
    """Stop every WallShell video host and its decoder, even ones from earlier clicks."""
    if not IS_WINDOWS:
        return
    ps = ("Get-CimInstance Win32_Process | Where-Object { "
          "($_.CommandLine -like '*--player*' -and $_.CommandLine -like '*wallpaper*') -or "
          "($_.Name -like 'ff*.exe' -and $_.CommandLine -like '*rawvideo*pipe:1*') -or "
          "($_.Name -eq 'ffplay.exe' -and $_.CommandLine -like '*WallpaperCalendarVideoPlayer*') -or "
          "($_.Name -eq 'WallShellPlayer.exe') } | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                   creationflags=NO_WINDOW, capture_output=True, timeout=30)


def stop_builtin_video():
    info = player_info()
    _kill(info.get("decoder"))
    _kill(info.get("ffplay"))              # older versions
    _kill(info.get("host"))
    try:
        os.remove(PLAYER_PID)
    except OSError:
        pass
    try:
        _kill_leftover_players()
    except Exception:                       # noqa: BLE001
        pass


def repair_desktop():
    """Fix a black or stuck desktop: stop all video layers and restart Windows Explorer
    (the desktop, icons and taskbar come back within a few seconds)."""
    stop_builtin_video()
    if IS_WINDOWS:
        subprocess.run(["taskkill", "/f", "/im", "explorer.exe"], creationflags=NO_WINDOW,
                       capture_output=True)
        time.sleep(1.5)
        subprocess.Popen(["explorer.exe"])
        time.sleep(4)
    log("Desktop repaired (Explorer restarted).")


# --- Windows desktop layers -------------------------------------------------
GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_CHILD, WS_VISIBLE, WS_POPUP = 0x40000000, 0x10000000, 0x80000000
WS_CAPTION, WS_THICKFRAME, WS_SYSMENU = 0x00C00000, 0x00040000, 0x00080000
WS_MINIMIZEBOX, WS_MAXIMIZEBOX = 0x00020000, 0x00010000
WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = 0x80, 0x40000
WS_EX_NOACTIVATE, WS_EX_LAYERED = 0x08000000, 0x80000
WS_EX_NOREDIRECTIONBITMAP = 0x00200000
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER = 0x1, 0x2, 0x4
SWP_NOACTIVATE, SWP_FRAMECHANGED, SWP_SHOWWINDOW = 0x10, 0x20, 0x40
HWND_BOTTOM = 1


def _make_child_style(hwnd, extra_ex=0):
    style = user32.GetWindowLongPtrW(hwnd, GWL_STYLE)
    style &= ~(WS_POPUP | WS_CAPTION | WS_THICKFRAME | WS_SYSMENU | WS_MINIMIZEBOX | WS_MAXIMIZEBOX)
    user32.SetWindowLongPtrW(hwnd, GWL_STYLE, style | WS_CHILD | WS_VISIBLE)
    ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    ex = (ex & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | extra_ex
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex)


def _desktop_layers():
    """Find the desktop windows. Returns (layout, progman, icons, wallpaper_worker)."""
    progman = user32.FindWindowW("Progman", None)
    res = ctypes.c_size_t()
    user32.SendMessageTimeoutW(progman, 0x052C, 0xD, 0x1, 0, 1000, ctypes.byref(res))
    user32.SendMessageTimeoutW(progman, 0x052C, 0, 0, 0, 1000, ctypes.byref(res))
    time.sleep(0.2)
    defview = user32.FindWindowExW(progman, None, "SHELLDLL_DefView", None)
    raised = bool(user32.GetWindowLongPtrW(progman, GWL_EXSTYLE) & WS_EX_NOREDIRECTIONBITMAP)
    if defview or raised:
        # Windows 11 24H2+ ("raised desktop"): icons AND wallpaper layer live inside Progman.
        # Pick the biggest WorkerW child (Explorer also has tiny helper ones).
        best, best_area, child = None, -1, None
        rect = wintypes.RECT()
        while True:
            child = user32.FindWindowExW(progman, child, "WorkerW", None)
            if not child:
                break
            user32.GetWindowRect(child, ctypes.byref(rect))
            area = (rect.right - rect.left) * (rect.bottom - rect.top)
            if area > best_area:
                best, best_area = child, area
        if defview and (best or raised):
            return "raised", progman, defview, best
    # Classic (Windows 10, Windows 11 up to 23H2): icons move into a top-level
    # WorkerW, and the wallpaper WorkerW is the next top-level window after it.
    found = []

    def _enum(h, _):
        if user32.FindWindowExW(h, None, "SHELLDLL_DefView", None):
            w = user32.FindWindowExW(None, h, "WorkerW", None)
            if w:
                found.append(w)
        return True
    user32.EnumWindows(WNDENUMPROC(_enum), 0)
    return "classic", progman, None, (found[0] if found else progman)


def _dump_desktop_tree(progman):
    """Write the desktop's window layers to the log (for troubleshooting)."""
    try:
        user32.GetClassNameW.argtypes = [HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindow.restype = HWND
        user32.GetWindow.argtypes = [HWND, UINT]
        rect = wintypes.RECT()
        lines = []
        child = user32.GetWindow(progman, 5)                 # GW_CHILD = top of z-order
        while child:
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(child, name, 64)
            user32.GetWindowRect(child, ctypes.byref(rect))
            ex = user32.GetWindowLongPtrW(child, GWL_EXSTYLE) & 0xFFFFFFFF
            lines.append(f"{name.value}#{child} vis={int(bool(user32.IsWindowVisible(child)))} "
                         f"ex=0x{ex:08X} {rect.right - rect.left}x{rect.bottom - rect.top}")
            child = user32.GetWindow(child, 2)               # GW_HWNDNEXT
        log("[player] Progman children, top to bottom: " + " | ".join(lines))
    except Exception as e:                  # noqa: BLE001
        log(f"[player] tree dump failed: {e}")


def _place_host(host, W, H, ulw=False, method=1):
    """Put our host window behind the desktop icons. Returns the layout name.
    ulw=True: the window is already layered and fed with UpdateLayeredWindow."""
    layout, progman, defview, worker = _desktop_layers()
    # Progman/WorkerW cover ALL screens; the main screen starts at minus the virtual-screen origin
    x, y = -user32.GetSystemMetrics(76), -user32.GetSystemMetrics(77)
    if layout == "raised" and method == 2 and worker:      # (method here = placement)
        # Method 2: live INSIDE Explorer's own wallpaper layer (the WorkerW child of Progman)
        _make_child_style(host, WS_EX_LAYERED if ulw else 0)
        user32.SetParent(host, worker)
        user32.SetWindowPos(host, None, 0, 0, W, H,
                            SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_SHOWWINDOW)
        layout = "raised/inside-wallpaper"
    elif layout == "raised":
        # Method 1: a LAYERED child of Progman, directly under the icons.
        _make_child_style(host, WS_EX_LAYERED)
        if not ulw:
            user32.SetLayeredWindowAttributes(host, 0, 255, 0x2)
        user32.SetParent(host, progman)
        user32.SetWindowPos(host, defview, x, y, W, H,
                            SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_SHOWWINDOW)
        if worker:
            user32.SetWindowPos(worker, HWND_BOTTOM, 0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
    else:
        _make_child_style(host, WS_EX_LAYERED if ulw else 0)
        user32.SetParent(host, worker)
        user32.SetWindowPos(host, None, x, y, W, H,
                            SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_SHOWWINDOW)
    try:
        user32.GetParent.restype = HWND
        user32.GetParent.argtypes = [HWND]
        log(f"[player] layout={layout} progman={progman} exstyle=0x"
            f"{user32.GetWindowLongPtrW(progman, GWL_EXSTYLE) & 0xFFFFFFFF:08X} icons={defview} "
            f"wallpaperWorker={worker} host={host} parentNow={user32.GetParent(host)} "
            f"visible={bool(user32.IsWindowVisible(host))} hostExstyle=0x"
            f"{user32.GetWindowLongPtrW(host, GWL_EXSTYLE) & 0xFFFFFFFF:08X} at=({x},{y}) {W}x{H}")
    except Exception:                       # noqa: BLE001
        pass
    _dump_desktop_tree(progman)
    return layout, defview


def run_player_host(video):
    """Runs in its own process (--player). Creates a 'layered' window behind the desktop
    icons and hands every video frame to Windows as a finished picture with
    UpdateLayeredWindow - the way Windows wants layered windows to be fed, and the one
    that shows on the newer Windows 11 'raised desktop'. FFmpeg decodes the video,
    loops it forever and sends the frames through a pipe."""
    def status(**kw):
        with open(PLAYER_PID, "w", encoding="utf-8") as f:
            json.dump(kw, f)

    if not IS_WINDOWS:
        status(state="error", msg="Windows only")
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:                       # noqa: BLE001
        user32.SetProcessDPIAware()
    W, H = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        status(state="error", msg="FFmpeg not found - install it with: winget install Gyan.FFmpeg")
        return
    gdi32 = ctypes.windll.gdi32

    # ---------- our own window (created LAYERED from the start)
    WNDPROC = ctypes.WINFUNCTYPE(LPARAM, HWND, UINT, WPARAM, LPARAM)
    user32.DefWindowProcW.argtypes = [HWND, UINT, WPARAM, LPARAM]
    user32.DefWindowProcW.restype = LPARAM

    def wndproc(h, msg, wp, lp):
        if msg == 0x0002:                   # WM_DESTROY
            user32.PostQuitMessage(0)
            return 0
        if msg == 0x0014:                   # WM_ERASEBKGND -> never paint black over the video
            return 1
        if msg == 0x000F:                   # WM_PAINT -> just accept it; next frame repaints
            user32.ValidateRect(h, None)
            return 0
        if msg == 0x0021:                   # WM_MOUSEACTIVATE -> never take focus
            return 3
        return user32.DefWindowProcW(h, msg, wp, lp)
    wndproc_ref = WNDPROC(wndproc)          # keep a reference so it isn't garbage-collected

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [("cbSize", UINT), ("style", UINT), ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
                    ("hIconSm", wintypes.HICON)]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    hinst = kernel32.GetModuleHandleW(None)
    wc = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), 0, wndproc_ref, 0, 0, hinst, None, None, None,
                     None, "WallShellVideoHost", None)
    user32.RegisterClassExW(ctypes.byref(wc))
    user32.CreateWindowExW.restype = HWND
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    host = user32.CreateWindowExW(WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
                                  "WallShellVideoHost", "WallShell video host", WS_POPUP,
                                  0, 0, W, H, None, None, hinst, None)
    if not host:
        status(state="error", msg=f"couldn't create the video window (error {kernel32.GetLastError()})")
        return

    # ---------- an off-screen picture (DIB) that we fill with each frame
    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                    ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                    ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]
    class SIZE(ctypes.Structure):
        _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]
    class POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]
    class BLENDFUNCTION(ctypes.Structure):
        _fields_ = [("BlendOp", wintypes.BYTE), ("BlendFlags", wintypes.BYTE),
                    ("SourceConstantAlpha", wintypes.BYTE), ("AlphaFormat", wintypes.BYTE)]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, UINT,
                                       ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    user32.UpdateLayeredWindow.argtypes = [HWND, wintypes.HDC, ctypes.c_void_p, ctypes.c_void_p,
                                           wintypes.HDC, ctypes.c_void_p, wintypes.DWORD,
                                           ctypes.c_void_p, wintypes.DWORD]
    user32.PeekMessageW.argtypes = [ctypes.c_void_p, HWND, UINT, UINT, UINT]
    bmi = BITMAPINFOHEADER(40, W, -H, 1, 32, 0, 0, 0, 0, 0, 0)       # -H = top-down rows
    bits = ctypes.c_void_p()
    memdc = gdi32.CreateCompatibleDC(None)
    dib = gdi32.CreateDIBSection(memdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
    gdi32.SelectObject(memdc, dib)
    size, origin = SIZE(W, H), POINT(0, 0)
    blend = BLENDFUNCTION(0, 0, 255, 0)
    ULW_OPAQUE = 0x4

    def push_frame():
        return user32.UpdateLayeredWindow(host, None, None, ctypes.byref(size), memdc,
                                          ctypes.byref(origin), 0, ctypes.byref(blend), ULW_OPAQUE)

    # Show a black first frame, THEN move the window behind the icons
    # Methods: 1 = draw + under icons, 2 = draw + inside wallpaper layer,
    #          3 = hand-off + under icons, 4 = hand-off + inside wallpaper layer
    method = int(load_config().get("video_layer", 1))
    use_ulw = method in (3, 4)
    placement = 2 if method in (2, 4) else 1
    user32.ValidateRect.argtypes = [HWND, ctypes.c_void_p]
    user32.GetDC.restype = wintypes.HDC
    user32.GetDC.argtypes = [HWND]
    user32.ReleaseDC.argtypes = [HWND, wintypes.HDC]
    gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    if use_ulw:
        push_frame()
    else:
        # classic layered window: fully opaque, set BEFORE it moves behind the icons
        user32.SetLayeredWindowAttributes(host, 0, 255, 0x2)

        def push_frame():                   # noqa: F811 - draw straight onto our window
            hdc = user32.GetDC(host)
            ok = gdi32.BitBlt(hdc, 0, 0, W, H, memdc, 0, 0, 0x00CC0020)      # SRCCOPY
            gdi32.GdiFlush()
            user32.ReleaseDC(host, hdc)
            return ok
    # Clue from your PC: a window that was SHOWN before moving behind the icons did appear.
    # So show it once, off-screen, let Windows draw it, then move it into the desktop.
    user32.SetWindowPos(host, None, -W - 100, 0, W, H, 0x0040 | 0x0010 | 0x0004)   # SHOWWINDOW|NOACTIVATE|NOZORDER
    push_frame()
    msg0 = wintypes.MSG()
    t_end = time.time() + 0.4
    while time.time() < t_end:
        while user32.PeekMessageW(ctypes.byref(msg0), None, 0, 0, 1):
            user32.TranslateMessage(ctypes.byref(msg0))
            user32.DispatchMessageW(ctypes.byref(msg0))
        time.sleep(0.02)
    layout, defview = _place_host(host, W, H, ulw=True, method=placement)
    layout += f" (method {method})"

    # ---------- FFmpeg decodes, we copy each frame into the DIB and hand it to Windows
    vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=bicubic,"
          f"crop={W}:{H},fps=30,format=bgra")
    proc = subprocess.Popen(
        [ffmpeg, "-loglevel", "quiet", "-nostdin", "-stream_loop", "-1", "-re", "-i", video,
         "-an", "-vf", vf, "-f", "rawvideo", "pipe:1"],
        stdout=subprocess.PIPE, creationflags=NO_WINDOW, bufsize=0)
    frame_bytes = W * H * 4
    lock = threading.Lock()
    state = {"run": True, "new": False, "frames": 0}

    def reader():
        buf = bytearray(frame_bytes)
        mv = memoryview(buf)
        cbuf = (ctypes.c_char * frame_bytes).from_buffer(buf)
        while state["run"]:
            n = 0
            while n < frame_bytes:
                got = proc.stdout.readinto(mv[n:])
                if not got:
                    state["run"] = False
                    return
                n += got
            with lock:
                ctypes.memmove(bits, ctypes.addressof(cbuf), frame_bytes)
                state["new"] = True
    threading.Thread(target=reader, daemon=True).start()

    msg = wintypes.MSG()
    started = time.time()
    reported = False
    try:
        while state["run"]:
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):     # PM_REMOVE
                if msg.message == 0x0012:                                    # WM_QUIT
                    state["run"] = False
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            if state["new"]:
                with lock:
                    ok = push_frame()
                    state["new"] = False
                state["frames"] += 1
                if not reported:
                    err = kernel32.GetLastError()
                    ex = user32.GetWindowLongPtrW(host, GWL_EXSTYLE) & 0xFFFFFFFF
                    log(f"[player] first frame: {'UpdateLayeredWindow' if use_ulw else 'BitBlt'}={'OK' if ok else 'FAILED'}"
                        f" (error {err}), host exstyle=0x{ex:08X}")
                    if not ok:
                        status(state="error", msg=f"Windows refused the video frames (error {err})")
                        break
                    status(state="playing", host=os.getpid(), decoder=proc.pid, layout=layout,
                           size=f"{W}x{H}")
                    log(f"Video playing ({layout} desktop, {W}x{H}): {os.path.basename(video)}")
                    reported = True
            else:
                time.sleep(0.004)
            if not reported and time.time() - started > 12:
                status(state="error", msg="FFmpeg couldn't read this video")
                break
            if proc.poll() is not None and not state["new"]:
                break
    finally:
        state["run"] = False
        if proc.poll() is None:
            proc.kill()
        user32.DestroyWindow(host)


def player_command(video):
    if getattr(sys, "frozen", False):
        return [sys.executable, "--player", video]
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return [pyw if os.path.exists(pyw) else exe, os.path.abspath(__file__), "--player", video]


NATIVE_PLAYER = os.path.join(BASE, "WallShellPlayer.exe")


def start_builtin_video(path):
    if not IS_WINDOWS:
        return False, "Windows only"
    if not find_tool("ffmpeg"):
        return False, "FFmpeg not found - install it with: winget install Gyan.FFmpeg"
    stop_builtin_video()
    started = False
    if os.path.exists(NATIVE_PLAYER) and load_config().get("use_native", True):
        # Native player (a real Windows program). Smart App Control may block it.
        method = str(load_config().get("video_layer", 1))
        try:
            subprocess.Popen([NATIVE_PLAYER, "--ffmpeg", find_tool("ffmpeg"), "--video", path,
                              "--method", method, "--status", PLAYER_PID, "--log", LOG_FILE],
                             creationflags=NO_WINDOW)
            started = True
        except OSError as e:
            log(f"Native player blocked by Windows ({e}); using the Python player instead.")
            cfg = load_config()
            cfg["use_native"] = False       # don't keep trying a blocked program
            save_config(cfg)
    if not started:
        subprocess.Popen(player_command(path), creationflags=NO_WINDOW)
    for _ in range(150):                     # wait up to 15 s for the host to report
        time.sleep(0.1)
        info = player_info()
        if info.get("state") == "playing":
            return True, ""
        if info.get("state") == "error":
            return False, info.get("msg", "unknown error")
    return False, "the video player didn't start in time"


def run_lively(cfg, *args):
    exe = find_lively(cfg)
    if not exe:
        return False
    try:
        subprocess.run([exe, *args], creationflags=NO_WINDOW, timeout=30)
        return True
    except Exception as e:                  # noqa: BLE001
        log(f"Lively command failed: {e}")
        return False


# IDesktopWallpaper (Windows 8+): sets picture + position without touching the registry,
# which matters for the Store version (its registry writes go to a private copy).
_DW_POSITIONS = {"center": 0, "tile": 1, "stretch": 2, "fit": 3, "fill": 4, "span": 5}


def _set_picture_com(path, style):
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16),
                    ("d", ctypes.c_ubyte * 8)]

    def guid(text):
        g = GUID()
        ctypes.oledll.ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(g))
        return g
    ole32 = ctypes.oledll.ole32
    ctypes.windll.ole32.CoInitialize(None)          # harmless if already done
    ptr = ctypes.c_void_p()
    ole32.CoCreateInstance(ctypes.byref(guid("{C2CF3110-460E-4fc1-B9D0-8A1C0C9CC4BD}")), None, 4,
                           ctypes.byref(guid("{B92B56A9-8B55-4E14-9A89-0199BBB6F93B}")), ctypes.byref(ptr))
    vtbl = ctypes.cast(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    HR = ctypes.HRESULT
    release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
    set_wp = ctypes.WINFUNCTYPE(HR, ctypes.c_void_p, wintypes.LPCWSTR, wintypes.LPCWSTR)(vtbl[3])
    set_pos = ctypes.WINFUNCTYPE(HR, ctypes.c_void_p, ctypes.c_int)(vtbl[10])
    try:
        set_pos(ptr, _DW_POSITIONS.get(style, 4))
        set_wp(ptr, None, path)                     # None = every monitor
    finally:
        release(ptr)
    return True


def set_picture(path):
    if not IS_WINDOWS:
        return False
    cfg = load_config()
    style = cfg.get("style", "fill")
    if cfg.get("auto_straighten", True) and exif_turn(path):
        try:                                        # Windows ignores the photo's turn note
            path = straighten_picture(path, auto=False)[0]
        except Exception as e:                      # noqa: BLE001
            log(f"Couldn't straighten {path}: {e}")
    try:
        return _set_picture_com(path, style)
    except Exception as e:                          # noqa: BLE001  (fall back to the classic way)
        log(f"IDesktopWallpaper failed ({e}); using the classic method.")
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop", 0,
                        winreg.KEY_SET_VALUE) as k:
        style, tile = PICTURE_STYLES.get(load_config().get("style", "fill"), ("10", "0"))
        winreg.SetValueEx(k, "WallpaperStyle", 0, winreg.REG_SZ, style)
        winreg.SetValueEx(k, "TileWallpaper", 0, winreg.REG_SZ, tile)
    return bool(user32.SystemParametersInfoW(20, 0, path, 3))     # 20 = set wallpaper


VIDEO_ENGINES = {"auto": "Automatic", "builtin": "Built-in player (FFmpeg)",
                 "lively": "Lively Wallpaper"}


def apply_wallpaper(cfg, path):
    """Returns (ok, message)."""
    if not path:
        return False, "nothing to apply"
    if not is_video(path):
        log(f"Picture wallpaper: {path}")
        stop_builtin_video()
        if find_lively(cfg):
            run_lively(cfg, "closewp", "--monitor", "-1")
        return (set_picture(path), "")

    log(f"Video wallpaper: {path}")
    engine = cfg.get("video_engine", "auto")
    # Automatic: Lively first when it's installed (it supports the newest Windows desktops),
    # otherwise the built-in player
    # Automatic: our own player first, Lively as a backup if it's installed
    order = {"auto": ["builtin"] + (["lively"] if find_lively(cfg) else [])}.get(engine, [engine])
    errors = []
    for e in order:
        if e == "builtin":
            ok, msg = start_builtin_video(path)
            if ok:
                if find_lively(cfg):
                    run_lively(cfg, "closewp", "--monitor", "-1")
                return True, ""
            errors.append(f"Built-in player: {msg}")
        elif e == "lively":
            if find_lively(cfg):
                stop_builtin_video()
                if run_lively(cfg, "setwp", "--file", path):
                    return True, ""
            errors.append("Lively: Livelycu.exe not found")
        elif e == "windows":
            stop_builtin_video()
            if set_picture(path):           # works on Windows builds with video wallpapers
                return True, ""
            errors.append("Windows: this Windows version doesn't accept video wallpapers")
    log("Video failed: " + " | ".join(errors))
    return False, "\n".join(errors)


# ============================================================================
# 6. QUALITY BOOST: make pictures and videos Full HD / 2K / 4K / 8K
# ============================================================================
SIZES = {"Original": None, "Full HD": 1080, "2K": 1440, "4K": 2160, "8K": 4320}
SHAPES = {"Keep shape": "keep", "Fill screen": "fill", "Fit + blur sides": "fit"}
FOCUS = {"Center": (0.5, 0.5), "Top": (0.5, 0.0), "Bottom": (0.5, 1.0),
         "Left": (0.0, 0.5), "Right": (1.0, 0.5)}
AI_PICTURE_MODELS = {"AI · Anime / art": "realesrgan-x4plus-anime",
                     "AI · Photo": "realesrgan-x4plus"}


def even(x):
    return max(2, int(round(x / 2)) * 2)


def target_box(height, ratio, src_w, src_h):
    """Width x height of the result for a chosen size and the screen's shape."""
    h = height or src_h
    return even(h * ratio), even(h)


# ---------------------------------------------------------------- upright pictures
# Phones often save photos sideways/upside down with a hidden "turn me" note (EXIF).
# Windows and the upscaler ignore that note, so WallShell turns the pixels themselves.
def exif_turn(path):
    """Degrees the hidden EXIF note asks for (0 if none)."""
    from PIL import Image
    try:
        with Image.open(path) as im:
            o = im.getexif().get(0x0112, 1)
    except Exception:                               # noqa: BLE001
        return 0
    return {3: 180, 6: 270, 8: 90}.get(o, 0) if o in (3, 6, 8) else (-1 if o in (2, 4, 5, 7) else 0)


FACE_MODEL = "face_detection_yunet.onnx"          # OpenCV YuNet (MIT), ~230 KB, in models\


def _face_model():
    for folder in (BUNDLE, BASE):
        f = os.path.join(folder, "models", FACE_MODEL)
        if os.path.exists(f):
            return f
    return None


def guess_turn(im):
    """Look for faces at 0/90/180/270 degrees. Returns the turn (counter-clockwise) that
    shows upright faces, or 0 when the picture already looks upright or has no faces."""
    model = _face_model()
    if not model:
        return 0
    try:
        import cv2
        import numpy as np
        try:
            cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
        except Exception:                           # noqa: BLE001
            pass
        small = im.convert("RGB")
        small.thumbnail((640, 640))

        def faces(angle):
            g = np.ascontiguousarray(np.asarray(small.rotate(angle, expand=True))[:, :, ::-1])
            det = cv2.FaceDetectorYN.create(model, "", (g.shape[1], g.shape[0]), 0.85, 0.3, 50)
            _, found = det.detect(g)
            return 0 if found is None else len(found)
        if faces(0):
            return 0                                # already upright
        counts = {a: faces(a) for a in (180, 90, 270)}
        best = max(counts, key=counts.get)
        return best if counts[best] else 0
    except Exception as e:                          # noqa: BLE001
        log(f"Face check skipped: {e}")
        return 0


def straighten_picture(src, extra_turn=0, auto=True, dest=None):
    """Return (path, note). Fixes the EXIF turn, guesses the turn from faces (auto), then
    adds extra_turn (counter-clockwise degrees). Writes a new file only when needed."""
    from PIL import Image, ImageOps
    if is_video(src):
        return src, ""
    with Image.open(src) as im0:
        im0.load()
        fmt = im0.format
        exif_fix = exif_turn(src) != 0
        im = ImageOps.exif_transpose(im0) if exif_fix else im0.copy()
    turn, note = 0, ""
    if exif_fix:
        note = "turned upright (photo info)"
    elif auto:
        turn = guess_turn(im)
        if turn:
            note = "turned upright (faces)"
    turn = (turn + extra_turn) % 360
    if turn:
        im = im.rotate(turn, expand=True)
        if extra_turn:
            note = "rotated"
    if not exif_fix and not turn:
        return src, ""
    if dest is None:
        work = os.path.join(DATA, "work")
        os.makedirs(work, exist_ok=True)
        stem, ext = os.path.splitext(os.path.basename(src))
        if ext.lower() not in (".jpg", ".jpeg", ".png", ".bmp", ".webp"):
            ext = ".png"
        dest = os.path.join(work, f"{stem}{ext}")
        n = 1
        while os.path.exists(dest) and os.path.abspath(dest) != os.path.abspath(src):
            dest = os.path.join(work, f"{stem} ({n}){ext}")
            n += 1
    ext = os.path.splitext(dest)[1].lower()
    if ext in (".jpg", ".jpeg"):
        im.convert("RGB").save(dest, "JPEG", quality=96, subsampling=0)
    else:
        im.save(dest)
    return dest, note


def upright_source(src):
    """Copy only when the EXIF note says turn (used before boosting/AI)."""
    if is_video(src) or not exif_turn(src):
        return src
    return straighten_picture(src, auto=False)[0]


def straighten_library(progress=None):
    """Settings button: straighten every picture already in WallShell (its own copies)."""
    cfg = load_config()
    fixed = 0
    files = [r["file"] for r in cfg.get("rules", []) if r.get("file")]
    if cfg.get("default"):
        files.append(cfg["default"])
    items = sorted(set(files))
    for i, rel in enumerate(items):
        path = media_path(rel)
        if not path or not os.path.exists(path) or is_video(path):
            continue
        if progress:
            progress(i / max(1, len(items)), os.path.basename(path))
        try:
            new, note = straighten_picture(path)
            if note:
                if os.path.abspath(new) != os.path.abspath(path):
                    os.replace(new, path)
                fixed += 1
        except Exception as e:                      # noqa: BLE001
            log(f"Straighten {path}: {e}")
    return fixed


def needs_work(size_label, shape_label):
    return SIZES.get(size_label) is not None or SHAPES.get(shape_label) != "keep"


def describe_result(size_label, shape_label, ratio, src_w, src_h):
    W, H = target_box(SIZES[size_label], ratio, src_w, src_h)
    shape = SHAPES[shape_label]
    if shape == "keep":
        s = min(W / src_w, H / src_h)
        W, H = even(src_w * s), even(src_h * s)
    if shape == "fill":
        factor = max(W / src_w, H / src_h)
    else:
        factor = min(W / src_w, H / src_h)
    return W, H, factor


# ---------- pictures
def fit_picture(im, size, shape="fill", focus="Center", sharpen=True):
    from PIL import Image, ImageEnhance, ImageFilter, ImageOps
    im = im.convert("RGB")
    W, H = size
    if shape == "fill":
        out = ImageOps.fit(im, size, Image.LANCZOS, centering=FOCUS.get(focus, (0.5, 0.5)))
        scale = max(W / im.width, H / im.height)
    elif shape == "fit":
        bg = ImageOps.fit(im, (max(W // 10, 1), max(H // 10, 1)), Image.BILINEAR)
        bg = bg.filter(ImageFilter.GaussianBlur(4)).resize(size, Image.BICUBIC)
        out = ImageEnhance.Brightness(bg).enhance(0.5)
        fg = ImageOps.contain(im, size, Image.LANCZOS)
        out.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
        scale = min(W / im.width, H / im.height)
    else:                                   # keep shape, just resize
        out = ImageOps.contain(im, size, Image.LANCZOS)
        scale = out.width / im.width
    if sharpen and scale > 1.15:
        out = out.filter(ImageFilter.UnsharpMask(radius=2, percent=60, threshold=2))
    return out


def ai_upscale_picture(src, model, dest):
    ai = find_ai_upscaler()
    subprocess.run([ai, "-i", src, "-o", dest, "-n", model, "-s", "4"],
                   cwd=os.path.dirname(ai), creationflags=NO_WINDOW, capture_output=True)
    return os.path.exists(dest)


def enhance_picture(src, size_label, shape_label, focus, method, ratio, progress=None):
    from PIL import Image
    src = upright_source(src)
    im = Image.open(src)
    im.load()
    W, H, factor = describe_result(size_label, shape_label, ratio, im.width, im.height)
    if method in AI_PICTURE_MODELS and find_ai_upscaler() and factor > 1.1:
        if progress:
            progress(None, "AI is redrawing the picture…")
        tmp = os.path.join(DATA, "ai_tmp.png")
        if ai_upscale_picture(src, AI_PICTURE_MODELS[method], tmp):
            im = Image.open(tmp)
            im.load()
            os.remove(tmp)
    if progress:
        progress(None, "Shaping and sharpening…")
    shape = SHAPES[shape_label]
    box = target_box(SIZES[size_label], ratio, im.width, im.height) if shape != "keep" else (W, H)
    out = fit_picture(im, box, shape, focus)
    stem = os.path.splitext(os.path.basename(src))[0]
    dest = unique_media_name(f"{stem} ({size_label if SIZES[size_label] else 'fitted'}).jpg")
    out.save(dest, quality=95, subsampling=0)
    return "media/" + os.path.basename(dest)


# ---------- videos
def probe_video(path):
    """Width, height, frames-per-second and duration of a video (needs ffprobe)."""
    ffprobe = find_tool("ffprobe")
    if not ffprobe:
        return None
    r = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height,r_frame_rate:format=duration", "-of", "json", path],
                       capture_output=True, text=True, creationflags=NO_WINDOW)
    try:
        info = json.loads(r.stdout)
        s = info["streams"][0]
        num, den = s.get("r_frame_rate", "30/1").split("/")
        fps = float(num) / float(den or 1) or 30.0
        dur = float(info.get("format", {}).get("duration") or 0)
        return {"w": int(s["width"]), "h": int(s["height"]), "fps": fps, "duration": dur}
    except (KeyError, IndexError, ValueError, json.JSONDecodeError):
        return None


def video_filter(shape, W, H, focus, sharpen):
    """Build an FFmpeg filter that resizes/crops/blurs to W x H."""
    sh = ",unsharp=5:5:0.5" if sharpen else ""
    fx, fy = FOCUS.get(focus, (0.5, 0.5))
    if shape == "fill":
        chain = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,"
                 f"crop={W}:{H}:(iw-{W})*{fx}:(ih-{H})*{fy}{sh},setsar=1,format=yuv420p[v]")
    elif shape == "fit":
        bw, bh = even(W / 8), even(H / 8)
        chain = (f"[0:v]split[a][b];"
                 f"[a]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},"
                 f"boxblur=8,scale={W}:{H},eq=brightness=-0.18[bg];"
                 f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos{sh}[fg];"
                 f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuv420p[v]")
    else:
        chain = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos,"
                 f"scale=trunc(iw/2)*2:trunc(ih/2)*2{sh},setsar=1,format=yuv420p[v]")
    return chain


def _run_ffmpeg(args, duration, progress, label):
    """Run FFmpeg and report progress (0..1)."""
    ffmpeg = find_tool("ffmpeg")
    p = subprocess.Popen([ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                          "-progress", "pipe:1", "-nostats", *args],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         creationflags=NO_WINDOW)
    for line in p.stdout:
        if line.startswith("out_time_us=") and duration and progress:
            try:
                progress(min(int(line.split("=")[1]) / 1e6 / duration, 1.0), label)
            except ValueError:
                pass
    err = p.stderr.read()
    if p.wait() != 0:
        raise RuntimeError(f"FFmpeg failed:\n{err[-600:]}")


def enhance_video(src, size_label, shape_label, focus, method, ratio, progress=None):
    if not find_tool("ffmpeg"):
        raise RuntimeError("Video quality boost needs FFmpeg.\n\nInstall it with:\n"
                           "    winget install Gyan.FFmpeg\nthen restart the app.")
    info = probe_video(src) or {"w": 1920, "h": 1080, "fps": 30, "duration": 0}
    W, H, factor = describe_result(size_label, shape_label, ratio, info["w"], info["h"])
    shape = SHAPES[shape_label]
    if shape != "keep":
        W, H = target_box(SIZES[size_label], ratio, info["w"], info["h"])
    stem = os.path.splitext(os.path.basename(src))[0]
    dest = unique_media_name(f"{stem} ({size_label if SIZES[size_label] else 'fitted'}).mp4")
    enc = h264_args() + ["-movflags", "+faststart"]
    use_ai = method.startswith("AI") and find_ai_upscaler() and factor > 1.1

    if not use_ai:
        _run_ffmpeg(["-i", src, "-filter_complex", video_filter(shape, W, H, focus, factor > 1.1),
                     "-map", "[v]", "-map", "0:a?", "-c:a", "aac", "-b:a", "192k", *enc, dest],
                    info["duration"], progress, "Upscaling video…")
        return "media/" + os.path.basename(dest)

    # --- AI path: split into frames -> AI redraws each frame -> join back together
    work = os.path.join(DATA, "ai_video_tmp")
    shutil.rmtree(work, ignore_errors=True)
    fin, fout = os.path.join(work, "in"), os.path.join(work, "out")
    os.makedirs(fin)
    os.makedirs(fout)
    try:
        _run_ffmpeg(["-i", src, "-q:v", "2", os.path.join(fin, "%06d.jpg")],
                    info["duration"], progress, "Step 1/3 · Splitting into frames…")
        total = len(os.listdir(fin))
        scale = min(4, max(2, math.ceil(factor)))
        ai = find_ai_upscaler()
        p = subprocess.Popen([ai, "-i", fin, "-o", fout, "-n", "realesr-animevideov3",
                              "-s", str(scale), "-f", "png"], cwd=os.path.dirname(ai),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=NO_WINDOW)
        while p.poll() is None:
            if progress and total:
                done = len(os.listdir(fout))
                progress(done / total, f"Step 2/3 · AI redrawing frame {done} of {total}…")
            time.sleep(1)
        out_pattern = os.path.join(fout, "%06d.png")
        _run_ffmpeg(["-framerate", f"{info['fps']:.5f}", "-i", out_pattern, "-i", src,
                     "-filter_complex", video_filter(shape, W, H, focus, False),
                     "-map", "[v]", "-map", "1:a?", "-c:a", "aac", "-b:a", "192k",
                     "-shortest", *enc, dest],
                    info["duration"], progress, "Step 3/3 · Building the new video…")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return "media/" + os.path.basename(dest)


def video_frame(path, at=1.0):
    """A still picture from a video (for previews). Cached in wallpaper_data/thumbs."""
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg or not path or not os.path.exists(path):
        return None
    key = hashlib.md5(f"{path}{os.path.getmtime(path)}".encode()).hexdigest()
    out = os.path.join(THUMBS, key + ".jpg")
    if not os.path.exists(out):
        for t in (at, 0):
            subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-ss", str(t), "-i", path,
                            "-frames:v", "1", "-vf", "scale=640:-2", out],
                           capture_output=True, creationflags=NO_WINDOW)
            if os.path.exists(out):
                break
    return out if os.path.exists(out) else None


# ---------- from a web link
def download_from_link(url, progress=None):
    """Download a picture/video from a link. Direct file links always work;
    pages from video sites work when yt-dlp is installed (pip install yt-dlp)."""
    url = url.strip()
    path_part = urllib.parse.urlparse(url).path.lower()
    if path_part.endswith(IMAGE_TYPES + VIDEO_TYPES):
        name = urllib.parse.unquote(os.path.basename(urllib.parse.urlparse(url).path)) or "download"
        dest = unique_media_name(name)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as r, open(dest, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            got = 0
            while chunk := r.read(1 << 16):
                f.write(chunk)
                got += len(chunk)
                if progress and total:
                    progress(got / total, f"Downloading… {got // 1_000_000} MB")
        return "media/" + os.path.basename(dest)

    if not has_ytdlp():
        raise RuntimeError("This link is a web page, not a direct file.\n\n"
                           "To download from video sites, install yt-dlp:\n"
                           "    pip install yt-dlp\nthen restart the app.")
    import yt_dlp

    def hook(d):
        if progress and d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                progress(d.get("downloaded_bytes", 0) / total, "Downloading video…")
    opts = {"outtmpl": os.path.join(MEDIA, "%(title).80s.%(ext)s"), "noplaylist": True,
            "quiet": True, "no_warnings": True, "progress_hooks": [hook],
            "format": "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b",
            "merge_output_format": "mp4", "restrictfilenames": False}
    if find_tool("ffmpeg"):
        opts["ffmpeg_location"] = os.path.dirname(find_tool("ffmpeg"))
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        fp = None
        for d in info.get("requested_downloads") or []:
            fp = d.get("filepath") or fp
        fp = fp or ydl.prepare_filename(info)
    if not fp or not os.path.exists(fp):
        raise RuntimeError("The download finished but the file couldn't be found.")
    return "media/" + os.path.basename(fp)


# ============================================================================
# 6b. AI STUDIO: fix & enhance, and turn a still picture into a live wallpaper
# ============================================================================
def has_numpy_cv2():
    try:
        import cv2  # noqa: F401
        import numpy  # noqa: F401
        return True
    except ImportError:
        return False


def _ai_video_frames(src, info, scale, progress):
    """Split a video into frames and let the AI redraw each one.
    Returns (work_folder, pattern_of_redrawn_frames)."""
    work = os.path.join(DATA, "ai_video_tmp")
    shutil.rmtree(work, ignore_errors=True)
    fin, fout = os.path.join(work, "in"), os.path.join(work, "out")
    os.makedirs(fin)
    os.makedirs(fout)
    _run_ffmpeg(["-i", src, "-q:v", "2", os.path.join(fin, "%06d.jpg")],
                info["duration"], progress, "Step 1/3 · Splitting into frames…")
    total = len(os.listdir(fin))
    ai = find_ai_upscaler()
    p = subprocess.Popen([ai, "-i", fin, "-o", fout, "-n", "realesr-animevideov3",
                          "-s", str(scale), "-f", "png"], cwd=os.path.dirname(ai),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    while p.poll() is None:
        if progress and total:
            done = len(os.listdir(fout))
            progress(done / total, f"Step 2/3 · AI redrawing frame {done} of {total}…")
        time.sleep(1)
    return work, os.path.join(fout, "%06d.png")


def fix_picture(src, ai_style, colors, sharpen, denoise, bigger, progress=None):
    """Clean up a picture: AI clean-up (removes blur and JPEG blocks), noise removal,
    better colours and sharpening. bigger=True makes it 2x larger."""
    from PIL import Image, ImageEnhance, ImageFilter, ImageOps
    src = upright_source(src)
    im = Image.open(src)
    im.load()
    im = im.convert("RGB")
    target = (im.width * (2 if bigger else 1), im.height * (2 if bigger else 1))
    if ai_style in AI_PICTURE_MODELS and find_ai_upscaler():
        if progress:
            progress(None, "AI is cleaning and redrawing the picture…")
        tmp = os.path.join(DATA, "ai_tmp.png")
        if ai_upscale_picture(src, AI_PICTURE_MODELS[ai_style], tmp):
            im = Image.open(tmp).convert("RGB")
            os.remove(tmp)
    if progress:
        progress(None, "Finishing touches…")
    if denoise:
        if has_numpy_cv2():
            import cv2
            import numpy as np
            arr = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)
            arr = cv2.fastNlMeansDenoisingColored(arr, None, 5, 5, 7, 21)
            im = Image.fromarray(cv2.cvtColor(arr, cv2.COLOR_BGR2RGB))
        else:
            im = im.filter(ImageFilter.MedianFilter(3))
    if im.size != target:
        im = im.resize(target, Image.LANCZOS)
    if colors:
        im = ImageOps.autocontrast(im, cutoff=0.5)
        im = ImageEnhance.Color(im).enhance(1.12)
    if sharpen:
        im = im.filter(ImageFilter.UnsharpMask(radius=2, percent=70, threshold=2))
    stem = os.path.splitext(os.path.basename(src))[0]
    dest = unique_media_name(f"{stem} (fixed).jpg")
    im.save(dest, quality=95, subsampling=0)
    return "media/" + os.path.basename(dest)


def fix_video(src, ai, colors, sharpen, denoise, bigger, progress=None):
    if not find_tool("ffmpeg"):
        raise RuntimeError("Video tools need FFmpeg:\n    winget install Gyan.FFmpeg")
    info = probe_video(src) or {"w": 1920, "h": 1080, "fps": 30, "duration": 0}
    W, H = even(info["w"] * (2 if bigger else 1)), even(info["h"] * (2 if bigger else 1))
    filters = [f"scale={W}:{H}:flags=lanczos"]
    if denoise:
        filters.append("hqdn3d=3:3:6:6")
    if colors:
        filters.append("eq=contrast=1.06:saturation=1.15")
    if sharpen:
        filters.append("unsharp=5:5:0.7")
    chain = "[0:v]" + ",".join(filters) + ",setsar=1,format=yuv420p[v]"
    stem = os.path.splitext(os.path.basename(src))[0]
    dest = unique_media_name(f"{stem} (fixed).mp4")
    enc = h264_args() + ["-movflags", "+faststart"]
    if ai and find_ai_upscaler():
        work, pattern = _ai_video_frames(src, info, 2, progress)
        try:
            _run_ffmpeg(["-framerate", f"{info['fps']:.5f}", "-i", pattern, "-i", src,
                         "-filter_complex", chain, "-map", "[v]", "-map", "1:a?", "-c:a", "aac",
                         "-shortest", *enc, dest], info["duration"], progress,
                        "Step 3/3 · Building the fixed video…")
        finally:
            shutil.rmtree(work, ignore_errors=True)
    else:
        _run_ffmpeg(["-i", src, "-filter_complex", chain, "-map", "[v]", "-map", "0:a?",
                     "-c:a", "aac", *enc, dest], info["duration"], progress, "Fixing video…")
    return "media/" + os.path.basename(dest)


# ---------------------------------------------------------------- 6b-2. Looks (style)
LOOKS = {
    "realistic": "📷  Very realistic",
    "semi": "🎨  Semi-cartoon",
    "cartoon": "🖍  Cartoon",
}


def _palette(arr, k):
    """k main colours of a picture (k-means on a small copy)."""
    import cv2
    import numpy as np
    small = cv2.resize(arr, (min(320, arr.shape[1]), min(320, arr.shape[1]) * arr.shape[0] // arr.shape[1] or 1),
                       interpolation=cv2.INTER_AREA)
    data = small.reshape(-1, 3).astype(np.float32)
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    _, _, centers = cv2.kmeans(data, k, None, crit, 3, cv2.KMEANS_PP_CENTERS)
    return centers.astype(np.float32)


_PAL_LUT = {}


def _apply_palette(arr, centers):
    """Snap every pixel to its nearest palette colour, using a 32x32x32 lookup table
    (fast enough for video)."""
    import numpy as np
    key = centers.tobytes()
    lut = _PAL_LUT.get(key)
    if lut is None:
        g = (np.arange(32, dtype=np.float32) * 8 + 4)
        grid = np.stack(np.meshgrid(g, g, g, indexing="ij"), -1).reshape(-1, 3)
        idx = ((grid[:, None, :] - centers[None, :, :]) ** 2).sum(2).argmin(1)
        lut = centers[idx].astype(np.uint8).reshape(32, 32, 32, 3)
        if len(_PAL_LUT) > 8:
            _PAL_LUT.clear()
        _PAL_LUT[key] = lut
    q = arr >> 3
    return lut[q[:, :, 0], q[:, :, 1], q[:, :, 2]]


def _edges(smooth, scale, strength):
    """Clean ink outlines from an already-smoothed picture: 1.0 = no line, 0.0 = black."""
    import cv2
    import numpy as np
    gray = cv2.cvtColor(smooth, cv2.COLOR_BGR2GRAY)
    gray = cv2.medianBlur(gray, 5)
    block = int(11 * scale) | 1
    thr = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, block, 5)
    lines = 255 - thr
    # drop tiny specks so only real outlines stay
    n, lab, stats, _ = cv2.connectedComponentsWithStats(lines, connectivity=8)
    keep = np.zeros(n, np.uint8)
    keep[1:] = (stats[1:, cv2.CC_STAT_AREA] >= int(40 * scale * scale)).astype(np.uint8) * 255
    lines = keep[lab]
    lines = cv2.GaussianBlur(lines, (0, 0), 0.6 * scale)        # smooth, not jagged
    return 1.0 - strength * (lines.astype(np.float32) / 255.0)[:, :, None]


def _smooth(arr, passes, d, sc, ss):
    """Edge-keeping blur (done at half size on big pictures, for speed)."""
    import cv2
    h, w = arr.shape[:2]
    passes = max(1, round(passes * min(1.0, min(w, h) / 1000)))   # small pictures: lighter
    half = min(w, h) > 1300
    sm = cv2.resize(arr, (w // 2, h // 2), interpolation=cv2.INTER_AREA) if half else arr
    for _ in range(passes):
        sm = cv2.bilateralFilter(sm, d, sc, ss)
    return cv2.resize(sm, (w, h), interpolation=cv2.INTER_CUBIC) if half else sm


def _saturate(img, factor, lift=0.0):
    import cv2
    import numpy as np
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV).astype(np.float32)
    hsv[:, :, 1] = np.clip(hsv[:, :, 1] * factor, 0, 255)
    if lift:
        hsv[:, :, 2] = np.clip(hsv[:, :, 2] * (1 - lift) + 255 * lift, 0, 255)
    return cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)


def look_frame(arr, look, strength=0.8, palette=None):
    """Restyle one BGR picture (numpy uint8). Returns BGR uint8."""
    import cv2
    import numpy as np
    h, w = arr.shape[:2]
    scale = max(1.0, min(w, h) / 1080)              # keep strokes the same on 4K
    if look == "realistic":
        # like a high-end camera: clean, clear detail, natural depth and colour - no "HDR" look
        clean = cv2.bilateralFilter(arr, 5, 18, 5)                  # removes grain, keeps texture
        lab = cv2.cvtColor(clean, cv2.COLOR_BGR2LAB)
        l, a, b = cv2.split(lab)
        l2 = cv2.createCLAHE(clipLimit=1.3, tileGridSize=(6, 6)).apply(l)
        l = cv2.addWeighted(l, 0.4, l2, 0.6, 0)                     # gentle local depth
        out = cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)
        det = cv2.detailEnhance(out, sigma_s=6, sigma_r=0.06)
        out = cv2.addWeighted(out, 0.6, det, 0.4, 0)                # micro-detail, not crunchy
        f = out.astype(np.float32) / 255.0
        f = f + 0.12 * (f - f ** 2) * (2 * f - 1)                   # soft film S-curve
        out = np.clip(f * 255, 0, 255).astype(np.uint8)
        hsv = cv2.cvtColor(out, cv2.COLOR_BGR2HSV).astype(np.float32)
        hsv[:, :, 1] = np.clip(hsv[:, :, 1] * (1 + 0.12 * (1 - hsv[:, :, 1] / 255)), 0, 255)  # vibrance
        out = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)
        blur = cv2.GaussianBlur(out, (0, 0), 1.0 * scale)
        out = cv2.addWeighted(out, 1.25, blur, -0.25, 0)            # crisp edges
    elif look == "semi":
        # painted / animated-film look: smooth surfaces, soft shading, thin outlines
        sm = _smooth(arr, 3, 9, 55, 7)
        sm = cv2.edgePreservingFilter(sm, flags=cv2.RECURS_FILTER, sigma_s=30, sigma_r=0.3)
        pal = palette if palette is not None else _palette(sm, 28)
        flat = _apply_palette(sm, pal)
        sm = cv2.addWeighted(sm, 0.6, flat, 0.4, 0)                 # keep some soft shading
        sm = _saturate(sm, 1.25, 0.04)
        out = (sm.astype(np.float32) * _edges(sm, scale, 0.55)).astype(np.uint8)
    else:  # cartoon
        # bold flat colours and clean black outlines
        sm = _smooth(arr, 6, 9, 80, 9)
        pal = palette if palette is not None else _palette(sm, 14)
        flat = cv2.medianBlur(_apply_palette(sm, pal), 7)
        flat = _saturate(flat, 1.35, 0.06)
        out = (flat.astype(np.float32) * _edges(sm, scale, 0.95)).astype(np.uint8)
    if strength < 0.999:
        out = cv2.addWeighted(out, float(strength), arr, float(1 - strength), 0)
    return out


def look_palette(arr, look):
    """Fixed colours for a whole video, so cartoon colours don't flicker frame to frame."""
    if look == "realistic":
        return None
    import cv2
    sm = _smooth(arr, 3, 9, 70, 8)
    return _palette(sm, 28 if look == "semi" else 14)


def restyle_picture(src, look, strength=0.8, progress=None):
    import cv2
    import numpy as np
    from PIL import Image
    if not has_numpy_cv2():
        raise RuntimeError("Styles need numpy and OpenCV:\n    pip install numpy opencv-python")
    src = upright_source(src)
    if progress:
        progress(None, {"realistic": "Making it look real…", "semi": "Painting a semi-cartoon…",
                        "cartoon": "Drawing the cartoon…"}[look])
    with Image.open(src) as im:
        arr = cv2.cvtColor(np.asarray(im.convert("RGB")), cv2.COLOR_RGB2BGR)
    out = look_frame(arr, look, strength)
    stem = os.path.splitext(os.path.basename(src))[0]
    tag = {"realistic": "realistic", "semi": "semi-cartoon", "cartoon": "cartoon"}[look]
    dest = unique_media_name(f"{stem} ({tag}).jpg")
    Image.fromarray(cv2.cvtColor(out, cv2.COLOR_BGR2RGB)).save(dest, quality=95, subsampling=0)
    return "media/" + os.path.basename(dest)


def restyle_video(src, look, strength=0.8, progress=None):
    """Restyle every frame of a video (sound kept)."""
    import numpy as np
    if not find_tool("ffmpeg"):
        raise RuntimeError("Video tools need FFmpeg:\n    winget install Gyan.FFmpeg")
    if not has_numpy_cv2():
        raise RuntimeError("Styles need numpy and OpenCV:\n    pip install numpy opencv-python")
    info = probe_video(src) or {"w": 1920, "h": 1080, "fps": 30, "duration": 0}
    OW, OH, fps = even(info["w"]), even(info["h"]), info.get("fps") or 30
    work = 1080 if look == "realistic" else 720     # flat cartoon colours scale up cleanly
    k = min(1.0, work / max(1, min(OW, OH)))       # restyle smaller, then scale back up
    W, H = even(OW * k), even(OH * k)
    total = max(1, int((info.get("duration") or 0) * fps))
    ffmpeg = find_tool("ffmpeg")
    stem = os.path.splitext(os.path.basename(src))[0]
    tag = {"realistic": "realistic", "semi": "semi-cartoon", "cartoon": "cartoon"}[look]
    dest = unique_media_name(f"{stem} ({tag}).mp4")
    dec = subprocess.Popen([ffmpeg, "-loglevel", "error", "-i", src, "-vf", f"scale={W}:{H}",
                            "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    enc = subprocess.Popen([ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
                            "-s", f"{W}x{H}", "-r", f"{fps:.5f}", "-i", "-", "-i", src,
                            "-map", "0:v", "-map", "1:a?", "-c:a", "aac", "-shortest",
                            "-vf", f"scale={OW}:{OH}:flags=lanczos",
                            *h264_args(), "-pix_fmt", "yuv420p", "-movflags", "+faststart", dest],
                           stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    size, n, palette = W * H * 3, 0, None
    try:
        while True:
            buf = dec.stdout.read(size)
            if len(buf) < size:
                break
            arr = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
            if n == 0:
                palette = look_palette(arr, look)
            enc.stdin.write(look_frame(arr, look, strength, palette).tobytes())
            n += 1
            if progress and n % 5 == 0:
                progress(min(n / total, 1.0), f"Restyling frame {n} of ~{total}…")
    finally:
        enc.stdin.close()
        dec.kill()
    err = enc.stderr.read().decode(errors="ignore")
    if enc.wait() != 0 or n == 0:
        raise RuntimeError(f"Couldn't make the video:\n{err[-500:]}")
    return "media/" + os.path.basename(dest)


# ---------------------------------------------------------------- 6b-3. AI redraw
# An image AI recognises what's in the picture (grass, people, sky, cars...) and redraws it.
# Runs on the user's own OpenRouter account (cloud) or a free local Stable Diffusion
# (Forge / AUTOMATIC1111 started with --api) on this PC.
REDRAW_LOOKS = {
    "photo": "📷  Real photo",
    "game": "🎮  Game graphics (GTA-style)",
    "cinema": "🎬  Cinematic movie",
}
_KEEP = ("Keep exactly the same scene: same composition and camera angle, same people with the same "
         "faces, poses, hair and clothes, same objects in the same places, same colours and time of day. "
         "Do not add, remove or move anything and do not add any text, logos or watermarks. ")
REDRAW_PROMPTS = {
    "photo": "Re-render this image as an ultra-realistic photograph taken with a professional full-frame "
             "camera. " + _KEEP + "Turn every drawn, cartoon, CGI or low-quality part into real-world "
             "materials: real grass blades, real leaves, real water, real sky and clouds, real skin with "
             "natural texture, real fabric and real metal. Natural light and shadows, sharp focus, rich detail.",
    "game": "Re-render this image as a screenshot from a modern AAA open-world 3D video game with highly "
            "realistic graphics (GTA-style city game look). " + _KEEP + "Realistic 3D character models "
            "with detailed faces and clothing, physically based materials, realistic grass, foliage and "
            "roads, dynamic lighting, soft shadows, light bloom and slight game colour grading. "
            "No user interface, no HUD, no minimap, no game logos.",
    "cinema": "Re-render this image as a still frame from a big-budget movie. " + _KEEP + "Photorealistic "
              "people and places, cinematic lighting with depth, professional colour grading, shallow "
              "depth of field, subtle film grain, anamorphic widescreen feel.",
}
REDRAW_NEGATIVE = ("cartoon, anime, drawing, painting, sketch, illustration, low quality, blurry, deformed, "
                   "distorted face, extra fingers, extra limbs, text, watermark, logo, signature, frame, hud")
CLOUD_IMAGE_MODELS = {
    "Gemini (fast, low cost)": "google/gemini-2.5-flash-image",
    "GPT Image (best detail)": "openai/gpt-image-1",
    "FLUX.2 Pro (very realistic)": "black-forest-labs/flux.2-pro",
}
OPENROUTER_IMAGES_URL = "https://openrouter.ai/api/v1/images"
LOCAL_IMAGE_AI_DEFAULT = "http://127.0.0.1:7860"
REDRAW_CONSENT = "image_redraw_cloud"
REDRAW_DATA_SENT = """When you use AI redraw with your AI account (cloud), WallShell sends to OpenRouter
and the image model you chose:
  • the picture you chose (as a copy, at up to 2048 pixels)
  • the instruction for the look you picked
Nothing else is sent: no other pictures, no names, no passwords. Each picture is billed by
OpenRouter to your own account (usually a few cents). The services handle the picture under
their own privacy policies. "On this PC" mode sends nothing over the internet."""


def local_image_ai_url():
    try:
        return (app_settings().get("local_image_ai") or LOCAL_IMAGE_AI_DEFAULT).rstrip("/")
    except Exception:                               # noqa: BLE001
        return LOCAL_IMAGE_AI_DEFAULT


def local_image_ai_ready(url=None):
    """Is a Stable Diffusion server (Forge / AUTOMATIC1111 with --api) running?"""
    try:
        with urllib.request.urlopen((url or local_image_ai_url()) + "/sdapi/v1/options", timeout=2) as r:
            return r.status == 200
    except Exception:                               # noqa: BLE001
        return False


def cloud_image_ai_ready():
    s = load_ai_settings()
    return s.get("provider") == "openrouter_login" and bool(s.get("key"))


def _nearest_ratio(w, h):
    ratios = {"1:1": 1, "16:9": 16 / 9, "9:16": 9 / 16, "4:3": 4 / 3, "3:4": 3 / 4,
              "3:2": 1.5, "2:3": 2 / 3, "21:9": 21 / 9}
    return min(ratios, key=lambda k: abs(ratios[k] - w / h))


def _b64_image(im, fmt="JPEG", long_side=2048):
    import base64
    import io
    im = im.copy()
    im.thumbnail((long_side, long_side))
    buf = io.BytesIO()
    im.save(buf, fmt, **({"quality": 92} if fmt == "JPEG" else {}))
    return base64.b64encode(buf.getvalue()).decode()


def _redraw_cloud(im, prompt, model, progress):
    import base64
    import io
    from PIL import Image
    key = load_ai_settings().get("key")
    if progress:
        progress(None, "Sending the picture to your AI account… (30-90 s)")
    body = {"model": model, "prompt": prompt, "n": 1, "aspect_ratio": _nearest_ratio(*im.size),
            "input_references": [{"type": "image_url", "image_url": {
                "url": "data:image/jpeg;base64," + _b64_image(im.convert("RGB"))}}]}
    head = {"Authorization": f"Bearer {key}", "X-Title": APP_NAME}
    try:
        r = _post_json(OPENROUTER_IMAGES_URL, body, head, timeout=300)
    except RuntimeError as e:
        if "(400)" not in str(e):
            raise
        body.pop("aspect_ratio")                    # some models don't take a shape
        r = _post_json(OPENROUTER_IMAGES_URL, body, head, timeout=300)
    data = (r.get("data") or [{}])[0]
    if not data.get("b64_json"):
        raise RuntimeError("The AI didn't send a picture back. Try another model or look.")
    cost = (r.get("usage") or {}).get("cost")
    if cost is not None:
        log(f"AI redraw cost: ${cost}")
    return Image.open(io.BytesIO(base64.b64decode(data["b64_json"]))).convert("RGB"), cost


def _redraw_local(im, prompt, keep, progress):
    import base64
    import io
    from PIL import Image
    url = local_image_ai_url()
    w, h = im.size
    k = 1024 / max(w, h)                            # SDXL works best around 1024 px
    W, H = max(64, int(w * k) // 8 * 8), max(64, int(h * k) // 8 * 8)
    if progress:
        progress(None, "Your PC's AI is redrawing the picture… (20 s - a few minutes)")
    body = {"init_images": [_b64_image(im.convert("RGB").resize((W, H), Image.LANCZOS), "PNG", 4096)],
            "prompt": prompt, "negative_prompt": REDRAW_NEGATIVE,
            "denoising_strength": round(0.68 - 0.43 * keep, 2),   # keep 1.0 -> 0.25, keep 0 -> 0.68
            "steps": 30, "cfg_scale": 6, "width": W, "height": H}
    r = _post_json(url + "/sdapi/v1/img2img", body, {}, timeout=1800)
    imgs = r.get("images") or []
    if not imgs:
        raise RuntimeError("The local AI didn't send a picture back.")
    return Image.open(io.BytesIO(base64.b64decode(imgs[0].split(",", 1)[-1]))).convert("RGB"), None


def redraw_picture(src, look, keep=0.7, engine="auto", cloud_model=None, progress=None):
    """AI redraw: returns (media path, engine used, cost or None)."""
    from PIL import Image
    if is_video(src):
        raise RuntimeError("AI redraw works on pictures. Tip: redraw a picture, then use "
                           "\"Make it live\" to turn it into a live wallpaper.")
    src = upright_source(src)
    with Image.open(src) as im0:
        im0.load()
        im = im0.convert("RGB")
    if engine == "auto":
        engine = "local" if local_image_ai_ready() else ("cloud" if cloud_image_ai_ready() else "")
    if engine == "local" and not local_image_ai_ready():
        raise RuntimeError("The AI on this PC isn't running.\n\nStart Stable Diffusion Forge (with --api) "
                           "and try again - see \"How to set up\" in this tab.")
    if engine == "cloud" and not cloud_image_ai_ready():
        raise RuntimeError("Sign in with OpenRouter first: Connect AI → \"Claude, Gemini & more - sign in "
                           "(OpenRouter)\". Each picture costs a few cents from your own OpenRouter credit.")
    if not engine:
        raise RuntimeError("AI redraw needs an image AI.\n\n• Easiest: Connect AI → sign in with OpenRouter "
                           "(a few cents per picture), or\n• Free: run Stable Diffusion Forge on this PC "
                           "(needs an NVIDIA graphics card with 8 GB+).")
    prompt = REDRAW_PROMPTS[look]
    if keep >= 0.85:
        prompt += " Change only materials, textures and lighting - nothing else."
    if engine == "cloud":
        out, cost = _redraw_cloud(im, prompt, cloud_model or next(iter(CLOUD_IMAGE_MODELS.values())), progress)
    else:
        out, cost = _redraw_local(im, prompt, keep, progress)
    if progress:
        progress(None, "Finishing…")
    # back to the original shape and (at least) the original size
    W, H = im.size
    if max(W, H) < 1920:
        k = 1920 / max(W, H)
        W, H = int(W * k), int(H * k)
    out = out.resize((W, H), Image.LANCZOS)
    stem = os.path.splitext(os.path.basename(src))[0]
    tag = {"photo": "AI photo", "game": "AI game", "cinema": "AI movie"}[look]
    dest = unique_media_name(f"{stem} ({tag}).jpg")
    out.save(dest, quality=95, subsampling=0)
    return "media/" + os.path.basename(dest), engine, cost


LIVE_EFFECTS = {
    "zoom": "🎥  Slow camera zoom",
    "fog": "🌫  Drifting fog / mist",
    "sparks": "✨  Floating sparks",
    "dust": "·  Floating dust",
    "snow": "❄  Snow",
    "rain": "🌧  Rain",
    "pulse": "💡  Light glow pulse",
}


def make_live(src, effects, strength=0.6, seconds=12, size_label="Full HD",
              shape_label="Fill screen", ratio=16 / 9, progress=None):
    """Turn a still picture into a seamless looping live wallpaper (MP4).
    Every motion completes whole cycles, so the end flows straight into the start."""
    if not has_numpy_cv2():
        raise RuntimeError("Make it live needs two helpers:\n    pip install numpy opencv-python")
    if not find_tool("ffmpeg"):
        raise RuntimeError("Make it live needs FFmpeg:\n    winget install Gyan.FFmpeg")
    import cv2
    import numpy as np
    from PIL import Image

    FPS = 30
    N = int(seconds * FPS)
    TAU = 2 * np.pi
    rng = np.random.default_rng(3)
    src = upright_source(src)
    with Image.open(src) as im0:
        im0.load()
        im = im0.convert("RGB")
    H = SIZES.get(size_label) or im.height
    W = even(H * ratio)
    H = even(H)
    shape = SHAPES.get(shape_label, "fill")
    pil = fit_picture(im, (W, H), shape if shape != "keep" else "fit", "Center")
    base = cv2.cvtColor(np.asarray(pil), cv2.COLOR_RGB2BGR).astype(np.float32) / 255
    s = float(strength)

    def periodic_noise(h, w, sy, sx, seed):
        r = np.random.default_rng(seed).standard_normal((h, w)).astype(np.float32)
        fy = np.fft.fftfreq(h)[:, None]
        fx = np.fft.rfftfreq(w)[None, :]
        filt = np.exp(-((fy * sy) ** 2 + (fx * sx) ** 2) * 2 * np.pi ** 2)
        n = np.fft.irfft2(np.fft.rfft2(r) * filt, s=(h, w)).astype(np.float32)
        n -= n.min()
        return n / max(n.max(), 1e-6)

    def smooth(a, b, x):
        t = np.clip((x - a) / (b - a), 0, 1)
        return t * t * (3 - 2 * t)

    fog = None
    if "fog" in effects:
        fh = H // 2
        fa = smooth(0.42, 0.88, periodic_noise(fh, W, fh / 7, W / 5, 1))
        fb = smooth(0.45, 0.9, periodic_noise(fh, W, fh / 12, W / 9, 2))
        ys = np.linspace(0, 1, fh, dtype=np.float32)[:, None]
        mask = smooth(0.0, 0.6, ys) * (0.35 + 0.45 * s)
        lum = cv2.cvtColor(base[H - fh:], cv2.COLOR_BGR2GRAY)
        tint = np.clip(np.median(base[H - fh:].reshape(-1, 3), axis=0) * 0.4 + 0.6, 0, 1)
        fog = (fa, fb, mask, tint, (0.65 + 0.35 * lum))

    particles = []
    def add_particles(kind, n, size, speed, color, sway):
        for _ in range(n):
            particles.append(dict(kind=kind, x=rng.uniform(0, W), y=rng.uniform(0, H),
                                  k=int(rng.choice(speed)), amp=rng.uniform(*sway),
                                  m=int(rng.integers(1, 4)), ph=rng.uniform(0, TAU),
                                  tw=int(rng.integers(2, 6)), tph=rng.uniform(0, TAU),
                                  b=rng.uniform(0.35, 1.0), r=rng.uniform(*size), c=color))
    scale_n = W * H / (1920 * 1080)
    if "sparks" in effects:
        add_particles("up", int(90 * s * scale_n) + 10, (1.2, 3.0), [1, 1, 2], (80, 170, 255), (10, 50))
    if "dust" in effects:
        add_particles("up", int(140 * s * scale_n) + 10, (0.8, 2.0), [1], (235, 235, 235), (20, 80))
    if "snow" in effects:
        add_particles("down", int(260 * s * scale_n) + 20, (1.5, 4.5), [1, 2], (255, 255, 255), (15, 60))
    if "rain" in effects:
        add_particles("rain", int(260 * s * scale_n) + 20, (1.0, 1.6), [4, 5, 6], (225, 215, 200), (0, 0))

    sprites = {}
    def sprite(radius):
        key = round(radius * 2) / 2
        if key not in sprites:
            r = max(1, int(key * 3))
            g = cv2.getGaussianKernel(2 * r + 1, key)
            g = (g @ g.T).astype(np.float32)
            sprites[key] = (r, g / g.max())
        return sprites[key]

    ffmpeg = find_tool("ffmpeg")
    stem = os.path.splitext(os.path.basename(src))[0]
    dest = unique_media_name(f"{stem} (live).mp4")
    enc = subprocess.Popen([ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
                            "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", *h264_args(), "-pix_fmt", "yuv420p",
                            "-movflags", "+faststart", dest],
                           stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW)
    try:
        for i in range(N):
            t = i / N
            out = base.copy()
            if "pulse" in effects:
                out *= 1 + (0.05 + 0.05 * s) * np.sin(TAU * 2 * t)
            if fog is not None:
                fa, fb, mask, tint, lumw = fog
                f = (0.6 * np.roll(fa, int(round(W * t)), 1) +
                     0.5 * np.roll(fb, -int(round(W * t)), 1)) * mask * lumw
                f = np.clip(f, 0, 1)[..., None] * tint[None, None, :]
                reg = out[H - f.shape[0]:]
                out[H - f.shape[0]:] = 1 - (1 - reg) * (1 - 0.85 * f)
            if particles:
                layer = np.zeros((H, W, 3), np.float32)
                for p in particles:
                    if p["kind"] == "up":
                        y = (p["y"] - p["k"] * H * t) % H
                    else:
                        y = (p["y"] + p["k"] * H * t) % H
                    x = (p["x"] + p["amp"] * np.sin(TAU * p["m"] * t + p["ph"])) % W
                    bright = p["b"] * (0.6 + 0.4 * np.sin(TAU * p["tw"] * t + p["tph"]))
                    col = np.array(p["c"], np.float32) / 255 * bright
                    if p["kind"] == "rain":
                        L = H * 0.035
                        cv2.line(layer, (int(x), int(y)), (int(x - L * 0.18), int(y - L)),
                                 tuple(float(v) * 0.45 for v in col), 1, cv2.LINE_AA)
                        continue
                    r, g = sprite(p["r"])
                    xi, yi = int(x), int(y)
                    if r <= xi < W - r and r <= yi < H - r:
                        layer[yi - r:yi + r + 1, xi - r:xi + r + 1] += g[..., None] * col
                out = 1 - (1 - out) * (1 - np.clip(layer, 0, 1))
            if "zoom" in effects:
                z = 1.035 + (0.015 + 0.02 * s) * np.sin(TAU * t - np.pi / 2)
                M = cv2.getRotationMatrix2D((W / 2, H / 2), 0, z)
                out = cv2.warpAffine(out, M, (W, H), flags=cv2.INTER_LINEAR,
                                     borderMode=cv2.BORDER_REFLECT)
            enc.stdin.write((np.clip(out, 0, 1) * 255 + 0.5).astype(np.uint8).tobytes())
            if progress and i % 10 == 0:
                progress(i / N, f"Animating frame {i} of {N}…")
        enc.stdin.close()
        if enc.wait() != 0:
            raise RuntimeError("FFmpeg failed: " + enc.stderr.read().decode(errors="ignore")[-400:])
    except Exception:
        enc.kill()
        raise
    return "media/" + os.path.basename(dest)


# ============================================================================
# 6c. AI ASSISTANT: connect ChatGPT / Claude / Gemini / a local AI
#     You type what you want; the AI answers and can operate the app for you.
# ============================================================================
AI_FILE = os.path.join(DATA, "ai.json")
AI_PROVIDERS = {
    "chatgpt_login":    {"label": "ChatGPT - sign in with your account", "model": "chat-latest",
                         "url": "https://api.openai.com/v1", "key": False, "login": "chatgpt",
                         "help": "Sign in with your ChatGPT account (ChatGPT's page lets you continue with Google, "
                                 "Microsoft or Apple). Using your ChatGPT plan in WallShell needs Plus or Pro."},
    "openrouter_login": {"label": "Claude, Gemini & more - sign in (OpenRouter)", "model": "openrouter/auto",
                         "url": "https://openrouter.ai/api/v1", "key": False, "login": "openrouter",
                         "help": "Sign in with your OpenRouter account (you can create it with Google) to use Claude, "
                                 "Gemini, ChatGPT and many free models - no API key to copy."},
    "ollama":    {"label": "Ollama (free, runs on this PC)", "model": "llama3.2",
                  "url": "http://localhost:11434", "key": False,
                  "help": "Free and private. Install from ollama.com, then run:  ollama pull llama3.2"},
    "openai":    {"label": "ChatGPT (advanced: API key)", "model": "chat-latest",
                  "url": "https://api.openai.com/v1", "key": True,
                  "help": "Get a key at platform.openai.com → API keys. (A ChatGPT Plus subscription "
                          "doesn't include the API; it's billed separately, usually cents per day here.)"},
    "anthropic": {"label": "Claude (advanced: API key)", "model": "claude-sonnet-5-5",
                  "url": "https://api.anthropic.com/v1", "key": True,
                  "help": "Get a key at console.anthropic.com → API keys."},
    "gemini":    {"label": "Gemini (advanced: API key)", "model": "gemini-flash-latest",
                  "url": "https://generativelanguage.googleapis.com/v1beta", "key": True,
                  "help": "Get a free key at aistudio.google.com → Get API key."},
    "custom":    {"label": "Other service (advanced)", "model": "",
                  "url": "http://localhost:1234/v1", "key": True,
                  "help": "For LM Studio, OpenRouter and similar services. Enter their base URL and model."},
}


# ---- keep the API key encrypted with your Windows account (DPAPI)
def _dpapi(data, protect):
    if not IS_WINDOWS:
        return data
    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(data, len(data))
    inp = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = BLOB()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(inp), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("Windows couldn't encrypt/decrypt the key")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def load_ai_settings():
    import base64
    try:
        with open(AI_FILE, encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, json.JSONDecodeError):
        s = {}
    s.setdefault("provider", "chatgpt_login")
    p = AI_PROVIDERS.get(s["provider"], AI_PROVIDERS["chatgpt_login"])
    s.setdefault("model", p["model"])
    s.setdefault("url", p["url"])
    key = ""
    if s.get("key_enc"):
        try:
            key = _dpapi(base64.b64decode(s["key_enc"]), False).decode()
        except Exception:                   # noqa: BLE001
            key = ""
    s["key"] = key
    return s


def save_ai_settings(provider, model, url, key):
    import base64
    try:
        with open(AI_FILE, encoding="utf-8") as f:
            data = json.load(f)                # keep sign-ins and consent
    except (OSError, json.JSONDecodeError):
        data = {}
    data.update({"provider": provider, "model": model.strip(), "url": url.strip().rstrip("/")})
    if key:
        data["key_enc"] = base64.b64encode(_dpapi(key.strip().encode(), True)).decode()
    tmp = AI_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, AI_FILE)


def ai_ready(s=None):
    s = s or load_ai_settings()
    p = AI_PROVIDERS.get(s["provider"], {})
    if p.get("login") == "chatgpt":
        return bool(load_chatgpt_record().get("refresh_token") or load_chatgpt_record().get("access_token"))
    if p.get("login") == "openrouter":
        return bool(s.get("key"))
    return bool(s.get("model")) and (bool(s.get("key")) or not p.get("key"))


def _post_json(url, body, headers, timeout=120):
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="ignore")
        try:
            j = json.loads(detail)
            detail = (j.get("error") or {}).get("message") if isinstance(j.get("error"), dict) else j.get("error") or detail
        except Exception:                   # noqa: BLE001
            pass
        raise RuntimeError(f"The AI service said ({e.code}): {str(detail)[:400]}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"Couldn't reach the AI service: {e.reason}")


def ai_chat(system, messages, s=None):
    """Send a conversation to the chosen AI. messages = [{'role': 'user'|'assistant', 'content': str}]"""
    s = s or load_ai_settings()
    prov, model, url, key = s["provider"], s["model"], s["url"].rstrip("/"), s.get("key", "")
    if prov == "chatgpt_login":
        return _chatgpt_respond(system, messages, model or "chat-latest")
    if prov == "openrouter_login":
        r = _post_json(f"{url}/chat/completions",
                       {"model": model or "openrouter/auto",
                        "messages": [{"role": "system", "content": system}] + messages},
                       {"Authorization": f"Bearer {key}", "X-Title": APP_NAME})
        return (r.get("choices") or [{}])[0].get("message", {}).get("content", "") or ""
    if prov == "anthropic":
        r = _post_json(f"{url}/messages", {"model": model, "max_tokens": 2000, "system": system,
                                           "messages": messages},
                       {"x-api-key": key, "anthropic-version": "2023-06-01"})
        return "".join(b.get("text", "") for b in r.get("content", []))
    if prov == "gemini":
        contents = [{"role": "model" if m["role"] == "assistant" else "user",
                     "parts": [{"text": m["content"]}]} for m in messages]
        r = _post_json(f"{url}/models/{model}:generateContent",
                       {"systemInstruction": {"parts": [{"text": system}]}, "contents": contents,
                        "generationConfig": {"responseMimeType": "application/json"}},
                       {"x-goog-api-key": key})
        parts = (r.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts)
    if prov == "ollama":
        r = _post_json(f"{url}/api/chat", {"model": model, "stream": False, "format": "json",
                                           "messages": [{"role": "system", "content": system}] + messages}, {},
                       timeout=300)
        return r.get("message", {}).get("content", "")
    # OpenAI and OpenAI-compatible services
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    r = _post_json(f"{url}/chat/completions",
                   {"model": model, "messages": [{"role": "system", "content": system}] + messages},
                   headers)
    return (r.get("choices") or [{}])[0].get("message", {}).get("content", "") or ""


def parse_ai_json(text):
    """Pull the {...} answer out of the AI's text (tolerates code fences and chatter)."""
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t[t.find("{"):] if "{" in t else t
    start, depth = t.find("{"), 0
    if start >= 0:
        for i in range(start, len(t)):
            depth += {"{": 1, "}": -1}.get(t[i], 0)
            if depth == 0:
                try:
                    return json.loads(t[start:i + 1])
                except json.JSONDecodeError:
                    break
    return {"reply": text.strip(), "actions": []}


# ---------------------------------------------------------------------------
# Sign in with an AI account instead of an API key
#   * ChatGPT:    "Sign in with ChatGPT" (OpenAI's open-source client flow).
#                 Plus/Pro users can use their ChatGPT plan inside WallShell.
#   * OpenRouter: one login for ChatGPT, Claude, Gemini and many free models.
# Both use OAuth with PKCE and a one-time local address (127.0.0.1) that the
# browser returns to after you sign in. No password ever passes through WallShell.
# ---------------------------------------------------------------------------
OPENAI_AUTH_URL = "https://auth.openai.com/api/accounts/authorize"
OPENAI_TOKEN_URL = "https://auth.openai.com/api/accounts/oauth/token"
OPENAI_SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
OPENAI_RESOURCE = "https://api.openai.com/v1"
OPENROUTER_AUTH_URL = "https://openrouter.ai/auth"
OPENROUTER_KEYS_URL = "https://openrouter.ai/api/v1/auth/keys"


def _enc(text):
    import base64
    return base64.b64encode(_dpapi(text.encode(), True)).decode()


def _dec(text):
    import base64
    return _dpapi(base64.b64decode(text), False).decode()


def _read_ai_file():
    try:
        with open(AI_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def _write_ai_file(data):
    tmp = AI_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, AI_FILE)


def load_chatgpt_record():
    d = _read_ai_file()
    try:
        return json.loads(_dec(d["chatgpt_enc"])) if d.get("chatgpt_enc") else {}
    except Exception:                       # noqa: BLE001
        return {}


def save_chatgpt_record(rec):
    d = _read_ai_file()
    d["chatgpt_enc"] = _enc(json.dumps(rec))
    _write_ai_file(d)


def _pkce():
    import base64
    import hashlib
    import secrets
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _post_form(url, fields, timeout=60):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(fields).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded",
                                          "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Sign-in server said ({e.code}): {e.read().decode(errors='ignore')[:300]}")


def _loopback_login(build_url, path="/auth/callback", timeout=300, host="127.0.0.1"):
    """Open the browser to sign in, and wait for it to come back to 127.0.0.1."""
    import http.server
    import webbrowser
    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            if u.path != path:
                self.send_response(404)
                self.end_headers()
                return
            result.update({k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()})
            ok = "error" not in result
            body = (f"<html><body style='font-family:Segoe UI;background:#151922;color:#eee;text-align:center;"
                    f"padding-top:80px'><h2>{'✅ Signed in to WallShell' if ok else '⚠ Sign-in was cancelled'}</h2>"
                    f"<p>You can close this window and go back to WallShell.</p></body></html>").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    redirect = f"http://{host}:{srv.server_address[1]}{'' if path == '/' else path}"
    webbrowser.open(build_url(redirect))
    srv.timeout = 1
    end = time.time() + timeout
    try:
        while not result and time.time() < end:
            srv.handle_request()
    finally:
        srv.server_close()
    if not result:
        raise RuntimeError("Sign-in timed out. Please try again.")
    return result, redirect


def _jwt_claims(token):
    import base64
    part = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def _check_id_token(id_token, client_id, nonce):
    """Check the identity token: signature (when PyJWT is installed), issuer,
    audience, expiry and nonce."""
    claims = _jwt_claims(id_token)
    try:
        import jwt                                    # pip install pyjwt[crypto]
        disc = json.loads(urllib.request.urlopen(
            "https://auth.openai.com/.well-known/openid-configuration", timeout=20).read())
        key = jwt.PyJWKClient(disc["jwks_uri"]).get_signing_key_from_jwt(id_token).key
        claims = jwt.decode(id_token, key, algorithms=["RS256"], audience=client_id,
                            options={"verify_iss": False})
    except ImportError:
        log("PyJWT not installed: checked the sign-in token's details but not its signature.")
    except (urllib.error.URLError, OSError, KeyError, ValueError) as e:
        log(f"Couldn't download OpenAI's signing keys ({e}); checked the token's details only.")
    aud = claims.get("aud")
    if (client_id not in (aud if isinstance(aud, list) else [aud])
            or claims.get("nonce") != nonce
            or float(claims.get("exp", 0)) < time.time()
            or not str(claims.get("iss", "")).startswith("https://auth.openai.com")):
        raise RuntimeError("The sign-in answer didn't pass WallShell's security checks. Please try again.")
    return claims


def signin_chatgpt():
    """Sign in with ChatGPT. Returns the signed-in email."""
    import secrets
    rec = load_chatgpt_record()
    host_id = rec.get("host_id") or uuid.uuid4().hex
    client_id = rec.get("client_id") or "dynamic_agent_client"
    verifier, challenge = _pkce()
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)

    def build(redirect):
        q = {"client_id": client_id, "ext_agent_host_id": host_id, "response_type": "code",
             "redirect_uri": redirect, "scope": OPENAI_SCOPES, "resource": OPENAI_RESOURCE,
             "state": state, "nonce": nonce, "code_challenge_method": "S256",
             "code_challenge": challenge}
        if client_id == "dynamic_agent_client":
            q["agent_name_hint"] = APP_NAME
        if rec.get("id_token"):
            q["id_token_hint"] = rec["id_token"]
        if rec.get("email"):
            q["login_hint"] = rec["email"]
        return OPENAI_AUTH_URL + "?" + urllib.parse.urlencode(q)

    params, redirect = _loopback_login(build)
    if params.get("state") != state:
        raise RuntimeError("Sign-in check failed (state mismatch). Please try again.")
    if params.get("error"):
        raise RuntimeError("Sign-in was cancelled." if params["error"] == "access_denied"
                           else f"Sign-in error: {params['error']}")
    issued = params.get("client_id") or client_id
    if rec.get("client_id") and issued != rec["client_id"]:
        raise RuntimeError("ChatGPT returned a different app registration. For safety it was rejected.")
    tok = _post_form(OPENAI_TOKEN_URL, {"grant_type": "authorization_code", "client_id": issued,
                                        "code": params.get("code", ""), "code_verifier": verifier,
                                        "redirect_uri": redirect, "resource": OPENAI_RESOURCE})
    claims = _check_id_token(tok["id_token"], issued, nonce)
    rec.update(client_id=issued, host_id=host_id, access_token=tok["access_token"],
               refresh_token=tok.get("refresh_token", ""), scope=tok.get("scope", ""),
               expires_at=time.time() + float(tok.get("expires_in", 3600)), id_token=tok["id_token"],
               email=claims.get("email", ""), sub=claims.get("sub", ""))
    save_chatgpt_record(rec)
    if "chatgpt.tokens.use.direct" not in rec["scope"].split():
        raise RuntimeError("You signed in, but WallShell wasn't allowed to use your ChatGPT plan.\n"
                           "Using your plan in other apps needs ChatGPT Plus or Pro - sign in again "
                           "and allow it, or choose another AI service.")
    log(f"Signed in with ChatGPT as {rec['email']}")
    return rec["email"]


def chatgpt_token():
    """A valid access token (refreshed automatically when it's about to expire)."""
    rec = load_chatgpt_record()
    if not rec.get("access_token"):
        raise RuntimeError("Not signed in with ChatGPT. Open “Connect AI” and sign in.")
    if time.time() < rec.get("expires_at", 0) - 120:
        return rec
    if not rec.get("refresh_token"):
        raise RuntimeError("Your ChatGPT sign-in expired. Please sign in again.")
    try:
        tok = _post_form(OPENAI_TOKEN_URL, {"grant_type": "refresh_token", "client_id": rec["client_id"],
                                            "refresh_token": rec["refresh_token"],
                                            "resource": OPENAI_RESOURCE})
    except RuntimeError:
        raise RuntimeError("Your ChatGPT sign-in expired. Please sign in again (Connect AI).")
    # replace access token, expiry, scopes and the rotating refresh token together
    rec.update(access_token=tok["access_token"], refresh_token=tok.get("refresh_token", rec["refresh_token"]),
               scope=tok.get("scope", rec.get("scope", "")),
               expires_at=time.time() + float(tok.get("expires_in", 3600)))
    if tok.get("id_token"):
        rec["id_token"] = tok["id_token"]
    save_chatgpt_record(rec)
    return rec


def chatgpt_models():
    rec = chatgpt_token()
    req = urllib.request.Request(OPENAI_RESOURCE + "/models",
                                 headers={"Authorization": f"Bearer {rec['access_token']}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        ids = [m["id"] for m in json.loads(r.read().decode()).get("data", [])]
    skip = ("image", "audio", "realtime", "transcribe", "tts", "embed", "moderation", "search", "codex")
    ids = [i for i in ids if not any(s in i for s in skip)]
    return sorted(ids, reverse=True)


def _chatgpt_respond(system, messages, model):
    rec = chatgpt_token()
    inp = [{"role": m["role"], "content": [{"type": "output_text" if m["role"] == "assistant" else "input_text",
                                            "text": m["content"]}]} for m in messages]
    body = {"model": model, "instructions": system, "input": inp, "store": False, "stream": True}
    req = urllib.request.Request(OPENAI_RESOURCE + "/responses", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Accept": "text/event-stream",
                                          "Authorization": f"Bearer {rec['access_token']}"})
    text, done = [], False
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            for raw in r:
                line = raw.decode("utf-8", "ignore").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if not data or data == "[DONE]":
                    continue
                ev = json.loads(data)
                kind = ev.get("type", "")
                if kind == "response.output_text.delta":
                    text.append(ev.get("delta", ""))
                elif kind == "response.completed":
                    done = True
                    break
                elif kind in ("response.failed", "error"):
                    err = (ev.get("response") or {}).get("error") or ev.get("error") or ev
                    raise RuntimeError(f"ChatGPT couldn't answer: {err}")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"ChatGPT said ({e.code}): {e.read().decode(errors='ignore')[:300]}")
    if not done:
        raise RuntimeError("ChatGPT's answer was cut off. Please try again.")
    return "".join(text)


def signin_openrouter():
    """Sign in with OpenRouter; your account gives WallShell its own key automatically."""
    verifier, challenge = _pkce()

    def build(redirect):
        return OPENROUTER_AUTH_URL + "?" + urllib.parse.urlencode(
            {"callback_url": redirect, "code_challenge": challenge, "code_challenge_method": "S256"})
    params, _ = _loopback_login(build)
    if not params.get("code"):
        raise RuntimeError("OpenRouter sign-in was cancelled.")
    r = _post_json(OPENROUTER_KEYS_URL, {"code": params["code"], "code_verifier": verifier,
                                         "code_challenge_method": "S256"}, {})
    key = r.get("key")
    if not key:
        raise RuntimeError("OpenRouter didn't return access for WallShell.")
    log("Signed in with OpenRouter.")
    return key


# ---------------------------------------------------------------------------
# Consent for sending data to an AI service (Microsoft Store policy 10.5.2)
# ---------------------------------------------------------------------------
def ai_consent_given(provider):
    return _read_ai_file().get("consent", {}).get(provider) is not None


def set_ai_consent(provider, allowed):
    d = _read_ai_file()
    c = d.setdefault("consent", {})
    if allowed:
        c[provider] = dt.datetime.now().isoformat(timespec="seconds")
    else:
        c.pop(provider, None)
    _write_ai_file(d)


def disconnect_ai():
    """Forget keys, sign-ins and consents (the ChatGPT app registration id is kept)."""
    d = _read_ai_file()
    rec = load_chatgpt_record()
    keep = {k: rec[k] for k in ("client_id", "host_id") if k in rec}
    for k in ("key_enc", "consent", "chatgpt_enc"):
        d.pop(k, None)
    if keep:
        d["chatgpt_enc"] = _enc(json.dumps(keep))
    _write_ai_file(d)
    log("AI disconnected: keys, sign-ins and consent removed.")


AI_DATA_SENT = """When you use the AI Assistant, WallShell sends this to the AI service you chose:
  • what you type in the Assistant, and the recent conversation
  • your wallpaper list (names, dates, times, file names) and settings
  • the names and sizes of your pictures/videos, today's date and your screen size

WallShell does NOT send your pictures or videos themselves, your files' contents,
passwords, or anything from other apps. The AI service handles this data under its
own privacy policy. You can disconnect at any time in “Connect AI”."""


def list_user_files():
    """Pictures/videos the assistant may use: the app's media folder + the app folder."""
    files = []
    for folder in (MEDIA, BASE):
        try:
            for n in sorted(os.listdir(folder)):
                p = os.path.join(folder, n)
                if os.path.isfile(p) and n.lower().endswith(IMAGE_TYPES + VIDEO_TYPES):
                    files.append(p)
        except OSError:
            pass
    return files


def find_user_file(name):
    if not name:
        return None
    name_l = os.path.basename(str(name)).lower()
    files = list_user_files()
    for p in files:
        if os.path.basename(p).lower() == name_l:
            return p
    for p in files:
        if name_l in os.path.basename(p).lower():
            return p
    return name if os.path.isfile(str(name)) else None


def assistant_system_prompt(cfg):
    now = dt.datetime.now()
    hijri = ""
    if HAS_HIJRI:
        h = Gregorian(now.year, now.month, now.day).to_hijri()
        hijri = f" ({h.day} {HIJRI_MONTHS[h.month - 1]} {h.year} AH)"
    sw, sh = screen_pixels()
    rules = [{"id": r["id"], "name": r["name"], "file": os.path.basename(r.get("file") or "") or None,
              "when": describe(r), "enabled": r.get("enabled", True)} for r in cfg["rules"]]
    files = []
    for p in list_user_files()[:80]:
        info = ""
        try:
            if is_video(p):
                v = probe_video(p)
                info = f"video {v['w']}x{v['h']} {v['duration']:.0f}s" if v else "video"
            else:
                from PIL import Image
                with Image.open(p) as im:
                    info = f"picture {im.width}x{im.height}"
        except Exception:                   # noqa: BLE001
            pass
        files.append(f"- {os.path.basename(p)} ({info})")
    _, current = resolve(cfg, now)
    tools = {"ai_upscaler": bool(find_ai_upscaler()), "ffmpeg": bool(find_tool("ffmpeg")),
             "make_live": has_numpy_cv2(), "links_from_video_sites": has_ytdlp()}
    return f"""You are the assistant inside "WallShell", a Windows app that changes the desktop
wallpaper (pictures or looping videos) by date and time. Be friendly, short and practical. The user
may write in English or Arabic - answer in their language (the app is set to {'Arabic' if LANG == 'ar' else 'English'}).

RIGHT NOW: {now:%A %d %B %Y, %H:%M}{hijri}. Screen: {sw}x{sh}. Automatic mode: {cfg.get('auto')}.
Showing now: {os.path.basename(current) if current else 'nothing'}.
Every-other-day wallpaper: {os.path.basename(cfg.get('default') or '') or 'not set'}.
Installed tools: {json.dumps(tools)}

WALLPAPER LIST:
{json.dumps(rules, ensure_ascii=False, indent=1)}

FILES YOU CAN USE (refer to them by exact file name):
{chr(10).join(files) or '(none yet)'}

ALWAYS answer with ONE JSON object and nothing else:
{{"reply": "what you tell the user", "actions": [ ... ]}}
Use "actions": [] when you only talk. Available actions:
{{"type":"add_wallpaper","name":"...","file":"<file name>","kind":"day|range|hijri|weekday|daily",
  "start":"MM-DD","end":"MM-DD","weekday":0-6 (0=Monday),"time_start":"HH:MM","time_end":"HH:MM"}}
   (hijri start/end use Islamic month-day, e.g. Eid al-Fitr 10-01..10-03, Eid al-Adha 12-09..12-12,
    Ramadan 09-01..09-30. Leave out time_start/time_end for all day. Times may cross midnight.)
{{"type":"update_wallpaper","target":"<id or name>", ...any add_wallpaper fields..., "enabled":true|false}}
{{"type":"delete_wallpaper","target":"<id or name>"}}            (the user will be asked to confirm)
{{"type":"set_default","file":"<file name>"}}                     (wallpaper for every other day)
{{"type":"apply","file":"<file name, optional>"}}                 (show now; no file = whatever fits now)
{{"type":"set_automatic","on":true|false}}
{{"type":"boost","file":"...","size":"Full HD|2K|4K|8K","shape":"Keep shape|Fill screen|Fit + blur sides","ai":true|false,"use_as":<USE>}}
{{"type":"fix","file":"...","ai":true|false,"colors":true,"sharpen":true,"denoise":true,"bigger":false,"use_as":<USE>}}
{{"type":"make_live","file":"<still picture>","effects":["zoom","fog","sparks","dust","snow","rain","pulse"],
  "strength":0.1-1.0,"seconds":8|12|20,"size":"Full HD|2K|4K","use_as":<USE>}}
{{"type":"download","url":"https://...","use_as":<USE>}}
<USE> is optional: "default", "apply", or an add_wallpaper object without "type"/"file"
(e.g. {{"name":"Snowy nights","kind":"daily","time_start":"20:00","time_end":"06:00"}}) so the NEW
file is used right away.
Rules: only use files from the list (or files created by your actions). Pick the screen size
({sw}x{sh}) for quality unless the user asks for more. Videos/AI work can take minutes - say so.
You cannot create brand-new images from nothing; suggest downloading one by link or using their files.
Never invent file names."""


def _rule_from_spec(spec, file_rel, existing=None):
    r = dict(existing) if existing else {"id": uuid.uuid4().hex[:8], "enabled": True,
                                          "kind": "day", "start": "01-01", "end": "01-01", "weekday": 4}
    for k in ("name", "kind", "start", "end", "weekday"):
        if spec.get(k) not in (None, ""):
            r[k] = spec[k]
    if r.get("kind") == "day":
        r["end"] = r["start"]
    if "time_start" in spec or "time_end" in spec:
        r["time_on"] = bool(spec.get("time_start") or spec.get("time_end"))
        r["time_start"] = spec.get("time_start") or "00:00"
        r["time_end"] = spec.get("time_end") or "23:59"
    if "enabled" in spec:
        r["enabled"] = bool(spec["enabled"])
    if file_rel:
        r["file"] = file_rel
    r.setdefault("name", "Wallpaper")
    return r


def run_assistant_actions(cfg, actions, progress, confirm, screen_ratio):
    """Carry out the AI's actions. Returns a list of short result lines."""
    results = []

    def find_rule(target):
        t = str(target or "").lower()
        for r in cfg["rules"]:
            if r["id"].lower() == t or r["name"].lower() == t:
                return r
        for r in cfg["rules"]:
            if t and t in r["name"].lower():
                return r
        return None

    def use(spec, rel, label):
        if not spec:
            return
        if spec == "default":
            cfg["default"] = rel
            results.append(f"✅ {label} set for every other day")
        elif spec == "apply":
            ok, msg = apply_wallpaper(cfg, media_path(rel))
            results.append("✅ Showing it now" if ok else f"⚠ Couldn't show it: {msg}")
        elif isinstance(spec, dict):
            r = _rule_from_spec(spec, rel)
            cfg["rules"].append(r)
            results.append(f"✅ Added “{r['name']}” ({describe(r)})")
        save_config(cfg)

    def src_file(a):
        p = find_user_file(a.get("file"))
        if not p:
            raise RuntimeError(f"I couldn't find the file “{a.get('file')}”.")
        return p

    for a in actions or []:
        kind = a.get("type")
        try:
            if kind == "add_wallpaper":
                p = src_file(a)
                r = _rule_from_spec(a, import_media(p))
                cfg["rules"].append(r)
                save_config(cfg)
                results.append(f"✅ Added “{r['name']}” ({describe(r)})")
            elif kind == "update_wallpaper":
                r = find_rule(a.get("target"))
                if not r:
                    raise RuntimeError(f"No wallpaper called “{a.get('target')}”.")
                rel = import_media(src_file(a)) if a.get("file") else None
                cfg["rules"][cfg["rules"].index(r)] = _rule_from_spec(a, rel, r)
                save_config(cfg)
                results.append(f"✅ Updated “{r['name']}”")
            elif kind == "delete_wallpaper":
                r = find_rule(a.get("target"))
                if r and confirm(f"Delete “{r['name']}”?"):
                    cfg["rules"].remove(r)
                    save_config(cfg)
                    results.append(f"🗑 Deleted “{r['name']}”")
                elif r:
                    results.append(f"Kept “{r['name']}”")
            elif kind == "set_default":
                cfg["default"] = import_media(src_file(a))
                save_config(cfg)
                results.append("✅ Every-other-day wallpaper set")
            elif kind == "apply":
                path = find_user_file(a.get("file")) if a.get("file") else resolve(cfg, dt.datetime.now())[1]
                ok, msg = apply_wallpaper(cfg, path)
                results.append("✅ Wallpaper applied" if ok else f"⚠ {msg}")
            elif kind == "set_automatic":
                cfg["auto"] = bool(a.get("on"))
                save_config(cfg)
                set_start_with_windows(cfg["auto"])
                if cfg["auto"]:
                    launch_background_now()
                results.append(f"✅ Automatic mode {'on' if cfg['auto'] else 'off'}")
            elif kind == "boost":
                p = src_file(a)
                method = ("AI · Anime / art" if a.get("ai", True) and find_ai_upscaler() else "Standard")
                fn = enhance_video if is_video(p) else enhance_picture
                rel = fn(p, a.get("size", "4K"), a.get("shape", "Fill screen"), "Center", method,
                         screen_ratio, progress)
                results.append(f"✨ Made {os.path.basename(rel)}")
                use(a.get("use_as"), rel, "The boosted version")
            elif kind == "fix":
                p = src_file(a)
                args = (bool(a.get("colors", True)), bool(a.get("sharpen", True)),
                        bool(a.get("denoise", True)), bool(a.get("bigger", False)))
                if is_video(p):
                    rel = fix_video(p, bool(a.get("ai", True)), *args, progress)
                else:
                    rel = fix_picture(p, "AI · Anime / art" if a.get("ai", True) else None, *args, progress)
                results.append(f"🩹 Made {os.path.basename(rel)}")
                use(a.get("use_as"), rel, "The fixed version")
            elif kind == "make_live":
                p = src_file(a)
                fx = set(a.get("effects") or ["zoom", "fog", "dust"]) & set(LIVE_EFFECTS)
                rel = make_live(p, fx or {"zoom"}, float(a.get("strength", 0.6)), int(a.get("seconds", 12)),
                                a.get("size", "Full HD"), "Fill screen", screen_ratio, progress)
                results.append(f"🌫 Made live wallpaper {os.path.basename(rel)}")
                use(a.get("use_as"), rel, "The live wallpaper")
            elif kind == "download":
                rel = download_from_link(a.get("url", ""), progress)
                results.append(f"⬇ Downloaded {os.path.basename(rel)}")
                use(a.get("use_as"), rel, "The download")
            elif kind:
                results.append(f"(skipped unknown action “{kind}”)")
        except Exception as e:              # noqa: BLE001
            results.append(f"⚠ {kind}: {e}")
    return results


# ============================================================================
# 6d. DESKTOP APP: icon, desktop + Start menu shortcuts, installer
# ============================================================================
ICON_FILE = os.path.join(DATA, "app.ico")


def ensure_icon():
    """The app icon: the one shipped with the app, else draw one once."""
    if os.path.exists(ICON_FILE):
        return ICON_FILE
    for folder in (BUNDLE, BASE):                   # icon shipped inside the Store build
        shipped = os.path.join(folder, "app.ico")
        if os.path.exists(shipped):
            try:
                shutil.copyfile(shipped, ICON_FILE)
                return ICON_FILE
            except OSError:
                return shipped
    try:
        from PIL import Image, ImageDraw
        S = 256
        im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        grad = Image.new("RGBA", (S, S))
        gd = ImageDraw.Draw(grad)
        for y in range(S):
            t = y / S
            gd.line([(0, y), (S, y)], fill=(int(124 + (59 - 124) * t), int(58 + (130 - 58) * t),
                                            int(237 + (246 - 237) * t), 255))
        mask = Image.new("L", (S, S), 0)
        ImageDraw.Draw(mask).rounded_rectangle([8, 8, S - 8, S - 8], 52, fill=255)
        im.paste(grad, (0, 0), mask)
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([52, 62, 204, 204], 20, fill=(255, 255, 255, 255))
        d.rounded_rectangle([52, 62, 204, 104], 20, fill=(239, 68, 68, 255))
        d.rectangle([52, 88, 204, 104], fill=(239, 68, 68, 255))
        for x in (88, 168):
            d.rounded_rectangle([x - 7, 44, x + 7, 80], 7, fill=(30, 30, 46, 255))
        d.polygon([(66, 190), (112, 128), (140, 162), (158, 140), (192, 190)], fill=(59, 130, 246, 255))
        d.ellipse([150, 116, 174, 140], fill=(250, 204, 21, 255))
        im.save(ICON_FILE, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    except Exception as e:                  # noqa: BLE001
        log(f"Couldn't draw the icon: {e}")
        return None
    return ICON_FILE


def create_shortcuts():
    """Put 'WallShell' on the desktop and in the Start menu (opens with no black window)."""
    if not IS_WINDOWS:
        return False, "Windows only"
    import base64
    ico = ensure_icon() or ""
    if getattr(sys, "frozen", False):
        target, args = sys.executable, ""
    else:
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        target, args = (pyw if os.path.exists(pyw) else sys.executable), f'"{os.path.abspath(__file__)}"'
    q = lambda s: s.replace("'", "''")      # noqa: E731  (PowerShell quoting)
    ps = f"""
$ws = New-Object -ComObject WScript.Shell
foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {{
  Remove-Item -LiteralPath (Join-Path $dir 'Wallpaper Calendar.lnk') -ErrorAction SilentlyContinue
  $s = $ws.CreateShortcut((Join-Path $dir 'WallShell.lnk'))
  $s.TargetPath = '{q(target)}'
  $s.Arguments = '{q(args)}'
  $s.WorkingDirectory = '{q(BASE)}'
  if ('{q(ico)}' -ne '') {{ $s.IconLocation = '{q(ico)},0' }}
  $s.Description = 'WallShell - your desktop, alive with every moment'
  $s.Save()
}}"""
    enc = base64.b64encode(ps.encode("utf-16-le")).decode()
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc],
                       capture_output=True, text=True, creationflags=NO_WINDOW)
    if r.returncode != 0:
        return False, (r.stderr or r.stdout)[-300:]
    log("Desktop and Start menu shortcuts created.")
    return True, ""


def install():
    """python wallpaper_calendar.py --install : helpers + shortcuts in one go."""
    print("\n  WallShell - your desktop, alive with every moment\n  Installing...\n")
    print("  1/2  Installing helper libraries (this can take a minute)...")
    subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", "customtkinter", "pillow",
                    "hijridate", "yt-dlp", "numpy", "opencv-python", "pyjwt[crypto]"])
    print("\n  2/2  Adding WallShell to your desktop and Start menu...")
    ok, msg = create_shortcuts()
    print("       Done!" if ok else f"       Couldn't create shortcuts: {msg}")
    if not find_tool("ffmpeg"):
        print("\n  Tip: for videos, also run:   winget install Gyan.FFmpeg")
    print("\n  Open it any time from the 'WallShell' icon on your desktop.\n")


# ============================================================================
# 6f. TERMS OF USE & PRIVACY POLICY (shown on first launch; must be accepted)
# ============================================================================
TERMS_VERSION = 5            # bump when the text changes: users are asked to accept again
SUPPORT_EMAIL = RELEASE.get("support_email", "")     # set in wallshell_release.json
PRIVACY_URL = RELEASE.get("privacy_url", "")

LEGAL_EN = f"""WALLSHELL - TERMS OF USE AND PRIVACY POLICY
Version {TERMS_VERSION} · Last updated: December 2026

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TERMS OF USE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
1. What WallShell is
WallShell changes your Windows desktop wallpaper (pictures and videos) by date and time, and includes
optional tools to improve pictures and videos and an optional AI Assistant.

2. Your content
You are responsible for the pictures, videos and links you use. Only use content you own or have the
right to use. Downloading from websites must follow those websites' rules.

3. AI features need your own AI account
The AI Assistant is optional. To use it, you must sign in to your OWN account with the AI service
(for example ChatGPT, or OpenRouter for Claude, Gemini and other models). You sign in on that service's
own page, using any sign-in it offers, such as your Google or Microsoft account. Signing in links that
AI account to WallShell on your PC only, and you can unlink it at any time with “Disconnect AI”.
AI answers are generated automatically and can be wrong, incomplete or unsuitable. Check important
results yourself. Use the 🚩 Report button to report inappropriate AI content.

4. Third-party services
AI services (such as OpenAI/ChatGPT, OpenRouter, Google Gemini, Anthropic Claude) and tools (FFmpeg,
Lively, Real-ESRGAN) are provided by others under their own terms. Your use of them is between you and
them, and any costs they charge are yours.

5. No warranty
WallShell is provided "as is", without warranty of any kind. To the extent allowed by law, the
developer is not liable for any loss or damage from using it. Changing desktop wallpapers and running
video wallpapers uses some computer resources.

6. Changes to this agreement
The developer may change these Terms of Use and this Privacy Policy at any time. When they change,
WallShell shows you the new version and asks you to accept it before you continue using the app.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
PRIVACY POLICY
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
A. Your information is private and only for you
Everything you put in WallShell - your wallpaper list, settings, pictures, videos, sign-ins and the
activity log - stays on your own computer and is used only by you, for your own wallpapers.
The developer does not collect, see, store, sell or share any of your information.

B. No tracking
WallShell has no advertising, no analytics and no tracking. The developer does not receive data about
you or how you use the app.

C. AI Assistant (only if you turn it on)
{AI_DATA_SENT}

AI redraw (only if you use it): with "My AI account", the one picture you choose and the look
you picked are sent to OpenRouter and the image model you chose, billed to your own account.
You are asked before the first time. With "On this PC", nothing leaves your computer.

D. Your AI account sign-in
When you sign in to your AI account, only a secure sign-in token is saved on your PC, encrypted with
your Windows account (Windows DPAPI). Your password - including your Google or Microsoft password - is
never seen or stored by WallShell, because you sign in on the AI service's own website. The token is
used only to send YOUR Assistant requests to YOUR AI account.

E. WallShell accounts (optional, stored only on this PC)
A WallShell account keeps your name, e-mail, date of birth and settings on your own computer, so
several people can share one PC. WallShell has no online account server: nothing is uploaded.
Your password and the answers to your security questions are never stored as text - only as
salted, one-way hashes. If you link a Google or Microsoft account for recovery, you sign in on
Google's or Microsoft's own page, and WallShell keeps only that account's ID and e-mail on your PC
to recognise you later. It does not get your Google or Microsoft password or any other data.

F. Internet use
WallShell connects to the internet only when you: use the AI Assistant, add a file "From link",
sign in to an AI service, or link a Google/Microsoft account. Picture and video improvements run on
your own computer.

G. Deleting your data
Use “Disconnect AI” to remove AI sign-ins, keys and consent, and Settings > Account to delete your
WallShell account. Uninstalling WallShell removes everything it stored on your PC.

H. Your data and responsibility
WallShell stores your information only on your own device and does not send it to us. You are
responsible for the security of your device, your Windows account and your backups. AI services
you choose to connect are operated by other companies under their own terms and privacy policies.
WallShell is provided "as is", and to the maximum extent permitted by law, the developer is not
liable for loss of data or damages arising from use of the app.

I. Children
WallShell is a general-audience utility and does not knowingly collect information from anyone.
Nothing you enter leaves your PC except as described in section C.

J. Contact
{SUPPORT_EMAIL or "See the WallShell page in the Microsoft Store for the developer's contact details."}
"""

LEGAL_AR = f"""WallShell - شروط الاستخدام وسياسة الخصوصية
الإصدار {TERMS_VERSION} · آخر تحديث: ديسمبر 2026

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
شروط الاستخدام
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
1. ما هو WallShell
يغيّر WallShell خلفية سطح المكتب في Windows (صور وفيديوهات) حسب التاريخ والوقت، ويتضمن أدوات اختيارية
لتحسين الصور والفيديوهات، ومساعدًا ذكيًا اختياريًا.

2. المحتوى الخاص بك
أنت مسؤول عن الصور والفيديوهات والروابط التي تستخدمها. استخدم فقط محتوى تملكه أو يحق لك استخدامه،
والتزم بقوانين المواقع التي تُنزّل منها.

3. ميزات الذكاء الاصطناعي تتطلب حسابك الخاص
المساعد الذكي اختياري. ولاستخدامه يجب أن تسجّل الدخول إلى حسابك الخاص في خدمة الذكاء الاصطناعي
(مثل ChatGPT، أو OpenRouter للوصول إلى Claude وGemini ونماذج أخرى). يتم تسجيل الدخول في صفحة الخدمة نفسها
وبأي طريقة تتيحها، مثل حساب Google أو Microsoft. يربط تسجيل الدخول حسابك بـ WallShell على جهازك فقط،
ويمكنك فك الربط في أي وقت من "Disconnect AI".
الإجابات تُنشأ تلقائيًا وقد تكون خاطئة أو غير مناسبة، فتحقّق من النتائج المهمة بنفسك. استخدم زر 🚩 للإبلاغ عن أي محتوى غير لائق.

4. خدمات الطرف الثالث
خدمات الذكاء الاصطناعي (مثل ChatGPT وOpenRouter وGemini وClaude) والأدوات (FFmpeg وLively وReal-ESRGAN)
تقدمها جهات أخرى وفق شروطها الخاصة، وأي تكاليف تفرضها تكون عليك.

5. إخلاء المسؤولية
يُقدَّم WallShell "كما هو" دون أي ضمان. وفي حدود ما يسمح به القانون، لا يتحمل المطوّر مسؤولية أي خسارة
أو ضرر ناتج عن استخدامه.

6. تعديل هذه الاتفاقية
يحق للمطوّر تعديل شروط الاستخدام وسياسة الخصوصية في أي وقت. وعند تعديلها يعرض عليك WallShell النسخة
الجديدة ويطلب موافقتك عليها قبل متابعة استخدام التطبيق.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
سياسة الخصوصية
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
أ. معلوماتك خاصة ولك وحدك
كل ما تضعه في WallShell (قائمة خلفياتك، إعداداتك، صورك وفيديوهاتك، تسجيلات الدخول، وسجل التشغيل) يبقى على
جهازك فقط، ولا يُستخدم إلا من قِبلك ولخلفياتك أنت.
لا يجمع المطوّر أي معلومات عنك، ولا يراها أو يحفظها أو يبيعها أو يشاركها.

ب. لا تتبّع
لا يحتوي WallShell على إعلانات أو تحليلات أو تتبّع، ولا يصل المطوّر أي بيانات عنك أو عن استخدامك.

ج. المساعد الذكي (فقط إذا شغّلته)
يُرسل WallShell إلى خدمة الذكاء الاصطناعي التي تختارها: ما تكتبه في المساعد والمحادثة الأخيرة،
وقائمة خلفياتك (الأسماء والتواريخ والأوقات وأسماء الملفات)، وأسماء وأحجام صورك وفيديوهاتك، وتاريخ اليوم
ودقة شاشتك. ولا يُرسل صورك أو فيديوهاتك نفسها ولا كلمات المرور. تتعامل الخدمة مع هذه البيانات وفق سياسة
الخصوصية الخاصة بها، ويمكنك فصلها في أي وقت من "Connect AI".

إعادة الرسم بالذكاء الاصطناعي (فقط إذا استخدمتها): مع "حسابي في الذكاء الاصطناعي" تُرسل الصورة الواحدة التي
تختارها والمظهر الذي حددته إلى OpenRouter ونموذج الصور الذي اخترته، ويُحتسب سعرها من حسابك، ويُطلب إذنك قبل أول
مرة. ومع "على هذا الجهاز" لا يخرج أي شيء من جهازك.

د. تسجيل الدخول إلى حساب الذكاء الاصطناعي
عند تسجيل الدخول إلى حسابك، يُحفظ على جهازك فقط رمز دخول آمن مشفّر بحساب Windows الخاص بك.
لا يرى WallShell كلمة مرورك ولا يحفظها أبدًا (بما فيها كلمة مرور Google أو Microsoft)، لأنك تسجّل الدخول في
موقع خدمة الذكاء الاصطناعي نفسها. ويُستخدم هذا الرمز فقط لإرسال طلباتك أنت إلى حسابك أنت.

هـ. حسابات WallShell (اختيارية ومحفوظة على جهازك فقط)
يحفظ حساب WallShell اسمك وبريدك وتاريخ ميلادك وإعداداتك على جهازك أنت، ليتمكن أكثر من شخص من استخدام نفس
الجهاز. لا يوجد خادم حسابات على الإنترنت، ولا يُرفع أي شيء.
لا تُحفظ كلمة المرور ولا إجابات أسئلة الأمان كنص أبدًا، بل كبصمة مشفّرة باتجاه واحد فقط.
وإذا ربطت حساب Google أو Microsoft للاسترداد، فإنك تسجّل الدخول في صفحة Google أو Microsoft نفسها، ولا يحفظ
WallShell على جهازك إلا مُعرّف ذلك الحساب وبريده للتعرّف عليك لاحقًا، ولا يحصل على كلمة مرورك أو أي بيانات أخرى.

و. استخدام الإنترنت
يتصل WallShell بالإنترنت فقط عند استخدام المساعد الذكي، أو إضافة ملف من رابط، أو تسجيل الدخول إلى خدمة
ذكاء اصطناعي، أو ربط حساب Google/Microsoft. أما تحسين الصور والفيديوهات فيتم على جهازك.

ز. حذف بياناتك
استخدم "Disconnect AI" لحذف تسجيلات دخول الذكاء الاصطناعي والمفاتيح والموافقات، ومن الإعدادات > الحساب
يمكنك حذف حساب WallShell. وإلغاء تثبيت WallShell يزيل كل ما خزّنه على جهازك.

ح. بياناتك ومسؤوليتك
يحفظ WallShell معلوماتك على جهازك فقط ولا يرسلها إلينا. أنت مسؤول عن حماية جهازك وحساب Windows الخاص بك
ونسخك الاحتياطية. وخدمات الذكاء الاصطناعي التي تختار ربطها تديرها شركات أخرى وفق شروطها وسياسات الخصوصية
الخاصة بها. يُقدَّم WallShell "كما هو"، وإلى أقصى حد يسمح به القانون لا يتحمل المطوّر مسؤولية فقدان البيانات
أو أي أضرار ناتجة عن استخدام التطبيق.

ط. الأطفال
WallShell أداة لعامة المستخدمين ولا يجمع عن قصد أي معلومات من أي شخص.

ي. التواصل
{SUPPORT_EMAIL or "راجع صفحة WallShell في متجر مايكروسوفت للحصول على بيانات تواصل المطوّر."}
"""


def write_legal_files():
    """Also save the texts as files (handy for hosting the privacy policy page)."""
    for name, text in (("TERMS_AND_PRIVACY.txt", LEGAL_EN), ("TERMS_AND_PRIVACY_AR.txt", LEGAL_AR)):
        try:
            with open(os.path.join(DATA if FROZEN else BASE, name), "w", encoding="utf-8") as f:
                f.write(text)
        except OSError:
            pass


# ============================================================================
# 6g. ACCOUNTS (stored only on this PC) + APP LANGUAGE
#     * Guest mode works without an account.
#     * Each account has its own wallpapers, settings and AI connection.
#     * You stay logged in until you press "Log out" - even after a restart.
#     * Passwords are never stored; only a salted PBKDF2 hash is kept.
# ============================================================================
APP_FILE = os.path.join(DATA, "app.json")
ACCOUNTS_FILE = os.path.join(DATA, "accounts.json")
USERS_DIR = os.path.join(DATA, "users")
GUEST_RULES, GUEST_AI = RULES_FILE, os.path.join(DATA, "ai.json")


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def app_settings():
    return _read_json(APP_FILE, {"lang": "en"})


def save_app_settings(d):
    _write_json(APP_FILE, d)


def load_accounts():
    a = _read_json(ACCOUNTS_FILE, {})
    a.setdefault("users", [])
    a.setdefault("current", None)
    return a


def _hash_pw(password, salt_hex):
    import hashlib
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), 200_000).hex()


def current_user():
    a = load_accounts()
    return next((u for u in a["users"] if u["id"] == a["current"]), None)


def activate_user(user):
    """Point WallShell at this account's data (or the guest data when None)."""
    global RULES_FILE, AI_FILE
    if user:
        folder = os.path.join(USERS_DIR, user["id"])
        os.makedirs(folder, exist_ok=True)
        RULES_FILE, AI_FILE = os.path.join(folder, "rules.json"), os.path.join(folder, "ai.json")
    else:
        RULES_FILE, AI_FILE = GUEST_RULES, GUEST_AI


def activate_from_disk():
    activate_user(current_user())


def _find_user(a, identifier):
    ident = identifier.strip().lower()
    return next((u for u in a["users"]
                 if u["name"].lower() == ident or (u.get("email") and u["email"].lower() == ident)), None)


def create_account(name, email, password, bring_current=True, birth=None, qas=None, links=None):
    import secrets
    name, email = name.strip(), email.strip()
    birth = _check_birth(birth) if birth is not None else None
    questions = _make_qas(qas) if qas is not None else None
    if len(name) < 2:
        raise ValueError("Please enter a name (at least 2 characters).")
    if email and ("@" not in email or "." not in email.split("@")[-1]):
        raise ValueError("That e-mail address doesn't look right.")
    if len(password) < 6:
        raise ValueError("The password needs at least 6 characters.")
    a = load_accounts()
    if _find_user(a, name) or (email and _find_user(a, email)):
        raise ValueError("An account with this name or e-mail already exists on this PC.")
    salt = secrets.token_hex(16)
    user = {"id": uuid.uuid4().hex[:12], "name": name, "email": email, "salt": salt,
            "pw": _hash_pw(password, salt), "created": dt.date.today().isoformat()}
    if birth:
        user["birth"] = birth
    if questions:
        user["questions"] = questions
    for ident in links or []:
        if find_by_identity(ident):
            raise ValueError(f"This {ident['provider'].title()} account is already linked to another WallShell account.")
    if links:
        user["links"] = [{"provider": i["provider"], "sub": i["sub"], "email": i.get("email", "")} for i in links]
    folder = os.path.join(USERS_DIR, user["id"])
    os.makedirs(folder, exist_ok=True)
    if bring_current:                       # start with the wallpapers you already set up
        for src, dst in ((RULES_FILE, "rules.json"), (AI_FILE, "ai.json")):
            if os.path.exists(src):
                shutil.copy2(src, os.path.join(folder, dst))
        copied = os.path.join(folder, "rules.json")
        if os.path.exists(copied):                  # a new account gets its own welcome tour
            c = _read_json(copied, {})
            c.pop("intro_done", None)
            _write_json(copied, c)
    a["users"].append(user)
    a["current"] = user["id"]
    _write_json(ACCOUNTS_FILE, a)
    activate_user(user)
    log(f"Account created: {name}")
    return user


def login(identifier, password):
    import hmac
    a = load_accounts()
    user = _find_user(a, identifier)
    if not user or not hmac.compare_digest(_hash_pw(password, user["salt"]), user["pw"]):
        raise ValueError("Wrong name/e-mail or password.")
    a["current"] = user["id"]               # remembered until you log out
    _write_json(ACCOUNTS_FILE, a)
    activate_user(user)
    log(f"Logged in: {user['name']}")
    return user


def logout():
    a = load_accounts()
    a["current"] = None
    _write_json(ACCOUNTS_FILE, a)
    activate_user(None)
    log("Logged out (guest mode).")


def update_account(user_id, name, email):
    a = load_accounts()
    user = next(u for u in a["users"] if u["id"] == user_id)
    name, email = name.strip(), email.strip()
    if len(name) < 2:
        raise ValueError("Please enter a name (at least 2 characters).")
    other = [u for u in a["users"] if u["id"] != user_id]
    if any(u["name"].lower() == name.lower() or (email and u.get("email", "").lower() == email.lower())
           for u in other):
        raise ValueError("Another account already uses this name or e-mail.")
    user["name"], user["email"] = name, email
    _write_json(ACCOUNTS_FILE, a)
    return user


def change_password(user_id, old, new):
    import hmac
    import secrets
    a = load_accounts()
    user = next(u for u in a["users"] if u["id"] == user_id)
    if not hmac.compare_digest(_hash_pw(old, user["salt"]), user["pw"]):
        raise ValueError("Your current password is not correct.")
    if len(new) < 6:
        raise ValueError("The new password needs at least 6 characters.")
    user["salt"] = secrets.token_hex(16)
    user["pw"] = _hash_pw(new, user["salt"])
    _write_json(ACCOUNTS_FILE, a)


def delete_account(user_id, password):
    """Delete an account and everything stored for it on this PC."""
    import hmac
    a = load_accounts()
    user = next(u for u in a["users"] if u["id"] == user_id)
    if not hmac.compare_digest(_hash_pw(password, user["salt"]), user["pw"]):
        raise ValueError("The password is not correct.")
    shutil.rmtree(os.path.join(USERS_DIR, user_id), ignore_errors=True)
    a["users"] = [u for u in a["users"] if u["id"] != user_id]
    if a["current"] == user_id:
        a["current"] = None
        activate_user(None)
    _write_json(ACCOUNTS_FILE, a)
    log(f"Account deleted: {user['name']}")


# ---- account security: birth date, security questions, recovery, linked accounts ----
SECURITY_QUESTIONS = [
    ("school", "What was the name of your first school?", "ما اسم أول مدرسة درست فيها؟"),
    ("friend", "What is the first name of your childhood best friend?", "ما الاسم الأول لصديق طفولتك المقرّب؟"),
    ("city", "In which city were you born?", "في أي مدينة وُلدت؟"),
    ("pet", "What was the name of your first pet?", "ما اسم أول حيوان أليف امتلكته؟"),
    ("teacher", "What is the last name of your favourite teacher?", "ما اسم عائلة معلمك المفضل؟"),
    ("food", "What is your favourite food?", "ما طعامك المفضل؟"),
    ("street", "What street did you grow up on?", "ما اسم الشارع الذي نشأت فيه؟"),
    ("car", "What was the model of your first car?", "ما طراز أول سيارة امتلكتها؟"),
]
RECOVERY_MAX_TRIES, RECOVERY_LOCK_MIN = 5, 15


def question_text(qid):
    for q, en, ar in SECURITY_QUESTIONS:
        if q == qid:
            return ar if LANG == "ar" else en
    return qid


def _norm_answer(a):
    return " ".join(a.lower().split())       # case and extra spaces don't matter


def _make_qas(qas):
    """qas = [(question_id, answer) x3] -> stored, hashed form."""
    import secrets
    if len(qas) != 3 or len({q for q, _ in qas}) != 3:
        raise ValueError("Please choose 3 different security questions.")
    out = []
    for q, a in qas:
        if len(_norm_answer(a)) < 2:
            raise ValueError("Please answer all 3 security questions.")
        salt = secrets.token_hex(16)
        out.append({"q": q, "salt": salt, "h": _hash_pw(_norm_answer(a), salt)})
    return out


def _check_birth(birth):
    try:
        d = dt.date.fromisoformat(birth)
    except (TypeError, ValueError):
        raise ValueError("Please choose your date of birth.")
    if not (dt.date(1900, 1, 1) <= d <= dt.date.today()):
        raise ValueError("Please choose a real date of birth.")
    return d.isoformat()


def set_security_questions(user_id, password, qas):
    import hmac
    a = load_accounts()
    user = next(u for u in a["users"] if u["id"] == user_id)
    if not hmac.compare_digest(_hash_pw(password, user["salt"]), user["pw"]):
        raise ValueError("Your current password is not correct.")
    user["questions"] = _make_qas(qas)
    _write_json(ACCOUNTS_FILE, a)


def recovery_questions(identifier):
    a = load_accounts()
    user = _find_user(a, identifier)
    if not user:
        raise ValueError("No account with this name or e-mail on this PC.")
    if not user.get("questions"):
        raise ValueError("This account has no security questions. Use a linked Google/Microsoft account instead.")
    return user["id"], [q["q"] for q in user["questions"]]


def _set_new_password(user, new):
    import secrets
    if len(new) < 6:
        raise ValueError("The new password needs at least 6 characters.")
    user["salt"] = secrets.token_hex(16)
    user["pw"] = _hash_pw(new, user["salt"])


def reset_with_answers(user_id, answers, new_password):
    """All 3 answers must be right. Too many wrong tries lock recovery for a while."""
    import hmac
    a = load_accounts()
    user = next(u for u in a["users"] if u["id"] == user_id)
    lock = user.get("recovery_lock_until", 0)
    if time.time() < lock:
        raise ValueError(f"Too many wrong answers. Try again in {int((lock - time.time()) // 60) + 1} minutes.")
    ok = len(answers) == 3 and all(
        hmac.compare_digest(_hash_pw(_norm_answer(ans), q["salt"]), q["h"])
        for ans, q in zip(answers, user["questions"]))
    if not ok:
        user["recovery_fails"] = user.get("recovery_fails", 0) + 1
        if user["recovery_fails"] >= RECOVERY_MAX_TRIES:
            user["recovery_lock_until"], user["recovery_fails"] = time.time() + RECOVERY_LOCK_MIN * 60, 0
        _write_json(ACCOUNTS_FILE, a)
        raise ValueError("One or more answers are not correct.")
    _set_new_password(user, new_password)
    user["recovery_fails"], user["recovery_lock_until"] = 0, 0
    a["current"] = user["id"]
    _write_json(ACCOUNTS_FILE, a)
    activate_user(user)
    log(f"Password reset with security questions: {user['name']}")
    return user


# ---- Google / Microsoft sign-in (only to prove who you are, for linking & recovery) ----
# Fill these in after registering WallShell (free) - or put them in wallpaper_data/app.json
# under "oauth": {"google_client_id": "...", "google_client_secret": "...", "microsoft_client_id": "..."}
GOOGLE_CLIENT_ID = RELEASE.get("google_client_id", "")         # set in wallshell_release.json
GOOGLE_CLIENT_SECRET = RELEASE.get("google_client_secret", "")  # Google "Desktop app" value (not secret)
MICROSOFT_CLIENT_ID = RELEASE.get("microsoft_client_id", "")
IDENTITY_PROVIDERS = {
    "google": {"label": "Google",
               "auth": "https://accounts.google.com/o/oauth2/v2/auth",
               "token": "https://oauth2.googleapis.com/token",
               "discovery": "https://accounts.google.com/.well-known/openid-configuration",
               "issuers": ("https://accounts.google.com", "accounts.google.com"),
               "host": "127.0.0.1", "path": "/auth/callback"},
    "microsoft": {"label": "Microsoft",
                  "auth": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
                  "token": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
                  "discovery": "https://login.microsoftonline.com/common/v2.0/.well-known/openid-configuration",
                  "issuers": ("https://login.microsoftonline.com/",),
                  "host": "localhost", "path": "/"},
}


def identity_client(provider):
    o = app_settings().get("oauth", {})
    if provider == "google":
        return o.get("google_client_id") or GOOGLE_CLIENT_ID, o.get("google_client_secret") or GOOGLE_CLIENT_SECRET
    return o.get("microsoft_client_id") or MICROSOFT_CLIENT_ID, ""


def identity_available(provider):
    return bool(identity_client(provider)[0])


def identity_signin(provider):
    """Open Google/Microsoft sign-in in the browser; returns {'provider','sub','email','name'}."""
    import secrets
    p = IDENTITY_PROVIDERS[provider]
    client_id, secret = identity_client(provider)
    if not client_id:
        raise RuntimeError(f"{p['label']} sign-in isn't set up in this copy of WallShell yet.")
    verifier, challenge = _pkce()
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)

    def build(redirect):
        q = {"client_id": client_id, "response_type": "code", "redirect_uri": redirect,
             "scope": "openid email profile", "state": state, "nonce": nonce,
             "code_challenge": challenge, "code_challenge_method": "S256", "prompt": "select_account"}
        return p["auth"] + "?" + urllib.parse.urlencode(q)

    params, redirect = _loopback_login(build, path=p["path"], host=p["host"])
    if params.get("state") != state:
        raise RuntimeError("Sign-in check failed. Please try again.")
    if params.get("error"):
        raise RuntimeError("Sign-in was cancelled.")
    fields = {"grant_type": "authorization_code", "client_id": client_id, "code": params.get("code", ""),
              "code_verifier": verifier, "redirect_uri": redirect}
    if secret:
        fields["client_secret"] = secret
    if provider == "microsoft":
        fields["scope"] = "openid email profile"
    tok = _post_form(p["token"], fields)
    claims = _verify_identity_token(tok["id_token"], provider, client_id, nonce)
    return {"provider": provider, "sub": str(claims["sub"]),
            "email": claims.get("email") or claims.get("preferred_username", ""),
            "name": claims.get("name", "")}


def _verify_identity_token(id_token, provider, client_id, nonce):
    p = IDENTITY_PROVIDERS[provider]
    claims = _jwt_claims(id_token)
    try:
        import jwt
        disc = json.loads(urllib.request.urlopen(p["discovery"], timeout=20).read())
        key = jwt.PyJWKClient(disc["jwks_uri"]).get_signing_key_from_jwt(id_token).key
        claims = jwt.decode(id_token, key, algorithms=["RS256"], audience=client_id,
                            options={"verify_iss": False})
    except ImportError:
        log("PyJWT not installed: checked the sign-in token's details but not its signature.")
    except (urllib.error.URLError, OSError, KeyError, ValueError) as e:
        log(f"Couldn't check the sign-in signature online ({e}); checked its details only.")
    aud = claims.get("aud")
    iss = str(claims.get("iss", ""))
    if (client_id not in (aud if isinstance(aud, list) else [aud]) or claims.get("nonce") != nonce
            or float(claims.get("exp", 0)) < time.time() or not iss.startswith(p["issuers"])
            or not claims.get("sub")):
        raise RuntimeError("The sign-in answer didn't pass WallShell's security checks.")
    return claims


def link_identity(user_id, ident):
    a = load_accounts()
    for u in a["users"]:
        if u["id"] != user_id and any(l["provider"] == ident["provider"] and l["sub"] == ident["sub"]
                                      for l in u.get("links", [])):
            raise ValueError(f"This {ident['provider'].title()} account is already linked to another WallShell account.")
    user = next(u for u in a["users"] if u["id"] == user_id)
    links = [l for l in user.get("links", []) if l["provider"] != ident["provider"]]
    links.append({"provider": ident["provider"], "sub": ident["sub"], "email": ident.get("email", "")})
    user["links"] = links
    _write_json(ACCOUNTS_FILE, a)


def unlink_identity(user_id, provider):
    a = load_accounts()
    user = next(u for u in a["users"] if u["id"] == user_id)
    user["links"] = [l for l in user.get("links", []) if l["provider"] != provider]
    _write_json(ACCOUNTS_FILE, a)


def find_by_identity(ident):
    a = load_accounts()
    return next((u for u in a["users"] for l in u.get("links", [])
                 if l["provider"] == ident["provider"] and l["sub"] == ident["sub"]), None)


def reset_with_identity(user_id, new_password):
    """Called right after Google/Microsoft proved who you are."""
    a = load_accounts()
    user = next(u for u in a["users"] if u["id"] == user_id)
    _set_new_password(user, new_password)
    a["current"] = user["id"]
    _write_json(ACCOUNTS_FILE, a)
    activate_user(user)
    log(f"Password reset through a linked account: {user['name']}")
    return user


def login_with_identity(ident):
    user = find_by_identity(ident)
    if not user:
        raise ValueError("No WallShell account on this PC is linked to this account yet.")
    a = load_accounts()
    a["current"] = user["id"]
    _write_json(ACCOUNTS_FILE, a)
    activate_user(user)
    log(f"Logged in with {ident['provider'].title()}: {user['name']}")
    return user


def greeting(user=None):
    """'Good evening, Ahmed 👋' (and a birthday wish on the birthday)."""
    h = dt.datetime.now().hour
    if LANG == "ar":
        part = "صباح الخير" if 5 <= h < 12 else ("مساء الخير" if h >= 12 else "أهلًا")
    else:
        part = "Good morning" if 5 <= h < 12 else ("Good afternoon" if 12 <= h < 17 else "Good evening")
    name = user["name"].split()[0] if user else ("" if LANG == "ar" else "")
    birthday = False
    if user and user.get("birth"):
        b, t = dt.date.fromisoformat(user["birth"]), dt.date.today()
        birthday = (b.month, b.day) == (t.month, t.day)
    if birthday:
        return (f"🎂 عيد ميلاد سعيد يا {name}!" if LANG == "ar" else f"🎂 Happy birthday, {name}!")
    if LANG == "ar":
        return f"{part}{' يا ' + name if name else ''} 👋"
    return f"{part}{', ' + name if name else ''} 👋"


# ---- feature guides ("Hi 👋 - here's how to use it") ------------------------
GUIDES = {
    "add": ("➕", "Add a wallpaper", "إضافة خلفية", [
        ("Give it a name, e.g. “National Day”.", "اكتب اسمًا لها، مثل «اليوم الوطني»."),
        ("Press 📁 Choose file (a picture or video) or 🔗 From link.", "اضغط 📁 اختيار ملف (صورة أو فيديو) أو 🔗 من رابط."),
        ("Optional: ✨ Quality boost makes it fit your screen in 2K, 4K or 8K.",
         "اختياري: ✨ تحسين الجودة يجعلها مناسبة لشاشتك بدقة 2K أو 4K أو 8K."),
        ("Choose WHICH DAYS: one day, a date range, an Islamic date, a weekday or every day.",
         "اختر الأيام: يوم واحد، فترة، تاريخ هجري، يوم في الأسبوع، أو كل يوم."),
        ("Optional: turn on WHAT TIME to show it only between certain hours.",
         "اختياري: فعّل «الوقت» لعرضها في ساعات معيّنة فقط."),
        ("Press Save - done!", "اضغط حفظ وانتهى!"),
    ]),
    "studio": ("✨", "AI Studio", "استوديو الذكاء", [
        ("Press 📁 Choose file (or 🔗 From link) to pick a picture or video.",
         "اضغط 📁 اختيار ملف (أو 🔗 من رابط) لاختيار صورة أو فيديو."),
        ("Pick a tool: ✨ Boost quality, 🩹 Fix & enhance, or 🌫 Make it live.",
         "اختر أداة: ✨ تحسين الجودة، 🩹 الإصلاح والتحسين، أو 🌫 اجعلها حيّة."),
        ("Adjust the options (size, shape, effects…).", "عدّل الخيارات (الحجم، الشكل، المؤثرات…)."),
        ("Press the big button at the bottom and wait for ✅ Done.", "اضغط الزر الكبير بالأسفل وانتظر ✅ تم."),
        ("Use the result: as a wallpaper, for every other day, or save a copy.",
         "استخدم النتيجة: كخلفية، أو لباقي الأيام، أو احفظ نسخة."),
    ]),
    "assistant": ("🤖", "AI Assistant", "المساعد الذكي", [
        ("First press ⚙ Connect AI and sign in to your AI account (once).",
         "اضغط أولًا ⚙ ربط الذكاء الاصطناعي وسجّل الدخول إلى حسابك (مرة واحدة)."),
        ("Type what you want in your own words - English or Arabic.", "اكتب ما تريد بكلماتك، بالعربية أو الإنجليزية."),
        ("Or tap one of the suggestions above the text box.", "أو اضغط أحد الاقتراحات فوق مربع الكتابة."),
        ("The Assistant answers and sets it up in WallShell for you.", "سيجيبك المساعد ويجهّز ذلك في WallShell."),
        ("If an answer is wrong or inappropriate, press 🚩 Report.", "إذا كانت الإجابة خاطئة أو غير لائقة اضغط 🚩 إبلاغ."),
    ]),
    "connect_ai": ("🔌", "Connect an AI", "ربط الذكاء الاصطناعي", [
        ("Choose a service - the top ones let you sign in, no key needed.",
         "اختر خدمة، والخيارات الأولى تتيح تسجيل الدخول دون مفتاح."),
        ("Press 🔐 Sign in. Your browser opens - sign in there (Google/Microsoft work too).",
         "اضغط 🔐 تسجيل الدخول، سيفتح المتصفح فسجّل الدخول هناك (يعمل Google وMicrosoft أيضًا)."),
        ("Read what's shared and press Allow.", "اقرأ ما تتم مشاركته واضغط سماح."),
        ("Press Test, then Save.", "اضغط اختبار ثم حفظ."),
    ]),
    "settings": ("⚙", "Settings", "الإعدادات", [
        ("General: language, theme, clock and automatic mode.", "عام: اللغة والمظهر والساعة والوضع التلقائي."),
        ("Wallpaper & video: how pictures fit and how videos play.", "الخلفية والفيديو: ملاءمة الصور وطريقة تشغيل الفيديو."),
        ("AI: connect or disconnect your AI account.", "الذكاء الاصطناعي: ربط حسابك أو فصله."),
        ("Privacy & data: the agreement, your data folder and backups.", "الخصوصية والبيانات: الاتفاقية ومجلد بياناتك والنسخ الاحتياطية."),
        ("Tools and About: what's installed, the version, and this intro.", "الأدوات وحول: ما هو مثبت والإصدار والجولة التعريفية."),
    ]),
    "account": ("👤", "Your account", "حسابك", [
        ("Log in with your name or e-mail and password - or with Google/Microsoft.",
         "سجّل الدخول بالاسم أو البريد وكلمة المرور، أو عبر Google/Microsoft."),
        ("New here? Open Sign up, fill in your details and 3 security questions.",
         "جديد؟ افتح إنشاء حساب واملأ بياناتك و3 أسئلة أمان."),
        ("Forgot your password? Use “Forgot password or e-mail?”.", "نسيت كلمة المرور؟ استخدم «نسيت كلمة المرور أو البريد؟»."),
        ("You stay logged in until you press Log out.", "تبقى مسجّل الدخول حتى تضغط تسجيل الخروج."),
    ]),
}


def _guides_file():
    return os.path.join(os.path.dirname(RULES_FILE), "guides.json")


def guide_seen(key):
    return key in _read_json(_guides_file(), {}).get("seen", [])


def mark_guide_seen(key, seen=True):
    d = _read_json(_guides_file(), {})
    s = set(d.get("seen", []))
    s.add(key) if seen else s.discard(key)
    d["seen"] = sorted(s)
    _write_json(_guides_file(), d)


def reset_guides():
    _write_json(_guides_file(), {"seen": []})


# ---- backups (export / import your wallpapers) ---------------------------
APP_VERSION = "1.0"
PICTURE_STYLES = {"fill": ("10", "0"), "fit": ("6", "0"), "stretch": ("2", "0"),
                  "center": ("0", "0"), "span": ("22", "0"), "tile": ("0", "1")}


def export_backup(zip_path, cfg):
    """Save this account's wallpaper list + the pictures/videos it uses into one .zip file."""
    import zipfile
    used = {r.get("file") for r in cfg["rules"] if r.get("file")} | ({cfg["default"]} if cfg.get("default") else set())
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        safe = {k: v for k, v in cfg.items() if k in ("rules", "default", "style", "video_engine", "video_layer")}
        z.writestr("wallshell_backup.json", json.dumps({"app": APP_NAME, "version": APP_VERSION, **safe},
                                                       indent=2, ensure_ascii=False))
        for rel in used:
            p = media_path(rel)
            if p and os.path.exists(p):
                z.write(p, rel)
    return len(used)


def import_backup(zip_path, cfg, replace=False):
    """Add (or replace with) the wallpapers from a WallShell backup .zip."""
    import zipfile
    with zipfile.ZipFile(zip_path) as z:
        data = json.loads(z.read("wallshell_backup.json"))
        renamed = {}
        for name in z.namelist():
            if not name.startswith("media/") or name.endswith("/"):
                continue
            base = os.path.basename(name)
            dest = os.path.join(MEDIA, base)
            if os.path.exists(dest):
                dest = unique_media_name(base)
            with z.open(name) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
            renamed[name] = "media/" + os.path.basename(dest)
    rules = []
    for r in data.get("rules", []):
        r = dict(r)
        r["id"] = uuid.uuid4().hex[:8]
        r["file"] = renamed.get(r.get("file"), r.get("file"))
        rules.append(r)
    cfg["rules"] = rules if replace else cfg["rules"] + rules
    if data.get("default") and (replace or not cfg.get("default")):
        cfg["default"] = renamed.get(data["default"], data["default"])
    save_config(cfg)
    return len(rules)


def tools_status_text(cfg):
    def line(ok, good, bad):
        return ("✅ " + good) if ok else ("⚪ " + bad)
    return "\n".join([
        line(os.path.exists(NATIVE_PLAYER), "Native video player (WallShellPlayer.exe)",
             "Native video player: missing WallShellPlayer.exe"),
        line(find_tool("ffmpeg"), "FFmpeg: video player + video tools",
             "FFmpeg (videos): winget install Gyan.FFmpeg"),
        line(find_ai_upscaler(), "AI upscaler (Real-ESRGAN)", "AI upscaler: add Real-ESRGAN to the app folder"),
        line(has_numpy_cv2(), "Make it live (numpy + OpenCV)", "Make it live: pip install numpy opencv-python"),
        line(has_ytdlp(), "Links from video sites (yt-dlp)", "Video-site links: pip install yt-dlp"),
        line(find_lively(cfg), "Lively Wallpaper", "Lively Wallpaper: optional"),
    ])


# ---- language -------------------------------------------------------------
LANG = app_settings().get("lang", "en")
AR = {
    "Your wallpapers": "خلفياتك", "All": "الكل", "Pictures": "صور", "Videos": "فيديوهات",
    "+  Add wallpaper": "+  إضافة خلفية", "🤖  Assistant": "🤖  المساعد", "✨  AI Studio": "✨  استوديو الذكاء",
    "RIGHT NOW": "الآن", "Apply now": "تطبيق الآن", "EVERY OTHER DAY": "باقي الأيام", "Change": "تغيير",
    "Automatic mode": "الوضع التلقائي", "Runs in the background and starts with Windows.":
        "يعمل في الخلفية ويبدأ مع تشغيل Windows.",
    "Play videos with": "تشغيل الفيديوهات بواسطة", "TOOLS": "الأدوات", "Check again": "إعادة الفحص",
    "Locate Livelycu.exe…": "تحديد Livelycu.exe…", "🧹  Fix black desktop": "🧹  إصلاح الشاشة السوداء",
    "📜  Terms & Privacy": "📜  الشروط والخصوصية", "🔌  Connect AI (ChatGPT…)": "🔌  ربط الذكاء الاصطناعي",
    "🖥  Add to desktop & Start menu": "🖥  إضافة لسطح المكتب وقائمة ابدأ",
    "Video method (if a video stays hidden, try the next number)":
        "طريقة الفيديو (إذا لم يظهر الفيديو جرّب الرقم التالي)",
    "Nothing here yet — click  “+ Add wallpaper”.": "لا يوجد شيء بعد — اضغط «+ إضافة خلفية».",
    "● Active today": "● نشط اليوم", "● Showing now": "● معروض الآن", "Tomorrow": "غدًا",
    "In {n} days": "بعد {n} يوم", "Today": "اليوم", "Not set": "غير محدد",
    "Every-other-day wallpaper": "خلفية باقي الأيام", "Nothing set yet": "لم يتم تحديد شيء بعد",
    "your desktop, alive with every moment": "سطح مكتبك، ينبض مع كل لحظة",
    # account + language
    "👤  Log in / Sign up": "👤  دخول / تسجيل", "Log in": "تسجيل الدخول", "Sign up": "إنشاء حساب",
    "Name or e-mail": "الاسم أو البريد الإلكتروني", "Password": "كلمة المرور", "Name": "الاسم",
    "E-mail (optional)": "البريد الإلكتروني (اختياري)", "Confirm password": "تأكيد كلمة المرور",
    "Bring my current wallpapers into this account": "انقل خلفياتي الحالية إلى هذا الحساب",
    "Create account": "إنشاء الحساب", "Account": "الحساب", "Log out": "تسجيل الخروج",
    "Save changes": "حفظ التغييرات", "Change password": "تغيير كلمة المرور",
    "Current password": "كلمة المرور الحالية", "New password": "كلمة المرور الجديدة",
    "Delete account": "حذف الحساب", "Member since": "عضو منذ",
    "Accounts are kept only on this PC. Your information is private and used only by you.":
        "الحسابات محفوظة على هذا الجهاز فقط. معلوماتك خاصة ولا يستخدمها غيرك.",
    "You stay logged in until you press “Log out”.": "تبقى مسجّل الدخول حتى تضغط «تسجيل الخروج».",
    "Guest": "ضيف", "Language": "اللغة",
    "Settings": "الإعدادات", "General": "عام", "Wallpaper & video": "الخلفية والفيديو", "AI": "الذكاء الاصطناعي",
    "Privacy & data": "الخصوصية والبيانات", "Tools": "الأدوات", "About": "حول",
    "The window reopens in the new language.": "تُعاد فتح النافذة باللغة الجديدة.",
    "Theme": "المظهر", "Dark": "داكن", "Light": "فاتح", "System": "حسب النظام", "Clock": "الساعة",
    "Shortcuts": "الاختصارات", "Picture fit": "ملاءمة الصورة", "Fill": "ملء", "Fit": "احتواء",
    "Stretch": "تمديد", "Center": "توسيط", "Span": "عبر الشاشات",
    "How pictures fill your screen. Span stretches one picture across all monitors.":
        "طريقة ملء الصورة للشاشة. «عبر الشاشات» تمدّ صورة واحدة على كل الشاشات.",
    "Video method": "طريقة الفيديو", "If a video stays hidden, try the next number.":
        "إذا لم يظهر الفيديو جرّب الرقم التالي.", "Repair": "إصلاح",
    "Disconnect AI": "فصل الذكاء الاصطناعي", "Connected": "متصل", "Model": "النموذج", "Not connected": "غير متصل",
    "AI is optional. WallShell only shares data with an AI service after you allow it.":
        "الذكاء الاصطناعي اختياري، ولا يشارك WallShell أي بيانات إلا بعد موافقتك.",
    "Disconnect AI and remove saved sign-ins and keys?": "فصل الذكاء الاصطناعي وحذف تسجيلات الدخول والمفاتيح؟",
    "Agreement": "الاتفاقية", "Your data": "بياناتك", "📂  Open data folder": "📂  فتح مجلد البيانات",
    "Everything WallShell stores is in this folder on your PC.": "كل ما يحفظه WallShell موجود في هذا المجلد على جهازك.",
    "Backup": "نسخة احتياطية", "⬇  Export backup…": "⬇  تصدير نسخة احتياطية…", "⬆  Import backup…": "⬆  استيراد نسخة احتياطية…",
    "Save your wallpapers (and their pictures/videos) into one file, or bring them back.":
        "احفظ خلفياتك (مع صورها وفيديوهاتها) في ملف واحد، أو استعدها.",
    "Cache": "الذاكرة المؤقتة", "🧽  Clear preview images": "🧽  مسح صور المعاينة",
    "Frees space. Previews are recreated when needed.": "يوفّر مساحة، وتُنشأ المعاينات من جديد عند الحاجة.",
    "Backup saved ({n} files).": "تم حفظ النسخة الاحتياطية ({n} ملف).",
    "Replace your current wallpapers?\n\nYes = replace   ·   No = add to them":
        "استبدال خلفياتك الحالية؟\n\nنعم = استبدال   ·   لا = إضافة إليها",
    "Imported {n} wallpapers.": "تم استيراد {n} خلفية.", "This is not a WallShell backup.": "هذا ليس ملف نسخة احتياطية من WallShell.",
    "Done.": "تم.", "Version": "الإصدار",
    "Date of birth": "تاريخ الميلاد", "Day": "اليوم", "Month": "الشهر", "Year": "السنة",
    "Your answer": "إجابتك", "Continue with": "المتابعة باستخدام", "Link": "ربط", "Unlink": "فك الربط",
    "SECURITY QUESTIONS (to reset a forgotten password)": "أسئلة الأمان (لاستعادة كلمة المرور المنسية)",
    "LINK AN ACCOUNT (optional, for recovery)": "ربط حساب (اختياري، للاستعادة)",
    "The passwords don't match.": "كلمتا المرور غير متطابقتين.", "Forgot password or e-mail?": "نسيت كلمة المرور أو البريد؟",
    "or": "أو", "Reset your password": "إعادة تعيين كلمة المرور", "WITH YOUR SECURITY QUESTIONS": "بأسئلة الأمان",
    "Next": "التالي", "Back": "رجوع", "Skip": "تخطي", "Let's go!": "لنبدأ!", "Reset password": "إعادة تعيين كلمة المرور",
    "OR WITH YOUR LINKED GOOGLE / MICROSOFT ACCOUNT": "أو بحساب Google / Microsoft المرتبط",
    "Also works if you forgot your e-mail or name.": "يعمل أيضًا إذا نسيت بريدك أو اسمك.",
    "No WallShell account on this PC is linked to this account yet.": "لا يوجد حساب WallShell على هذا الجهاز مرتبط بهذا الحساب.",
    "Your password was changed. You're logged in.": "تم تغيير كلمة المرور وتسجيل دخولك.",
    "Security": "الأمان", "LINKED ACCOUNTS": "الحسابات المرتبطة", "not linked": "غير مرتبط",
    "SECURITY QUESTIONS": "أسئلة الأمان", "Set": "تم الإعداد", "Not set yet": "لم يتم الإعداد بعد",
    "Security questions saved.": "تم حفظ أسئلة الأمان.", "Save security questions": "حفظ أسئلة الأمان",
    "Password changed.": "تم تغيير كلمة المرور.", "The account was deleted.": "تم حذف الحساب.",
    "Enter your password to permanently delete this account and all of its wallpapers and settings on this PC:":
        "أدخل كلمة المرور لحذف الحساب وكل خلفياته وإعداداته نهائيًا من هذا الجهاز:",
    "{p} sign-in isn't set up in this copy of WallShell yet.": "تسجيل الدخول عبر {p} غير مُعدّ في هذه النسخة من WallShell بعد.",
    "Show the intro again": "عرض الجولة التعريفية مجددًا",
    "Privacy policy (online)": "سياسة الخصوصية (على الإنترنت)",
    "Apply style": "تطبيق النمط", "Look": "المظهر",
    "Redraw with AI": "إعادة الرسم بالذكاء الاصطناعي", "Original": "الأصل",
    "📷  Real photo": "📷  صورة حقيقية", "🎮  Game graphics (GTA-style)": "🎮  رسوم ألعاب (بأسلوب GTA)",
    "🎬  Cinematic movie": "🎬  فيلم سينمائي", "More change": "تغيير أكثر", "Keep it closer": "قريب من الأصل",
    "Automatic": "تلقائي", "My AI account (OpenRouter)": "حسابي في الذكاء الاصطناعي (OpenRouter)",
    "On this PC (free)": "على هذا الجهاز (مجاني)", "Run on": "التشغيل على", "AI model": "نموذج الذكاء",
    "How to set up": "طريقة الإعداد", "Report": "إبلاغ", "Made by AI": "صُنعت بالذكاء الاصطناعي",
    "on this PC": "على هذا الجهاز", "Preparing…": "جارٍ التحضير…",
    "Report this AI picture": "الإبلاغ عن صورة الذكاء الاصطناعي",
    "Thank you - your report was recorded.": "شكرًا لك - تم تسجيل البلاغ.",
    "The AI recognises what's in your picture - grass, people, sky, cars - and redraws it in the look you pick.":
        "يتعرّف الذكاء الاصطناعي على محتوى صورتك - العشب والأشخاص والسماء والسيارات - ويعيد رسمها بالمظهر الذي تختاره.",
    "My AI account (OpenRouter): a few cents per picture": "حسابي (OpenRouter): بضعة سنتات لكل صورة",
    "On this PC: free, needs Stable Diffusion Forge": "على هذا الجهاز: مجاني، ويحتاج Stable Diffusion Forge",
    "Pictures only. Results are made by AI and can change small details.":
        "للصور فقط. النتائج من صنع الذكاء الاصطناعي وقد تتغير بعض التفاصيل الصغيرة.",
    "Choose a picture for AI redraw (this file is a video).": "اختر صورة لإعادة الرسم (هذا الملف فيديو).",
    "📷  Very realistic": "📷  واقعي جدًا", "🎨  Semi-cartoon": "🎨  شبه كرتوني", "🖍  Cartoon": "🖍  كرتوني",
    "Videos: every frame is restyled, so this takes a few minutes.": "الفيديو: يتم تعديل كل لقطة، لذلك يستغرق بضع دقائق.",
    "Lower the strength to mix in more of the original.": "خفّف القوة لدمج جزء أكبر من الأصل.",
    "Makes it look like a photo from a high-end camera: clean, clear detail, natural depth and colour - without the fake \"HDR\" look.":
        "يجعلها كصورة من كاميرا احترافية: نقية وتفاصيل واضحة وعمق وألوان طبيعية - بدون مظهر \"HDR\" المبالغ فيه.",
    "A painted, animated-film look: smooth surfaces, soft shading, livelier colours and thin outlines. Faces and details stay recognisable.":
        "مظهر مرسوم كأفلام الرسوم المتحركة: أسطح ناعمة وظلال خفيفة وألوان أكثر حيوية وخطوط رفيعة، مع بقاء الوجوه والتفاصيل واضحة.",
    "A real cartoon: bold flat colours and clean black outlines.": "كرتون حقيقي: ألوان قوية مسطّحة وخطوط سوداء واضحة.",
    "Turn:": "تدوير:", "Turned upright automatically": "تم تعديل الاتجاه تلقائيًا",
    "Upright pictures": "اتجاه الصور",
    "Turn sideways / upside-down pictures automatically": "تعديل الصور المقلوبة أو الجانبية تلقائيًا",
    "Straighten all my pictures now": "تعديل اتجاه كل صوري الآن",
    "Pictures turned upright:": "عدد الصور التي تم تعديلها:",
    "Answers are written by AI and can be wrong. Use 🚩 Report for anything inappropriate.":
        "الإجابات يكتبها الذكاء الاصطناعي وقد تكون خاطئة. استخدم 🚩 للإبلاغ عن أي محتوى غير لائق.",
    "Show all “How to use” guides again": "إظهار كل أدلة «طريقة الاستخدام» مجددًا",
}


def T(text, **kw):
    """Translate a piece of the interface into the chosen language."""
    out = AR.get(text, text) if LANG == "ar" else text
    return out.format(**kw) if kw else out


# ============================================================================
# 7. AUTOMATIC MODE (runs silently in the background)
# ============================================================================
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


STARTUP_TASK_ID = "WallShellAutomatic"          # same id as in AppxManifest.xml


def _startup_task(enable):
    """Store version: turn the package's startup task on/off (Settings > Apps > Startup)."""
    try:
        import asyncio
        from winrt.windows.applicationmodel import StartupTask, StartupTaskState

        async def go():
            task = await StartupTask.get_async(STARTUP_TASK_ID)
            if enable:
                if task.state == StartupTaskState.DISABLED:
                    await task.request_enable_async()
                return task.state
            task.disable()
            return task.state
        state = asyncio.run(go())
        log(f"Startup task state: {state}")
        return True
    except Exception as e:                          # noqa: BLE001
        log(f"Startup task not changed ({e}); the background part still follows the on/off switch.")
        return False


def background_command():
    if FROZEN:
        auto = os.path.join(BASE, "WallShellAuto.exe")
        return f'"{auto}"' if os.path.exists(auto) else f'"{sys.executable}" --background'
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(pyw):
        exe = pyw
    return f'"{exe}" "{os.path.abspath(__file__)}" --background'


def set_start_with_windows(on):
    if not IS_WINDOWS:
        return
    if IS_PACKAGED:
        # Store apps can't use the Run key; the package has a startup task instead.
        # Even if Windows keeps it enabled, the background part quits when Automatic is off.
        _startup_task(on)
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        for old_name in OLD_NAMES:          # remove entries from older versions
            try:
                winreg.DeleteValue(k, old_name)
            except FileNotFoundError:
                pass
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, background_command())
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except FileNotFoundError:
                pass


def launch_background_now():
    if IS_WINDOWS:
        subprocess.Popen(background_command(), creationflags=NO_WINDOW)


def background_loop():
    if IS_WINDOWS:                          # only one copy at a time
        kernel32.CreateMutexW(None, False, "WallpaperCalendarBackground")
        if kernel32.GetLastError() == 183:
            return
    screen_pixels()                         # become DPI-aware for correct sizes
    log("Automatic mode started.")
    last = None
    while True:
        activate_from_disk()                # follow log in / log out / account switches
        cfg = load_config()                 # re-read each time: your edits apply at once
        if not cfg.get("auto"):
            log("Automatic mode switched off - stopping.")
            return
        _, path = resolve(cfg, dt.datetime.now())
        engine_builtin = cfg.get("video_engine", "auto") in ("auto", "builtin")
        restart_player = (path == last and is_video(path) and engine_builtin
                          and find_tool("ffmpeg") and not player_running())
        if path and (path != last or restart_player):
            apply_wallpaper(cfg, path)
            last = path
        time.sleep(30)


# ============================================================================
# 8. THE APP WINDOW
# ============================================================================
def run_gui():
    try:
        import customtkinter as ctk
        from PIL import Image, ImageDraw, ImageOps
    except ImportError:
        print("\nMissing library. Run this command, then start the app again:\n")
        print("    pip install customtkinter pillow hijridate yt-dlp numpy opencv-python\n")
        input("Press Enter to close...")
        return
    from tkinter import filedialog, messagebox

    ctk.set_appearance_mode(app_settings().get("theme", "dark"))
    ctk.set_default_color_theme("blue")
    ACCENT, GREEN, AMBER = "#3B82F6", "#22C55E", "#F59E0B"
    CARD = ("#F3F4F6", "#1F2430")
    CARD_HOVER = ("#E5E7EB", "#262C3A")
    SUB = ("#6B7280", "#9CA3AF")
    BG = ("#FFFFFF", "#151922")
    SIDEBAR = ("#F9FAFB", "#10131A")
    ALL_TYPES = " ".join("*" + e for e in IMAGE_TYPES + VIDEO_TYPES)
    thumb_cache = {}

    def preview_image(path):
        """PIL picture to show for a file (a frame for videos), or None."""
        if not path or not os.path.exists(path):
            return None
        try:
            src = video_frame(path) if is_video(path) else path
            if src:
                im = Image.open(src)
                im.load()
                return ImageOps.exif_transpose(im).convert("RGB")
        except Exception:                   # noqa: BLE001
            pass
        return None

    def thumbnail(path, size=(160, 90)):
        key = (path, size, os.path.getmtime(path) if path and os.path.exists(path) else 0)
        if key in thumb_cache:
            return thumb_cache[key]
        w2, h2 = size[0] * 2, size[1] * 2
        im = preview_image(path)
        if im is not None:
            img = ImageOps.fit(im, (w2, h2), Image.LANCZOS)
        else:
            img = Image.new("RGB", (w2, h2), "#0B0E14")
        d = ImageDraw.Draw(img)
        if is_video(path):                  # play badge for videos
            cx, cy, r = w2 - 34, h2 - 34, 22
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(0, 0, 0))
            d.polygon([(cx - 8, cy - 12), (cx - 8, cy + 12), (cx + 13, cy)], fill=ACCENT)
        elif im is None:
            d.text((w2 / 2 - 34, h2 / 2 - 6), "No file yet", fill="#6B7280")
        result = ctk.CTkImage(light_image=img, dark_image=img, size=size)
        thumb_cache[key] = result
        return result

    def file_info(path):
        if not path or not os.path.exists(path):
            return ""
        if is_video(path):
            v = probe_video(path)
            return f"🎬 Video · {v['w']}×{v['h']} · {v['duration']:.0f}s" if v else "🎬 Video"
        try:
            with Image.open(path) as im:
                return f"🖼  Picture · {im.width}×{im.height}"
        except Exception:                   # noqa: BLE001
            return "🖼  Picture"

    def days_text(n):
        if n is None:
            return "", SUB
        if n == 0:
            return T("● Active today"), GREEN
        if n == 1:
            return T("Tomorrow"), ACCENT
        return T("In {n} days", n=n), SUB

    # ======================================================= add / edit dialog
    class RuleDialog(ctk.CTkToplevel):
        """Add or edit a wallpaper. With is_default=True it edits the
        'every other day' wallpaper (no date/time section)."""

        def __init__(self, master, rule, on_save, is_default=False, initial_file=None):
            super().__init__(master)
            today = dt.date.today()
            self.is_default = is_default
            self.rule = dict(rule) if rule else {
                "id": uuid.uuid4().hex[:8], "name": "", "file": None,
                "kind": "day", "start": f"{today:%m-%d}", "end": f"{today:%m-%d}",
                "weekday": 4, "enabled": True,
                "time_on": False, "time_start": "20:00", "time_end": "06:00"}
            self.file_src = media_path(self.rule.get("file"))   # current source file
            self.file_is_new = False
            self.src_small, self.src_size = None, (0, 0)
            self.on_save = on_save
            sw, sh = screen_pixels()
            self.ratio = sw / sh
            title = ("Every other day" if is_default else
                     "Edit wallpaper" if rule else "Add wallpaper")
            self.title(title)
            set_icon(self)
            self.geometry("620x820")
            self.minsize(600, 520)
            self.configure(fg_color=BG)
            self.transient(master)
            self.after(150, self._focus)
            self.grid_columnconfigure(0, weight=1)
            self.grid_rowconfigure(1, weight=1)

            ctk.CTkLabel(self, text=title, font=ctk.CTkFont(size=22, weight="bold"),
                         anchor="w").grid(row=0, padx=28, pady=(20, 8), sticky="ew")
            body = ctk.CTkScrollableFrame(self, fg_color="transparent")
            body.grid(row=1, sticky="nsew", padx=(10, 4))
            body.grid_columnconfigure(0, weight=1)
            pad = {"padx": 14, "sticky": "ew"}

            def heading(row, text):
                ctk.CTkLabel(body, text=text, text_color=SUB, anchor="w",
                             font=ctk.CTkFont(size=12, weight="bold")
                             ).grid(row=row, pady=(16, 4), **pad)

            r = 0
            if not is_default:
                heading(r, "NAME"); r += 1
                self.name = ctk.CTkEntry(body, height=36, placeholder_text="e.g. UAE National Day")
                self.name.insert(0, self.rule.get("name", ""))
                self.name.grid(row=r, **pad); r += 1

            # ---- file
            heading(r, "PICTURE OR VIDEO  ·  any file, or a link"); r += 1
            fbox = ctk.CTkFrame(body, fg_color=CARD, corner_radius=12)
            fbox.grid(row=r, **pad); r += 1
            fbox.grid_columnconfigure(1, weight=1)
            self.preview = ctk.CTkLabel(fbox, text="", width=192, height=108)
            self.preview.grid(row=0, column=0, rowspan=2, padx=10, pady=10)
            self.fname = ctk.CTkLabel(fbox, text="", anchor="w", wraplength=290, justify="left")
            self.fname.grid(row=0, column=1, sticky="sw", padx=(0, 10), pady=(14, 0))
            brow = ctk.CTkFrame(fbox, fg_color="transparent")
            brow.grid(row=1, column=1, sticky="nw", pady=(6, 10))
            ctk.CTkButton(brow, text="📁  Choose file…", width=130, command=self.pick_file
                          ).pack(side="left")
            ctk.CTkButton(brow, text="🔗  From link…", width=120, command=self.from_link,
                          fg_color="transparent", border_width=1,
                          text_color=("gray20", "gray85")).pack(side="left", padx=8)
            # turn the picture if it's sideways or upside down
            self.rot_row = ctk.CTkFrame(fbox, fg_color="transparent")
            self.rot_row.grid(row=2, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 10))
            ctk.CTkLabel(self.rot_row, text=T("Turn:"), text_color=SUB).pack(side="left", padx=(0, 6))
            for txt, deg, tip in (("⟲", 90, "Turn left"), ("⟳", 270, "Turn right"), ("↕  180°", 180, "Upside down")):
                ctk.CTkButton(self.rot_row, text=txt, width=56 if deg != 180 else 80, height=28,
                              fg_color="transparent", border_width=1, text_color=("gray20", "gray85"),
                              command=lambda d=deg: self.turn(d)).pack(side="left", padx=3)
            self.rot_note = ctk.CTkLabel(self.rot_row, text="", text_color=SUB)
            self.rot_note.pack(side="left", padx=8)
            self.orig_src, self.extra_turn = None, 0

            # ---- quality boost
            self.qbox = ctk.CTkFrame(body, fg_color=CARD, corner_radius=12)
            self.qbox.grid(row=r, pady=(10, 0), **pad); r += 1
            self.qbox.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(self.qbox, text="✨  Quality boost", anchor="w",
                         font=ctk.CTkFont(size=15, weight="bold")
                         ).grid(row=0, column=0, columnspan=2, sticky="ew", padx=14, pady=(12, 8))

            def qrow(row, label, widget):
                ctk.CTkLabel(self.qbox, text=label, width=70, anchor="w"
                             ).grid(row=row, column=0, padx=(14, 6), pady=4, sticky="w")
                widget.grid(row=row, column=1, sticky="w", padx=(0, 14), pady=4)

            self.size = ctk.StringVar(value="Original")
            qrow(1, "Size", ctk.CTkSegmentedButton(self.qbox, values=list(SIZES), variable=self.size,
                                                    command=lambda _: self._update_preview()))
            self.shape = ctk.StringVar(value="Keep shape")
            qrow(2, "Shape", ctk.CTkSegmentedButton(self.qbox, values=list(SHAPES), variable=self.shape,
                                                     command=lambda _: self._update_preview()))
            self.focus = ctk.StringVar(value="Center")
            self.focus_menu = ctk.CTkOptionMenu(self.qbox, values=list(FOCUS), variable=self.focus,
                                                width=140, command=lambda _: self._update_preview())
            qrow(3, "Keep", self.focus_menu)
            methods = ["Standard"]
            if find_ai_upscaler():
                methods += list(AI_PICTURE_MODELS)
            self.method = ctk.StringVar(value=methods[1] if len(methods) > 1 else "Standard")
            qrow(4, "Method", ctk.CTkOptionMenu(self.qbox, values=methods, variable=self.method,
                                                width=200, command=lambda _: self._update_preview()))
            self.qinfo = ctk.CTkLabel(self.qbox, text="", text_color=SUB, anchor="w",
                                      justify="left", wraplength=520)
            self.qinfo.grid(row=5, column=0, columnspan=2, sticky="ew", padx=14, pady=(6, 12))

            if not is_default:
                # ---- date
                heading(r, "WHICH DAYS?"); r += 1
                labels = {"day": "One day", "range": "Date range", "hijri": "Islamic",
                          "weekday": "Weekday", "daily": "Every day"}
                self.kind_labels = labels
                self.kind = ctk.StringVar(value=labels.get(self.rule["kind"], "One day"))
                ctk.CTkSegmentedButton(body, values=list(labels.values()), variable=self.kind,
                                       command=lambda _: self._build_when(), height=34
                                       ).grid(row=r, **pad); r += 1
                self.when = ctk.CTkFrame(body, fg_color="transparent")
                self.when.grid(row=r, pady=(8, 0), **pad); r += 1
                self._build_when()

                # ---- time
                heading(r, "WHAT TIME?"); r += 1
                tbox = ctk.CTkFrame(body, fg_color=CARD, corner_radius=12)
                tbox.grid(row=r, pady=(0, 10), **pad); r += 1
                self.time_on = ctk.BooleanVar(value=self.rule.get("time_on", False))
                ctk.CTkSwitch(tbox, text="Only at certain times of the day", variable=self.time_on,
                              command=self._toggle_time).pack(fill="x", padx=14, pady=(12, 4))
                self.trow = ctk.CTkFrame(tbox, fg_color="transparent")
                self.trow.pack(fill="x", padx=14)
                self.get_t1 = self._time_picker(self.trow, "From", self.rule.get("time_start", "20:00"))
                self.get_t2 = self._time_picker(self.trow, "To", self.rule.get("time_end", "06:00"))
                ctk.CTkLabel(tbox, text="Off = all day.  Example: 20:00 → 06:00 for a night wallpaper.",
                             text_color=SUB, anchor="w", justify="left", wraplength=520
                             ).pack(fill="x", padx=14, pady=(6, 12))
                self._toggle_time()

            # ---- bottom bar (always visible)
            bar = ctk.CTkFrame(self, fg_color="transparent")
            bar.grid(row=2, sticky="ew", padx=28, pady=(8, 18))
            bar.grid_columnconfigure(0, weight=1)
            self.status = ctk.CTkLabel(bar, text="", text_color=ACCENT, anchor="w")
            self.status.grid(row=0, column=0, columnspan=3, sticky="ew")
            self.bar = ctk.CTkProgressBar(bar, height=8)
            self.bar.set(0)
            self.cancel_btn = ctk.CTkButton(bar, text="Cancel", height=38, width=110,
                                            fg_color="transparent", border_width=1,
                                            text_color=("gray20", "gray80"), command=self.destroy)
            self.cancel_btn.grid(row=2, column=1, padx=10, pady=(8, 0))
            self.save_btn = ctk.CTkButton(bar, text="Save", height=38, width=110, command=self.save)
            self.save_btn.grid(row=2, column=2, pady=(8, 0))

            self._load_source(self.file_src, new=False)
            if initial_file:
                self._after_new_file(initial_file)
            if not is_default:
                add_help_button(self, "add")

        # ---------------------------------------------------------- helpers
        def _focus(self):
            self.lift(); self.focus_force()
            try:
                self.grab_set()
            except Exception:               # noqa: BLE001
                pass

        def _busy(self, on, text=""):
            self.status.configure(text=text)
            if on:
                self.bar.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(6, 0))
                self.save_btn.configure(state="disabled")
            else:
                self.bar.grid_remove()
                self.save_btn.configure(state="normal")

        def _progress(self, fraction, text):
            """Called from worker threads -> hand over to the window thread."""
            def ui():
                if not self.winfo_exists():
                    return
                self.status.configure(text="⏳ " + text)
                if fraction is None:
                    self.bar.configure(mode="indeterminate"); self.bar.start()
                else:
                    self.bar.stop(); self.bar.configure(mode="determinate"); self.bar.set(fraction)
            self.after(0, ui)

        def _load_source(self, path, new, straighten=True):
            note = ""
            if straighten:                      # a newly chosen file: remember the original
                self.orig_src, self.extra_turn = path, 0
                if (path and new and not is_video(path) and os.path.exists(path)
                        and load_config().get("auto_straighten", True)):
                    try:
                        path, note = straighten_picture(path)
                    except Exception as e:      # noqa: BLE001
                        log(f"Straighten failed: {e}")
            self.file_src, self.file_is_new = path, new
            if path and not is_video(path):
                self.rot_row.grid()
                self.rot_note.configure(text=("✓ " + T("Turned upright automatically")) if note.startswith("turned") else "")
            else:
                self.rot_row.grid_remove()
            self.src_small = preview_image(path)
            if self.src_small is not None:
                if is_video(path):
                    v = probe_video(path)
                    self.src_size = (v["w"], v["h"]) if v else self.src_small.size
                else:
                    with Image.open(path) as im:
                        self.src_size = im.size
                self.src_small.thumbnail((900, 900))
            if path:
                shown = self.orig_src if self.orig_src and not is_video(path) else path
                self.fname.configure(text=f"{os.path.basename(shown)}\n{file_info(path)}")
            else:
                self.fname.configure(text="No file chosen yet")
            if path and (self.src_small is not None or is_video(path)):
                self.qbox.grid()
            else:
                self.qbox.grid_remove()
            self._update_preview()

        def turn(self, degrees):
            """Rotate the chosen picture (works on a copy, never on your original)."""
            base = self.orig_src or self.file_src
            if not base or is_video(base):
                return
            self.extra_turn = (self.extra_turn + degrees) % 360
            try:
                auto = load_config().get("auto_straighten", True)
                path, _ = straighten_picture(base, extra_turn=self.extra_turn, auto=auto)
            except Exception as e:              # noqa: BLE001
                messagebox.showerror(APP_NAME, f"Couldn't turn the picture:\n\n{e}", parent=self)
                return
            self._load_source(path, new=True, straighten=False)
            self.rot_note.configure(text="")

        def pick_file(self):
            path = filedialog.askopenfilename(parent=self, title="Choose a picture or video",
                filetypes=[("Pictures and videos", ALL_TYPES),
                           ("Pictures", " ".join("*" + e for e in IMAGE_TYPES)),
                           ("Videos", " ".join("*" + e for e in VIDEO_TYPES)),
                           ("All files", "*.*")])
            if path:
                self._after_new_file(path)

        def _after_new_file(self, path):
            self._load_source(path, new=True)
            if not self.is_default and not self.name.get().strip():
                self.name.insert(0, os.path.splitext(os.path.basename(path))[0])

        def from_link(self):
            dlg = ctk.CTkInputDialog(title="From link",
                                     text="Paste a link to a picture or video\n"
                                          "(a direct file link, or a page on a video site):")
            url = dlg.get_input()
            if not url or not url.strip():
                return
            self._busy(True, "⏳ Downloading…")
            self._progress(None, "Downloading…")

            def work():
                try:
                    rel = download_from_link(url, self._progress)
                    self.after(0, lambda: (self._busy(False), self._after_new_file(media_path(rel))))
                except Exception as e:      # noqa: BLE001
                    msg = str(e)
                    self.after(0, lambda: (self._busy(False), messagebox.showerror(
                        APP_NAME, f"Couldn't download it:\n\n{msg}", parent=self)))
            threading.Thread(target=work, daemon=True).start()

        def _update_preview(self):
            path = self.file_src
            self.focus_menu.configure(state="normal" if SHAPES[self.shape.get()] == "fill" else "disabled")
            if self.src_small is None:
                self.preview.configure(image=thumbnail(path, (192, 108)))
                if path and is_video(path) and not find_tool("ffmpeg"):
                    self.qinfo.configure(text="Install FFmpeg to preview and boost videos:\n"
                                              "    winget install Gyan.FFmpeg", text_color=AMBER)
                return
            sw, sh = self.src_size
            size, shape = self.size.get(), self.shape.get()
            if not needs_work(size, shape):
                img = self.src_small
                self.qinfo.configure(text="Used exactly as it is. Pick a size (e.g. 4K) or a "
                                          "shape to improve it.", text_color=SUB)
            else:
                W, H, factor = describe_result(size, shape, self.ratio, sw, sh)
                mode = SHAPES[shape]
                small_box = (384, round(384 / self.ratio)) if mode != "keep" else \
                    (round(384 * W / max(W, H)), round(384 * H / max(W, H)))
                img = fit_picture(self.src_small, small_box, mode, self.focus.get(), sharpen=False)
                ai = self.method.get().startswith("AI") and find_ai_upscaler()
                lines = [f"{sw}×{sh}  →  {W}×{H}   (×{factor:.1f})"]
                if factor > 2.5 and not ai:
                    lines.append("⚠ Big enlargement without AI will look soft. Use a bigger "
                                 "original, or add the AI upscaler (see Settings).")
                elif ai and factor > 1.1:
                    lines.append("AI will redraw the details — sharpest result."
                                 + ("  Videos: AI takes a while (≈ seconds per frame)." if is_video(self.file_src) else ""))
                if mode == "fill":
                    lines.append("Fill screen crops the edges so nothing is empty.")
                elif mode == "fit":
                    lines.append("Fit keeps the whole picture and fills the sides with a blurred copy.")
                self.qinfo.configure(text="\n".join(lines),
                                     text_color=AMBER if (factor > 2.5 and not ai) else SUB)
            prev = ImageOps.contain(img, (384, 216))
            if is_video(path):
                prev = prev.copy()
                d = ImageDraw.Draw(prev)
                d.ellipse((prev.width - 52, prev.height - 52, prev.width - 12, prev.height - 12), fill=(0, 0, 0))
                d.polygon([(prev.width - 39, prev.height - 43), (prev.width - 39, prev.height - 21),
                           (prev.width - 20, prev.height - 32)], fill=ACCENT)
            self.preview.configure(image=ctk.CTkImage(prev, prev, size=(prev.width // 2, prev.height // 2)))

        def _time_picker(self, parent, label, value):
            h, m = value.split(":")
            row = ctk.CTkFrame(parent, fg_color="transparent")
            row.pack(side="left", padx=(0, 18), pady=4)
            ctk.CTkLabel(row, text=label, width=40, anchor="w").pack(side="left")
            hv, mv = ctk.StringVar(value=f"{int(h):02d}"), ctk.StringVar(value=f"{int(m):02d}")
            ctk.CTkOptionMenu(row, values=[f"{i:02d}" for i in range(24)], variable=hv, width=70).pack(side="left")
            ctk.CTkLabel(row, text=" : ").pack(side="left")
            mins = sorted({f"{i:02d}" for i in range(0, 60, 5)} | {"59", mv.get()})
            ctk.CTkOptionMenu(row, values=mins, variable=mv, width=70).pack(side="left")
            return lambda: f"{hv.get()}:{mv.get()}"

        def _toggle_time(self):
            for w in self.trow.winfo_children():
                for c in w.winfo_children():
                    try:
                        c.configure(state="normal" if self.time_on.get() else "disabled")
                    except Exception:       # noqa: BLE001
                        pass

        def _date_picker(self, parent, label, value, months, max_day):
            m, d = map(int, value.split("-"))
            m = min(max(m, 1), 12); d = min(max(d, 1), max_day)
            row = ctk.CTkFrame(parent, fg_color="transparent")
            row.pack(fill="x", pady=4)
            ctk.CTkLabel(row, text=label, width=60, anchor="w").pack(side="left")
            dv, mv = ctk.StringVar(value=str(d)), ctk.StringVar(value=months[m - 1])
            ctk.CTkOptionMenu(row, values=[str(i) for i in range(1, max_day + 1)],
                              variable=dv, width=80).pack(side="left", padx=(0, 8))
            ctk.CTkOptionMenu(row, values=months, variable=mv, width=200).pack(side="left")
            return lambda: f"{months.index(mv.get()) + 1:02d}-{int(dv.get()):02d}"

        def _build_when(self):
            for w in self.when.winfo_children():
                w.destroy()
            kind = {v: k for k, v in self.kind_labels.items()}[self.kind.get()]
            self.cur_kind = kind
            self.get_start = self.get_end = None
            rs, re_ = self.rule.get("start", "01-01"), self.rule.get("end", self.rule.get("start", "01-01"))
            if kind == "day":
                self.get_start = self._date_picker(self.when, "Date", rs, MONTHS, 31)
                hint = "Shows on this date every year."
            elif kind == "range":
                self.get_start = self._date_picker(self.when, "From", rs, MONTHS, 31)
                self.get_end = self._date_picker(self.when, "To", re_, MONTHS, 31)
                hint = "Shows every day in this range, every year."
            elif kind == "hijri":
                self.get_start = self._date_picker(self.when, "From", rs, HIJRI_MONTHS, 30)
                self.get_end = self._date_picker(self.when, "To", re_, HIJRI_MONTHS, 30)
                hint = "Follows the Islamic calendar, so it moves by itself each year (Eid al-Fitr = 1–3 Shawwal)."
                if not HAS_HIJRI:
                    hint += "\n⚠ Install it first:  pip install hijridate"
            elif kind == "weekday":
                row = ctk.CTkFrame(self.when, fg_color="transparent"); row.pack(fill="x", pady=4)
                ctk.CTkLabel(row, text="Every", width=60, anchor="w").pack(side="left")
                self.wd = ctk.StringVar(value=WEEKDAYS[self.rule.get("weekday", 4)])
                ctk.CTkOptionMenu(row, values=WEEKDAYS, variable=self.wd, width=200).pack(side="left")
                hint = "Repeats every week. Special dates win over weekdays."
            else:
                hint = "Every single day — great with a time (e.g. a night wallpaper)."
            ctk.CTkLabel(self.when, text=hint, text_color=SUB, anchor="w", justify="left",
                         wraplength=520).pack(fill="x", pady=(6, 0))

        # ---------------------------------------------------------- save
        def save(self):
            r = self.rule
            if not self.is_default:
                name = self.name.get().strip()
                if not name:
                    messagebox.showwarning(APP_NAME, "Please give it a name.", parent=self); return
                r["name"], r["kind"] = name, self.cur_kind
                if self.cur_kind == "weekday":
                    r["weekday"] = WEEKDAYS.index(self.wd.get())
                elif self.cur_kind != "daily":
                    r["start"] = self.get_start()
                    r["end"] = self.get_end() if self.get_end else r["start"]
                r["time_on"] = self.time_on.get()
                r["time_start"], r["time_end"] = self.get_t1(), self.get_t2()
            if not self.file_src:
                messagebox.showwarning(APP_NAME, "Please choose a picture or video.", parent=self); return

            size, shape = self.size.get(), self.shape.get()
            if not needs_work(size, shape):
                if self.file_is_new:
                    r["file"] = import_media(self.file_src)
                self._finish(r)
                return
            src, method, focus = self.file_src, self.method.get(), self.focus.get()
            self._busy(True, "⏳ Working…")

            def work():
                try:
                    fn = enhance_video if is_video(src) else enhance_picture
                    r["file"] = fn(src, size, shape, focus, method, self.ratio, self._progress)
                    self.after(0, lambda: self._finish(r))
                except Exception as e:      # noqa: BLE001
                    msg = str(e)
                    self.after(0, lambda: (self._busy(False), messagebox.showerror(
                        APP_NAME, f"Quality boost failed:\n\n{msg}", parent=self)))
            threading.Thread(target=work, daemon=True).start()

        def _finish(self, r):
            if self.winfo_exists():
                self.on_save(r)
                self.destroy()

    # ============================================================ feature guides
    def show_guide(parent, key, force=False):
        """'Hi 👋 - here's how to use it'. First time automatically, or from ❓."""
        if (not force and guide_seen(key)) or key not in GUIDES:
            return
        emoji, title_en, title_ar, steps = GUIDES[key]
        ar = LANG == "ar"
        u = current_user()
        first = u["name"].split()[0] if u else ""
        win = ctk.CTkToplevel(parent)
        win.title("WallShell")
        win.geometry(f"500x{205 + 40 * len(steps)}")
        win.resizable(False, False)
        win.configure(fg_color=BG)
        win.transient(parent)
        set_icon(win)
        hi = (f"أهلًا {first} 👋" if first else "أهلًا 👋") if ar else (f"Hi {first} 👋" if first else "Hi there 👋")
        ctk.CTkLabel(win, text=hi, font=ctk.CTkFont(size=22, weight="bold"), anchor="w").pack(fill="x", padx=24, pady=(20, 0))
        ctk.CTkLabel(win, text=(f"إليك طريقة استخدام {emoji} {title_ar}:" if ar else
                                f"Here's how to use {emoji} {title_en}:"),
                     text_color=SUB, anchor="w", font=ctk.CTkFont(size=14)).pack(fill="x", padx=24, pady=(2, 10))
        box = ctk.CTkFrame(win, fg_color=CARD, corner_radius=12)
        box.pack(fill="both", expand=True, padx=20)
        for i, (en, a) in enumerate(steps, 1):
            row = ctk.CTkFrame(box, fg_color="transparent")
            row.pack(fill="x", padx=12, pady=(10 if i == 1 else 4, 4))
            ctk.CTkLabel(row, text=str(i), width=26, height=26, corner_radius=13, fg_color=ACCENT,
                         text_color="white", font=ctk.CTkFont(weight="bold")).pack(side="left", anchor="n")
            ctk.CTkLabel(row, text=a if ar else en, anchor="w", justify="left", wraplength=390
                         ).pack(side="left", padx=10, fill="x")
        bar = ctk.CTkFrame(win, fg_color="transparent")
        bar.pack(fill="x", padx=20, pady=14)
        again = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(bar, text="أظهر هذا الدليل مرة أخرى" if ar else "Show this guide again next time",
                        variable=again).pack(side="left")

        def close():
            mark_guide_seen(key, not again.get())
            win.destroy()
        ctk.CTkButton(bar, text="فهمت!" if ar else "Got it!", width=110, height=36, command=close).pack(side="right")
        win.protocol("WM_DELETE_WINDOW", close)
        win.after(120, lambda: (win.lift(), win.focus_force()))

    def add_help_button(win, key, x=-20):
        """A small ❓ in the window's top-right corner that reopens its guide."""
        ctk.CTkButton(win, text="❓ " + ("طريقة الاستخدام" if LANG == "ar" else "How to use"), width=110, height=28,
                      fg_color="transparent", border_width=1, text_color=("gray20", "gray85"),
                      hover_color=CARD_HOVER, command=lambda: show_guide(win, key, force=True)
                      ).place(relx=1.0, x=x, y=20, anchor="ne")
        win.after(450, lambda: win.winfo_exists() and show_guide(win, key))

    # ============================================================ AI assistant
    def set_icon(win):
        ico = ensure_icon()
        if ico and IS_WINDOWS:
            win.after(300, lambda: win.iconbitmap(ico))   # after CustomTkinter sets its own

    def ask_ai_consent(parent, provider_label, text=None):
        """Store policy 10.5.2: ask before any data goes to an AI service."""
        win = ctk.CTkToplevel(parent)
        win.title("Allow AI connection?")
        win.geometry("560x470")
        win.resizable(False, False)
        win.configure(fg_color=BG)
        win.transient(parent)
        set_icon(win)
        res = {"ok": False}
        ctk.CTkLabel(win, text="🛡  Allow WallShell to use " + provider_label + "?",
                     font=ctk.CTkFont(size=18, weight="bold"), anchor="w", wraplength=510,
                     justify="left").pack(fill="x", padx=24, pady=(20, 8))
        box = ctk.CTkTextbox(win, height=240, wrap="word")
        box.insert("1.0", text or (AI_DATA_SENT + "\n\n" + "يُرسل WallShell ما تكتبه وقائمة خلفياتك وأسماء ملفاتك "
                   "إلى خدمة الذكاء الاصطناعي التي اخترتها، ولا يُرسل صورك أو فيديوهاتك نفسها. "
                   "يمكنك الفصل في أي وقت."))
        box.configure(state="disabled")
        box.pack(fill="both", expand=True, padx=24)
        bar = ctk.CTkFrame(win, fg_color="transparent")
        bar.pack(fill="x", padx=24, pady=16)

        def done(ok):
            res["ok"] = ok
            win.destroy()
        ctk.CTkButton(bar, text="Allow", width=120, height=36, command=lambda: done(True)).pack(side="right")
        ctk.CTkButton(bar, text="Don't allow", width=120, height=36, fg_color="transparent", border_width=1,
                      text_color=("gray20", "gray85"), command=lambda: done(False)).pack(side="right", padx=10)
        win.protocol("WM_DELETE_WINDOW", lambda: done(False))
        win.after(150, lambda: (win.lift(), win.focus_force(), win.grab_set()))
        win.wait_window()
        return res["ok"]

    class TermsDialog(ctk.CTkToplevel):
        """First launch: the user must accept the Terms of Use and Privacy Policy."""

        def __init__(self, app):
            super().__init__(app)
            self.app = app
            self.accepted = False
            self.title("Welcome to WallShell")
            self.geometry("720x720")
            self.minsize(600, 520)
            self.configure(fg_color=BG)
            self.transient(app)
            set_icon(self)
            self.protocol("WM_DELETE_WINDOW", self.decline)
            ctk.CTkLabel(self, text="🐚  Welcome to WallShell", font=ctk.CTkFont(size=24, weight="bold"),
                         anchor="w").pack(fill="x", padx=26, pady=(20, 0))
            ctk.CTkLabel(self, text="Please read and accept the Terms of Use and Privacy Policy to continue.\n"
                                    "يرجى قراءة شروط الاستخدام وسياسة الخصوصية والموافقة عليها للمتابعة.",
                         text_color=SUB, anchor="w", justify="left").pack(fill="x", padx=26, pady=(4, 10))
            tabs = ctk.CTkTabview(self, fg_color=CARD)
            tabs.pack(fill="both", expand=True, padx=20)
            for name, text, align in (("English", LEGAL_EN, "left"), ("العربية", LEGAL_AR, "right")):
                t = tabs.add(name)
                box = ctk.CTkTextbox(t, wrap="word", font=ctk.CTkFont(size=13))
                box.insert("1.0", text)
                box.tag_config("align", justify=align)
                box.tag_add("align", "1.0", "end")
                box.configure(state="disabled")
                box.pack(fill="both", expand=True)
            if LANG == "ar":
                tabs.set("العربية")
            self.agree = ctk.BooleanVar(value=False)
            ctk.CTkCheckBox(self, text="I have read and agree to the Terms of Use and Privacy Policy\n"
                                       "قرأت شروط الاستخدام وسياسة الخصوصية وأوافق عليها",
                            variable=self.agree, command=self._toggle).pack(anchor="w", padx=26, pady=(12, 4))
            bar = ctk.CTkFrame(self, fg_color="transparent")
            bar.pack(fill="x", padx=26, pady=(6, 18))
            self.ok_btn = ctk.CTkButton(bar, text="Agree & continue  ·  موافق", height=38, width=220,
                                        state="disabled", command=self.accept)
            self.ok_btn.pack(side="right")
            ctk.CTkButton(bar, text="Decline  ·  رفض", height=38, width=140, fg_color="transparent",
                          border_width=1, text_color=("gray20", "gray85"), command=self.decline).pack(side="right", padx=10)
            self.after(150, lambda: (self.lift(), self.focus_force(), self.grab_set()))

        def _toggle(self):
            self.ok_btn.configure(state="normal" if self.agree.get() else "disabled")

        def accept(self):
            self.accepted = True
            self.app.cfg["terms_accepted"] = TERMS_VERSION
            self.app.cfg["terms_accepted_at"] = dt.datetime.now().isoformat(timespec="seconds")
            save_config(self.app.cfg)
            write_legal_files()
            self.destroy()

        def decline(self):
            self.accepted = False
            self.destroy()

    class AISettingsDialog(ctk.CTkToplevel):
        def __init__(self, master, on_saved=None):
            super().__init__(master)
            self.on_saved = on_saved
            self.title("Connect an AI")
            self.geometry("600x680")
            self.resizable(False, False)
            self.configure(fg_color=BG)
            self.transient(master)
            self.after(150, lambda: (self.lift(), self.focus_force()))
            set_icon(self)
            s = load_ai_settings()
            self.saved_key = s.get("key", "")
            self.new_key = ""                     # key received from an OpenRouter sign-in
            self.keys = list(AI_PROVIDERS)
            pad = {"padx": 24, "sticky": "ew"}
            self.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(self, text="🔌  Connect an AI", font=ctk.CTkFont(size=22, weight="bold"),
                         anchor="w").grid(row=0, pady=(20, 4), **pad)
            ctk.CTkLabel(self, text="Optional. WallShell works fully without AI. Choose a service that lets you "
                                    "sign in (no key), or paste a key.", text_color=SUB, anchor="w",
                         justify="left", wraplength=540).grid(row=1, **pad)
            ctk.CTkLabel(self, text="AI service", anchor="w").grid(row=2, pady=(16, 2), **pad)
            self.prov = ctk.StringVar(value=AI_PROVIDERS.get(s["provider"], AI_PROVIDERS["openai"])["label"])
            ctk.CTkOptionMenu(self, values=[p["label"] for p in AI_PROVIDERS.values()], variable=self.prov,
                              command=self._changed).grid(row=3, **pad)
            self.help = ctk.CTkLabel(self, text="", text_color=SUB, anchor="w", justify="left", wraplength=540)
            self.help.grid(row=4, pady=(6, 0), **pad)

            # sign-in area (login services)
            self.login_box = ctk.CTkFrame(self, fg_color=CARD, corner_radius=12)
            self.login_box.grid(row=5, pady=(14, 0), **pad)
            self.login_btn = ctk.CTkButton(self.login_box, text="", height=40,
                                           font=ctk.CTkFont(size=14, weight="bold"), command=self.sign_in)
            self.login_btn.pack(fill="x", padx=14, pady=(14, 6))
            self.login_state = ctk.CTkLabel(self.login_box, text="", anchor="w", justify="left", wraplength=500)
            self.login_state.pack(fill="x", padx=14, pady=(0, 12))

            # key area (key services)
            self.key_box = ctk.CTkFrame(self, fg_color="transparent")
            self.key_box.grid(row=6, pady=(14, 0), **pad)
            ctk.CTkLabel(self.key_box, text="API key", anchor="w").pack(fill="x")
            self.key = ctk.CTkEntry(self.key_box, show="•", height=34,
                                    placeholder_text="(saved — leave empty to keep)" if self.saved_key else "paste your key here")
            self.key.pack(fill="x", pady=(2, 0))

            ctk.CTkLabel(self, text="Model", anchor="w").grid(row=7, pady=(14, 2), **pad)
            self.model = ctk.CTkComboBox(self, values=[s.get("model", "")], height=34)
            self.model.set(s.get("model", ""))
            self.model.grid(row=8, **pad)
            ctk.CTkLabel(self, text="Server address (only change for Ollama/other services)", anchor="w",
                         text_color=SUB).grid(row=9, pady=(14, 2), **pad)
            self.url = ctk.CTkEntry(self, height=34)
            self.url.insert(0, s.get("url", ""))
            self.url.grid(row=10, **pad)
            self.status = ctk.CTkLabel(self, text="🔒 Sign-ins and keys are stored encrypted with your Windows account.",
                                       text_color=SUB, anchor="w", wraplength=540, justify="left")
            self.status.grid(row=11, pady=(14, 0), **pad)
            bar = ctk.CTkFrame(self, fg_color="transparent")
            bar.grid(row=12, pady=(16, 20), **pad)
            ctk.CTkButton(bar, text="Save", width=110, height=36, command=self.save).pack(side="right")
            ctk.CTkButton(bar, text="Test", width=90, height=36, fg_color="transparent", border_width=1,
                          text_color=("gray20", "gray85"), command=self.test).pack(side="right", padx=10)
            ctk.CTkButton(bar, text="Disconnect AI", width=120, height=36, fg_color="transparent",
                          border_width=1, text_color=("#B91C1C", "#F87171"),
                          command=self.disconnect).pack(side="left")
            self._changed(self.prov.get(), initial=True)
            add_help_button(self, "connect_ai")

        def _pkey(self):
            return self.keys[[p["label"] for p in AI_PROVIDERS.values()].index(self.prov.get())]

        def _changed(self, _label, initial=False):
            p = AI_PROVIDERS[self._pkey()]
            self.help.configure(text=p["help"])
            if p.get("login"):
                self.key_box.grid_remove()
                self.login_box.grid()
                self.login_btn.configure(text="🔐  Sign in with " + ("ChatGPT" if p["login"] == "chatgpt" else "OpenRouter"))
                self._show_login_state()
            else:
                self.login_box.grid_remove()
                self.key_box.grid()
                self.key.configure(state="normal" if p["key"] else "disabled")
            if not initial:
                self.model.set(p["model"])
                self.model.configure(values=[p["model"]] if p["model"] else [])
                self.url.delete(0, "end"); self.url.insert(0, p["url"])

        def _show_login_state(self):
            p = AI_PROVIDERS[self._pkey()]
            if p.get("login") == "chatgpt":
                rec = load_chatgpt_record()
                if rec.get("access_token"):
                    self.login_state.configure(text=f"✅ Signed in as {rec.get('email') or 'your ChatGPT account'}",
                                               text_color=GREEN)
                    return
            elif self.new_key or (self.saved_key and load_ai_settings()["provider"] == self._pkey()):
                self.login_state.configure(text="✅ Signed in to OpenRouter", text_color=GREEN)
                return
            self.login_state.configure(text="Not signed in. A browser window opens - sign in there, then come back.",
                                       text_color=SUB)

        def sign_in(self):
            p = AI_PROVIDERS[self._pkey()]
            if not ask_ai_consent(self, p["label"]):
                return
            set_ai_consent(self._pkey(), True)
            self.login_btn.configure(state="disabled")
            self.login_state.configure(text="⏳ Waiting for you to sign in in your browser…", text_color=ACCENT)

            def work():
                try:
                    if p["login"] == "chatgpt":
                        email = signin_chatgpt()
                        try:
                            models = chatgpt_models()
                        except Exception:   # noqa: BLE001
                            models = []
                        def ui():
                            if models:
                                self.model.configure(values=models)
                                if self.model.get() not in models:
                                    self.model.set(models[0])
                            self.login_state.configure(text=f"✅ Signed in as {email}", text_color=GREEN)
                        self.after(0, ui)
                    else:
                        self.new_key = signin_openrouter()
                        self.after(0, lambda: self.login_state.configure(text="✅ Signed in to OpenRouter",
                                                                         text_color=GREEN))
                except Exception as e:      # noqa: BLE001
                    msg = str(e)
                    self.after(0, lambda: self.login_state.configure(text=f"⚠ {msg}", text_color=AMBER))
                finally:
                    self.after(0, lambda: self.login_btn.configure(state="normal"))
            threading.Thread(target=work, daemon=True).start()

        def _settings(self):
            k = self._pkey()
            key = self.new_key or self.key.get().strip() or (self.saved_key if load_ai_settings()["provider"] == k
                                                                or not AI_PROVIDERS[k].get("login") else "")
            return {"provider": k, "model": self.model.get().strip(), "url": self.url.get().strip(), "key": key}

        def test(self):
            s = self._settings()
            self.status.configure(text="⏳ Testing…", text_color=ACCENT)

            def work():
                try:
                    out = ai_chat('Answer only with JSON: {"reply": "<a 5-word greeting>", "actions": []}',
                                  [{"role": "user", "content": "Hello!"}], s)
                    msg = parse_ai_json(out).get("reply") or out
                    self.after(0, lambda: self.status.configure(text=f"✅ Connected! The AI says: {msg[:120]}",
                                                                text_color=GREEN))
                except Exception as e:      # noqa: BLE001
                    err = str(e)
                    self.after(0, lambda: self.status.configure(text=f"⚠ {err}", text_color=AMBER))
            threading.Thread(target=work, daemon=True).start()

        def save(self):
            s = self._settings()
            p = AI_PROVIDERS[s["provider"]]
            if p.get("login") == "chatgpt" and not load_chatgpt_record().get("access_token"):
                messagebox.showwarning(APP_NAME, "Please sign in with ChatGPT first.", parent=self); return
            if p.get("login") == "openrouter" and not s["key"]:
                messagebox.showwarning(APP_NAME, "Please sign in with OpenRouter first.", parent=self); return
            if not p.get("login") and p["key"] and not s["key"]:
                messagebox.showwarning(APP_NAME, "Please paste your API key.", parent=self); return
            if not ai_consent_given(s["provider"]):
                if not ask_ai_consent(self, p["label"]):
                    return
                set_ai_consent(s["provider"], True)
            save_ai_settings(s["provider"], s["model"], s["url"], s["key"])
            if self.on_saved:
                self.on_saved()
            self.destroy()

        def disconnect(self):
            if messagebox.askyesno(APP_NAME, "Disconnect AI?\n\nThis removes saved sign-ins, keys and your "
                                   "permission. The Assistant stops until you connect again.", parent=self):
                disconnect_ai()
                self.saved_key = self.new_key = ""
                self._changed(self.prov.get(), initial=True)
                if self.on_saved:
                    self.on_saved()
                self.status.configure(text="Disconnected. Nothing is shared with any AI service now.",
                                      text_color=SUB)

    class AssistantDialog(ctk.CTkToplevel):
        SUGGESTIONS = ["Show the UAE flag on National Day", "Make my picture live with snow",
                       "Make my wallpaper 4K", "A dark wallpaper every night after 9 PM"]

        def __init__(self, app):
            super().__init__(app)
            self.app = app
            self.title("AI Assistant")
            self.geometry("680x800")
            self.minsize(560, 560)
            self.configure(fg_color=BG)
            self.after(150, lambda: (self.lift(), self.focus_force()))
            set_icon(self)
            sw, sh = screen_pixels()
            self.ratio = sw / sh
            self.grid_columnconfigure(0, weight=1)
            self.grid_rowconfigure(1, weight=1)

            head = ctk.CTkFrame(self, fg_color="transparent")
            head.grid(row=0, sticky="ew", padx=22, pady=(18, 8))
            head.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(head, text="🤖  AI Assistant", font=ctk.CTkFont(size=22, weight="bold"),
                         anchor="w").grid(row=0, column=0, sticky="w")
            self.conn = ctk.CTkLabel(head, text="", text_color=SUB, anchor="w")
            self.conn.grid(row=1, column=0, sticky="w")
            ctk.CTkLabel(head, text=T("Answers are written by AI and can be wrong. Use 🚩 Report for "
                                      "anything inappropriate."),
                         text_color=SUB, font=ctk.CTkFont(size=11), anchor="w").grid(row=2, column=0, sticky="w")
            ctk.CTkButton(head, text="⚙  Connect AI", width=130, fg_color="transparent", border_width=1,
                          text_color=("gray20", "gray85"),
                          command=lambda: AISettingsDialog(self, self._show_conn)).grid(row=0, column=1, rowspan=3)

            self.chat = ctk.CTkScrollableFrame(self, fg_color=SIDEBAR, corner_radius=14)
            self.chat.grid(row=1, sticky="nsew", padx=18)
            self.chat.grid_columnconfigure(0, weight=1)
            self.rows = 0

            chips = ctk.CTkFrame(self, fg_color="transparent")
            chips.grid(row=2, sticky="ew", padx=18, pady=(8, 0))
            for i, s in enumerate(self.SUGGESTIONS):
                ctk.CTkButton(chips, text=s, height=26, fg_color=CARD, hover_color=CARD_HOVER,
                              text_color=("gray20", "gray85"), font=ctk.CTkFont(size=12),
                              command=lambda s=s: self.send(s)).grid(row=i // 2, column=i % 2, padx=3, pady=3, sticky="ew")
            chips.grid_columnconfigure((0, 1), weight=1)

            inp = ctk.CTkFrame(self, fg_color="transparent")
            inp.grid(row=3, sticky="ew", padx=18, pady=(8, 18))
            inp.grid_columnconfigure(0, weight=1)
            self.entry = ctk.CTkEntry(inp, height=42, placeholder_text="Tell me what you want… (English or عربي)")
            self.entry.grid(row=0, column=0, sticky="ew")
            self.entry.bind("<Return>", lambda e: self.send())
            self.send_btn = ctk.CTkButton(inp, text="Send ➤", width=96, height=42, command=self.send)
            self.send_btn.grid(row=0, column=1, padx=(8, 0))

            for m in self.app.ai_history:
                if m["role"] == "user":
                    self.bubble(m["content"], "user")
                else:
                    reply = parse_ai_json(m["content"]).get("reply", "")
                    lbl = self.bubble(reply, "ai")
                    if lbl is not None:
                        self.add_report(lbl.master, reply)
            if not self.app.ai_history:
                pass
            add_help_button(self, "assistant", x=-172)
            if not self.app.ai_history:
                self.bubble("Hi! 👋 Tell me what you'd like — for example “use the castle picture every Friday” "
                            "or “make a live wallpaper with rain from my picture”. I'll set it up in the app.", "ai")
            self._show_conn()

        def _show_conn(self):
            s = load_ai_settings()
            if ai_ready(s):
                self.conn.configure(text=f"Connected: {AI_PROVIDERS[s['provider']]['label']} · {s['model']}",
                                    text_color=GREEN)
            else:
                self.conn.configure(text="Not connected yet — click “Connect AI”.", text_color=AMBER)

        def add_report(self, frame, text):
            """Store policy 11.16: let people report inappropriate AI content."""
            ctk.CTkButton(frame, text="🚩 Report", width=70, height=20, fg_color="transparent",
                          hover_color=CARD_HOVER, text_color=SUB, font=ctk.CTkFont(size=11),
                          command=lambda: self.report(text)).pack(anchor="e", padx=8, pady=(0, 6))

        def report(self, text):
            reason = ctk.CTkInputDialog(title="Report this AI answer",
                                        text="What's wrong with this answer? (optional)\n"
                                             "ما المشكلة في هذه الإجابة؟ (اختياري)").get_input()
            if reason is None:
                return
            prov = load_ai_settings()["provider"]
            entry = (f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} | service: {prov}\nReason: {reason}\n"
                     f"Answer: {text}\n{'-' * 60}\n")
            with open(os.path.join(DATA, "ai_reports.txt"), "a", encoding="utf-8") as f:
                f.write(entry)
            if SUPPORT_EMAIL:
                import webbrowser
                webbrowser.open("mailto:" + SUPPORT_EMAIL + "?" + urllib.parse.urlencode(
                    {"subject": "WallShell AI content report", "body": entry}, quote_via=urllib.parse.quote))
            messagebox.showinfo(APP_NAME, "Thank you - your report was recorded"
                                + (" and an e-mail to the developer was prepared." if SUPPORT_EMAIL else ".")
                                + "\nشكرًا لك، تم تسجيل البلاغ.", parent=self)

        def bubble(self, text, who):
            if not text:
                return None
            user = who == "user"
            box = ctk.CTkFrame(self.chat, fg_color=ACCENT if user else (CARD if who == "ai" else "transparent"),
                               corner_radius=14)
            box.grid(row=self.rows, column=0, sticky="e" if user else "w", padx=10, pady=5)
            lbl = ctk.CTkLabel(box, text=text, wraplength=430, justify="left", anchor="w",
                               text_color="white" if user else (SUB if who == "status" else None))
            lbl.pack(padx=12, pady=8)
            self.rows += 1
            self.after(50, lambda: self.chat._parent_canvas.yview_moveto(1.0))
            return lbl

        def send(self, text=None):
            text = (text or self.entry.get()).strip()
            if not text:
                return
            if not ai_ready():
                AISettingsDialog(self, self._show_conn)
                return
            prov = load_ai_settings()["provider"]
            if not ai_consent_given(prov):
                if not ask_ai_consent(self, AI_PROVIDERS[prov]["label"]):
                    return
                set_ai_consent(prov, True)
            self.entry.delete(0, "end")
            self.bubble(text, "user")
            status = self.bubble("⏳ Thinking…", "status")
            self.send_btn.configure(state="disabled")
            history = self.app.ai_history[-12:] + [{"role": "user", "content": text}]

            def progress(frac, msg):
                pct = f" {int(frac * 100)}%" if frac is not None else ""
                self.after(0, lambda: status.winfo_exists() and status.configure(text=f"⏳ {msg}{pct}"))

            def confirm(question):
                ev, res = threading.Event(), {}
                def ask():
                    res["ok"] = messagebox.askyesno(APP_NAME, question, parent=self)
                    ev.set()
                self.after(0, ask)
                ev.wait()
                return res.get("ok", False)

            def work():
                try:
                    raw = ai_chat(assistant_system_prompt(self.app.cfg), history)
                    data = parse_ai_json(raw)
                    self.app.ai_history += [{"role": "user", "content": text},
                                            {"role": "assistant", "content": json.dumps(data, ensure_ascii=False)}]
                    self.after(0, lambda: (status.configure(text=data.get("reply", "")),
                                           status.master.configure(fg_color=CARD),
                                           status.configure(text_color=("gray10", "gray90")),
                                           self.add_report(status.master, data.get("reply", ""))))
                    actions = data.get("actions") or []
                    if actions:
                        st2 = {}
                        self.after(0, lambda: st2.setdefault("lbl", self.bubble("⏳ Working on it…", "status")))
                        time.sleep(0.2)
                        def prog2(frac, msg):
                            lbl = st2.get("lbl")
                            pct = f" {int(frac * 100)}%" if frac is not None else ""
                            self.after(0, lambda: lbl and lbl.winfo_exists() and lbl.configure(text=f"⏳ {msg}{pct}"))
                        results = run_assistant_actions(self.app.cfg, actions, prog2, confirm, self.ratio)
                        self.after(0, lambda: (st2["lbl"].configure(text="\n".join(results) or "Done."),
                                               self.app.refresh()))
                except Exception as e:      # noqa: BLE001
                    err = str(e)
                    self.after(0, lambda: status.configure(text=f"⚠ {err}", text_color=AMBER))
                finally:
                    self.after(0, lambda: self.send_btn.configure(state="normal"))
            threading.Thread(target=work, daemon=True).start()

    # ============================================================ AI studio
    class StudioDialog(ctk.CTkToplevel):
        """✨ AI Studio: boost quality, fix & enhance, or make a picture live."""

        def __init__(self, app):
            super().__init__(app)
            self.app = app
            self.src = None
            self.result = None
            sw, sh = screen_pixels()
            self.ratio = sw / sh
            self.title("AI Studio")
            set_icon(self)
            self.geometry("760x860")
            self.minsize(700, 600)
            self.configure(fg_color=BG)
            self.transient(app)
            self.after(150, lambda: (self.lift(), self.focus_force()))
            self.grid_columnconfigure(0, weight=1)
            self.grid_rowconfigure(1, weight=1)
            ctk.CTkLabel(self, text=T("✨  AI Studio"), font=ctk.CTkFont(size=24, weight="bold"),
                         anchor="w").grid(row=0, padx=28, pady=(20, 6), sticky="ew")
            body = ctk.CTkScrollableFrame(self, fg_color="transparent")
            body.grid(row=1, sticky="nsew", padx=(14, 6))
            body.grid_columnconfigure(0, weight=1)
            pad = {"padx": 12, "sticky": "ew"}

            # ---- source
            sbox = ctk.CTkFrame(body, fg_color=CARD, corner_radius=12)
            sbox.grid(row=0, pady=(4, 10), **pad)
            sbox.grid_columnconfigure(1, weight=1)
            self.prev = ctk.CTkLabel(sbox, text="", width=240, height=135)
            self.prev.grid(row=0, column=0, rowspan=2, padx=12, pady=12)
            self.prev.configure(image=thumbnail(None, (240, 135)))
            self.src_lbl = ctk.CTkLabel(sbox, text="Choose a picture or video to work on",
                                        anchor="w", justify="left", wraplength=330)
            self.src_lbl.grid(row=0, column=1, sticky="sw", pady=(18, 0))
            row = ctk.CTkFrame(sbox, fg_color="transparent")
            row.grid(row=1, column=1, sticky="nw", pady=(8, 12))
            ctk.CTkButton(row, text="📁  Choose file…", width=130, command=self.pick).pack(side="left")
            ctk.CTkButton(row, text="🔗  From link…", width=120, fg_color="transparent", border_width=1,
                          text_color=("gray20", "gray85"), command=self.link).pack(side="left", padx=8)

            # ---- tools
            self.tabs = ctk.CTkTabview(body, height=360, fg_color=CARD, corner_radius=12,
                                       command=self._tab_changed)
            self.tabs.grid(row=1, **pad)
            t_boost = self.tabs.add("✨ Boost quality")
            t_fix = self.tabs.add("🩹 Fix & enhance")
            t_live = self.tabs.add("🌫 Make it live")
            t_style = self.tabs.add("🎨 Style")
            t_redraw = self.tabs.add("🪄 AI redraw")
            has_ai = bool(find_ai_upscaler())


            def labeled(parent, r, text, widget):
                ctk.CTkLabel(parent, text=text, width=80, anchor="w").grid(row=r, column=0, sticky="w", padx=(10, 6), pady=5)
                widget.grid(row=r, column=1, sticky="w", pady=5)

            # Style: very realistic / semi-cartoon / cartoon
            self.s_look = ctk.StringVar(value=T(LOOKS["realistic"]))
            self._looks = {T(v): k for k, v in LOOKS.items()}
            labeled(t_style, 0, "Look", ctk.CTkSegmentedButton(t_style, values=list(self._looks),
                                                                variable=self.s_look,
                                                                command=lambda _: self._style_hint()))
            self.s_strength = ctk.DoubleVar(value=0.85)
            labeled(t_style, 1, "Strength", ctk.CTkSlider(t_style, from_=0.2, to=1.0, variable=self.s_strength,
                                                         width=260))
            self.style_note = ctk.CTkLabel(t_style, text="", text_color=SUB, justify="left", anchor="w",
                                           wraplength=600)
            self.style_note.grid(row=2, column=0, columnspan=2, sticky="ew", padx=10, pady=(10, 0))
            self._style_hint()

            # AI redraw: an image AI recognises the scene and redraws it
            self.r_look = ctk.StringVar(value=T(REDRAW_LOOKS["photo"]))
            self._rlooks = {T(v): k for k, v in REDRAW_LOOKS.items()}
            labeled(t_redraw, 0, "Look", ctk.CTkSegmentedButton(t_redraw, values=list(self._rlooks),
                                                                 variable=self.r_look))
            self.r_keep = ctk.DoubleVar(value=0.7)
            krow = ctk.CTkFrame(t_redraw, fg_color="transparent")
            ctk.CTkLabel(krow, text=T("More change"), text_color=SUB).pack(side="left")
            ctk.CTkSlider(krow, from_=0.3, to=1.0, variable=self.r_keep, width=200).pack(side="left", padx=6)
            ctk.CTkLabel(krow, text=T("Keep it closer"), text_color=SUB).pack(side="left")
            labeled(t_redraw, 1, "Original", krow)
            self._engines = {T("Automatic"): "auto", T("My AI account (OpenRouter)"): "cloud",
                             T("On this PC (free)"): "local"}
            self.r_engine = ctk.StringVar(value=T("Automatic"))
            labeled(t_redraw, 2, "Run on", ctk.CTkOptionMenu(t_redraw, values=list(self._engines),
                                                             variable=self.r_engine, width=230,
                                                             command=lambda _: self._redraw_hint()))
            self.r_model = ctk.StringVar(value=next(iter(CLOUD_IMAGE_MODELS)))
            labeled(t_redraw, 3, "AI model", ctk.CTkOptionMenu(t_redraw, values=list(CLOUD_IMAGE_MODELS),
                                                               variable=self.r_model, width=230))
            self.redraw_note = ctk.CTkLabel(t_redraw, text="", text_color=SUB, justify="left", anchor="w",
                                            wraplength=600)
            self.redraw_note.grid(row=4, column=0, columnspan=2, sticky="ew", padx=10, pady=(8, 0))
            ctk.CTkButton(t_redraw, text="❔  " + T("How to set up"), width=150, height=28,
                          fg_color="transparent", border_width=1, text_color=("gray20", "gray85"),
                          command=self._redraw_help).grid(row=5, column=0, columnspan=2, sticky="w", padx=10,
                                                          pady=(8, 0))
            self.last_ai_image = False

            # Boost
            self.b_size = ctk.StringVar(value="4K")
            labeled(t_boost, 0, "Size", ctk.CTkSegmentedButton(t_boost, values=[k for k in SIZES if k != "Original"],
                                                                variable=self.b_size))
            self.b_shape = ctk.StringVar(value="Fill screen")
            labeled(t_boost, 1, "Shape", ctk.CTkSegmentedButton(t_boost, values=list(SHAPES), variable=self.b_shape))
            methods = ["Standard"] + (list(AI_PICTURE_MODELS) if has_ai else [])
            self.b_method = ctk.StringVar(value=methods[1] if has_ai else "Standard")
            labeled(t_boost, 2, "Method", ctk.CTkOptionMenu(t_boost, values=methods, variable=self.b_method, width=200))
            ctk.CTkLabel(t_boost, text="Makes a picture or video bigger and sharper, shaped for your screen.\n"
                                       "AI redraws real detail. Standard only enlarges and sharpens.",
                         text_color=SUB, justify="left", anchor="w", wraplength=600
                         ).grid(row=3, column=0, columnspan=2, sticky="ew", padx=10, pady=(10, 0))

            # Fix
            self.f_ai = ctk.BooleanVar(value=has_ai)
            self.f_style = ctk.StringVar(value="AI · Anime / art")
            sw_ai = ctk.CTkSwitch(t_fix, text="AI clean-up (removes blur, blocks and smudges)", variable=self.f_ai)
            sw_ai.grid(row=0, column=0, sticky="w", padx=10, pady=6)
            ctk.CTkOptionMenu(t_fix, values=list(AI_PICTURE_MODELS), variable=self.f_style, width=170
                              ).grid(row=0, column=1, sticky="w", padx=6)
            if not has_ai:
                sw_ai.configure(state="disabled")
            self.f_noise = ctk.BooleanVar(value=True)
            self.f_colors = ctk.BooleanVar(value=True)
            self.f_sharp = ctk.BooleanVar(value=True)
            self.f_big = ctk.BooleanVar(value=False)
            for i, (txt, var) in enumerate((("Remove noise / grain", self.f_noise),
                                            ("Better colours and contrast", self.f_colors),
                                            ("Sharpen", self.f_sharp),
                                            ("Make it 2× bigger", self.f_big)), start=1):
                ctk.CTkSwitch(t_fix, text=txt, variable=var).grid(row=i, column=0, columnspan=2, sticky="w", padx=10, pady=6)
            ctk.CTkLabel(t_fix, text="Repairs blurry, noisy or low-quality pictures and videos." +
                         ("" if has_ai else "\nTip: add the Real-ESRGAN AI upscaler for the AI clean-up."),
                         text_color=SUB, justify="left", anchor="w", wraplength=600
                         ).grid(row=5, column=0, columnspan=2, sticky="ew", padx=10, pady=(8, 0))

            # Live
            self.l_fx = {}
            fxbox = ctk.CTkFrame(t_live, fg_color="transparent")
            fxbox.grid(row=0, column=0, columnspan=2, sticky="ew", padx=6)
            for i, (key, label) in enumerate(LIVE_EFFECTS.items()):
                v = ctk.BooleanVar(value=key in ("zoom", "fog", "dust"))
                self.l_fx[key] = v
                ctk.CTkCheckBox(fxbox, text=label, variable=v).grid(row=i // 2, column=i % 2, sticky="w", padx=6, pady=4)
            self.l_strength = ctk.DoubleVar(value=0.6)
            labeled(t_live, 1, "Strength", ctk.CTkSlider(t_live, from_=0.1, to=1.0, variable=self.l_strength, width=260))
            self.l_len = ctk.StringVar(value="12 s")
            labeled(t_live, 2, "Length", ctk.CTkSegmentedButton(t_live, values=["8 s", "12 s", "20 s"], variable=self.l_len))
            self.l_size = ctk.StringVar(value="Full HD")
            labeled(t_live, 3, "Size", ctk.CTkSegmentedButton(t_live, values=["Full HD", "2K", "4K"], variable=self.l_size))
            self.l_shape = ctk.StringVar(value="Fill screen")
            labeled(t_live, 4, "Shape", ctk.CTkSegmentedButton(t_live, values=["Fill screen", "Fit + blur sides"],
                                                               variable=self.l_shape))
            self.live_note = ctk.CTkLabel(t_live, text="Turns a still picture into a seamless looping live wallpaper.",
                                          text_color=SUB, justify="left", anchor="w", wraplength=600)
            self.live_note.grid(row=5, column=0, columnspan=2, sticky="ew", padx=10, pady=(8, 0))

            # ---- result
            self.rbox = ctk.CTkFrame(body, fg_color=CARD, corner_radius=12)
            self.rbox.grid(row=2, pady=(10, 6), **pad)
            self.rbox.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(self.rbox, text="✅  Result", font=ctk.CTkFont(size=15, weight="bold"), anchor="w"
                         ).grid(row=0, column=0, columnspan=2, sticky="ew", padx=12, pady=(10, 4))
            self.rprev = ctk.CTkLabel(self.rbox, text="", width=240, height=135)
            self.rprev.grid(row=1, column=0, rowspan=2, padx=12, pady=(0, 12))
            self.rinfo = ctk.CTkLabel(self.rbox, text="", anchor="w", justify="left", wraplength=330)
            self.rinfo.grid(row=1, column=1, sticky="sw")
            rb = ctk.CTkFrame(self.rbox, fg_color="transparent")
            rb.grid(row=2, column=1, sticky="nw", pady=(8, 12))
            ctk.CTkButton(rb, text="Use as wallpaper…", width=150, command=self.use).pack(side="left")
            ctk.CTkButton(rb, text="Every other day", width=120, command=self.use_default).pack(side="left", padx=6)
            ctk.CTkButton(rb, text="▶ Try now", width=90, fg_color="transparent", border_width=1,
                          text_color=("gray20", "gray85"), command=self.try_now).pack(side="left")
            ctk.CTkButton(rb, text="Save a copy…", width=110, fg_color="transparent", border_width=1,
                          text_color=("gray20", "gray85"), command=self.save_copy).pack(side="left", padx=6)
            self.report_btn = ctk.CTkButton(self.rbox, text="🚩 " + T("Report"), width=90, height=26,
                                            fg_color="transparent", text_color=SUB, hover=False,
                                            command=self.report_image)
            self.rbox.grid_remove()

            # ---- bottom bar
            bar = ctk.CTkFrame(self, fg_color="transparent")
            bar.grid(row=2, sticky="ew", padx=28, pady=(6, 18))
            bar.grid_columnconfigure(0, weight=1)
            self.status = ctk.CTkLabel(bar, text="", text_color=ACCENT, anchor="w")
            self.status.grid(row=0, column=0, columnspan=2, sticky="ew")
            self.pbar = ctk.CTkProgressBar(bar, height=8)
            self.pbar.set(0)
            self.go_btn = ctk.CTkButton(bar, text="✨  Boost quality", height=40, width=200,
                                        font=ctk.CTkFont(size=14, weight="bold"), command=self.run)
            self.go_btn.grid(row=2, column=1, pady=(8, 0))
            self._tab_changed()
            add_help_button(self, "studio")

        # ---------- source
        def pick(self):
            path = filedialog.askopenfilename(parent=self, title="Choose a picture or video",
                                              filetypes=[("Pictures and videos", ALL_TYPES), ("All files", "*.*")])
            if path:
                self._set_src(path)

        def link(self):
            url = ctk.CTkInputDialog(title="From link", text="Paste a link to a picture or video:").get_input()
            if not url or not url.strip():
                return
            self._start(lambda p: media_path(download_from_link(url, p)), self._set_src, "Downloading…")

        def _set_src(self, path):
            self.src = path
            self.prev.configure(image=thumbnail(path, (240, 135)))
            self.src_lbl.configure(text=f"{os.path.basename(path)}\n{file_info(path)}")
            self.rbox.grid_remove()
            self._tab_changed()

        def _tab_changed(self):
            tab = self.tabs.get()
            self.go_btn.configure(text={"✨ Boost quality": "✨  Boost quality", "🩹 Fix & enhance": "🩹  Fix it",
                                        "🌫 Make it live": "🌫  Make it live",
                                        "🎨 Style": "🎨  " + T("Apply style"),
                                        "🪄 AI redraw": "🪄  " + T("Redraw with AI")}[tab])
            if tab == "🎨 Style":
                self._style_hint()
            if tab == "🪄 AI redraw":
                self._redraw_hint()
            if tab == "🌫 Make it live" and self.src and is_video(self.src):
                self.live_note.configure(text="⚠ Choose a still picture for this tool (this file is already a video).",
                                         text_color=AMBER)
            else:
                self.live_note.configure(text="Turns a still picture into a seamless looping live wallpaper. "
                                              "Nothing is invented — the picture stays the same; fog, particles, "
                                              "light and a gentle camera move bring it to life.", text_color=SUB)

        def _style_hint(self):
            look = self._looks.get(self.s_look.get(), "realistic")
            text = {"realistic": "Makes it look like a photo from a high-end camera: clean, clear detail, "
                                 "natural depth and colour - without the fake \"HDR\" look.",
                    "semi": "A painted, animated-film look: smooth surfaces, soft shading, livelier colours "
                            "and thin outlines. Faces and details stay recognisable.",
                    "cartoon": "A real cartoon: bold flat colours and clean black outlines."}[look]
            if self.src and is_video(self.src):
                text += "\n" + T("Videos: every frame is restyled, so this takes a few minutes.")
            self.style_note.configure(text=T(text) + "\n" + T("Lower the strength to mix in more of the original."))

        def _redraw_hint(self):
            def check():
                local, cloud = local_image_ai_ready(), cloud_image_ai_ready()
                ok, no = "✅", "⬜"
                text = (T("The AI recognises what's in your picture - grass, people, sky, cars - and redraws "
                          "it in the look you pick.") + "\n"
                        + f"{ok if cloud else no}  " + T("My AI account (OpenRouter): a few cents per picture")
                        + "\n" + f"{ok if local else no}  " + T("On this PC: free, needs Stable Diffusion Forge")
                        + "\n" + T("Pictures only. Results are made by AI and can change small details."))
                if self.src and is_video(self.src):
                    text = "⚠ " + T("Choose a picture for AI redraw (this file is a video).") + "\n" + text
                self.after(0, lambda: self.winfo_exists() and self.redraw_note.configure(text=text))
            threading.Thread(target=check, daemon=True).start()

        def _redraw_help(self):
            messagebox.showinfo(APP_NAME, T(
                "OPTION 1 - Your AI account (easiest, works on any PC)\n"
                "1. AI Studio > Connect AI (or Settings > AI).\n"
                "2. Choose \"Claude, Gemini & more - sign in (OpenRouter)\" and sign in.\n"
                "3. Add a little credit at openrouter.ai (each picture costs a few cents).\n\n"
                "OPTION 2 - Free on this PC (needs an NVIDIA graphics card with 8 GB or more)\n"
                "1. Download \"Stable Diffusion WebUI Forge\" (one-click package) from "
                "github.com/lllyasviel/stable-diffusion-webui-forge\n"
                "2. Download a realistic model, for example \"RealVisXL\" or \"Juggernaut XL\", and put it in "
                "Forge's models\\Stable-diffusion folder.\n"
                "3. Edit webui-user.bat: set COMMANDLINE_ARGS=--api  then start it with run.bat.\n"
                "4. Leave it open - WallShell finds it automatically."), parent=self)

        # ---------- running
        def _progress(self, fraction, text):
            def ui():
                if not self.winfo_exists():
                    return
                self.status.configure(text="⏳ " + text)
                if fraction is None:
                    self.pbar.configure(mode="indeterminate"); self.pbar.start()
                else:
                    self.pbar.stop(); self.pbar.configure(mode="determinate"); self.pbar.set(fraction)
            self.after(0, ui)

        def _start(self, job, on_done, first_text):
            self.go_btn.configure(state="disabled")
            self.pbar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
            self._progress(None, first_text)

            def work():
                try:
                    res = job(self._progress)
                    self.after(0, lambda: (self._stop(""), on_done(res)))
                except Exception as e:      # noqa: BLE001
                    msg = str(e)
                    self.after(0, lambda: (self._stop(""), messagebox.showerror(APP_NAME, msg, parent=self)))
            threading.Thread(target=work, daemon=True).start()

        def _stop(self, text):
            if self.winfo_exists():
                self.pbar.stop(); self.pbar.grid_remove()
                self.status.configure(text=text)
                self.go_btn.configure(state="normal")

        def run(self):
            if not self.src:
                messagebox.showinfo(APP_NAME, "Choose a picture or video first.", parent=self)
                return
            src, video, tab = self.src, is_video(self.src), self.tabs.get()
            self.last_ai_image = False
            if tab == "✨ Boost quality":
                size, shape, method = self.b_size.get(), self.b_shape.get(), self.b_method.get()
                fn = enhance_video if video else enhance_picture
                job = lambda p: media_path(fn(src, size, shape, "Center", method, self.ratio, p))  # noqa: E731
            elif tab == "🩹 Fix & enhance":
                args = (self.f_colors.get(), self.f_sharp.get(), self.f_noise.get(), self.f_big.get())
                ai_on = self.f_ai.get()
                if video:
                    job = lambda p: media_path(fix_video(src, ai_on, *args, p))  # noqa: E731
                else:
                    style = self.f_style.get() if ai_on else None
                    job = lambda p: media_path(fix_picture(src, style, *args, p))  # noqa: E731
            elif tab == "🪄 AI redraw":
                if video:
                    messagebox.showinfo(APP_NAME, T("AI redraw works on pictures. Tip: redraw a picture, then use "
                                                    "\"Make it live\" to turn it into a live wallpaper."), parent=self)
                    return
                look, keep = self._rlooks.get(self.r_look.get(), "photo"), self.r_keep.get()
                engine = self._engines.get(self.r_engine.get(), "auto")
                if engine == "auto":
                    engine = "local" if local_image_ai_ready() else ("cloud" if cloud_image_ai_ready() else "auto")
                if engine == "cloud" and not ai_consent_given(REDRAW_CONSENT):
                    if not ask_ai_consent(self, "AI redraw (OpenRouter)", REDRAW_DATA_SENT + "\n\n" +
                                          "عند استخدام إعادة الرسم بالذكاء الاصطناعي عبر حسابك، يُرسل WallShell "
                                          "الصورة التي اخترتها فقط مع وصف المظهر إلى OpenRouter ونموذج الصور الذي "
                                          "اخترته، ويُحتسب سعرها من رصيدك. لا يُرسل أي شيء آخر. وضع \"على هذا "
                                          "الجهاز\" لا يُرسل أي شيء عبر الإنترنت."):
                        return
                    set_ai_consent(REDRAW_CONSENT, True)
                model = CLOUD_IMAGE_MODELS.get(self.r_model.get())

                def job(p):
                    rel, used, cost = redraw_picture(src, look, keep, engine, model, p)
                    self._redraw_info = (used, cost)
                    return media_path(rel)
                self.last_ai_image = True
                self._start(job, self._show_result, T("Preparing…"))
                return
            elif tab == "🎨 Style":
                look, st = self._looks.get(self.s_look.get(), "realistic"), self.s_strength.get()
                fn = restyle_video if video else restyle_picture
                job = lambda p: media_path(fn(src, look, st, p))  # noqa: E731
            else:
                if video:
                    messagebox.showinfo(APP_NAME, "Make it live works on still pictures.", parent=self)
                    return
                fx = {k for k, v in self.l_fx.items() if v.get()}
                if not fx:
                    messagebox.showinfo(APP_NAME, "Tick at least one effect.", parent=self)
                    return
                secs = int(self.l_len.get().split()[0])
                st, size, shape = self.l_strength.get(), self.l_size.get(), self.l_shape.get()
                job = lambda p: media_path(make_live(src, fx, st, secs, size, shape, self.ratio, p))  # noqa: E731
            self._start(job, self._show_result, "Working…")

        def report_image(self):
            reason = ctk.CTkInputDialog(title=T("Report this AI picture"),
                                        text="What's wrong with this picture? (optional)\n"
                                             "ما المشكلة في هذه الصورة؟ (اختياري)").get_input()
            if reason is None:
                return
            entry = (f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} | AI redraw | file: "
                     f"{os.path.basename(self.result or '')}\nReason: {reason}\n{'-' * 60}\n")
            with open(os.path.join(DATA, "ai_reports.txt"), "a", encoding="utf-8") as f:
                f.write(entry)
            if SUPPORT_EMAIL:
                import webbrowser
                webbrowser.open("mailto:" + SUPPORT_EMAIL + "?" + urllib.parse.urlencode(
                    {"subject": "WallShell AI picture report", "body": entry}, quote_via=urllib.parse.quote))
            messagebox.showinfo(APP_NAME, T("Thank you - your report was recorded.") + "\nشكرًا لك، تم تسجيل البلاغ.",
                                parent=self)

        def _show_result(self, path):
            self.result = path
            self.rprev.configure(image=thumbnail(path, (240, 135)))
            extra = ""
            if self.last_ai_image:
                used, cost = getattr(self, "_redraw_info", ("", None))
                extra = "\n🤖 " + T("Made by AI") + (" · " + T("on this PC") if used == "local" else
                                                      " · OpenRouter" + (f" · ${cost:.3f}" if cost else ""))
                self.report_btn.grid(row=0, column=1, sticky="e", padx=12, pady=(10, 4))
            else:
                self.report_btn.grid_remove()
            self.last_ai_image = False
            self.rinfo.configure(text=f"{os.path.basename(path)}\n{file_info(path)}{extra}\n\nSaved in your app's media folder.")
            self.rbox.grid()
            self.status.configure(text="✅ Done!")

        # ---------- use the result
        def use(self):
            if self.result:
                RuleDialog(self.app, None, self.app.save_rule, initial_file=self.result)

        def use_default(self):
            if self.result:
                self.app.save_default({"file": "media/" + os.path.basename(self.result)})
                messagebox.showinfo(APP_NAME, "Set as your every-other-day wallpaper.", parent=self)

        def try_now(self):
            if self.result:
                self.app._apply(self.result)

        def save_copy(self):
            if not self.result:
                return
            ext = os.path.splitext(self.result)[1]
            dest = filedialog.asksaveasfilename(parent=self, initialfile=os.path.basename(self.result),
                                                defaultextension=ext, filetypes=[("Same type", "*" + ext)])
            if dest:
                shutil.copy2(self.result, dest)

    # ============================================================ account window
    MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

    class AccountDialog(ctk.CTkToplevel):
        """Log in / Sign up / Forgot password when logged out; account management when logged in."""

        def __init__(self, app):
            super().__init__(app)
            self.app = app
            self.title(T("Account"))
            self.geometry("520x720")
            self.minsize(500, 560)
            self.configure(fg_color=BG)
            self.transient(app)
            set_icon(self)
            self.after(150, lambda: (self.lift(), self.focus_force()))
            self.body = ctk.CTkFrame(self, fg_color="transparent")
            self.body.pack(fill="both", expand=True, padx=24, pady=18)
            self.pending_links = []
            self.render()
            if not current_user():
                add_help_button(self, "account")

        # ---------- small helpers
        def _clear(self):
            for w in self.body.winfo_children():
                w.destroy()

        def _entry(self, parent, label, secret=False, value=""):
            ctk.CTkLabel(parent, text=T(label), anchor="w").pack(fill="x", pady=(10, 2))
            e = ctk.CTkEntry(parent, height=34, show="•" if secret else "")
            if value:
                e.insert(0, value)
            e.pack(fill="x")
            return e

        def _msg(self, parent):
            lbl = ctk.CTkLabel(parent, text="", text_color=AMBER, anchor="w", wraplength=430, justify="left")
            lbl.pack(fill="x", pady=(8, 0))
            return lbl

        def _heading(self, parent, text):
            ctk.CTkLabel(parent, text=T(text), text_color=SUB, anchor="w",
                         font=ctk.CTkFont(size=12, weight="bold")).pack(fill="x", pady=(16, 0))

        def _birth_picker(self, parent, value=None):
            ctk.CTkLabel(parent, text=T("Date of birth"), anchor="w").pack(fill="x", pady=(10, 2))
            row = ctk.CTkFrame(parent, fg_color="transparent")
            row.pack(fill="x")
            d0 = dt.date.fromisoformat(value) if value else None
            dv = ctk.StringVar(value=str(d0.day) if d0 else T("Day"))
            mv = ctk.StringVar(value=MONTH_NAMES[d0.month - 1] if d0 else T("Month"))
            yv = ctk.StringVar(value=str(d0.year) if d0 else T("Year"))
            ctk.CTkOptionMenu(row, values=[str(i) for i in range(1, 32)], variable=dv, width=80).pack(side="left")
            ctk.CTkOptionMenu(row, values=MONTH_NAMES, variable=mv, width=100).pack(side="left", padx=6)
            ctk.CTkOptionMenu(row, values=[str(y) for y in range(dt.date.today().year, 1919, -1)],
                              variable=yv, width=100).pack(side="left")

            def get():
                try:
                    return dt.date(int(yv.get()), MONTH_NAMES.index(mv.get()) + 1, int(dv.get())).isoformat()
                except ValueError:
                    return ""
            return get

        def _question_pickers(self, parent):
            labels = [question_text(q) for q, _, _ in SECURITY_QUESTIONS]
            ids = [q for q, _, _ in SECURITY_QUESTIONS]
            rows = []
            for i in range(3):
                qv = ctk.StringVar(value=labels[i])
                ctk.CTkOptionMenu(parent, values=labels, variable=qv, dynamic_resizing=False
                                  ).pack(fill="x", pady=(10 if i else 6, 2))
                a = ctk.CTkEntry(parent, height=32, placeholder_text=T("Your answer"))
                a.pack(fill="x")
                rows.append((qv, a))
            return lambda: [(ids[labels.index(qv.get())], a.get()) for qv, a in rows]

        def _identity_buttons(self, parent, on_ident, verb="Continue with"):
            row = ctk.CTkFrame(parent, fg_color="transparent")
            row.pack(fill="x", pady=(8, 0))
            for prov, color in (("google", "#FFFFFF"), ("microsoft", "#2F2F2F")):
                label = IDENTITY_PROVIDERS[prov]["label"]
                ctk.CTkButton(row, text=f"{'G' if prov == 'google' else '⊞'}  {T(verb)} {label}", height=36,
                              fg_color=color, hover_color=CARD_HOVER,
                              text_color="#1F1F1F" if prov == "google" else "white",
                              command=lambda p=prov: self._run_identity(p, on_ident)
                              ).pack(side="left", expand=True, fill="x", padx=(0 if prov == "google" else 6, 0))

        def _run_identity(self, provider, on_ident):
            if not identity_available(provider):
                messagebox.showinfo(APP_NAME, T("{p} sign-in isn't set up in this copy of WallShell yet.",
                                                p=IDENTITY_PROVIDERS[provider]["label"]), parent=self)
                return

            def work():
                try:
                    ident = identity_signin(provider)
                    self.after(0, lambda: on_ident(ident))
                except Exception as e:      # noqa: BLE001
                    msg = str(e)
                    self.after(0, lambda: messagebox.showwarning(APP_NAME, msg, parent=self))
            threading.Thread(target=work, daemon=True).start()

        def render(self):
            self._clear()
            user = current_user()
            self._manage(user) if user else self._auth()

        # ---------- logged out
        def _auth(self):
            ctk.CTkLabel(self.body, text="🐚  WallShell", font=ctk.CTkFont(size=24, weight="bold"),
                         anchor="w").pack(fill="x")
            ctk.CTkLabel(self.body, text=T("Accounts are kept only on this PC. Your information is private and used only by you."),
                         text_color=SUB, anchor="w", justify="left", wraplength=450).pack(fill="x", pady=(4, 8))
            tabs = ctk.CTkTabview(self.body, fg_color=CARD)
            tabs.pack(fill="both", expand=True)
            t_in, t_up = tabs.add(T("Log in")), tabs.add(T("Sign up"))

            # Log in
            f = ctk.CTkFrame(t_in, fg_color="transparent")
            f.pack(fill="both", expand=True, padx=10)
            ident = self._entry(f, "Name or e-mail")
            pw = self._entry(f, "Password", secret=True)
            msg = self._msg(f)

            def do_login(_=None):
                try:
                    login(ident.get(), pw.get())
                    self._done()
                except ValueError as e:
                    msg.configure(text="⚠ " + str(e))
            pw.bind("<Return>", do_login)
            ctk.CTkButton(f, text=T("Log in"), height=40, font=ctk.CTkFont(size=14, weight="bold"),
                          command=do_login).pack(fill="x", pady=(14, 0))
            ctk.CTkButton(f, text=T("Forgot password or e-mail?"), height=26, fg_color="transparent",
                          hover_color=CARD_HOVER, text_color=ACCENT, command=self._recover).pack(pady=(8, 0))
            ctk.CTkLabel(f, text="— " + T("or") + " —", text_color=SUB).pack(pady=(8, 0))

            def ident_login(i):
                try:
                    login_with_identity(i)
                    self._done()
                except ValueError as e:
                    msg.configure(text="⚠ " + str(e))
            self._identity_buttons(f, ident_login)
            ctk.CTkLabel(f, text=T("You stay logged in until you press “Log out”."), text_color=SUB).pack(pady=(12, 0))

            # Sign up (scrollable: it's a longer form)
            g = ctk.CTkScrollableFrame(t_up, fg_color="transparent")
            g.pack(fill="both", expand=True)
            name = self._entry(g, "Name")
            email = self._entry(g, "E-mail (optional)")
            get_birth = self._birth_picker(g)
            p1 = self._entry(g, "Password", secret=True)
            p2 = self._entry(g, "Confirm password", secret=True)
            self._heading(g, "SECURITY QUESTIONS (to reset a forgotten password)")
            get_qas = self._question_pickers(g)
            self._heading(g, "LINK AN ACCOUNT (optional, for recovery)")
            linked_lbl = ctk.CTkLabel(g, text="", text_color=GREEN, anchor="w")

            def add_link(i):
                self.pending_links = [l for l in self.pending_links if l["provider"] != i["provider"]] + [i]
                linked_lbl.configure(text="✅ " + ", ".join(f"{l['provider'].title()}: {l['email']}"
                                                           for l in self.pending_links))
            self._identity_buttons(g, add_link, verb="Link")
            linked_lbl.pack(fill="x", pady=(4, 0))
            bring = ctk.BooleanVar(value=not load_accounts()["users"])
            ctk.CTkCheckBox(g, text=T("Bring my current wallpapers into this account"),
                            variable=bring).pack(anchor="w", pady=(12, 0))
            msg2 = self._msg(g)

            def do_signup():
                if p1.get() != p2.get():
                    msg2.configure(text="⚠ " + T("The passwords don't match."))
                    return
                try:
                    create_account(name.get(), email.get(), p1.get(), bring.get(), birth=get_birth(),
                                   qas=get_qas(), links=self.pending_links)
                    self._done(first_time=True)
                except ValueError as e:
                    msg2.configure(text="⚠ " + str(e))
            ctk.CTkButton(g, text=T("Create account"), height=40, font=ctk.CTkFont(size=14, weight="bold"),
                          command=do_signup).pack(fill="x", pady=(14, 10))

        def _done(self, first_time=False):
            self.app.on_account_changed()
            self.destroy()

        # ---------- forgot password / e-mail
        def _recover(self):
            self._clear()
            ctk.CTkLabel(self.body, text="🔑  " + T("Reset your password"), font=ctk.CTkFont(size=20, weight="bold"),
                         anchor="w").pack(fill="x")
            box = ctk.CTkFrame(self.body, fg_color=CARD, corner_radius=12)
            box.pack(fill="both", expand=True, pady=(10, 0))
            inner = ctk.CTkScrollableFrame(box, fg_color="transparent")
            inner.pack(fill="both", expand=True, padx=8, pady=8)
            self._heading(inner, "WITH YOUR SECURITY QUESTIONS")
            ident = self._entry(inner, "Name or e-mail")
            area = ctk.CTkFrame(inner, fg_color="transparent")
            area.pack(fill="x")
            msg = self._msg(inner)

            def show_questions():
                for w in area.winfo_children():
                    w.destroy()
                try:
                    uid, qs = recovery_questions(ident.get())
                except ValueError as e:
                    msg.configure(text="⚠ " + str(e))
                    return
                msg.configure(text="")
                answers = []
                for q in qs:
                    ctk.CTkLabel(area, text=question_text(q), anchor="w", wraplength=420,
                                 justify="left").pack(fill="x", pady=(10, 2))
                    e = ctk.CTkEntry(area, height=32)
                    e.pack(fill="x")
                    answers.append(e)
                n1 = self._entry(area, "New password", secret=True)
                n2 = self._entry(area, "Confirm password", secret=True)

                def do_reset():
                    if n1.get() != n2.get():
                        msg.configure(text="⚠ " + T("The passwords don't match."))
                        return
                    try:
                        reset_with_answers(uid, [a.get() for a in answers], n1.get())
                        messagebox.showinfo(APP_NAME, T("Your password was changed. You're logged in."), parent=self)
                        self._done()
                    except ValueError as e:
                        msg.configure(text="⚠ " + str(e))
                ctk.CTkButton(area, text=T("Reset password"), height=38, command=do_reset).pack(fill="x", pady=(14, 0))
            ctk.CTkButton(inner, text=T("Next"), height=34, command=show_questions).pack(fill="x", pady=(10, 0))

            self._heading(inner, "OR WITH YOUR LINKED GOOGLE / MICROSOFT ACCOUNT")
            ctk.CTkLabel(inner, text=T("Also works if you forgot your e-mail or name."), text_color=SUB,
                         anchor="w").pack(fill="x")
            found = ctk.CTkFrame(inner, fg_color="transparent")

            def by_identity(i):
                user = find_by_identity(i)
                for w in found.winfo_children():
                    w.destroy()
                if not user:
                    msg.configure(text="⚠ " + T("No WallShell account on this PC is linked to this account yet."))
                    return
                ctk.CTkLabel(found, text=f"✅ {user['name']}  ·  {user.get('email') or '—'}", text_color=GREEN,
                             anchor="w").pack(fill="x", pady=(10, 0))
                n1 = self._entry(found, "New password", secret=True)
                n2 = self._entry(found, "Confirm password", secret=True)

                def do_reset():
                    if n1.get() != n2.get():
                        msg.configure(text="⚠ " + T("The passwords don't match."))
                        return
                    try:
                        reset_with_identity(user["id"], n1.get())
                        messagebox.showinfo(APP_NAME, T("Your password was changed. You're logged in."), parent=self)
                        self._done()
                    except ValueError as e:
                        msg.configure(text="⚠ " + str(e))
                ctk.CTkButton(found, text=T("Reset password"), height=38, command=do_reset).pack(fill="x", pady=(12, 0))
            self._identity_buttons(inner, by_identity)
            found.pack(fill="x")
            ctk.CTkButton(self.body, text="← " + T("Back"), height=32, fg_color="transparent", border_width=1,
                          text_color=("gray20", "gray85"), command=self.render).pack(anchor="w", pady=(10, 0))

        # ---------- logged in: account management
        def _manage(self, user):
            head = ctk.CTkFrame(self.body, fg_color=CARD, corner_radius=14)
            head.pack(fill="x")
            initials = "".join(p[0] for p in user["name"].split()[:2]).upper() or "?"
            ctk.CTkLabel(head, text=initials, width=64, height=64, corner_radius=32, fg_color=ACCENT,
                         text_color="white", font=ctk.CTkFont(size=24, weight="bold")).pack(side="left", padx=16, pady=16)
            info = ctk.CTkFrame(head, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True)
            ctk.CTkLabel(info, text=user["name"], font=ctk.CTkFont(size=18, weight="bold"), anchor="w").pack(fill="x")
            ctk.CTkLabel(info, text=user.get("email") or "—", text_color=SUB, anchor="w").pack(fill="x")
            ctk.CTkLabel(info, text=f"{T('Member since')} {user.get('created', '')}", text_color=SUB,
                         anchor="w").pack(fill="x")

            tabs = ctk.CTkTabview(self.body, fg_color=CARD)
            tabs.pack(fill="both", expand=True, pady=(12, 0))
            t_prof, t_sec, t_pw = tabs.add(T("Account")), tabs.add(T("Security")), tabs.add(T("Change password"))

            f = ctk.CTkFrame(t_prof, fg_color="transparent")
            f.pack(fill="both", expand=True, padx=10)
            name = self._entry(f, "Name", value=user["name"])
            email = self._entry(f, "E-mail (optional)", value=user.get("email", ""))
            get_birth = self._birth_picker(f, user.get("birth"))
            msg = self._msg(f)

            def save_profile():
                try:
                    update_account(user["id"], name.get(), email.get())
                    b = get_birth()
                    if b:
                        a = load_accounts()
                        next(u for u in a["users"] if u["id"] == user["id"])["birth"] = _check_birth(b)
                        _write_json(ACCOUNTS_FILE, a)
                    self.app.on_account_changed()
                    self.render()
                except ValueError as e:
                    msg.configure(text="⚠ " + str(e))
            ctk.CTkButton(f, text=T("Save changes"), height=36, command=save_profile).pack(fill="x", pady=(14, 0))

            # Security: questions + linked accounts
            s = ctk.CTkScrollableFrame(t_sec, fg_color="transparent")
            s.pack(fill="both", expand=True)
            self._heading(s, "LINKED ACCOUNTS")
            links = {l["provider"]: l for l in user.get("links", [])}
            for prov in ("google", "microsoft"):
                row = ctk.CTkFrame(s, fg_color="transparent")
                row.pack(fill="x", pady=4)
                label = IDENTITY_PROVIDERS[prov]["label"]
                l = links.get(prov)
                ctk.CTkLabel(row, text=f"{label}: " + (l["email"] if l else T("not linked")),
                             text_color=GREEN if l else SUB, anchor="w").pack(side="left")
                if l:
                    ctk.CTkButton(row, text=T("Unlink"), width=80, height=28, fg_color="transparent", border_width=1,
                                  text_color=("#B91C1C", "#F87171"),
                                  command=lambda p=prov: (unlink_identity(user["id"], p), self.render())).pack(side="right")
                else:
                    def link(i, uid=user["id"]):
                        try:
                            link_identity(uid, i)
                            self.render()
                        except ValueError as e:
                            messagebox.showwarning(APP_NAME, str(e), parent=self)
                    ctk.CTkButton(row, text=T("Link"), width=80, height=28,
                                  command=lambda p=prov, cb=link: self._run_identity(p, cb)).pack(side="right")
            self._heading(s, "SECURITY QUESTIONS")
            ctk.CTkLabel(s, text=("✅ " + T("Set")) if user.get("questions") else ("⚠ " + T("Not set yet")),
                         text_color=GREEN if user.get("questions") else AMBER, anchor="w").pack(fill="x")
            get_qas = self._question_pickers(s)
            cur = self._entry(s, "Current password", secret=True)
            msg3 = self._msg(s)

            def save_q():
                try:
                    set_security_questions(user["id"], cur.get(), get_qas())
                    msg3.configure(text="✅ " + T("Security questions saved."), text_color=GREEN)
                except ValueError as e:
                    msg3.configure(text="⚠ " + str(e), text_color=AMBER)
            ctk.CTkButton(s, text=T("Save security questions"), height=36, command=save_q).pack(fill="x", pady=(12, 8))

            g = ctk.CTkFrame(t_pw, fg_color="transparent")
            g.pack(fill="both", expand=True, padx=10)
            old = self._entry(g, "Current password", secret=True)
            new = self._entry(g, "New password", secret=True)
            msg2 = self._msg(g)

            def save_pw():
                try:
                    change_password(user["id"], old.get(), new.get())
                    msg2.configure(text="✅ " + T("Password changed."), text_color=GREEN)
                except ValueError as e:
                    msg2.configure(text="⚠ " + str(e), text_color=AMBER)
            ctk.CTkButton(g, text=T("Change password"), height=36, command=save_pw).pack(fill="x", pady=(14, 0))

            bar = ctk.CTkFrame(self.body, fg_color="transparent")
            bar.pack(fill="x", pady=(12, 0))
            ctk.CTkButton(bar, text=T("Log out"), height=38, width=150, command=self.do_logout).pack(side="right")
            ctk.CTkButton(bar, text=T("Delete account"), height=38, width=150, fg_color="transparent",
                          border_width=1, text_color=("#B91C1C", "#F87171"),
                          command=lambda: self.do_delete(user)).pack(side="left")

        def do_logout(self):
            logout()
            self.app.on_account_changed()
            self.destroy()

        def do_delete(self, user):
            pw = ctk.CTkInputDialog(title=T("Delete account"),
                                    text=T("Enter your password to permanently delete this account and all of its wallpapers and settings on this PC:")
                                    ).get_input()
            if not pw:
                return
            try:
                delete_account(user["id"], pw)
                self.app.on_account_changed()
                messagebox.showinfo(APP_NAME, T("The account was deleted."), parent=self.app)
                self.destroy()
            except ValueError as e:
                messagebox.showwarning(APP_NAME, str(e), parent=self)

    # ============================================================ welcome tour
    class TourDialog(ctk.CTkToplevel):
        """Say hi and give a quick introduction (first time, or from Settings → About)."""

        def __init__(self, app):
            super().__init__(app)
            self.app = app
            u = current_user()
            first = u["name"].split()[0] if u else ""
            ar = LANG == "ar"
            self.slides = [
                ("👋", (f"أهلًا {first}!" if first else "أهلًا بك!") if ar else (f"Hi {first}!" if first else "Hi there!"),
                 "مرحبًا بك في WallShell، التطبيق الذي يجعل سطح مكتبك ينبض مع كل لحظة. إليك جولة سريعة."
                 if ar else "Welcome to WallShell - the app that makes your desktop come alive with every moment. "
                            "Here's a 30-second tour."),
                ("🗓", "خلفية لكل يوم" if ar else "A wallpaper for every day",
                 "اضغط «+ إضافة خلفية» واختر صورة أو فيديو، ثم اختر الأيام: يوم واحد، فترة، تاريخ هجري مثل العيد، "
                 "أو يوم في الأسبوع، وحتى وقت معيّن." if ar else
                 "Press “+ Add wallpaper”, pick a picture or video, then choose when: one day, a date range, an "
                 "Islamic date like Eid, a weekday - even certain hours."),
                ("✨", "استوديو الذكاء" if ar else "AI Studio",
                 "حسّن الصور والفيديوهات حتى 4K أو 8K، أصلح الصور الضعيفة، أو حوّل صورة ثابتة إلى خلفية حيّة بالضباب "
                 "والثلج والمطر." if ar else
                 "Boost pictures and videos up to 4K or 8K, fix low-quality ones, or turn a still picture into a live "
                 "wallpaper with fog, snow or rain."),
                ("🤖", "المساعد الذكي" if ar else "The Assistant",
                 "اربط حسابك في ChatGPT أو غيره، ثم اكتب ما تريد بكلماتك وسيجهّزه لك المساعد." if ar else
                 "Link your ChatGPT (or another AI) account, then just type what you want - the Assistant sets it up."),
                ("⚡", "شغّل الوضع التلقائي" if ar else "Turn on Automatic mode",
                 "فعّل «الوضع التلقائي» في الشريط الجانبي، وسيغيّر WallShell خلفيتك وحده حتى بعد إعادة تشغيل الجهاز. "
                 "كل الإعدادات في ⚙ بالأعلى." if ar else
                 "Switch on “Automatic mode” in the sidebar and WallShell changes your wallpaper by itself - even after a "
                 "restart. Everything else is in ⚙ Settings at the top."),
            ]
            self.i = 0
            self.title("WallShell")
            self.geometry("560x420")
            self.resizable(False, False)
            self.configure(fg_color=BG)
            self.transient(app)
            set_icon(self)
            self.emoji = ctk.CTkLabel(self, text="", font=ctk.CTkFont(size=60))
            self.emoji.pack(pady=(30, 4))
            self.head = ctk.CTkLabel(self, text="", font=ctk.CTkFont(size=24, weight="bold"))
            self.head.pack()
            self.text = ctk.CTkLabel(self, text="", wraplength=470, justify="center", text_color=SUB,
                                     font=ctk.CTkFont(size=14))
            self.text.pack(pady=(12, 0), padx=30)
            self.dots = ctk.CTkLabel(self, text="", text_color=ACCENT, font=ctk.CTkFont(size=18))
            self.dots.pack(side="bottom", pady=(0, 6))
            bar = ctk.CTkFrame(self, fg_color="transparent")
            bar.pack(side="bottom", fill="x", padx=26, pady=12)
            self.next_btn = ctk.CTkButton(bar, text="", width=130, height=38, command=self.next)
            self.next_btn.pack(side="right")
            self.back_btn = ctk.CTkButton(bar, text=T("Back"), width=100, height=38, fg_color="transparent",
                                          border_width=1, text_color=("gray20", "gray85"), command=self.back)
            self.back_btn.pack(side="right", padx=8)
            ctk.CTkButton(bar, text=T("Skip"), width=80, height=38, fg_color="transparent", hover_color=CARD_HOVER,
                          text_color=SUB, command=self.finish).pack(side="left")
            self.protocol("WM_DELETE_WINDOW", self.finish)
            self.show()
            self.after(150, lambda: (self.lift(), self.focus_force()))

        def show(self):
            e, h, t = self.slides[self.i]
            self.emoji.configure(text=e)
            self.head.configure(text=h)
            self.text.configure(text=t)
            self.dots.configure(text="  ".join("●" if k == self.i else "○" for k in range(len(self.slides))))
            last = self.i == len(self.slides) - 1
            self.next_btn.configure(text=T("Let's go!") if last else T("Next") + " →")
            self.back_btn.configure(state="normal" if self.i else "disabled")

        def next(self):
            if self.i == len(self.slides) - 1:
                self.finish()
            else:
                self.i += 1
                self.show()

        def back(self):
            if self.i:
                self.i -= 1
                self.show()

        def finish(self):
            self.app.cfg["intro_done"] = True
            save_config(self.app.cfg)
            self.destroy()

    # ============================================================ settings window
    class SettingsDialog(ctk.CTkToplevel):
        def __init__(self, app):
            super().__init__(app)
            self.app = app
            self.title(T("Settings"))
            self.geometry("680x640")
            self.minsize(620, 560)
            self.configure(fg_color=BG)
            self.transient(app)
            set_icon(self)
            self.after(150, lambda: (self.lift(), self.focus_force()))
            ctk.CTkLabel(self, text="⚙  " + T("Settings"), font=ctk.CTkFont(size=24, weight="bold"),
                         anchor="w").pack(fill="x", padx=24, pady=(18, 6))
            tabs = ctk.CTkTabview(self, fg_color=CARD)
            tabs.pack(fill="both", expand=True, padx=18, pady=(0, 18))
            self._general(tabs.add(T("General")))
            self._wallpaper(tabs.add(T("Wallpaper & video")))
            self._ai(tabs.add(T("AI")))
            self._privacy(tabs.add(T("Privacy & data")))
            self._tools(tabs.add(T("Tools")))
            self._about(tabs.add(T("About")))
            add_help_button(self, "settings")

        # helpers
        def _row(self, parent, label, widget_factory, hint=None):
            row = ctk.CTkFrame(parent, fg_color="transparent")
            row.pack(fill="x", padx=12, pady=7)
            ctk.CTkLabel(row, text=T(label), width=170, anchor="w",
                         font=ctk.CTkFont(weight="bold")).pack(side="left", anchor="n", pady=4)
            col = ctk.CTkFrame(row, fg_color="transparent")
            col.pack(side="left", fill="x", expand=True)
            w = widget_factory(col)
            w.pack(anchor="w")
            if hint:
                ctk.CTkLabel(col, text=T(hint), text_color=SUB, anchor="w", justify="left",
                             wraplength=380).pack(anchor="w", pady=(3, 0))
            return w

        def _button(self, parent, text, cmd, danger=False, primary=False):
            kw = {} if primary else {"fg_color": "transparent", "border_width": 1,
                                      "text_color": ("#B91C1C", "#F87171") if danger else ("gray20", "gray85")}
            return ctk.CTkButton(parent, text=T(text), height=32, command=cmd, **kw)

        # ---- General
        def _general(self, t):
            st = app_settings()
            self.lang = ctk.StringVar(value="العربية" if LANG == "ar" else "English")
            self._row(t, "Language", lambda p: ctk.CTkSegmentedButton(
                p, values=["English", "العربية"], variable=self.lang, command=self._set_lang),
                "The window reopens in the new language.")
            self.theme = ctk.StringVar(value={"dark": T("Dark"), "light": T("Light"),
                                              "system": T("System")}[st.get("theme", "dark")])
            self._row(t, "Theme", lambda p: ctk.CTkSegmentedButton(
                p, values=[T("Dark"), T("Light"), T("System")], variable=self.theme, command=self._set_theme))
            self.clock = ctk.StringVar(value="24h" if st.get("clock24") else "12h")
            self._row(t, "Clock", lambda p: ctk.CTkSegmentedButton(
                p, values=["12h", "24h"], variable=self.clock, command=self._set_clock))
            self._row(t, "Automatic mode", lambda p: ctk.CTkSwitch(
                p, text="", variable=self.app.auto_var, command=self.app.toggle_auto),
                "Runs in the background and starts with Windows.")
            u = current_user()
            self._row(t, "Account", lambda p: self._button(
                p, ("👤  " + u["name"]) if u else "👤  Log in / Sign up", lambda: AccountDialog(self.app)))
            if not IS_PACKAGED:                 # the Store version is already in the Start menu
                self._row(t, "Shortcuts", lambda p: self._button(
                    p, "🖥  Add to desktop & Start menu", self.app.add_shortcuts))

        def _set_lang(self, label):
            self.destroy()
            self.app.set_language(label)

        def _set_theme(self, label):
            key = {T("Dark"): "dark", T("Light"): "light", T("System"): "system"}[label]
            st = app_settings(); st["theme"] = key; save_app_settings(st)
            ctk.set_appearance_mode(key)

        def _set_clock(self, label):
            st = app_settings(); st["clock24"] = label == "24h"; save_app_settings(st)
            self.app.clock24 = st["clock24"]

        # ---- Wallpaper & video
        def _wallpaper(self, t):
            cfg = self.app.cfg
            labels = {"fill": T("Fill"), "fit": T("Fit"), "stretch": T("Stretch"), "center": T("Center"),
                      "span": T("Span")}
            self.style = ctk.StringVar(value=labels.get(cfg.get("style", "fill"), T("Fill")))

            def set_style(label):
                cfg["style"] = {v: k for k, v in labels.items()}[label]
                save_config(cfg)
            self._row(t, "Picture fit", lambda p: ctk.CTkSegmentedButton(
                p, values=list(labels.values()), variable=self.style, command=set_style),
                "How pictures fill your screen. Span stretches one picture across all monitors.")
            self.engine = ctk.StringVar(value=VIDEO_ENGINES.get(cfg.get("video_engine", "auto")))
            self._row(t, "Play videos with", lambda p: ctk.CTkOptionMenu(
                p, values=list(VIDEO_ENGINES.values()), variable=self.engine, width=240,
                command=self.app.set_engine))
            self.layer = ctk.StringVar(value=str(cfg.get("video_layer", 1)))
            self._row(t, "Video method", lambda p: ctk.CTkSegmentedButton(
                p, values=["1", "2", "3", "4"], variable=self.layer, command=self.app.set_layer),
                "If a video stays hidden, try the next number.")
            self.straight = ctk.BooleanVar(value=cfg.get("auto_straighten", True))

            def set_straight():
                cfg["auto_straighten"] = bool(self.straight.get())
                save_config(cfg)
            self._row(t, "Upright pictures", lambda p: ctk.CTkSwitch(
                p, text=T("Turn sideways / upside-down pictures automatically"), variable=self.straight,
                command=set_straight))
            self._row(t, "", lambda p: self._button(p, "↻  " + T("Straighten all my pictures now"),
                                                     self._straighten_all))
            self._row(t, "Repair", lambda p: self._button(p, "🧹  Fix black desktop", self.app.fix_black))

        def _straighten_all(self):
            def work():
                n = straighten_library()
                self.after(0, lambda: (messagebox.showinfo(
                    APP_NAME, T("Pictures turned upright:") + f" {n}", parent=self), self.app.refresh()))
            threading.Thread(target=work, daemon=True).start()

        # ---- AI
        def _ai(self, t):
            self.ai_state = ctk.CTkLabel(t, text="", anchor="w", justify="left", wraplength=560)
            self.ai_state.pack(fill="x", padx=14, pady=(14, 10))
            row = ctk.CTkFrame(t, fg_color="transparent")
            row.pack(fill="x", padx=12)
            self._button(row, "🔌  Connect AI (ChatGPT…)", lambda: AISettingsDialog(self, self._show_ai),
                         primary=True).pack(side="left")
            self._button(row, "Disconnect AI", self._disconnect, danger=True).pack(side="left", padx=10)
            ctk.CTkLabel(t, text=T("AI is optional. WallShell only shares data with an AI service after you allow it."),
                         text_color=SUB, anchor="w", justify="left", wraplength=560).pack(fill="x", padx=14, pady=(14, 0))
            self._show_ai()

        def _show_ai(self):
            s = load_ai_settings()
            if ai_ready(s):
                who = load_chatgpt_record().get("email") if s["provider"] == "chatgpt_login" else ""
                self.ai_state.configure(text=f"✅ {T('Connected')}: {AI_PROVIDERS[s['provider']]['label']}"
                                             + (f"  ·  {who}" if who else "") + f"\n{T('Model')}: {s.get('model') or '—'}",
                                        text_color=GREEN)
            else:
                self.ai_state.configure(text="⚪ " + T("Not connected"), text_color=SUB)

        def _disconnect(self):
            if messagebox.askyesno(APP_NAME, T("Disconnect AI and remove saved sign-ins and keys?"), parent=self):
                disconnect_ai()
                self._show_ai()

        # ---- Privacy & data
        def _privacy(self, t):
            self._row(t, "Agreement", lambda p: self._button(p, "📜  Terms & Privacy", lambda: TermsDialog(self.app)))
            self._row(t, "Your data", lambda p: self._button(p, "📂  Open data folder",
                                                               lambda: os.startfile(DATA) if IS_WINDOWS else None),
                      "Everything WallShell stores is in this folder on your PC.")
            box = self._row(t, "Backup", lambda p: ctk.CTkFrame(p, fg_color="transparent"),
                            "Save your wallpapers (and their pictures/videos) into one file, or bring them back.")
            self._button(box, "⬇  Export backup…", self._export).pack(side="left")
            self._button(box, "⬆  Import backup…", self._import).pack(side="left", padx=8)
            self._row(t, "Cache", lambda p: self._button(p, "🧽  Clear preview images", self._clear_cache),
                      "Frees space. Previews are recreated when needed.")

        def _export(self):
            path = filedialog.asksaveasfilename(parent=self, defaultextension=".zip",
                                                initialfile=f"WallShell backup {dt.date.today()}.zip",
                                                filetypes=[("WallShell backup", "*.zip")])
            if path:
                n = export_backup(path, self.app.cfg)
                messagebox.showinfo(APP_NAME, T("Backup saved ({n} files).", n=n), parent=self)

        def _import(self):
            path = filedialog.askopenfilename(parent=self, filetypes=[("WallShell backup", "*.zip")])
            if not path:
                return
            replace = messagebox.askyesnocancel(APP_NAME, T("Replace your current wallpapers?\n\nYes = replace   ·   No = add to them"),
                                                parent=self)
            if replace is None:
                return
            try:
                n = import_backup(path, self.app.cfg, replace)
                self.app.refresh()
                messagebox.showinfo(APP_NAME, T("Imported {n} wallpapers.", n=n), parent=self)
            except Exception as e:          # noqa: BLE001
                messagebox.showerror(APP_NAME, f"{T('This is not a WallShell backup.')}\n{e}", parent=self)

        def _clear_cache(self):
            shutil.rmtree(THUMBS, ignore_errors=True)
            os.makedirs(THUMBS, exist_ok=True)
            messagebox.showinfo(APP_NAME, T("Done."), parent=self)

        # ---- Tools
        def _tools(self, t):
            self.tools_lbl = ctk.CTkLabel(t, text=tools_status_text(self.app.cfg), anchor="w", justify="left",
                                          wraplength=580)
            self.tools_lbl.pack(fill="x", padx=14, pady=(14, 10))
            row = ctk.CTkFrame(t, fg_color="transparent")
            row.pack(fill="x", padx=12)

            def recheck():
                self.app.recheck_tools()
                self.tools_lbl.configure(text=tools_status_text(self.app.cfg))
            self._button(row, "Check again", recheck).pack(side="left")
            self._button(row, "Locate Livelycu.exe…", self.app.pick_lively).pack(side="left", padx=8)

        # ---- About
        def _about(self, t):
            ctk.CTkLabel(t, text="🐚", font=ctk.CTkFont(size=54)).pack(pady=(24, 0))
            ctk.CTkLabel(t, text=APP_NAME, font=ctk.CTkFont(size=26, weight="bold")).pack()
            ctk.CTkLabel(t, text=T(APP_TAGLINE), text_color=SUB, font=ctk.CTkFont(slant="italic")).pack()
            ctk.CTkLabel(t, text=f"{T('Version')} {APP_VERSION}  ·  {T('Agreement')} v{TERMS_VERSION}",
                         text_color=SUB).pack(pady=(12, 0))
            ctk.CTkLabel(t, text=SUPPORT_EMAIL or "", text_color=SUB).pack()
            if PRIVACY_URL:
                import webbrowser
                ctk.CTkButton(t, text="🔒  " + T("Privacy policy (online)"), height=28, fg_color="transparent",
                              text_color=ACCENT, hover=False,
                              command=lambda: webbrowser.open(PRIVACY_URL)).pack(pady=(4, 0))
            ctk.CTkButton(t, text="👋  " + T("Show the intro again"), height=32,
                          command=lambda: TourDialog(self.app)).pack(pady=(14, 0))
            ctk.CTkButton(t, text="❓  " + T("Show all “How to use” guides again"), height=32, fg_color="transparent",
                          border_width=1, text_color=("gray20", "gray85"),
                          command=lambda: (reset_guides(), messagebox.showinfo(APP_NAME, T("Done."), parent=self))
                          ).pack(pady=(8, 0))

    # ============================================================ main window
    class App(ctk.CTk):
        def __init__(self):
            if IS_WINDOWS:
                try:   # own taskbar identity + icon (not "Python")
                    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("WallShell.App")
                except Exception:           # noqa: BLE001
                    pass
            super().__init__()
            set_icon(self)
            self.ai_history = []
            self.cfg = load_config()
            self.title(APP_NAME)
            self.geometry("1240x780")
            self.minsize(1040, 640)
            self.configure(fg_color=BG)
            self.grid_columnconfigure(1, weight=1)
            self.grid_rowconfigure(0, weight=1)
            self._build_sidebar()
            self._build_main()
            self.refresh()
            self._clock_tick()
            if self.cfg.get("auto"):
                launch_background_now()          # make sure automatic mode is running
            self.welcome = None
            if getattr(self, "skip_welcome", False):
                self.after(300, self._check_terms)
            else:
                self._show_welcome()
            if IS_WINDOWS and not IS_PACKAGED and not self.cfg.get("asked_shortcut"):
                self.after(1500, self._first_run)

        # ---------------------------------------------------------- welcome screen
        def _show_welcome(self):
            """A full-window greeting shown before entering the app."""
            if getattr(self, "welcome", None) is not None and self.welcome.winfo_exists():
                self.welcome.destroy()
            ar = LANG == "ar"
            u = current_user()
            w = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
            w.place(relx=0, rely=0, relwidth=1, relheight=1)
            w.lift()
            self.welcome = w
            mid = ctk.CTkFrame(w, fg_color="transparent")
            mid.place(relx=0.5, rely=0.47, anchor="center")

            ico = ensure_icon()
            if ico:
                try:
                    im = Image.open(ico)
                    im.size = (256, 256)
                    im = im.convert("RGBA").resize((120, 120), Image.LANCZOS)
                    ctk.CTkLabel(mid, text="", image=ctk.CTkImage(im, im, size=(120, 120))).pack()
                except Exception:           # noqa: BLE001
                    ctk.CTkLabel(mid, text="🐚", font=ctk.CTkFont(size=80)).pack()
            ctk.CTkLabel(mid, text=greeting(u) if u else ("أهلًا بك 👋" if ar else "Hi there 👋"),
                         font=ctk.CTkFont(size=38, weight="bold")).pack(pady=(14, 0))
            ctk.CTkLabel(mid, text=("مرحبًا بك في WallShell" if ar else "Welcome to WallShell"),
                         font=ctk.CTkFont(size=18, weight="bold"), text_color=ACCENT).pack(pady=(2, 10))
            intro = ("WallShell يجعل سطح مكتبك ينبض مع كل لحظة: صور وفيديوهات حيّة تتغيّر وحدها حسب اليوم والوقت\n"
                     "والمناسبات مثل العيد واليوم الوطني، مع أدوات ذكية لتحسين الجودة ومساعد يجهّز كل شيء بكلماتك."
                     if ar else
                     "WallShell brings your desktop to life: pictures and live videos that change by themselves\n"
                     "with the day, the time and occasions like Eid and National Day - with smart tools to boost\n"
                     "quality and an Assistant that sets everything up from your own words.")
            ctk.CTkLabel(mid, text=intro, text_color=SUB, font=ctk.CTkFont(size=14), justify="center").pack()

            # what's on your desktop today
            rule, path = resolve(self.cfg, dt.datetime.now())
            if path:
                card = ctk.CTkFrame(mid, fg_color=CARD, corner_radius=14)
                card.pack(pady=(20, 0))
                ctk.CTkLabel(card, text="", image=thumbnail(path, (128, 72))).pack(side="left", padx=12, pady=12)
                info = ctk.CTkFrame(card, fg_color="transparent")
                info.pack(side="left", padx=(0, 18))
                ctk.CTkLabel(info, text=("على سطح مكتبك اليوم" if ar else "On your desktop today"), text_color=SUB,
                             anchor="w", font=ctk.CTkFont(size=12)).pack(fill="x")
                ctk.CTkLabel(info, text=rule["name"] if rule else T("Every-other-day wallpaper"), anchor="w",
                             font=ctk.CTkFont(size=16, weight="bold")).pack(fill="x")
                ctk.CTkLabel(info, text=f"{dt.date.today():%A, %d %B %Y}", text_color=SUB, anchor="w").pack(fill="x")

            btns = ctk.CTkFrame(mid, fg_color="transparent")
            btns.pack(pady=(26, 0))
            if u:
                enter = ctk.CTkButton(btns, text=("الدخول إلى WallShell  ←" if ar else "Enter WallShell  →"),
                                      width=260, height=48, corner_radius=24,
                                      font=ctk.CTkFont(size=17, weight="bold"), command=self._enter_app)
                enter.pack()
                ctk.CTkButton(btns, text=("لست أنت؟ سجّل الخروج" if ar else f"Not {u['name'].split()[0]}? Log out"),
                              fg_color="transparent", hover_color=CARD_HOVER, text_color=SUB, height=28,
                              command=self._welcome_logout).pack(pady=(10, 0))
            else:
                ctk.CTkButton(btns, text=T("👤  Log in / Sign up"), width=260, height=48, corner_radius=24,
                              font=ctk.CTkFont(size=17, weight="bold"),
                              command=lambda: AccountDialog(self)).pack()
                ctk.CTkButton(btns, text=("المتابعة كضيف" if ar else "Continue as guest"), width=260, height=40,
                              corner_radius=20, fg_color="transparent", border_width=1,
                              text_color=("gray20", "gray85"), command=self._enter_app).pack(pady=(10, 0))
            # language switch right on the welcome screen
            lang = ctk.StringVar(value="العربية" if ar else "English")
            ctk.CTkSegmentedButton(w, values=["English", "العربية"], variable=lang,
                                   command=self.set_language).place(relx=1.0, x=-24, y=20, anchor="ne")
            ctk.CTkLabel(w, text=f"{APP_NAME} {APP_VERSION}  ·  {T(APP_TAGLINE)}", text_color=SUB,
                         font=ctk.CTkFont(size=11)).place(relx=0.5, rely=1.0, y=-18, anchor="s")
            self.bind("<Return>", lambda e: self._enter_app() if getattr(self, "welcome", None) else None)

        def _welcome_logout(self):
            logout()
            self.on_account_changed()

        def _enter_app(self):
            if getattr(self, "welcome", None) is not None:
                self.welcome.destroy()
                self.welcome = None
                self.unbind("<Return>")
                self._check_terms()          # agreement first, then the beginner guide (first time)

        def _maybe_tour(self):
            if not self.cfg.get("intro_done"):
                TourDialog(self)

        def _check_terms(self, switched=False):
            if self.cfg.get("terms_accepted") == TERMS_VERSION:
                self.after(400, self._maybe_tour)
                return
            dlg = TermsDialog(self)
            self.wait_window(dlg)
            if dlg.accepted:
                self.after(400, self._maybe_tour)
            if not dlg.accepted and switched and current_user():
                logout()                         # declined for this account: back to guest
                self.on_account_changed()
                return
            if not dlg.accepted:
                messagebox.showinfo(APP_NAME, "You need to accept the Terms of Use and Privacy Policy to use "
                                              "WallShell.\nيجب الموافقة على الشروط وسياسة الخصوصية لاستخدام WallShell.")
                self.destroy()

        def _first_run(self):
            if self.cfg.get("terms_accepted") != TERMS_VERSION or getattr(self, "welcome", None) is not None:
                self.after(1500, self._first_run)       # wait until the terms are accepted
                return
            self.cfg["asked_shortcut"] = True
            save_config(self.cfg)
            if messagebox.askyesno(APP_NAME, "Add WallShell to your desktop and Start menu?\n\n"
                                             "Then you can open it like any other app.", parent=self):
                self.add_shortcuts()

        def add_shortcuts(self):
            ok, msg = create_shortcuts()
            if ok:
                messagebox.showinfo(APP_NAME, "Done! Look for the “WallShell” icon on your desktop "
                                              "and in the Start menu.", parent=self)
            else:
                messagebox.showwarning(APP_NAME, f"Couldn't create the shortcuts:\n{msg}", parent=self)
            self._minute_tick()

        # ---------------------------------------------------------- sidebar
        def _build_sidebar(self):
            sb = ctk.CTkScrollableFrame(self, width=300, corner_radius=0, fg_color=SIDEBAR)
            sb.grid(row=0, column=0, sticky="nsw")
            sb.grid_columnconfigure(0, weight=1)
            brand = ctk.CTkFrame(sb, fg_color="transparent")
            brand.grid(row=0, padx=12, pady=(18, 12), sticky="ew")
            ctk.CTkLabel(brand, text="🐚  " + APP_NAME, font=ctk.CTkFont(size=22, weight="bold"),
                         anchor="w").pack(fill="x")
            ctk.CTkLabel(brand, text=T(APP_TAGLINE), text_color=SUB, anchor="w",
                         font=ctk.CTkFont(size=12, slant="italic")).pack(fill="x", padx=2)

            card = ctk.CTkFrame(sb, fg_color=CARD, corner_radius=16)
            card.grid(row=1, padx=6, sticky="ew")
            ctk.CTkLabel(card, text=T("RIGHT NOW"), text_color=SUB, anchor="w",
                         font=ctk.CTkFont(size=11, weight="bold")).pack(fill="x", padx=16, pady=(14, 0))
            self.today_hijri = ctk.CTkLabel(card, text="", text_color=SUB, anchor="w")
            self.today_hijri.pack(fill="x", padx=16)
            self.today_img = ctk.CTkLabel(card, text="")
            self.today_img.pack(padx=16, pady=(8, 6))
            self.today_name = ctk.CTkLabel(card, text="", font=ctk.CTkFont(size=14, weight="bold"),
                                           wraplength=250)
            self.today_name.pack(padx=16)
            ctk.CTkButton(card, text=T("Apply now"), height=36, command=self.apply_now
                          ).pack(fill="x", padx=16, pady=(10, 16))

            dcard = ctk.CTkFrame(sb, fg_color=CARD, corner_radius=16)
            dcard.grid(row=2, padx=6, pady=12, sticky="ew")
            dcard.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(dcard, text=T("EVERY OTHER DAY"), text_color=SUB, anchor="w",
                         font=ctk.CTkFont(size=11, weight="bold")
                         ).grid(row=0, column=0, columnspan=2, sticky="ew", padx=16, pady=(14, 6))
            self.def_img = ctk.CTkLabel(dcard, text="")
            self.def_img.grid(row=1, column=0, rowspan=2, padx=(16, 10), pady=(0, 14))
            self.def_name = ctk.CTkLabel(dcard, text="", anchor="w", wraplength=110, justify="left")
            self.def_name.grid(row=1, column=1, sticky="sw")
            ctk.CTkButton(dcard, text=T("Change"), width=90, height=28, command=self.edit_default
                          ).grid(row=2, column=1, sticky="nw", pady=(6, 14))

            scard = ctk.CTkFrame(sb, fg_color=CARD, corner_radius=16)
            scard.grid(row=3, padx=6, sticky="ew")
            self.auto_var = ctk.BooleanVar(value=self.cfg.get("auto", False))
            ctk.CTkSwitch(scard, text=T("Automatic mode"), variable=self.auto_var, command=self.toggle_auto,
                          font=ctk.CTkFont(size=14, weight="bold")).pack(fill="x", padx=16, pady=(14, 2))
            ctk.CTkLabel(scard, text=T("Runs in the background and starts with Windows."),
                         text_color=SUB, anchor="w", wraplength=250, justify="left").pack(fill="x", padx=16)
            ctk.CTkButton(scard, text="⚙  " + T("Settings"), height=36,
                          command=lambda: SettingsDialog(self)).pack(fill="x", padx=16, pady=(14, 16))

        # ---------------------------------------------------------- main area
        def _build_main(self):
            main = ctk.CTkFrame(self, fg_color="transparent")
            main.grid(row=0, column=1, sticky="nsew", padx=26, pady=(16, 16))
            main.grid_columnconfigure(0, weight=1)
            main.grid_rowconfigure(3, weight=1)

            # 👤 account + 🌐 language, top right
            top = ctk.CTkFrame(main, fg_color="transparent")
            top.grid(row=0, sticky="ew", pady=(0, 8))
            self.account_btn = ctk.CTkButton(top, text="", height=34, width=180, corner_radius=17,
                                             fg_color=CARD, hover_color=CARD_HOVER,
                                             text_color=("gray10", "gray90"), command=lambda: AccountDialog(self))
            self.hello = ctk.CTkLabel(top, text="", font=ctk.CTkFont(size=16, weight="bold"), anchor="w")
            self.hello.pack(side="left")
            self.account_btn.pack(side="right")
            ctk.CTkButton(top, text="⚙", width=36, height=34, corner_radius=17, fg_color=CARD,
                          hover_color=CARD_HOVER, text_color=("gray10", "gray90"), font=ctk.CTkFont(size=16),
                          command=lambda: SettingsDialog(self)).pack(side="right", padx=(0, 8))
            self.lang_var = ctk.StringVar(value="العربية" if LANG == "ar" else "English")
            ctk.CTkSegmentedButton(top, values=["English", "العربية"], variable=self.lang_var,
                                   command=self.set_language).pack(side="right", padx=10)
            ctk.CTkLabel(top, text="🌐", font=ctk.CTkFont(size=16)).pack(side="right")
            self._show_account()

            head = ctk.CTkFrame(main, fg_color="transparent")
            head.grid(row=1, sticky="ew")
            head.grid_columnconfigure(0, weight=1)
            ctk.CTkLabel(head, text=T("Your wallpapers"), font=ctk.CTkFont(size=26, weight="bold"),
                         anchor="w").grid(row=0, column=0, rowspan=2, sticky="w")
            # 🕒 live clock, top right
            self.clock = ctk.CTkLabel(head, text="", font=ctk.CTkFont(size=30, weight="bold"), anchor="e")
            self.clock.grid(row=0, column=1, sticky="e")
            self.clock_date = ctk.CTkLabel(head, text="", text_color=SUB, anchor="e")
            self.clock_date.grid(row=1, column=1, sticky="e")

            bar = ctk.CTkFrame(main, fg_color="transparent")
            bar.grid(row=2, sticky="ew", pady=(12, 10))
            self.filter = ctk.StringVar(value=T("All"))
            ctk.CTkSegmentedButton(bar, values=[T("All"), T("Pictures"), T("Videos")], variable=self.filter,
                                   command=lambda _: self.refresh()).pack(side="left")
            ctk.CTkButton(bar, text=T("+  Add wallpaper"), height=38, width=170,
                          font=ctk.CTkFont(size=14, weight="bold"),
                          command=lambda: RuleDialog(self, None, self.save_rule)).pack(side="right")
            ctk.CTkButton(bar, text=T("🤖  Assistant"), height=38, width=140,
                          font=ctk.CTkFont(size=14, weight="bold"), fg_color="#059669", hover_color="#047857",
                          command=lambda: AssistantDialog(self)).pack(side="right")
            ctk.CTkButton(bar, text=T("✨  AI Studio"), height=38, width=140,
                          font=ctk.CTkFont(size=14, weight="bold"), fg_color="#7C3AED", hover_color="#6D28D9",
                          command=lambda: StudioDialog(self)).pack(side="right", padx=10)
            self.listbox = ctk.CTkScrollableFrame(main, fg_color="transparent")
            self.listbox.grid(row=3, sticky="nsew")
            self.listbox.grid_columnconfigure(0, weight=1)

        def _show_account(self):
            u = current_user()
            self.account_btn.configure(text=("👤  " + u["name"]) if u else T("👤  Log in / Sign up"))
            if hasattr(self, "hello"):
                self.hello.configure(text=greeting(u))

        def on_account_changed(self):
            """Logged in / out / switched: load that account's wallpapers and settings."""
            activate_from_disk()
            self.cfg = load_config()
            self.ai_history = []
            self.auto_var.set(self.cfg.get("auto", False))
            set_start_with_windows(self.cfg.get("auto", False))
            if self.cfg.get("auto"):
                launch_background_now()
            self._show_account()
            self.refresh()
            _, path = resolve(self.cfg, dt.datetime.now())
            if path:
                self._apply(path)
            if getattr(self, "welcome", None) is not None:
                self._show_welcome()             # update "Hi …" - the user then presses Enter
            else:
                self.after(300, lambda: self._check_terms(switched=True))

        def set_language(self, label):
            global LANG
            LANG = "ar" if label == "العربية" else "en"
            st = app_settings()
            st["lang"] = LANG
            save_app_settings(st)
            self.restart = True                  # rebuild the window in the new language
            self.restart_skip_welcome = getattr(self, "welcome", None) is None
            self.destroy()

        def _clock_tick(self):
            now = dt.datetime.now()
            if getattr(self, "clock24", None) is None:
                self.clock24 = bool(app_settings().get("clock24"))
            self.clock.configure(text=now.strftime("%H:%M:%S") if self.clock24
                                 else now.strftime("%I:%M:%S %p").lstrip("0"))
            self.clock_date.configure(text=f"{now:%A}, {now.day} {now:%B %Y}")
            self.after(1000, self._clock_tick)

        def _minute_tick(self):
            self.after(60_000, lambda: (self.refresh(), self._show_account(), self._minute_tick()))

        def _rule_card(self, row, rule, days, winner):
            card = ctk.CTkFrame(self.listbox, fg_color=CARD, corner_radius=14)
            card.grid(row=row, sticky="ew", pady=6, padx=(0, 8))
            card.grid_columnconfigure(1, weight=1)
            path = media_path(rule.get("file"))
            ok_path = path if path and os.path.exists(path) else None
            ctk.CTkLabel(card, text="", image=thumbnail(ok_path)).grid(row=0, column=0, rowspan=3, padx=12, pady=12)
            name = rule["name"] + ("" if rule.get("enabled", True) else "   (off)")
            ctk.CTkLabel(card, text=name, font=ctk.CTkFont(size=16, weight="bold"), anchor="w"
                         ).grid(row=0, column=1, sticky="sw", pady=(16, 0))
            ctk.CTkLabel(card, text=describe(rule), text_color=SUB, anchor="w"
                         ).grid(row=1, column=1, sticky="w")
            badge = file_info(ok_path) if ok_path else "⚠ Choose a file (✎)"
            when, color = days_text(days)
            if days == 0 and winner is not rule:
                if rule.get("time_on") and not time_matches(rule, dt.datetime.now()):
                    when, color = f"Today at {rule.get('time_start', '00:00')}", ACCENT
                elif winner:
                    when, color = "Today · hidden by “" + winner["name"] + "”", SUB
                else:
                    when, color = "Today", SUB
            elif days == 0:
                when = T("● Showing now")
            info = ctk.CTkFrame(card, fg_color="transparent")
            info.grid(row=2, column=1, sticky="nw", pady=(2, 12))
            ctk.CTkLabel(info, text=badge, text_color=SUB).pack(side="left")
            if when and rule.get("enabled", True) and ok_path:
                ctk.CTkLabel(info, text="   " + when, text_color=color,
                             font=ctk.CTkFont(weight="bold")).pack(side="left")
            btns = ctk.CTkFrame(card, fg_color="transparent")
            btns.grid(row=0, column=2, rowspan=3, padx=14)
            var = ctk.BooleanVar(value=rule.get("enabled", True))
            ctk.CTkSwitch(btns, text="", width=44, variable=var,
                          command=lambda: self.toggle_rule(rule["id"], var.get())).pack(side="left", padx=6)
            for txt, cmd in (("▶", lambda: self.try_rule(rule)),
                             ("✎", lambda: RuleDialog(self, rule, self.save_rule)),
                             ("🗑", lambda: self.delete_rule(rule))):
                ctk.CTkButton(btns, text=txt, width=38, height=34, fg_color="transparent",
                              hover_color=CARD_HOVER, border_width=1, text_color=("gray20", "gray85"),
                              command=cmd).pack(side="left", padx=3)

        # ---------------------------------------------------------- refresh
        def refresh(self):
            today, now = dt.date.today(), dt.datetime.now()
            if HAS_HIJRI:
                h = Gregorian(today.year, today.month, today.day).to_hijri()
                self.today_hijri.configure(text=f"{h.day} {HIJRI_MONTHS[h.month - 1]} {h.year} AH")
            rule, path = resolve(self.cfg, now)
            self.today_img.configure(image=thumbnail(path, (240, 135)))
            self.today_name.configure(text=rule["name"] if rule else
                                      (T("Every-other-day wallpaper") if path else T("Nothing set yet")))
            dpath = media_path(self.cfg.get("default"))
            dok = dpath if dpath and os.path.exists(dpath) else None
            self.def_img.configure(image=thumbnail(dok, (112, 63)))
            self.def_name.configure(text=os.path.basename(dok) if dok else T("Not set"))
            self._show_tools()

            for w in self.listbox.winfo_children():
                w.destroy()
            f = self.filter.get()
            items = []
            for r in self.cfg["rules"]:
                p = media_path(r.get("file"))
                if f == T("Pictures") and (not p or is_video(p)):
                    continue
                if f == T("Videos") and not is_video(p):
                    continue
                items.append((next_occurrence(r, today), r))
            items.sort(key=lambda x: (not x[1].get("enabled", True), x[1] is not rule,
                                      x[0] if x[0] is not None else 9999))
            if not items:
                ctk.CTkLabel(self.listbox, text=T("Nothing here yet — click  “+ Add wallpaper”."),
                             text_color=SUB, font=ctk.CTkFont(size=15)).grid(row=0, pady=60)
            for i, (days, r) in enumerate(items):
                self._rule_card(i, r, days, rule)

        def _show_tools(self):
            def line(ok, good, bad):
                return ("✅ " + good) if ok else ("⚪ " + bad)
            lines = [
                line(os.path.exists(NATIVE_PLAYER), "Native video player (WallShellPlayer.exe)",
                     "Native video player: missing WallShellPlayer.exe"),
                line(find_tool("ffmpeg"), "FFmpeg: built-in video player + video tools",
                     "FFmpeg (videos): winget install Gyan.FFmpeg"),
                line(find_ai_upscaler(), "AI upscaler (Real-ESRGAN)",
                     "AI upscaler: add Real-ESRGAN to the app folder"),
                line(has_numpy_cv2(), "Make it live (numpy + OpenCV)",
                     "Make it live: pip install numpy opencv-python"),
                line(has_ytdlp(), "Links from video sites (yt-dlp)",
                     "Video-site links: pip install yt-dlp"),
                line(find_lively(self.cfg), "Lively Wallpaper", "Lively: optional"),
            ]
            if getattr(self, "tools_lbl", None) is not None:
                self.tools_lbl.configure(text="\n".join(lines))

        # ---------------------------------------------------------- actions
        def recheck_tools(self):
            for t in list(_tool_cache):
                find_tool(t, refresh=True)
            _tool_cache.clear()
            self.refresh()

        def save_rule(self, rule):
            for i, r in enumerate(self.cfg["rules"]):
                if r["id"] == rule["id"]:
                    self.cfg["rules"][i] = rule
                    break
            else:
                self.cfg["rules"].append(rule)
            save_config(self.cfg)
            self.refresh()

        def save_default(self, rule):
            self.cfg["default"] = rule.get("file")
            save_config(self.cfg)
            self.refresh()

        def edit_default(self):
            RuleDialog(self, {"id": "default", "name": "Every other day", "file": self.cfg.get("default"),
                              "kind": "daily"}, self.save_default, is_default=True)

        def delete_rule(self, rule):
            if messagebox.askyesno(APP_NAME, f"Delete “{rule['name']}”?", parent=self):
                self.cfg["rules"] = [r for r in self.cfg["rules"] if r["id"] != rule["id"]]
                save_config(self.cfg)
                self.refresh()

        def toggle_rule(self, rid, on):
            for r in self.cfg["rules"]:
                if r["id"] == rid:
                    r["enabled"] = on
            save_config(self.cfg)
            self.refresh()

        def try_rule(self, rule):
            path = media_path(rule.get("file"))
            if not path or not os.path.exists(path):
                messagebox.showinfo(APP_NAME, "Choose a file for this wallpaper first (✎).", parent=self)
                return
            self._apply(path)

        def apply_now(self):
            _, path = resolve(self.cfg, dt.datetime.now())
            if not path:
                messagebox.showinfo(APP_NAME, "Nothing is set for right now. Add a wallpaper, or "
                                              "set one for every other day.", parent=self)
                return
            self._apply(path)

        def _apply(self, path):
            if getattr(self, "_applying", False):
                return                       # already working on it - ignore extra clicks
            self._applying = True
            self.config(cursor="watch")
            self.today_name.configure(text="⏳ Starting video…" if is_video(path) else "⏳ Applying…")

            def work():
                ok, msg = apply_wallpaper(self.cfg, path)

                def done():
                    self._applying = False
                    self.config(cursor="")
                    self.refresh()
                    if not ok:
                        messagebox.showwarning(APP_NAME, "Couldn't set this wallpaper.\n\n" + msg + (
                            "\n\nFor videos, the easiest fix is installing FFmpeg:\n"
                            "    winget install Gyan.FFmpeg\nthen click “Check again”." if is_video(path) else ""),
                            parent=self)
                self.after(0, done)
            threading.Thread(target=work, daemon=True).start()

        def fix_black(self):
            if not messagebox.askyesno(APP_NAME, "Fix a black desktop?\n\nThis stops all video layers and "
                                       "restarts Windows Explorer — your taskbar and icons blink for a few "
                                       "seconds and open File Explorer windows close. Nothing is deleted.",
                                       parent=self):
                return
            self.today_name.configure(text="⏳ Repairing the desktop…")

            def work():
                repair_desktop()
                _, path = resolve(self.cfg, dt.datetime.now())
                if path and not is_video(path):
                    apply_wallpaper(self.cfg, path)
                self.after(0, self.refresh)
            threading.Thread(target=work, daemon=True).start()

        def set_layer(self, label):
            self.cfg["video_layer"] = int(label)
            save_config(self.cfg)
            _, path = resolve(self.cfg, dt.datetime.now())
            if path and is_video(path):
                self._apply(path)            # restart the current video with the new method

        def set_engine(self, label):
            key = {v: k for k, v in VIDEO_ENGINES.items()}[label]
            self.cfg["video_engine"] = key
            save_config(self.cfg)

        def pick_lively(self):
            path = filedialog.askopenfilename(parent=self, title="Find Livelycu.exe",
                                              filetypes=[("Livelycu", "Livelycu.exe"), ("Programs", "*.exe")])
            if path:
                self.cfg["lively_path"] = path
                save_config(self.cfg)
                self.refresh()

        def toggle_auto(self):
            on = self.auto_var.get()
            self.cfg["auto"] = on
            save_config(self.cfg)
            set_start_with_windows(on)
            if on:
                launch_background_now()
                messagebox.showinfo(APP_NAME, "Automatic mode is ON.\n\nYour wallpaper now changes by "
                                              "itself — even after you close this window and when you "
                                              "restart your PC.", parent=self)

    skip = False
    while True:
        App.skip_welcome = skip
        app = App()
        app.restart = False
        app.mainloop()
        if not getattr(app, "restart", False):
            break
        skip = getattr(app, "restart_skip_welcome", False)


# ============================================================================
# 9. START HERE
# ============================================================================
activate_from_disk()          # use the logged-in account's data (or guest data)

# WallShellAuto.exe is the same program, started by Windows at sign-in (Store startup task)
_AUTO_EXE = FROZEN and os.path.basename(sys.executable).lower().startswith("wallshellauto")

if __name__ == "__main__":
    if "--background" in sys.argv or _AUTO_EXE:
        background_loop()
    elif "--install" in sys.argv:
        install()
    elif "--player" in sys.argv:
        run_player_host(sys.argv[sys.argv.index("--player") + 1])
    else:
        run_gui()
