"""Windows app shell tests (stage 3): the real app controller built on the
Windows shell (pystray / pywebview stand-ins), driven without opening any
windows or tray icons.

    .\\venv\\Scripts\\python tests\\test_win_app.py
"""

from __future__ import annotations

import json
import sys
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

import echowrite_shell_win as shell        # noqa: E402
import echowrite_menubar as mb             # noqa: E402
import echowrite_win as winplat            # noqa: E402

ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS" if cond else "FAIL"), name, detail)


app = mb.EchoWriteApp()
app._launch_timer.stop()                   # don't open the window in CI
check("controller builds on the Windows shell", isinstance(app, shell.App))
check("defaults: Parakeet (ONNX) for meetings, Right Ctrl shortcut",
      app.settings["engine"] == "parakeet" and app._shortcuts()[0]["label"] == "Right Ctrl",
      f"{app.settings['engine']} / {app._shortcuts()}")
check("system audio = Windows loopback", mb.SYSTEM_TAP_NAME == "Windows system audio")

cfg = shell.call_sync(app.handle_ui, "ready", {})
check("UI 'ready' answers on the app thread", "config" in cfg and "rec" in cfg,
      f"devices: {len(cfg['config']['devices']['mic'])} mics")
check("UI config is JSON-serialisable", bool(json.dumps(cfg)))
pk = cfg["config"]["models"].get("parakeet") or []
check("Parakeet offered as the ONNX build (no MLX v3 model)", len(pk) == 1 and pk[0]["cached"], str(pk)[:160])
items = shell.call_sync(app.handle_ui, "list", {})
check("library lists recordings", isinstance(items, list), f"{len(items)} items")
stats = shell.call_sync(app.handle_ui, "dictationStats", {})
check("dictation stats", isinstance(stats, dict))
# Enhance on Windows = llama.cpp (installed by requirements.txt); not switched on
# here (that would start the ~1 GB model download) — ci.yml evaluates it separately.
check("Enhance offered on Windows (llama-cpp-python installed)", cfg["config"].get("enhanceSupported") is True)

# parity with the Mac (2026-12-04): global hotkeys, wake/unlock warm-up, mute, tray badge
hks = cfg["config"].get("hotkeys") or []
check("global hotkeys registered (Ctrl+Alt+Shift+R/P/M/N)",
      len(hks) == 4 and all(h["ok"] for h in hks) and hks[0]["keys"] == "Ctrl+Alt+Shift+R",
      ", ".join(f"{h['keys']}={'ok' if h['ok'] else 'taken'}" for h in hks))
check("screen-lock check answers (not locked on CI)", winplat.screen_locked() is False)
check("wake/unlock timer runs on Windows", getattr(app, "_meeting_timer", None) is not None)
try:
    import comtypes
    comtypes.CoInitialize()
    was = winplat.output_muted()
    winplat.set_output_muted(not was)
    flipped = winplat.output_muted() == (not was)
    winplat.set_output_muted(was)
    check("speaker mute toggles and is restored", flipped and winplat.output_muted() == was)
except Exception as e:  # noqa: BLE001 — CI runners may have no audio output device
    print(f"SKIP speaker mute (no output device here: {e!r})")
# call detection: Windows' own "mic in use" record (what lights the taskbar mic icon)
import winreg                                          # noqa: E402
import echowrite_meetings as meetings                  # noqa: E402
fake = meetings._MIC_KEY + r"\NonPackaged\C:#Program Files#Zoom#bin#Zoom.exe"
with winreg.CreateKey(winreg.HKEY_CURRENT_USER, fake) as k:
    winreg.SetValueEx(k, "LastUsedTimeStart", 0, winreg.REG_QWORD, 133000000000000000)
    winreg.SetValueEx(k, "LastUsedTimeStop", 0, winreg.REG_QWORD, 0)
try:
    using = meetings.apps_using_mic()
    check("call detection sees an app holding the mic", meetings.meeting_app(using) == "Zoom", str(using)[:120])
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, fake, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "LastUsedTimeStop", 0, winreg.REG_QWORD, 133000000100000000)
    check("…and notices when it lets go", meetings.meeting_app(meetings.apps_using_mic()) is None)
finally:
    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, fake)
img = app._image("rec")
check("tray icon gets a recording badge", img.size == (64, 64) and img.getpixel((50, 50))[0] > 200)

# menu model the tray renders
spec = shell._menu_spec(app.menu)
check("tray menu builds", len(spec) > 5, f"{len(spec)} entries")

# the dictation daemon starts the way the app starts it (piped, no console,
# the app's arguments) and reaches "ready" — model loading stubbed out, CI has none
import subprocess                                                    # noqa: E402
stub = ("import sys, echowrite_dictate as d; d.Dictation.load_model = lambda self: None; "
        "sys.argv = ['echowrite_dictate.py'] + sys.argv[1:]; d.main()")
proc = subprocess.Popen([str(mb.PYTHON), "-c", stub, *app._dictation_args()],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        cwd=str(mb.HERE), env=mb._child_env(PYTHONUNBUFFERED="1"),
                        creationflags=0x08000000)
lines, t_end = [], time.time() + 60
for raw in iter(proc.stdout.readline, b""):
    lines.append(raw.decode("utf-8", "replace").rstrip())
    if "dictation ready" in lines[-1] or time.time() > t_end:
        break
check("dictation daemon reaches 'ready' as the app runs it",
      any("dictation ready" in x for x in lines), " | ".join(lines[-6:]))
try:
    proc.stdin.write(b"q\n"); proc.stdin.flush()
    proc.wait(timeout=10)
except Exception:  # noqa: BLE001
    proc.kill()

# a timer fires on the app thread
fired = []
t = shell.Timer(lambda _t: fired.append(__import__("threading").current_thread().name), 0.05)
t.start()
time.sleep(0.4)
t.stop()
check("timers run on the app thread", fired and all(n == "echowrite-app" for n in fired), str(fired[:3]))

print("ALL OK" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
