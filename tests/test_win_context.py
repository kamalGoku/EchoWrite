"""Windows: dictation's "match the text around the cursor" (UI Automation)
reads the focused text box — tried on a real Notepad window.

    .\\venv\\Scripts\\python tests\\test_win_context.py
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tempfile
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

import echowrite_dictate as d      # noqa: E402
import echowrite_win as w          # noqa: E402

ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS" if cond else "FAIL"), name, detail)


VK_CONTROL, VK_END, VK_HOME, VK_LEFT, VK_SHIFT = 0x11, 0x23, 0x24, 0x25, 0x10
TEXT = "Hello world. This is EchoWrite"

tmp = Path(tempfile.mkdtemp()) / "echowrite_context.txt"
tmp.write_text(TEXT, encoding="utf-8")
proc = subprocess.Popen(["notepad.exe", str(tmp)])
user32 = ctypes.windll.user32
hwnd = 0
for _ in range(100):                       # wait for Notepad's window
    time.sleep(0.1)
    hwnd = user32.FindWindowW(None, f"{tmp.name} - Notepad") or user32.FindWindowW("Notepad", None)
    if hwnd:
        break
check("Notepad opened", bool(hwnd))
try:
    user32.ShowWindow(hwnd, 9)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.8)

    t0 = time.perf_counter()
    d.warm_context()
    warm_ms = (time.perf_counter() - t0) * 1000

    w._send_keys((VK_CONTROL, False), (VK_HOME, False), (VK_HOME, True), (VK_CONTROL, True))
    time.sleep(0.3)
    try:                                   # step by step, so a failure says where
        U, uia = d._uia()
        el = uia.GetFocusedElement()
        print("focused:", el.CurrentControlType, repr(el.CurrentClassName), repr(el.CurrentName)[:60],
              "fg:", user32.GetForegroundWindow() == hwnd)
        pat = el.GetCurrentPattern(10014)
        print("TextPattern:", bool(pat))
        if pat:
            tp = pat.QueryInterface(U.IUIAutomationTextPattern)
            sels = tp.GetSelection()
            print("selections:", sels.Length if sels else None)
        pat2 = el.GetCurrentPattern(10024)
        print("TextPattern2:", bool(pat2))
        print("range:", d._caret_range(U, el))
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
    t0 = time.perf_counter()
    ctx = d.text_around_cursor()
    ms = (time.perf_counter() - t0) * 1000
    check("caret at the start: nothing before, the text after",
          ctx is not None and ctx[0] == "" and ctx[2].startswith("Hello world."), f"{ctx!r} {ms:.0f} ms (warm-up {warm_ms:.0f} ms)")

    w._send_keys((VK_CONTROL, False), (VK_END, False), (VK_END, True), (VK_CONTROL, True))
    time.sleep(0.3)
    ctx = d.text_around_cursor()
    check("caret at the end: the text before, nothing after",
          ctx is not None and ctx[0].endswith("This is EchoWrite") and ctx[2] == "", repr(ctx))

    # select the last word (Shift+Left x9 = "EchoWrite")
    w._send_keys((VK_SHIFT, False), *[s for _ in range(9) for s in ((VK_LEFT, False), (VK_LEFT, True))], (VK_SHIFT, True))
    time.sleep(0.3)
    ctx = d.text_around_cursor()
    check("a selection comes back as the selected text",
          ctx is not None and ctx[1] == "EchoWrite" and ctx[0].endswith("This is "), repr(ctx))

    # what dictation does with it: pasted mid-sentence, the final period goes
    if ctx:
        fitted, _ = d.fit_to_context("Hello there.", ctx[0], ctx[2], ctx[1])
        check("fit_to_context uses it (mid-sentence: no final period)", fitted == "Hello there", repr(fitted))
finally:
    proc.kill()
    try:
        os.remove(tmp)
    except OSError:
        pass

print("ALL OK" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
