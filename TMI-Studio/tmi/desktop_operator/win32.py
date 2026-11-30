"""Small ctypes layer over user32/shcore for the desktop operator (Windows only).

Everything here is side-effect free except ``set_foreground``, ``send_click`` and ``show_no_activate``.
On non-Windows platforms the helpers return neutral values so the package imports everywhere (tests).
"""
from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes
from pathlib import Path

IS_WINDOWS = os.name == "nt"

if IS_WINDOWS:
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    try:
        shcore = ctypes.windll.shcore
    except OSError:  # pragma: no cover - very old Windows
        shcore = None
    try:  # pointer-sized returns must not be truncated to c_int on 64-bit Python
        user32.MonitorFromWindow.restype = ctypes.c_void_p
        user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.OpenInputDesktop.restype = ctypes.c_void_p
        user32.CloseDesktop.argtypes = [ctypes.c_void_p]
        user32.GetUserObjectInformationW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                                                     wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        user32.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.LPWSTR,
                                                        ctypes.POINTER(wintypes.DWORD)]
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        if shcore is not None:
            shcore.GetDpiForMonitor.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_uint),
                                                ctypes.POINTER(ctypes.c_uint)]
    except Exception:  # noqa: BLE001
        pass
else:  # pragma: no cover - non-Windows import only
    user32 = kernel32 = shcore = None

GA_ROOT = 2
SW_SHOWNOACTIVATE = 4
SW_HIDE = 0
SW_RESTORE = 9
GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOPMOST = 0x00000008
WDA_NONE = 0
WDA_EXCLUDEFROMCAPTURE = 0x11
MONITOR_DEFAULTTONEAREST = 2
DESKTOP_SWITCHDESKTOP = 0x0100


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", wintypes.DWORD),
                ("szDevice", wintypes.WCHAR * 32)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def rect_dict(r: RECT) -> dict:
    return {"left": r.left, "top": r.top, "right": r.right, "bottom": r.bottom,
            "width": r.right - r.left, "height": r.bottom - r.top}


def ensure_dpi_aware() -> str:
    """Per-monitor-v2 awareness so window rects, captures and SendInput all use physical pixels.
    Fails harmlessly when the process already chose an awareness (e.g. the GUI toolkit did)."""
    if not IS_WINDOWS:
        return "n/a"
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
    except Exception:  # noqa: BLE001
        try:
            shcore.SetProcessDpiAwareness(2)
        except Exception:  # noqa: BLE001
            pass
    return dpi_awareness()


def dpi_awareness() -> str:
    if not IS_WINDOWS:
        return "n/a"
    try:
        ctx = user32.GetThreadDpiAwarenessContext()
        val = user32.GetAwarenessFromDpiAwarenessContext(ctypes.c_void_p(ctx))
        return {0: "unaware", 1: "system", 2: "per_monitor"}.get(val, str(val))
    except Exception:  # noqa: BLE001
        return "unknown"


def foreground() -> int:
    return int(user32.GetForegroundWindow() or 0) if IS_WINDOWS else 0


def root_of(hwnd: int) -> int:
    return int(user32.GetAncestor(wintypes.HWND(hwnd), GA_ROOT) or 0) if IS_WINDOWS and hwnd else 0


def is_window(hwnd: int) -> bool:
    return bool(IS_WINDOWS and hwnd and user32.IsWindow(wintypes.HWND(hwnd)))


def is_visible(hwnd: int) -> bool:
    return bool(IS_WINDOWS and hwnd and user32.IsWindowVisible(wintypes.HWND(hwnd)))


def is_minimized(hwnd: int) -> bool:
    return bool(IS_WINDOWS and hwnd and user32.IsIconic(wintypes.HWND(hwnd)))


def title(hwnd: int) -> str:
    if not IS_WINDOWS or not hwnd:
        return ""
    n = user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(wintypes.HWND(hwnd), buf, n + 1)
    return buf.value


def class_name(hwnd: int) -> str:
    if not IS_WINDOWS or not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(wintypes.HWND(hwnd), buf, 256)
    return buf.value


def pid_of(hwnd: int) -> int:
    if not IS_WINDOWS or not hwnd:
        return 0
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return int(pid.value)


def process_path(pid: int) -> str:
    if not IS_WINDOWS or not pid:
        return ""
    h = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
    finally:
        kernel32.CloseHandle(h)
    return ""


def process_name(pid: int) -> str:
    p = process_path(pid)
    return Path(p).name if p else ""


def window_rect(hwnd: int) -> dict:
    if not IS_WINDOWS or not hwnd:
        return rect_dict(RECT(0, 0, 0, 0))
    r = RECT()
    # DWM extended frame bounds = the visible window (GetWindowRect includes invisible resize borders).
    try:
        if ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(r), ctypes.sizeof(r)) == 0:
            return rect_dict(r)
    except Exception:  # noqa: BLE001
        pass
    user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    return rect_dict(r)


def dpi_for_window(hwnd: int) -> int:
    if not IS_WINDOWS or not hwnd:
        return 96
    try:
        return int(user32.GetDpiForWindow(wintypes.HWND(hwnd)) or 96)
    except Exception:  # noqa: BLE001
        return 96


def _monitor_info(hmon) -> dict:
    mi = MONITORINFOEXW()
    mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
    user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
    dpi_x, dpi_y = ctypes.c_uint(96), ctypes.c_uint(96)
    try:
        shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y))
    except Exception:  # noqa: BLE001
        pass
    return {"device": mi.szDevice, "primary": bool(mi.dwFlags & 1), "rect": rect_dict(mi.rcMonitor),
            "work": rect_dict(mi.rcWork), "dpi": int(dpi_x.value), "scale": round(dpi_x.value / 96.0, 2)}


def monitors() -> list[dict]:
    if not IS_WINDOWS:
        return []
    out: list[dict] = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(RECT), wintypes.LPARAM)

    def cb(hmon, _hdc, _rc, _lp):
        try:
            out.append(_monitor_info(hmon))
        except Exception:  # noqa: BLE001
            pass
        return True

    user32.EnumDisplayMonitors(None, None, proto(cb), 0)
    for i, m in enumerate(out):
        m["index"] = i + 1  # mss numbering: 1..n (0 = all monitors)
    return out


def monitor_for_window(hwnd: int) -> dict:
    if not IS_WINDOWS or not hwnd:
        return {}
    hmon = user32.MonitorFromWindow(wintypes.HWND(hwnd), MONITOR_DEFAULTTONEAREST)
    info = _monitor_info(hmon)
    for m in monitors():
        if m["device"] == info["device"]:
            info["index"] = m["index"]
    return info


def virtual_screen() -> dict:
    if not IS_WINDOWS:
        return {"left": 0, "top": 0, "width": 0, "height": 0}
    return {"left": user32.GetSystemMetrics(76), "top": user32.GetSystemMetrics(77),
            "width": user32.GetSystemMetrics(78), "height": user32.GetSystemMetrics(79)}


def desktop_locked() -> bool:
    """True while the workstation is locked / on the secure desktop (UAC, Ctrl+Alt+Del, logon)."""
    if not IS_WINDOWS:
        return False
    try:
        hdesk = user32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
        if not hdesk:
            return True  # input desktop is Winlogon/secure desktop: not accessible to us
        try:
            buf = ctypes.create_unicode_buffer(256)
            needed = wintypes.DWORD()
            user32.GetUserObjectInformationW(hdesk, 2, buf, ctypes.sizeof(buf), ctypes.byref(needed))  # UOI_NAME
            if buf.value and buf.value.lower() != "default":
                return True
        finally:
            user32.CloseDesktop(hdesk)
    except Exception:  # noqa: BLE001
        pass
    return not foreground()


def window_from_point(x: int, y: int) -> int:
    if not IS_WINDOWS:
        return 0
    return root_of(int(user32.WindowFromPoint(wintypes.POINT(int(x), int(y))) or 0))


def cursor_pos() -> tuple[int, int]:
    if not IS_WINDOWS:
        return (0, 0)
    p = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return (p.x, p.y)


def set_foreground(hwnd: int, timeout: float = 2.0) -> bool:
    """Bring a window to the front. Windows only lets the foreground process do that, so we
    momentarily attach to the foreground thread's input (documented workaround), never elevate."""
    if not is_window(hwnd):
        return False
    h = wintypes.HWND(hwnd)
    if is_minimized(hwnd):
        user32.ShowWindow(h, SW_RESTORE)
    if foreground() == hwnd:
        return True
    fg = foreground()
    cur = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(wintypes.HWND(fg), None) if fg else 0
    attached = False
    try:
        if fg_tid and fg_tid != cur:
            attached = bool(user32.AttachThreadInput(cur, fg_tid, True))
        user32.BringWindowToTop(h)
        user32.SetForegroundWindow(h)
        user32.SetFocus(h)
    finally:
        if attached:
            user32.AttachThreadInput(cur, fg_tid, False)
    end = time.monotonic() + timeout
    nudged = False
    while time.monotonic() < end:
        if foreground() == hwnd:
            return True
        if not nudged and time.monotonic() > end - timeout / 2:
            # Foreground lock: a bare Alt tap (documented workaround) lets SetForegroundWindow succeed.
            user32.keybd_event(0x12, 0, 0, 0)
            user32.keybd_event(0x12, 0, 2, 0)
            user32.SetForegroundWindow(h)
            nudged = True
        time.sleep(0.05)
    return foreground() == hwnd


def send_click(x: int, y: int, button: str = "left", double: bool = False) -> None:
    """SendInput absolute click on the virtual desktop (physical pixels; caller is DPI aware)."""
    vs = virtual_screen()
    nx = int(round((x - vs["left"]) * 65535 / max(1, vs["width"] - 1)))
    ny = int(round((y - vs["top"]) * 65535 / max(1, vs["height"] - 1)))
    MOVE, ABS, VDESK = 0x0001, 0x8000, 0x4000
    down, up = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}[button]
    seq = [MOVE | ABS | VDESK, down | ABS | VDESK, up | ABS | VDESK]
    if double:
        seq += [down | ABS | VDESK, up | ABS | VDESK]
    arr = (INPUT * len(seq))()
    for i, flags in enumerate(seq):
        arr[i].type = 0
        arr[i].u.mi = MOUSEINPUT(nx, ny, 0, flags, 0, None)
    user32.SendInput(len(seq), arr, ctypes.sizeof(INPUT))


def show_no_activate(hwnd: int) -> None:
    if IS_WINDOWS and hwnd:
        user32.ShowWindow(wintypes.HWND(hwnd), SW_SHOWNOACTIVATE)


def set_no_activate(hwnd: int, on: bool) -> None:
    if not (IS_WINDOWS and hwnd):
        return
    get = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    setl = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    style = get(wintypes.HWND(hwnd), GWL_EXSTYLE)
    style = (style | WS_EX_NOACTIVATE) if on else (style & ~WS_EX_NOACTIVATE)
    setl(wintypes.HWND(hwnd), GWL_EXSTYLE, style)


def exclude_from_capture(hwnd: int, on: bool = True) -> bool:
    """Win10 2004+: the window is invisible to screen capture (our overlay never appears in shots)."""
    if not (IS_WINDOWS and hwnd):
        return False
    try:
        return bool(user32.SetWindowDisplayAffinity(wintypes.HWND(hwnd), WDA_EXCLUDEFROMCAPTURE if on else WDA_NONE))
    except Exception:  # noqa: BLE001
        return False


def top_level_windows() -> list[int]:
    if not IS_WINDOWS:
        return []
    out: list[int] = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, _l):
        if user32.IsWindowVisible(h) and user32.GetWindowTextLengthW(h) > 0 and not is_cloaked(int(h)):
            out.append(int(h))
        return True

    user32.EnumWindows(proto(cb), 0)
    return out


def is_cloaked(hwnd: int) -> bool:
    """UWP/suspended windows are 'visible' but cloaked by DWM (not on screen)."""
    if not (IS_WINDOWS and hwnd):
        return False
    c = wintypes.DWORD()
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(c), ctypes.sizeof(c))
    except Exception:  # noqa: BLE001
        return False
    return bool(c.value)


def enabled_popup(hwnd: int) -> int:
    """A classic modal dialog owned by ``hwnd`` (GW_ENABLEDPOPUP), or 0."""
    if not (IS_WINDOWS and hwnd):
        return 0
    p = int(user32.GetWindow(wintypes.HWND(hwnd), 6) or 0)
    return p if p and p != hwnd and user32.IsWindowVisible(wintypes.HWND(p)) else 0
