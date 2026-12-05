"""Windows: the floating live transcript window (echowrite_window_win.LiveWindow)
opens on top, shows queued lines with the speaker, and closes.

    .\\venv\\Scripts\\python tests\\test_win_live_window.py
"""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
if sys.platform != "win32":
    print("skipped: Windows only")
    sys.exit(0)

import webview                      # noqa: E402

import echowrite_window_win as ww   # noqa: E402

ok = True
result: dict = {}


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS" if cond else "FAIL"), name, detail, flush=True)


def scenario() -> None:
    try:
        lw = ww.LiveWindow()
        for _ in range(100):
            if lw._loaded.is_set():
                break
            time.sleep(0.1)
        result["loaded"] = lw._loaded.is_set()
        lw.q.put(("ME", "Hello from my side.", None))
        lw.q.put(("OTHERS", "And hello from the call.", "Priya"))
        lw.drain()
        time.sleep(2.0)                                  # let the page type them out
        result["text"] = lw._win.evaluate_js("document.getElementById('t').innerText")
        result["on_top"] = bool(getattr(lw._win, "on_top", False))
        lw.close()
        time.sleep(0.5)
        result["closed"] = lw.closed
    except Exception as e:  # noqa: BLE001
        result["error"] = repr(e)
    finally:
        host.destroy()


host = webview.create_window("host", html="<p>host</p>", hidden=True)
threading.Timer(1.0, scenario).start()
webview.start()

check("no error", "error" not in result, result.get("error", ""))
check("live window loads", result.get("loaded"))
text = result.get("text") or ""
check("shows both lines with the speaker", "ME: Hello from my side." in text and "Priya: And hello from the call." in text, repr(text))
check("stays on top of other apps", result.get("on_top"))
check("closes", result.get("closed"))
print("ALL OK" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
