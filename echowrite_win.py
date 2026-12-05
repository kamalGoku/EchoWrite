"""
Windows side of EchoWrite dictation (stage 2 of the port, docs/windows-port.md).
Everything via ctypes on user32/kernel32 — no extra packages.

  KeyHook        low-level keyboard hook (WH_KEYBOARD_LL) on its own thread with
                 a message loop; feeds the shared ShortcutMatcher, exactly like
                 the macOS KeyTap does with CGEventTap.
  paste_text     put text on the clipboard (excluded from Win+V history and
                 cloud clipboard), Ctrl+V via SendInput, then restore the old
                 clipboard (not if a password manager owned it).
  copy_text, press_return, frontmost_app, play
Key codes are Windows virtual-key codes (VK_*); left/right modifiers are
distinct (VK_LCONTROL / VK_RCONTROL …) in low-level hooks.
"""

from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t
WH_KEYBOARD_LL, HC_ACTION = 13, 0
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP, WM_QUIT = 0x100, 0x101, 0x104, 0x105, 0x12
LLKHF_INJECTED = 0x10
OUR_MARK = 0x6D746370                   # dwExtraInfo on our SendInput events: the hook ignores them
INPUT_KEYBOARD, KEYEVENTF_KEYUP = 1, 0x2
VK_CONTROL, VK_LCONTROL, VK_V, VK_RETURN = 0x11, 0xA2, 0x56, 0x0D
CF_UNICODETEXT, GMEM_MOVEABLE = 13, 0x2


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):     # only to give INPUT its real size
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.EnumClipboardFormats.argtypes = [wintypes.UINT]
user32.EnumClipboardFormats.restype = wintypes.UINT
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wintypes.UINT
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalSize.restype = ctypes.c_size_t
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


# ---------------------------------------------------------------------------
# Keyboard hook
# ---------------------------------------------------------------------------

def make_key_hook(matcher_cls):
    """KeyHook class built on the shared ShortcutMatcher (passed in to avoid an
    import cycle with echowrite_dictate)."""

    class KeyHook(matcher_cls):
        def __init__(self, *a, **kw) -> None:
            super().__init__(*a, **kw)
            self._held: set[int] = set()            # for telling autorepeat from presses
            self._hook = None
            self._thread_id = 0
            self._proc = HOOKPROC(self._hook_proc)  # keep a reference
            self.ready = threading.Event()
            self.error: str | None = None

        def start(self) -> None:
            threading.Thread(target=self._run, name="keyhook", daemon=True).start()
            self.ready.wait(3.0)

        def stop(self) -> None:
            if self._thread_id:
                user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)

        def _run(self) -> None:
            self._thread_id = kernel32.GetCurrentThreadId()
            self._hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, kernel32.GetModuleHandleW(None), 0)
            if not self._hook:
                self.error = f"could not install the keyboard hook (error {ctypes.get_last_error()})"
                self.ready.set()
                return
            self.ready.set()
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
            user32.UnhookWindowsHookEx(self._hook)

        def _hook_proc(self, n_code, w_param, l_param):
            try:
                if n_code == HC_ACTION:
                    kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    if kb.dwExtraInfo == OUR_MARK:
                        return user32.CallNextHookEx(None, n_code, w_param, l_param)
                    # AltGr sends a fake Left Ctrl (scan code 0x21D) before Right Alt.
                    if kb.vkCode == VK_LCONTROL and kb.scanCode == 0x21D:
                        return user32.CallNextHookEx(None, n_code, w_param, l_param)
                    if self.feed(int(kb.vkCode), w_param in (WM_KEYDOWN, WM_SYSKEYDOWN)):
                        return 1                    # swallowed
            except Exception:  # noqa: BLE001 — never break the user's keyboard
                pass
            return user32.CallNextHookEx(None, n_code, w_param, l_param)

        def feed(self, code: int, down: bool) -> bool:
            """One raw key event -> matcher. Returns True to swallow it."""
            repeat = down and code in self._held
            (self._held.add if down else self._held.discard)(code)
            if code in self.modifier_codes:
                if repeat:
                    return False                    # Windows autorepeats held modifiers too
                return self.handle_modifier(code, down)
            return self.handle_key(code, down, repeat)

    return KeyHook


# ---------------------------------------------------------------------------
# Typing: Ctrl+V / Return via SendInput
# ---------------------------------------------------------------------------

def _send_keys(*steps) -> None:
    arr = (INPUT * len(steps))()
    for i, (vk, up) in enumerate(steps):
        arr[i].type = INPUT_KEYBOARD
        arr[i].u.ki = KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP if up else 0, 0, OUR_MARK)
    user32.SendInput(len(steps), arr, ctypes.sizeof(INPUT))


def press_return() -> None:
    _send_keys((VK_RETURN, False), (VK_RETURN, True))


def press_undo() -> None:
    """Ctrl+Z in the focused app (undo AI edit: take back the paste)."""
    _send_keys((VK_CONTROL, False), (0x5A, False), (0x5A, True), (VK_CONTROL, True))


# ---------------------------------------------------------------------------
# Clipboard
# ---------------------------------------------------------------------------

def _fmt(name: str) -> int:
    return user32.RegisterClipboardFormatW(name)


# Formats whose handles aren't HGLOBAL memory (GDI objects etc.): not copyable.
_GDI_FORMATS = {2, 3, 9, 14, 0x80, 0x82, 0x83, 0x8E}


def _open_clipboard() -> bool:
    for _ in range(20):                         # another app may hold it for a moment
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.01)
    return False


def _global_bytes(data: bytes) -> int:
    h = kernel32.GlobalAlloc(GMEM_MOVEABLE, max(1, len(data)))
    p = kernel32.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    kernel32.GlobalUnlock(h)
    return h


def _save_clipboard() -> list[tuple[int, bytes]]:
    saved = []
    if not _open_clipboard():
        return saved
    try:
        fmt = user32.EnumClipboardFormats(0)
        while fmt:
            if fmt not in _GDI_FORMATS:
                h = user32.GetClipboardData(fmt)
                if h:
                    size = kernel32.GlobalSize(h)
                    p = kernel32.GlobalLock(h)
                    if p and size:
                        saved.append((fmt, ctypes.string_at(p, size)))
                    if p:
                        kernel32.GlobalUnlock(h)
            fmt = user32.EnumClipboardFormats(fmt)
    finally:
        user32.CloseClipboard()
    return saved


def _write_clipboard(items: list[tuple[int, bytes]]) -> None:
    if not _open_clipboard():
        return
    try:
        user32.EmptyClipboard()
        for fmt, data in items:
            user32.SetClipboardData(fmt, _global_bytes(data))
    finally:
        user32.CloseClipboard()


def copy_text(text: str) -> None:
    _write_clipboard([(CF_UNICODETEXT, (text + "\0").encode("utf-16-le"))])


def paste_text(text: str):
    """Clipboard + Ctrl+V; returns a function that restores the old clipboard
    (call it ~0.6 s later). The temporary text is kept out of Win+V history
    and cloud clipboard, like the macOS version marks it transient."""
    saved = _save_clipboard()
    exclude = _fmt("ExcludeClipboardContentFromMonitorProcessing")
    sensitive = any(f == exclude for f, _ in saved)   # password managers set this
    _write_clipboard([
        (CF_UNICODETEXT, (text + "\0").encode("utf-16-le")),
        (_fmt("CanIncludeInClipboardHistory"), (0).to_bytes(4, "little")),
        (_fmt("CanUploadToCloudClipboard"), (0).to_bytes(4, "little")),
        (exclude, b"\0"),
    ])
    ours = user32.GetClipboardSequenceNumber()
    _send_keys((VK_CONTROL, False), (VK_V, False), (VK_V, True), (VK_CONTROL, True))

    def restore() -> None:
        if user32.GetClipboardSequenceNumber() != ours:
            return                              # something else wrote meanwhile: leave it
        _write_clipboard([] if sensitive else saved)
    return restore


# ---------------------------------------------------------------------------
# Misc
# ---------------------------------------------------------------------------

def process_image(pid: int) -> str:
    """Executable path of a running process ("" if it isn't running)."""
    h = kernel32.OpenProcess(0x1000, False, int(pid))      # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        code = wintypes.DWORD()
        if kernel32.GetExitCodeProcess(h, ctypes.byref(code)) and code.value != 259:   # STILL_ACTIVE
            return ""
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(len(buf))
        return buf.value if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
    finally:
        kernel32.CloseHandle(h)


def frontmost_app() -> tuple[str, str]:
    """(name, exe path) of the foreground window's process."""
    try:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(pid))
        h = kernel32.OpenProcess(0x1000, False, pid.value)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return "", ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            n = wintypes.DWORD(len(buf))
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                path = buf.value
                return os.path.splitext(os.path.basename(path))[0], path
        finally:
            kernel32.CloseHandle(h)
    except Exception:  # noqa: BLE001
        pass
    return "", ""


_MEDIA = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Media")
SOUNDS = {
    "start": os.path.join(_MEDIA, "Speech On.wav"),
    "stop": os.path.join(_MEDIA, "Speech Off.wav"),
    "lock": os.path.join(_MEDIA, "Speech Sleep.wav"),
    "cancel": os.path.join(_MEDIA, "Speech Misrecognition.wav"),
}


def play(name: str, enabled: bool) -> None:
    path = SOUNDS.get(name)
    if enabled and path and os.path.exists(path):
        import winsound
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)


# ---------------------------------------------------------------------------
# Files and login item (app shell, stage 3)
# ---------------------------------------------------------------------------

class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]


def trash(path: str) -> str | None:
    """Move a file to the Recycle Bin. Returns an error message or None."""
    FO_DELETE, FOF_ALLOWUNDO, FOF_NOCONFIRMATION, FOF_SILENT, FOF_NOERRORUI = 3, 0x40, 0x10, 0x4, 0x400
    op = SHFILEOPSTRUCTW(None, FO_DELETE, os.path.abspath(path) + "\0", None,
                         FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI, False, None, None)
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc or op.fAnyOperationsAborted:
        return f"couldn't move to the Recycle Bin (error {rc})"
    return None


def reveal(path: str) -> None:
    import subprocess
    subprocess.Popen(["explorer", "/select,", os.path.abspath(path)])


def open_path(path: str) -> None:
    os.startfile(path)  # noqa: S606 — opens with the default app, like macOS `open`


_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _endpoint_volume():
    """IAudioEndpointVolume of the default output device (pycaw / comtypes).
    Call from a thread that has initialised COM (comtypes.CoInitialize)."""
    from pycaw.pycaw import AudioUtilities
    dev = AudioUtilities.GetSpeakers()
    ev = getattr(dev, "EndpointVolume", None)            # pycaw >= 2024: a wrapper object
    if ev is not None:
        return ev
    from ctypes import POINTER, cast
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import IAudioEndpointVolume
    return cast(dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None), POINTER(IAudioEndpointVolume))


def output_muted() -> bool:
    return bool(_endpoint_volume().GetMute())


def set_output_muted(muted: bool) -> None:
    _endpoint_volume().SetMute(1 if muted else 0, None)


def screen_locked() -> bool:
    """Is the workstation locked? The input desktop can't be switched to then
    (the lock screen owns it)."""
    try:
        u = ctypes.windll.user32
        u.OpenInputDesktop.restype = ctypes.c_void_p
        h = u.OpenInputDesktop(0, False, 0x0100)          # DESKTOP_SWITCHDESKTOP
        if not h:
            return True
        try:
            return not u.SwitchDesktop(ctypes.c_void_p(h))
        finally:
            u.CloseDesktop(ctypes.c_void_p(h))
    except Exception:  # noqa: BLE001
        return False


def login_item_enabled() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as k:
            winreg.QueryValueEx(k, "EchoWrite")
            return True
    except OSError:
        return False


def set_login_item(enabled: bool, command: str) -> None:
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, "EchoWrite", 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(k, "EchoWrite")
            except OSError:
                pass


# ---------------------------------------------------------------------------
# App icon + taskbar identity (the Mac app's icon, assets/echowrite.png)
# ---------------------------------------------------------------------------

APP_ID = "Kamal.EchoWrite"                 # taskbar grouping: EchoWrite, not "Python"
_ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
ICON_PNG = os.path.join(_ASSETS, "echowrite.png")
ICON_ICO = os.path.join(_ASSETS, "echowrite_win.ico")    # generated (gitignored)
_ICO_SIZES = [(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)]


def app_icon_image(size: int = 256):
    """The icon as a PIL image, cropped to the rounded square (the PNG's
    macOS drop-shadow margin would make it look small and muddy on Windows)."""
    from PIL import Image
    img = Image.open(ICON_PNG).convert("RGBA")
    box = img.getchannel("A").point(lambda a: 255 if a > 200 else 0).getbbox() or (0, 0) + img.size
    side = max(box[2] - box[0], box[3] - box[1])
    cx, cy = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
    img = img.crop((cx - side // 2, cy - side // 2, cx + side // 2, cy + side // 2))
    a = img.getchannel("A").point(lambda v: 0 if v < 200 else v)     # drop the shadow fringe
    img.putalpha(a)
    return img.resize((size, size), Image.LANCZOS)


def ensure_icon() -> str:
    """assets/echowrite.ico (made from the PNG; remade when the PNG changes)."""
    if not os.path.exists(ICON_ICO) or os.path.getmtime(ICON_ICO) < os.path.getmtime(ICON_PNG):
        app_icon_image(256).save(ICON_ICO, sizes=_ICO_SIZES)
    return ICON_ICO


def set_app_id() -> None:
    """Call before any window exists: the taskbar then shows EchoWrite's own
    button and icon instead of grouping it under Python."""
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:  # noqa: BLE001
        pass


def set_window_icon(hwnd: int) -> bool:
    """Title-bar / taskbar / Alt+Tab icon of a window."""
    IMAGE_ICON, LR_LOADFROMFILE, WM_SETICON = 1, 0x10, 0x80
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    try:
        ico = ensure_icon()
    except Exception:  # noqa: BLE001
        return False
    big = user32.LoadImageW(None, ico, IMAGE_ICON, user32.GetSystemMetrics(11), user32.GetSystemMetrics(12),
                            LR_LOADFROMFILE)        # SM_CXICON / SM_CYICON
    small = user32.LoadImageW(None, ico, IMAGE_ICON, user32.GetSystemMetrics(49), user32.GetSystemMetrics(50),
                              LR_LOADFROMFILE)      # SM_CXSMICON / SM_CYSMICON
    if big:
        user32.SendMessageW(hwnd, WM_SETICON, 1, big)
    if small:
        user32.SendMessageW(hwnd, WM_SETICON, 0, small)
    return bool(big or small)


def find_own_window(title: str) -> int:
    """Top-level window of this process with exactly this title (0 if none)."""
    found = []
    pid = os.getpid()
    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        p = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid:
            buf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, buf, 256)
            if buf.value == title:
                found.append(hwnd)
                return False
        return True
    user32.EnumWindows(EnumProc(cb), 0)
    return found[0] if found else 0
