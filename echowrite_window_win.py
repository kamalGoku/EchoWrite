"""
Windows main window: the same local web UI (ui/) in pywebview (Edge
WebView2), with the same interface as echowrite_window.MainWindow so the app
controller doesn't care which platform it's on.

  JS -> Python : window.pywebview.api.post(JSON {id, cmd, args})   (app.js picks
                 this when window.webkit isn't there)
  Python -> JS : echowrite._reply(id, ok, payload) / echowrite._event(name, data)

Commands run on the app thread (echowrite_shell_win.call_sync), like every
other callback, so the controller stays single-threaded.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

_window = None                  # the pywebview window (created before the loop starts)
_main_window = None             # the MainWindow wrapper bound to it
_created = threading.Event()


class _Api:
    """Exposed to JS as window.pywebview.api."""

    def post(self, message: str):
        if _main_window is not None:
            _main_window._on_message(message)
        return None


def _create_window(ui_dir: Path | None = None) -> None:
    global _window
    import webview
    ui = ui_dir or Path(__file__).resolve().parent / "ui"
    _window = webview.create_window(
        "EchoWrite", url=(ui / "index.html").as_uri(), js_api=_Api(),
        width=1180, height=780, min_size=(920, 600), hidden=True, text_select=True)
    _window.events.closing += _on_closing
    _window.events.shown += _on_shown
    _created.set()


def _on_shown():
    """Give the window EchoWrite's icon (pywebview would show Python's)."""
    try:
        import echowrite_win
        hwnd = echowrite_win.find_own_window("EchoWrite")
        if hwnd:
            echowrite_win.set_window_icon(hwnd)
    except Exception:  # noqa: BLE001
        pass


def _on_closing():
    """The close button hides the window (the app keeps running in the tray)."""
    import echowrite_shell_win as shell
    if getattr(shell, "_quitting", False):
        return True
    if _window is not None:
        _window.hide()
    if _main_window is not None:
        _main_window.visible = False
    return False                # cancel the close


def run_main_loop() -> None:
    """Main thread: the WebView2 loop. Returns when the app quits."""
    import webview
    import echowrite_shell_win as shell
    port = os.environ.get("ECHOWRITE_DEVTOOLS_PORT")
    if port:        # tests only (tests/e2e_win_ui.py): DevTools on localhost; never on by default
        webview.settings["REMOTE_DEBUGGING_PORT"] = int(port)
    if _window is None:
        _create_window()

    def _destroy():
        shell._quitting = True
        try:
            _window.destroy()
        except Exception:  # noqa: BLE001
            pass
    shell._on_quit.append(_destroy)
    webview.start(gui="edgechromium", debug=bool(__import__("os").environ.get("ECHOWRITE_DEBUG")),
                  private_mode=False)


class MainWindow:
    def __init__(self, ui_dir: Path, read_root: Path, handler, *,
                 on_quit=None, icon_path: Path | None = None) -> None:
        """handler(cmd: str, args: dict) -> JSON-serialisable result."""
        global _main_window
        self._handler = handler
        self._on_quit = on_quit
        self._ready = False
        self._queued: list[str] = []
        self._lock = threading.Lock()
        self.visible = False
        _main_window = self
        if _window is None:
            _create_window(ui_dir)

    def show(self) -> None:
        if _window is not None:
            _window.show()
            try:
                _window.restore()
            except Exception:  # noqa: BLE001
                pass
        self.visible = True

    def _eval(self, js: str) -> None:
        with self._lock:
            if not self._ready:
                self._queued.append(js)
                return
        try:
            _window.evaluate_js(js)
        except Exception as e:  # noqa: BLE001 — the window may be closing
            print(f"window eval failed: {e!r}", file=sys.stderr)

    def push(self, event: str, payload) -> None:
        self._eval(f"window.echowrite&&echowrite._event({json.dumps(event)},{json.dumps(payload)})")

    def _on_message(self, body: str) -> None:
        """Called on a pywebview thread; the command itself runs on the app thread."""
        import echowrite_shell_win as shell
        try:
            msg = json.loads(str(body))
            mid, cmd, args = msg.get("id"), msg.get("cmd"), msg.get("args") or {}
        except (ValueError, AttributeError):
            return
        if cmd == "ready":
            with self._lock:
                self._ready = True
                queued, self._queued = self._queued, []
            for js in queued:
                try:
                    _window.evaluate_js(js)
                except Exception:  # noqa: BLE001
                    pass
        if cmd == "importFiles":
            # The file picker is modal: on the app thread it froze the whole app
            # (tray, timers, other commands) and call_sync gave up after 60 s.
            # Pick here, on this pywebview thread; the app thread only queues.
            try:
                app = sys.modules.get("__main__")          # echowrite_menubar runs as a script
                if not hasattr(app, "choose_media_files"):
                    import echowrite_menubar as app
                cmd, args = "importPaths", {"paths": app.choose_media_files()}
            except Exception as e:  # noqa: BLE001
                print(f"file picker failed: {e!r}", file=sys.stderr)
                cmd, args = "importPaths", {"paths": []}
        try:
            result, ok = shell.call_sync(self._handler, cmd, args), True
        except Exception as e:  # noqa: BLE001 — surface errors to the UI
            result, ok = str(e) or e.__class__.__name__, False
            print(f"ui command {cmd!r} failed: {e!r}", file=sys.stderr)
        try:
            payload = json.dumps(result)
        except (TypeError, ValueError) as e:
            payload, ok = json.dumps(f"internal error: {e}"), False
        self._eval(f"window.echowrite&&echowrite._reply({json.dumps(mid)},{json.dumps(ok)},{payload})")
