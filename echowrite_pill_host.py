"""The dictation pill, in its own always-Accessory process (macOS).

    venv/bin/python echowrite_pill_host.py        # spawned by the app (PillHost)

Why a separate process: macOS draws a Regular app's windows only on that app's
own Spaces, and the app turns Regular whenever its main window is open (Dock
icon, Cmd-Tab, a real menu). The pill then vanished over another app's
full-screen window. Switching the whole app to Accessory while the pill showed
fixed that but made EchoWrite's Dock icon and window drop out on every key
press. This process is Accessory from its first line and never changes, so its
panel shows over every Space and the app itself never flips.

stdin protocol, one command per line (the app writes, this reads):
    state <idle|listening|locked|transcribing>
    level <rms>
    flash <seconds> <text>
    close
EOF on stdin (the app quit or crashed) ends the process.
"""
from __future__ import annotations

import sys
import threading


def handle(pill, line: str) -> None:
    cmd, _, rest = line.partition(" ")
    if cmd == "state":
        pill.set_state(rest.strip())
    elif cmd == "level":
        try:
            pill.level(float(rest))
        except ValueError:
            pass
    elif cmd == "flash":
        secs, _, text = rest.partition(" ")
        try:
            pill.flash(text, float(secs))
        except ValueError:
            pill.flash(rest)
    elif cmd == "close":
        pill.close()


def main() -> int:
    from AppKit import NSApplication
    from PyObjCTools import AppHelper

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(1)            # Accessory BEFORE the run loop: never a Dock icon

    from echowrite_dictation import DictationPill
    pill = DictationPill()

    def reader() -> None:
        for raw in sys.stdin:
            AppHelper.callAfter(handle, pill, raw.rstrip("\n"))
        AppHelper.callAfter(AppHelper.stopEventLoop)   # the app is gone

    threading.Thread(target=reader, name="stdin", daemon=True).start()
    AppHelper.runEventLoop(installInterrupt=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
