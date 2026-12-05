"""
Windows system-wide hotkeys (RegisterHotKey), the same interface as
echowrite_hotkey (Carbon on macOS) so the controller doesn't care:

    hk.HotkeyManager().register(hk.CONTROL | hk.OPTION | hk.CMD, "R", callback)
    hk.describe(mods, "R")  -> "Ctrl+Alt+Shift+R"

The Mac's ⌃⌥⌘ maps to Ctrl+Alt+Shift here (Win-key combos are mostly taken
by Windows itself). RegisterHotKey needs no special permission. The hotkeys
belong to one thread with its own message loop; a press is handed to the app
thread with echowrite_shell_win.call_after, like every other callback.
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
_user32.RegisterHotKey.restype = wintypes.BOOL
_user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
_user32.GetMessageW.restype = wintypes.BOOL
_user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
WM_HOTKEY, WM_APP, WM_QUIT = 0x0312, 0x8000, 0x0012

# Names the controller uses (from the Mac module): ⌃ = Ctrl, ⌥ = Alt, ⌘ -> Shift.
CONTROL, OPTION, CMD, SHIFT = MOD_CONTROL, MOD_ALT, MOD_SHIFT, MOD_SHIFT


def describe(mods: int, key: str) -> str:
    parts = [n for bit, n in ((MOD_CONTROL, "Ctrl"), (MOD_ALT, "Alt"), (MOD_SHIFT, "Shift")) if mods & bit]
    return "+".join(parts + [key.upper()])


class HotkeyManager:
    """Register (mods, key) -> callback; callbacks run on the app thread."""

    def __init__(self) -> None:
        self._callbacks: dict[int, callable] = {}
        self._next_id = 1
        self._requests: list = []          # (id, mods, vk, done_event, result_list)
        self._lock = threading.Lock()
        self._tid = 0
        ready = threading.Event()
        self._thread = threading.Thread(target=self._loop, args=(ready,), name="echowrite-hotkeys", daemon=True)
        self._thread.start()
        if not ready.wait(5):
            raise OSError("hotkey thread didn't start")

    def register(self, mods: int, key: str, callback) -> bool:
        key = key.upper()
        if len(key) != 1 or not key.isalnum():
            return False
        hk_id = self._next_id
        self._next_id += 1
        done, result = threading.Event(), []
        with self._lock:
            self._requests.append((hk_id, mods | MOD_NOREPEAT, ord(key), done, result))
        _user32.PostThreadMessageW(self._tid, WM_APP, 0, 0)
        if not done.wait(5) or not result or not result[0]:
            return False                   # usually: the combo is taken by another app
        self._callbacks[hk_id] = callback
        return True

    def unregister_all(self) -> None:
        with self._lock:
            self._requests.append(("clear", 0, 0, threading.Event(), []))
        _user32.PostThreadMessageW(self._tid, WM_APP, 0, 0)
        self._callbacks.clear()

    def _loop(self, ready: threading.Event) -> None:
        self._tid = _kernel32.GetCurrentThreadId()
        msg = wintypes.MSG()
        _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)   # create this thread's message queue
        ready.set()
        ids: list[int] = []
        while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_APP:
                with self._lock:
                    reqs, self._requests = self._requests, []
                for hk_id, mods, vk, done, result in reqs:
                    if hk_id == "clear":
                        for i in ids:
                            _user32.UnregisterHotKey(None, i)
                        ids.clear()
                    else:
                        ok = bool(_user32.RegisterHotKey(None, hk_id, mods, vk))
                        if ok:
                            ids.append(hk_id)
                        result.append(ok)
                    done.set()
            elif msg.message == WM_HOTKEY:
                cb = self._callbacks.get(int(msg.wParam))
                if cb is not None:
                    import echowrite_shell_win as shell
                    shell.call_after(cb)
