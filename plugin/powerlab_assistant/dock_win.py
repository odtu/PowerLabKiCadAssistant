"""The Windows calls dock.py needs: where KiCad's editor windows are, moving them, and
hearing when the user does.

KiCad's windows belong to another process, so everything sent to them is asynchronous: a busy
KiCad (filling zones, a modal dialog) never blocks the panel. For the same reason the panel is
never made an owned or child window of KiCad's: that would tie the two message loops together,
and a hung panel would hang KiCad.

Rectangles are (left, top, right, bottom) in screen pixels, of the frame the user sees;
Windows' own include about 7 px of invisible border at the sides and the bottom.
"""

import ctypes
import ctypes.wintypes as wt

from . import kicad_window_win as kw

# A copy of its own, so these argtypes don't touch the other modules' ctypes.windll.user32.
user32 = ctypes.WinDLL("user32")
dwmapi = ctypes.WinDLL("dwmapi")

EVENT_FOREGROUND, EVENT_MOVESIZE_END = 0x0003, 0x000B
EVENT_MINIMIZE_START, EVENT_MINIMIZE_END = 0x0016, 0x0017
EVENT_DESTROY, EVENT_SHOW, EVENT_HIDE, EVENT_LOCATION = 0x8001, 0x8002, 0x8003, 0x800B
EVENT_RANGES = ((EVENT_FOREGROUND, EVENT_MINIMIZE_END), (EVENT_DESTROY, EVENT_HIDE),
                (EVENT_LOCATION, EVENT_LOCATION))

HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
NOSIZE, NOMOVE, NOZORDER, NOACTIVATE = 0x1, 0x2, 0x4, 0x10
ASYNC = 0x4000
SW_SHOWNORMAL, SW_SHOWMAXIMIZED = 1, 3
WPF_ASYNC = 4
IN_MOVESIZE = 0x2
GA_ROOTOWNER = 3
FRAME_BOUNDS = 9  # DWMWA_EXTENDED_FRAME_BOUNDS


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


class WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [("length", wt.UINT), ("flags", wt.UINT), ("showCmd", wt.UINT),
                ("ptMinPosition", wt.POINT), ("ptMaxPosition", wt.POINT), ("rcNormalPosition", wt.RECT)]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("flags", wt.DWORD), ("hwndActive", wt.HWND), ("hwndFocus", wt.HWND),
                ("hwndCapture", wt.HWND), ("hwndMenuOwner", wt.HWND), ("hwndMoveSize", wt.HWND),
                ("hwndCaret", wt.HWND), ("rcCaret", wt.RECT)]


WINEVENTPROC = ctypes.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD)

user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND] + [ctypes.c_int] * 4 + [wt.UINT]
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.IsZoomed.argtypes = user32.IsIconic.argtypes = [wt.HWND]
user32.IsWindow.argtypes = user32.IsWindowVisible.argtypes = [wt.HWND]
user32.GetDpiForWindow.argtypes = [wt.HWND]
user32.GetForegroundWindow.restype = wt.HWND
user32.GetAncestor.argtypes, user32.GetAncestor.restype = [wt.HWND, wt.UINT], wt.HWND
user32.MonitorFromWindow.argtypes, user32.MonitorFromWindow.restype = [wt.HWND, wt.DWORD], wt.HANDLE
user32.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.POINTER(MONITORINFO)]
user32.GetWindowPlacement.argtypes = [wt.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
user32.SetWindowPlacement.argtypes = [wt.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetGUIThreadInfo.argtypes = [wt.DWORD, ctypes.POINTER(GUITHREADINFO)]
user32.SetWinEventHook.argtypes = [wt.DWORD, wt.DWORD, wt.HMODULE, WINEVENTPROC, wt.DWORD, wt.DWORD, wt.DWORD]
user32.SetWinEventHook.restype = wt.HANDLE
user32.UnhookWinEvent.argtypes = [wt.HANDLE]
dwmapi.DwmSetWindowAttribute.argtypes = dwmapi.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]


def _tuple(r):
    return r.left, r.top, r.right, r.bottom


def editors(pid, titles):
    """{hwnd: minimized} of that KiCad's editor windows (any KiCad's if 0), topmost first."""
    return {h: bool(user32.IsIconic(h)) for h in kw.top_windows()
            if kw.window_text(h).endswith(titles) and (not pid or kw.window_pid(h) == pid)}


def pid_of(hwnd):
    return kw.window_pid(hwnd)


def exists(hwnd):
    return bool(user32.IsWindow(hwnd))


def foreground():
    """(the window in front, the main window it belongs to)."""
    hwnd = user32.GetForegroundWindow()
    return hwnd, (user32.GetAncestor(hwnd, GA_ROOTOWNER) if hwnd else None)


def zoomed(hwnd):
    return bool(user32.IsZoomed(hwnd))


def moving(hwnd):
    """True while the user drags or resizes the window."""
    info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    thread = user32.GetWindowThreadProcessId(hwnd, None)
    return bool(user32.GetGUIThreadInfo(thread, ctypes.byref(info)) and info.flags & IN_MOVESIZE
                and info.hwndMoveSize == hwnd)


def scale(hwnd):
    return (user32.GetDpiForWindow(hwnd) or 96) / 96


def _monitor(hwnd):
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(info))  # the nearest one
    return info


def work_area(hwnd):
    """The window's display without the taskbar."""
    return _tuple(_monitor(hwnd).rcWork)


def _outer(hwnd):
    rect = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return _tuple(rect)


def frame(hwnd):
    rect = wt.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)) \
            or rect.right <= rect.left:
        return _outer(hwnd)
    return _tuple(rect)


def _borders(hwnd):
    """How far Windows' rectangle reaches past the visible frame on each side."""
    if user32.IsWindowVisible(hwnd) and not zoomed(hwnd) and not user32.IsIconic(hwnd):
        return tuple(o - f for o, f in zip(_outer(hwnd), frame(hwnd)))
    side = round(7 * scale(hwnd))  # hidden or maximized: what a normal window has
    return -side, 0, side, side


def set_frame(hwnd, rect, own=False):
    """Move a window so its visible frame is rect. own: the panel's window, moved at once."""
    left, top, right, bottom = (a + b for a, b in zip(rect, _borders(hwnd)))
    user32.SetWindowPos(hwnd, None, left, top, right - left, bottom - top,
                        NOZORDER | NOACTIVATE | (0 if own else ASYNC))


def placement(hwnd):
    """Where the window is and goes back to when it's no longer maximized."""
    p = WINDOWPLACEMENT(length=ctypes.sizeof(WINDOWPLACEMENT))
    user32.GetWindowPlacement(hwnd, ctypes.byref(p))
    return p


def set_placement(hwnd, p, maximized):
    copy = WINDOWPLACEMENT.from_buffer_copy(p)
    copy.flags, copy.showCmd = WPF_ASYNC, SW_SHOWMAXIMIZED if maximized else SW_SHOWNORMAL
    user32.SetWindowPlacement(hwnd, ctypes.byref(copy))


def unmaximize(hwnd, rect):
    """Make a maximized window a normal one with that visible frame, in one step."""
    info = _monitor(hwnd)
    # A placement counts from the work area's corner, not the screen's.
    dx, dy = info.rcWork.left - info.rcMonitor.left, info.rcWork.top - info.rcMonitor.top
    left, top, right, bottom = (a + b for a, b in zip(rect, _borders(hwnd)))
    p = placement(hwnd)
    p.rcNormalPosition = wt.RECT(left - dx, top - dy, right - dx, bottom - dy)
    set_placement(hwnd, p, False)


def match_title_bar(hwnd):
    """A dark title bar when Windows' apps are dark, as KiCad's is (wx leaves it light)."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            dark = wt.BOOL(not winreg.QueryValueEx(key, "AppsUseLightTheme")[0])
    except OSError:
        return
    dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))  # IMMERSIVE_DARK_MODE


def raise_window(hwnd):
    """Put the panel's window above every normal window without taking the focus. Windows
    ignores HWND_TOP from a program in the background; topmost and back does it."""
    for after in (HWND_TOPMOST, HWND_NOTOPMOST):
        user32.SetWindowPos(hwnd, after, 0, 0, 0, 0, NOMOVE | NOSIZE | NOACTIVATE)


def put_below(hwnd, above, own=False):
    """Put a window right below another one."""
    user32.SetWindowPos(hwnd, above, 0, 0, 0, 0, NOMOVE | NOSIZE | NOACTIVATE | (0 if own else ASYNC))


def watch(pid, callback):
    """Call callback(event, hwnd) on this thread's message loop for that process's windows.
    Returns what unwatch() takes; it also keeps the callback alive."""
    def handler(_hook, event, hwnd, obj, child, _thread, _time):
        if hwnd and not obj and not child:  # windows themselves, not their parts or the cursor
            callback(event, hwnd)

    proc = WINEVENTPROC(handler)
    hooks = [user32.SetWinEventHook(low, high, None, proc, pid, 0, 0) for low, high in EVENT_RANGES]
    return proc, hooks


def unwatch(watched):
    for hook in watched[1]:
        if hook:
            user32.UnhookWinEvent(hook)
