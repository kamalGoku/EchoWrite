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


_create_lock = threading.Lock()


def _create_window(ui_dir: Path | None = None) -> None:
    """Create the one window. Both the main thread (run_main_loop) and the app
    thread (MainWindow, opened on launch) may get here first; without the lock
    both did, and two WebView2 pages ran — the UI's bridge answered the other
    one, so the visible window never got its config (seen in CI, 2026-12-04)."""
    global _window
    with _create_lock:
        if _window is not None:
            return
        import webview
        ui = ui_dir or Path(__file__).resolve().parent / "ui"
        w = webview.create_window(
            "EchoWrite", url=(ui / "index.html").as_uri(), js_api=_Api(),
            width=1180, height=780, min_size=(920, 600), hidden=True, text_select=True)
        w.events.closing += _on_closing
        w.events.shown += _on_shown
        _window = w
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


# ---------------------------------------------------------------------------
# Floating live transcript (the Mac's LiveTranscriptWindow): a small window
# that stays on top of other apps during a call. Same interface for the
# controller: q.put((label, text, name)), drain(), pending(), type_step(),
# closed, close(). Lines are typed out by the page itself (no Python timer).
# ---------------------------------------------------------------------------

_LIVE_HTML = """<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<style>
 html,body{margin:0;height:100%;background:#16171b;color:#e8e8ea;font:13px/1.5 Consolas,'Cascadia Mono',monospace}
 #t{padding:10px 12px;height:calc(100% - 20px);overflow-y:auto;white-space:pre-wrap;word-wrap:break-word}
 .ME{color:#5b9dff;font-weight:600}.OTHERS{color:#f0a04b;font-weight:600}.muted{color:#8a8b93}
</style></head><body><div id="t"><span class="muted">Listening… lines appear as people speak.</span></div>
<script>
 const t = document.getElementById('t'); let q = [], typing = false, first = true;
 window.addLine = (label, name, text) => { q.push([label, name, text]); if (!typing) step(); };
 function step() {
   if (!q.length) { typing = false; return; }
   typing = true;
   if (first) { t.textContent = ''; first = false; }
   const [label, name, text] = q.shift();
   const lab = document.createElement('span'); lab.className = label; lab.textContent = (name || label) + ': ';
   const body = document.createElement('span'); t.append(lab, body, '\\n');
   let i = 0; const per = Math.max(1, Math.ceil(text.length / 40));
   (function type() {
     body.textContent = text.slice(0, i += per); t.scrollTop = t.scrollHeight;
     if (i < text.length) requestAnimationFrame(type); else step();
   })();
 }
</script></body></html>"""


class LiveWindow:
    def __init__(self) -> None:
        import queue as _queue
        import webview
        self.q: "_queue.Queue" = _queue.Queue()
        self._closed = False
        self._loaded = threading.Event()
        self._win = webview.create_window("EchoWrite — live transcript", html=_LIVE_HTML, width=440, height=320,
                                          min_size=(280, 160), on_top=True, focus=False)
        self._win.events.loaded += self._loaded.set
        self._win.events.closed += self._on_closed

    def _on_closed(self) -> None:
        self._closed = True

    @property
    def closed(self) -> bool:
        return self._closed

    def drain(self) -> None:
        if self._closed or not self._loaded.is_set():
            return                            # lines wait in q until the page is up
        import queue as _queue
        while True:
            try:
                label, line, name = self.q.get_nowait()
            except _queue.Empty:
                break
            try:
                self._win.evaluate_js(f"addLine({json.dumps(label)},{json.dumps(name or '')},{json.dumps(line)})")
            except Exception:  # noqa: BLE001 — the window may be closing
                pass

    def pending(self) -> bool:
        return False                          # the page types the lines itself

    def type_step(self) -> bool:
        return False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._win.destroy()
        except Exception:  # noqa: BLE001
            pass
