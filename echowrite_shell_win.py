"""
Windows stand-in for the parts of `rumps` that echowrite_menubar uses, so the
same app controller runs on Windows (stage 3 of docs/windows-port.md).

    import echowrite_shell_win as rumps      # (done in echowrite_menubar on Windows)

Threading model — the same guarantee the macOS app has (everything on one
thread): every callback (menu clicks, timers, window commands, dictation
events) runs on a single "app thread", in order. The tray icon (pystray)
runs on its own thread; the window (pywebview) owns the main thread.

  App, MenuItem, Timer, notification, alert, quit_application — rumps API subset
  call_after(fn, *args)  — run on the app thread (AppHelper.callAfter stand-in)
  call_sync(fn, *args)   — run on the app thread and wait for the result
"""

from __future__ import annotations

import ctypes
import queue
import threading
import traceback
from pathlib import Path

_jobs: queue.Queue = queue.Queue()
_app_thread: threading.Thread | None = None
_icon = None                # pystray.Icon, once running
_app = None                 # the App instance
_on_quit = []               # callables run when the app quits (window destroy, …)


def _worker() -> None:
    while True:
        item = _jobs.get()
        if item is None:
            return
        fn, args, done = item
        try:
            result = fn(*args)
            if done is not None:
                done.append((True, result))
        except Exception as e:  # noqa: BLE001 — one failing callback must not stop the app
            if done is not None:
                done.append((False, e))
            else:
                traceback.print_exc()
        finally:
            if done is not None:
                done_event = getattr(done, "event", None)
                if done_event:
                    done_event.set()


def _ensure_thread() -> None:
    global _app_thread
    if _app_thread is None:
        _app_thread = threading.Thread(target=_worker, name="echowrite-app", daemon=True)
        _app_thread.start()


def call_after(fn, *args) -> None:
    _ensure_thread()
    _jobs.put((fn, args, None))


class _Done(list):
    def __init__(self) -> None:
        super().__init__()
        self.event = threading.Event()


def call_sync(fn, *args, timeout: float = 60.0):
    """Run fn on the app thread and return its result (raise its error)."""
    if threading.current_thread() is _app_thread:
        return fn(*args)
    _ensure_thread()
    done = _Done()
    _jobs.put((fn, args, done))
    if not done.event.wait(timeout):
        raise TimeoutError(f"{getattr(fn, '__name__', fn)} took longer than {timeout:.0f} s")
    ok, value = done[0]
    if not ok:
        raise value
    return value


# ---------------------------------------------------------------------------
# rumps subset
# ---------------------------------------------------------------------------

class MenuItem:
    def __init__(self, title: str, callback=None) -> None:
        self.title = title
        self.callback = callback
        self.state = 0
        self._children: list = []

    def set_callback(self, callback) -> None:
        self.callback = callback            # None = disabled (greyed out)

    def add(self, item) -> None:
        self._children.append(item)
        _refresh_menu()

    def clear(self) -> None:
        self._children = []
        _refresh_menu()

    def _click(self) -> None:
        if self.callback is not None:
            call_after(self.callback, self)


class Timer:
    """rumps.Timer: calls callback(timer) every interval seconds on the app thread."""

    def __init__(self, callback, interval: float) -> None:
        self.callback, self.interval = callback, interval
        self._stop = threading.Event()
        self._thread = None
        self._pending = threading.Event()   # don't pile up ticks if the app thread is busy

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            if not self._pending.is_set():
                self._pending.set()
                call_after(self._fire)

    def _fire(self) -> None:
        self._pending.clear()
        if not self._stop.is_set():
            self.callback(self)

    def stop(self) -> None:
        self._stop.set()

    @property
    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop.is_set()


def _text(m):
    return lambda _item: m.title


def _action(m):
    return lambda _icon, _item: m._click()


def _checked(m):
    return lambda _item: bool(m.state)


def _enabled(m):
    return lambda _item: m.callback is not None


def _submenu(m):
    import pystray
    return pystray.Menu(lambda: _menu_spec(m._children))


def _menu_spec(items):
    """rumps-style nested list -> pystray items (rebuilt each time the menu
    opens, so titles, checkmarks and enabled states are always current).
    pystray checks how many arguments callbacks take, so they're made by the
    small factories above instead of lambdas with captured defaults."""
    import pystray
    out = []
    for it in items:
        if it is None:
            out.append(pystray.Menu.SEPARATOR)
            continue
        if isinstance(it, (list, tuple)):
            parent, children = it[0], it[1]
            parent._children = list(children)
            it = parent
        if it._children:
            out.append(pystray.MenuItem(_text(it), _submenu(it)))
        else:
            out.append(pystray.MenuItem(_text(it), _action(it), checked=_checked(it), enabled=_enabled(it)))
    return out


def _refresh_menu() -> None:
    if _icon is not None:
        try:
            _icon.update_menu()
        except Exception:  # noqa: BLE001
            pass


class App:
    def __init__(self, name: str, title: str = "", quit_button=None, icon: str | None = None) -> None:
        global _app
        _app = self
        self.name = name
        self._title = title
        self._menu: list = []
        self.icon_path = icon

    @property
    def title(self) -> str:
        return self._title

    @title.setter
    def title(self, value: str) -> None:
        self._title = value
        if _icon is not None:               # the tray shows it as the tooltip…
            try:
                _icon.title = f"{self.name} {value}".strip()
            except Exception:  # noqa: BLE001
                pass
            # …and the icon gets a badge, like the Mac menu-bar title: red =
            # recording, amber = paused, blue = transcribing in the background.
            badge = ("rec" if value.startswith("●") else "paused" if value.startswith("⏸")
                     else "busy" if "⋯" in value else None)
            if badge != getattr(self, "_badge", None):
                self._badge = badge
                try:
                    _icon.icon = self._image(badge)
                except Exception:  # noqa: BLE001
                    pass

    @property
    def menu(self):
        return self._menu

    @menu.setter
    def menu(self, items) -> None:
        self._menu = list(items)
        for it in self._menu:               # rumps semantics: nested lists give submenus
            if isinstance(it, (list, tuple)):
                it[0]._children = list(it[1])
        _refresh_menu()

    _BADGES = {"rec": (229, 57, 53, 255), "paused": (245, 166, 35, 255), "busy": (37, 99, 235, 255)}

    def _image(self, badge: str | None = None):
        img = self._base_image()
        if badge in self._BADGES:
            from PIL import ImageDraw
            img = img.convert("RGBA").resize((64, 64))
            d = ImageDraw.Draw(img)
            d.ellipse((36, 36, 63, 63), fill=(255, 255, 255, 255))     # white ring keeps it visible on any taskbar
            d.ellipse((40, 40, 59, 59), fill=self._BADGES[badge])
        return img

    def _base_image(self):
        from PIL import Image, ImageDraw
        if self.icon_path and Path(self.icon_path).exists():
            try:
                return Image.open(self.icon_path)
            except Exception:  # noqa: BLE001
                pass
        try:                                 # the EchoWrite icon (same as the Mac app)
            import echowrite_win
            return echowrite_win.app_icon_image(64)
        except Exception:  # noqa: BLE001
            pass
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((6, 6, 58, 58), fill=(106, 79, 240, 255))
        d.rounded_rectangle((26, 16, 38, 40), radius=6, fill="white")
        d.arc((18, 26, 46, 48), 0, 180, fill="white", width=3)
        d.line((32, 48, 32, 54), fill="white", width=3)
        return img

    def run(self) -> None:
        """Tray icon on its own thread; the main thread runs the window loop
        (echowrite_window_win.run_main_loop) until quit."""
        global _icon
        import pystray
        import echowrite_win
        echowrite_win.set_app_id()           # before any window: taskbar shows EchoWrite, not Python
        _ensure_thread()
        _icon = pystray.Icon("EchoWrite", self._image(), f"{self.name} {self._title}".strip(),
                             menu=pystray.Menu(lambda: _menu_spec(self._menu)))
        _icon.run_detached()
        import echowrite_window_win as win
        win.run_main_loop()                 # blocks until quit_application()


def notification(title: str, subtitle: str, message: str, **_kw) -> None:
    """A tray balloon (no click action on Windows: data= from rumps is ignored)."""
    if _icon is not None:
        try:
            _icon.notify(message or subtitle, f"{title} — {subtitle}" if subtitle and message else (subtitle or title))
        except Exception:  # noqa: BLE001
            pass


def alert(title: str, message: str = "", ok: str | None = None, cancel: str | None = None) -> int:
    """Native message box. Returns 1 for OK / the first button, 0 otherwise."""
    MB_OK, MB_OKCANCEL, MB_TOPMOST, IDOK = 0x0, 0x1, 0x40000, 1
    text = message if not (ok or cancel) else f"{message}\n\n[OK = {ok or 'OK'}, Cancel = {cancel or 'Cancel'}]"
    style = (MB_OKCANCEL if cancel else MB_OK) | MB_TOPMOST
    return 1 if ctypes.windll.user32.MessageBoxW(None, text, title, style) == IDOK else 0


def quit_application() -> None:
    for fn in list(_on_quit):
        try:
            fn()
        except Exception:  # noqa: BLE001
            pass
    if _icon is not None:
        try:
            _icon.stop()
        except Exception:  # noqa: BLE001
            pass
