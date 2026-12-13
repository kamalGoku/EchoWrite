"""
App side of local dictation: runs echowrite_dictate.py as a subprocess and
shows the small floating "pill" while you dictate.

Same split as recording: the subprocess owns MLX (main-thread only) and the
keyboard tap; this process only reads its stdout protocol (see the
docstring of echowrite_dictate.py) and draws UI. Events from the reader thread
are hopped onto the main thread with AppHelper.callAfter, so no polling
timer runs while you're not dictating.
"""

from __future__ import annotations

import re
import subprocess
import threading
from pathlib import Path
from typing import Callable

_LINE = re.compile(r"^  dictation (\S+) ?(.*?)\s*$")
IS_WINDOWS = __import__("sys").platform == "win32"


def call_after(fn, *args) -> None:
    """Run fn on the UI thread: AppKit's main thread on macOS, the app thread
    of echowrite_shell_win on Windows."""
    if IS_WINDOWS:
        import echowrite_shell_win as shell
        shell.call_after(fn, *args)
    else:
        from PyObjCTools import AppHelper
        AppHelper.callAfter(fn, *args)


class DictationService:
    def __init__(self, python: Path, script: Path, cwd: Path, log_path: Path,
                 env_fn: Callable[..., dict], on_event: Callable[[str, str], None]) -> None:
        self.python, self.script, self.cwd = python, script, cwd
        self.log_path, self.env_fn, self.on_event = log_path, env_fn, on_event
        self.proc: subprocess.Popen | None = None
        self.args: list[str] = []
        self.status = "off"          # off | starting | ready | error
        self.error = ""
        self.error_notified = False  # an "error" line was already shown to the user
        self._stopping = False

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def ensure(self, args: list[str]) -> None:
        """Run with `args`, restarting only if they changed."""
        if self.running and args == self.args:
            return
        self.stop()
        self.args = list(args)
        self._stopping = False
        self.status, self.error, self.error_notified = "starting", "", False
        self.proc = subprocess.Popen(
            [str(self.python), str(self.script), *args],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            cwd=str(self.cwd), bufsize=-1, env=self.env_fn(PYTHONUNBUFFERED="1"),
            **({"creationflags": 0x08000000} if IS_WINDOWS else {}),   # no console window
        )
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()

    def send(self, line: str) -> bool:
        """One command to the daemon's stdin (see echowrite_dictate._stdin_reader)."""
        if not self.running or self.status != "ready":
            return False
        try:
            self.proc.stdin.write((line + "\n").encode("utf-8"))
            self.proc.stdin.flush()
            return True
        except (BrokenPipeError, OSError):
            return False

    def stop(self) -> None:
        proc, self.proc = self.proc, None
        self.status = "off"
        if proc is None or proc.poll() is not None:
            return
        self._stopping = True
        try:
            proc.stdin.write(b"q\n")
            proc.stdin.flush()
            proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass

        def reap() -> None:                 # off the main thread: never freeze the UI
            try:
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                proc.kill()
        threading.Thread(target=reap, daemon=True).start()

    def _reader(self, proc: subprocess.Popen) -> None:
        with open(self.log_path, "ab") as log:
            for raw in iter(proc.stdout.readline, b""):
                line = raw.decode("utf-8", errors="replace")
                m = _LINE.match(line)
                if m and m.group(1) == "@level":
                    call_after(self._dispatch, proc, "level", m.group(2))
                    continue
                try:
                    log.write(b"[dictation] " + raw)
                    log.flush()
                except OSError:
                    pass
                if m:
                    call_after(self._dispatch, proc, m.group(1), m.group(2))
        rc = proc.wait()
        call_after(self._dispatch, proc, "exited", str(rc))

    def _dispatch(self, proc, kind: str, arg: str) -> None:
        if proc is not self.proc and kind != "exited":
            return                                   # stale line from a replaced process
        if kind == "ready":
            self.status = "ready"
        elif kind == "error":                         # fatal: the daemon exits after it
            self.status, self.error, self.error_notified = "error", arg, True
        elif kind == "exited":
            if proc is not self.proc:
                return
            self.proc = None
            if self._stopping:
                return
            if self.status != "error":
                self.status, self.error = "error", f"Dictation stopped (exit code {arg})"
        self.on_event(kind, arg)


_PILL_VIEW_CLASS = None


def _pill_view_class():
    """NSView subclass that draws the pill, registered once (an Objective-C
    class name must be unique per process)."""
    global _PILL_VIEW_CLASS
    if _PILL_VIEW_CLASS is not None:
        return _PILL_VIEW_CLASS
    import math
    import random
    import time
    from AppKit import (NSAttributedString, NSBezierPath, NSColor, NSFont,
                        NSFontAttributeName, NSForegroundColorAttributeName,
                        NSGraphicsContext, NSMakeRect, NSShadow, NSView)

    BARS = 13
    ENV = [math.exp(-((i - (BARS - 1) / 2) / 3.6) ** 2) for i in range(BARS)]  # taller in the middle

    class EchoWritePillView(NSView):
        def isFlipped(self):  # noqa: N802
            return False

        def setup(self):
            self.mode = "hidden"          # hidden | listening | locked | transcribing | text
            self.text = ""
            self.alpha = 0.0
            self.alpha_target = 0.0
            self.scale = 0.86
            self.cur_w = 64.0
            self.target_w = 64.0
            self.level = 0.0              # smoothed input level 0..1
            self.level_target = 0.0
            self.bars = [0.0] * BARS
            self.jit = [random.uniform(0.85, 1.15) for _ in range(BARS)]
            self.t0 = time.monotonic()
            self.on_hidden = None
            self._attrs = {NSFontAttributeName: NSFont.systemFontOfSize_weight_(12.5, 0.23),
                           NSForegroundColorAttributeName: NSColor.colorWithWhite_alpha_(1.0, 0.92)}
            return self

        # -- model --
        def text_width(self, text):
            return NSAttributedString.alloc().initWithString_attributes_(text, self._attrs).size().width

        def tick_(self, _timer):
            now = time.monotonic()
            t = now - self.t0
            # Time-based easing: each constant is the per-frame factor tuned at
            # 60 fps, scaled to the real gap since the last tick. Fixed per-tick
            # factors made a late NSTimer tick (a busy main thread) show as a
            # stutter; this keeps the motion speed constant whatever the cadence.
            n = min(4.0, max(0.25, (now - getattr(self, "_last_tick", now - 1 / 60)) * 60))
            self._last_tick = now

            def ease(k):
                return 1.0 - (1.0 - k) ** n
            # Target speeds, measured frame by frame from a screen recording of a
            # snappy dictation pill (2026-12-11): it grows in with a ~25 ms time
            # constant (90% in ~60 ms, settled ~90 ms), changes width the same way
            # and shrinks away with ~30 ms (gone in ~100 ms). Ours ran ~2x slower
            # (0.28 / 0.25 / 0.24 per frame = 50-58 ms). 0.487 / 0.426 are those
            # time constants as per-frame factors at 60 fps.
            k_in, k_out = 0.487, 0.426
            k = k_in if self.alpha_target else k_out
            self.alpha += (self.alpha_target - self.alpha) * ease(k)
            self.scale += ((1.0 if self.alpha_target else 0.9) - self.scale) * ease(k)
            self.cur_w += (self.target_w - self.cur_w) * ease(k_in)
            rise = self.level_target > self.level
            self.level += (self.level_target - self.level) * ease(0.5 if rise else 0.12)
            self.level_target *= 0.93 ** n    # decay between level updates
            for i in range(BARS):
                if self.mode in ("listening", "locked"):
                    wave = 0.55 + 0.45 * math.sin(t * 7.5 + i * 0.85) * math.sin(t * 2.3 + i * 0.4)
                    idle = 0.10 + 0.05 * math.sin(t * 3.0 + i * 0.6)      # breathing when quiet
                    target = max(idle, min(1.0, self.level * ENV[i] * self.jit[i] * (0.5 + 0.5 * wave) * 1.15))
                else:
                    target = 0.0
                k = 0.45 if target > self.bars[i] else 0.18
                self.bars[i] += (target - self.bars[i]) * ease(k)
            if self.alpha_target == 0.0 and self.alpha < 0.02:
                self.alpha = 0.0
                if self.on_hidden:
                    self.on_hidden()
            # The fade is the layer's opacity (composited by the GPU), not a
            # repaint: drawRect_ draws at full strength.
            layer = self.layer()
            if layer is not None:
                layer.setOpacity_(self.alpha)
            # Repaint only when something visible moved — a settled text chip
            # needs no 60 fps redraw.
            sig = (self.mode, round(self.scale, 3), round(self.cur_w, 1), self.text,
                   tuple(round(b, 3) for b in self.bars))
            if self.mode in ("listening", "locked", "transcribing") or sig != getattr(self, "_drawn", None):
                self._drawn = sig
                self.setNeedsDisplay_(True)

        # -- drawing --
        def drawRect_(self, _rect):
            if self.alpha <= 0.0:
                return
            # Layer-backed: the layer's opacity does the fade, so draw at full
            # strength (also no darker overlaps mid-fade). No layer → old path.
            A = 1.0 if self.layer() is not None else self.alpha
            b = self.bounds()
            h = 34.0 * self.scale
            w = max(h, self.cur_w * self.scale)
            x = (b.size.width - w) / 2
            y = 14.0 + (34.0 - h) / 2
            ctx = NSGraphicsContext.currentContext()
            ctx.saveGraphicsState()
            sh = NSShadow.alloc().init()
            sh.setShadowBlurRadius_(12.0)
            sh.setShadowOffset_((0, -3))
            sh.setShadowColor_(NSColor.colorWithWhite_alpha_(0.0, 0.35 * A))
            sh.set()
            capsule = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(x, y, w, h), h / 2, h / 2)
            NSColor.colorWithCalibratedRed_green_blue_alpha_(0.07, 0.07, 0.08, 0.92 * A).setFill()
            capsule.fill()
            ctx.restoreGraphicsState()
            NSColor.colorWithWhite_alpha_(1.0, 0.13 * A).setStroke()
            capsule.setLineWidth_(1.0)
            capsule.stroke()

            cy = y + h / 2
            t = time.monotonic() - self.t0
            if self.mode in ("listening", "locked"):
                left = x + 16 * self.scale
                if self.mode == "locked":                       # hands-free: pulsing red dot
                    r = 3.6 * self.scale
                    a = (0.85 + 0.15 * math.sin(t * 4.0)) * A
                    NSColor.colorWithCalibratedRed_green_blue_alpha_(1.0, 0.27, 0.23, a).setFill()
                    NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(left - r, cy - r, 2 * r, 2 * r)).fill()
                bw, gap = 3.0 * self.scale, 3.0 * self.scale
                total = BARS * bw + (BARS - 1) * gap
                bx = x + (w - total) / 2 + (8 * self.scale if self.mode == "locked" else 0)
                NSColor.colorWithWhite_alpha_(1.0, 0.95 * A).setFill()
                for i in range(BARS):
                    bh = max(bw, (3.0 + 17.0 * self.bars[i]) * self.scale)
                    NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                        NSMakeRect(bx + i * (bw + gap), cy - bh / 2, bw, bh), bw / 2, bw / 2).fill()
            elif self.mode == "transcribing":                    # thinking: a wave across 5 dots
                n, d, gap = 5, 4.6 * self.scale, 5.0 * self.scale
                total = n * d + (n - 1) * gap
                bx = x + (w - total) / 2
                for i in range(n):
                    ph = 0.5 + 0.5 * math.sin(t * 6.0 - i * 0.9)
                    dy = 3.5 * self.scale * ph
                    NSColor.colorWithWhite_alpha_(1.0, (0.35 + 0.6 * ph) * A).setFill()
                    NSBezierPath.bezierPathWithOvalInRect_(
                        NSMakeRect(bx + i * (d + gap), cy - d / 2 + dy - 1.5, d, d)).fill()
            elif self.mode == "text" and self.text and self.cur_w > self.target_w * 0.8:
                s = NSAttributedString.alloc().initWithString_attributes_(self.text, self._attrs)
                sz = s.size()
                if sz.width < w - 20:
                    a = min(1.0, A)
                    if a < 1.0:
                        s = NSAttributedString.alloc().initWithString_attributes_(self.text, {
                            NSFontAttributeName: self._attrs[NSFontAttributeName],
                            NSForegroundColorAttributeName: NSColor.colorWithWhite_alpha_(1.0, 0.92 * a)})
                    s.drawAtPoint_((x + (w - sz.width) / 2, cy - sz.height / 2))

    _PILL_VIEW_CLASS = EchoWritePillView
    return _PILL_VIEW_CLASS


class NullPill:
    """Windows until stage 3b: the pill API, doing nothing."""
    state = "idle"

    def set_state(self, state: str) -> None:
        self.state = state

    def level(self, rms: float) -> None:
        pass

    def flash(self, text: str, seconds: float = 2.2) -> None:
        pass

    def close(self) -> None:
        pass


class PillHost:
    """The pill, drawn by echowrite_pill_host.py in its own process (macOS).

    Same API as DictationPill; each call is one line on the host's stdin. The
    host is Accessory for its whole life, so the pill shows over other apps'
    full-screen windows while this app stays Regular with its window open —
    no Dock icon or window dropping out on every key press (which is what
    flipping this app to Accessory while the pill showed did, 2026-12-11).
    A host that died is restarted on the next call."""

    def __init__(self, python: Path, script: Path, cwd: Path, env_fn: Callable[..., dict]) -> None:
        self.python, self.script, self.cwd, self.env_fn = python, script, cwd, env_fn
        self.proc: subprocess.Popen | None = None
        self.state = "idle"
        self._spawn()

    def _spawn(self) -> None:
        self.proc = subprocess.Popen(
            [str(self.python), str(self.script)], stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(self.cwd),
            env=self.env_fn(PYTHONUNBUFFERED="1"))

    def _send(self, line: str) -> None:
        for _ in range(2):                      # one restart if the host died
            if self.proc is None or self.proc.poll() is not None:
                self._spawn()
            try:
                self.proc.stdin.write((line.replace("\n", " ") + "\n").encode("utf-8"))
                self.proc.stdin.flush()
                return
            except (BrokenPipeError, OSError):
                self.proc = None

    def set_state(self, state: str) -> None:
        self.state = state
        self._send(f"state {state}")

    def level(self, rms: float) -> None:
        if self.state in ("listening", "locked"):
            self._send(f"level {rms:.5f}")

    def flash(self, text: str, seconds: float = 2.2) -> None:
        self._send(f"flash {seconds} {text}")

    def close(self) -> None:
        proc, self.proc = self.proc, None
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.stdin.write(b"close\n")
            proc.stdin.close()              # EOF ends the host
        except OSError:
            pass


class DictationPill:
    """The recording indicator: a small dark capsule at the bottom of the
    screen with the mouse. Listening = live waveform bars that follow your
    voice; hands-free adds a pulsing red dot; transcribing = a wave of dots;
    hints/results show as text. Drawn by EchoWritePillView at 60 fps only while
    visible. The panel is non-activating and click-through (the paste must
    land in the app you're typing in) and excluded from screen sharing."""

    WIDTH, HEIGHT, MARGIN = 420.0, 62.0, 26.0
    W_LISTEN, W_LOCKED, W_BUSY = 116.0, 134.0, 80.0

    def __init__(self) -> None:
        from AppKit import NSMakeRect
        self.view = _pill_view_class().alloc().initWithFrame_(
            NSMakeRect(0, 0, self.WIDTH, self.HEIGHT)).setup()
        # Layer-backed: drawing lands in a GPU-composited layer and the fade is
        # the layer's opacity (tick_), instead of repainting the window at 60 fps.
        self.view.setWantsLayer_(True)
        if self.view.layer() is not None:
            self.view.layer().setOpacity_(0.0)
        self.view.on_hidden = self._hidden
        self.panel, self._policy = None, None
        self._make_panel()
        self.timer = None
        self.state = "idle"
        self._gen = 0
        self._flash_until = 0.0

    # -- window plumbing --
    def _make_panel(self) -> None:
        """(Re)create the floating panel. Done again whenever the app's
        activation policy changed since: the main window flips the app between
        Regular and Accessory, and a panel made under the old policy stopped
        showing over other apps' full-screen windows until EchoWrite restarted."""
        from AppKit import NSApp, NSBackingStoreBuffered, NSColor, NSMakeRect, NSPanel
        if self.panel is not None:
            self.panel.setContentView_(None)
            self.panel.orderOut_(None)
        style = (1 << 7)                             # NSWindowStyleMaskNonactivatingPanel (borderless)
        panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, self.WIDTH, self.HEIGHT), style, NSBackingStoreBuffered, False)
        panel.setLevel_(101)                         # above full-screen apps (pop-up menu level)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.clearColor())
        panel.setHasShadow_(False)                   # the view draws its own soft shadow
        panel.setIgnoresMouseEvents_(True)
        panel.setHidesOnDeactivate_(False)
        panel.setReleasedWhenClosed_(False)
        panel.setSharingType_(0)                     # NSWindowSharingNone: not in screen shares
        # all Spaces | stationary | ignores cycle | full-screen auxiliary
        panel.setCollectionBehavior_((1 << 0) | (1 << 4) | (1 << 6) | (1 << 8))
        panel.setContentView_(self.view)
        self.panel, self._policy = panel, NSApp.activationPolicy()

    def _place(self) -> None:
        from AppKit import NSEvent, NSScreen
        mouse = NSEvent.mouseLocation()
        screen = next((s for s in NSScreen.screens()
                       if _contains(s.frame(), mouse)), NSScreen.mainScreen())
        vis = screen.visibleFrame()
        x = vis.origin.x + (vis.size.width - self.WIDTH) / 2
        self.panel.setFrameOrigin_((x, vis.origin.y + self.MARGIN))

    def _start_timer(self) -> None:
        if self.timer is None:
            from AppKit import NSRunLoop, NSRunLoopCommonModes, NSTimer
            # A display link ticks once per screen refresh, in step with it. The
            # fixed 1/60 s NSTimer it replaces judders on a 100 Hz display (60
            # doesn't divide 100, so frames are held 1 or 2 refreshes unevenly);
            # a vsync-driven animation (as in browsers) is what looks smooth.
            # tick_ eases by elapsed time, so any refresh rate is fine.
            if hasattr(self.view, "displayLinkWithTarget_selector_"):     # macOS 14+
                self.timer = self.view.displayLinkWithTarget_selector_(self.view, "tick:")
                # Common modes: keep animating while a menu is open.
                self.timer.addToRunLoop_forMode_(NSRunLoop.currentRunLoop(), NSRunLoopCommonModes)
                return
            self.timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
                1 / 60, self.view, "tick:", None, True)
            NSRunLoop.currentRunLoop().addTimer_forMode_(self.timer, NSRunLoopCommonModes)

    def _hidden(self) -> None:
        if self.view.alpha_target == 0.0:
            self.panel.orderOut_(None)
            if self.timer is not None:
                self.timer.invalidate()
                self.timer = None
            self.view.mode = "hidden"

    def _show(self, mode: str, width: float, text: str = "") -> None:
        v = self.view
        appearing = not self.panel.isVisible() or v.alpha_target == 0.0
        if not self.panel.isVisible():
            from AppKit import NSApp
            if NSApp.activationPolicy() != self._policy:
                self._make_panel()
            self._place()
            v.cur_w, v.scale = width * 0.6, 0.86       # grow in
            self.panel.orderFrontRegardless()
        v.mode, v.text, v.target_w, v.alpha_target = mode, text, width, 1.0
        if appearing:
            v.alpha = max(v.alpha, 0.05)
        self._start_timer()

    def _hide_later(self, delay: float) -> None:
        from PyObjCTools import AppHelper
        self._gen += 1
        gen = self._gen

        def hide():
            if gen == self._gen:
                self.view.alpha_target = 0.0
        AppHelper.callLater(delay, hide)

    # -- API used by echowrite_menubar --
    def set_state(self, state: str) -> None:
        import time
        if state in ("listening", "locked", "transcribing"):
            self._flash_until = 0.0
        self.state = state
        self._gen += 1                               # cancel pending hides
        if state == "listening":
            self._show("listening", self.W_LISTEN)
        elif state == "locked":
            self._show("locked", self.W_LOCKED)
        elif state == "transcribing":
            self.view.level_target = 0.0
            self._show("transcribing", self.W_BUSY)
        elif state == "idle":
            self._hide_later(max(0.12, self._flash_until - time.monotonic()))

    def level(self, rms: float) -> None:
        if self.state in ("listening", "locked"):
            # speech RMS on a laptop/headset mic is ~0.005-0.08; compress to 0..1
            self.view.level_target = max(self.view.level_target, min(1.0, (max(rms, 0.0) / 0.09) ** 0.6))

    def flash(self, text: str, seconds: float = 2.2) -> None:
        import time
        self._flash_until = time.monotonic() + seconds
        self._show("text", min(self.WIDTH - 24, self.view.text_width(text) + 36), text)
        self._hide_later(seconds)

    def close(self) -> None:
        self.view.alpha_target = 0.0
        self._hidden()


def _contains(frame, point) -> bool:
    return (frame.origin.x <= point.x < frame.origin.x + frame.size.width
            and frame.origin.y <= point.y < frame.origin.y + frame.size.height)


# ---------------------------------------------------------------------------
# Stats (stdlib only — the .app bundle has no numpy)
# ---------------------------------------------------------------------------

TYPING_WPM = 40          # average typing speed used for "time saved"
HEATMAP_WEEKS = 12


def read_stats(path: Path) -> list[dict]:
    import json
    out = []
    try:
        with open(path) as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(e, dict):
                    continue
                try:                        # one bad line must not break the Stats view
                    t, words = float(e["t"]), int(e["words"])
                    if not (0 < t < 4.1e9) or words <= 0:
                        continue
                    e.update(t=t, words=words, speech_s=float(e.get("speech_s") or 0),
                             latency_ms=int(e.get("latency_ms") or 0))
                except (KeyError, TypeError, ValueError):
                    continue
                out.append(e)
    except OSError:
        pass
    return out


def dictation_stats(path: Path) -> dict:
    """Aggregates for the Stats → Dictation view."""
    from collections import Counter, defaultdict
    from datetime import date, datetime, timedelta

    entries = read_stats(path)
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    if not entries:
        return {"count": 0}

    words = sum(int(e["words"]) for e in entries)
    timed = [e for e in entries if float(e.get("speech_s") or 0) >= 1.0]
    speech_min = sum(float(e["speech_s"]) for e in timed) / 60.0
    wpm = (sum(int(e["words"]) for e in timed) / speech_min) if speech_min else 0.0
    saved_s = sum(max(0.0, int(e["words"]) / TYPING_WPM * 60
                      - float(e.get("speech_s") or 0) - (e.get("latency_ms") or 0) / 1000)
                  for e in entries)

    by_day: dict = defaultdict(int)
    hours = [0] * 24
    apps: Counter = Counter()
    app_count: Counter = Counter()
    day_count: Counter = Counter()          # per day, for the day card in Stats → Dictation
    day_speech: dict = defaultdict(float)
    day_apps: dict = defaultdict(Counter)
    for e in entries:
        dt = datetime.fromtimestamp(float(e["t"]))
        by_day[dt.date()] += int(e["words"])
        day_count[dt.date()] += 1
        day_speech[dt.date()] += float(e.get("speech_s") or 0)
        day_apps[dt.date()][e.get("app") or "Unknown app"] += int(e["words"])
        hours[dt.hour] += int(e["words"])
        name = e.get("app") or "Unknown app"
        apps[name] += int(e["words"])
        app_count[name] += 1

    def streak(days: set, step: timedelta, start) -> int:
        n, d = 0, start
        if d not in days:                     # today not done yet: streak still alive
            d -= step
        while d in days:
            n, d = n + 1, d - step
        return n

    days = set(by_day)
    longest, run, prev = 0, 0, None
    for d in sorted(days):
        run = run + 1 if prev and d - prev == timedelta(days=1) else 1
        longest, prev = max(longest, run), d
    weeks = {d - timedelta(days=d.weekday()) for d in days}

    first = monday - timedelta(weeks=HEATMAP_WEEKS - 1)
    def cell(d):
        top = day_apps[d].most_common(1) if d in day_apps else []
        return {"date": d.isoformat(), "words": by_day.get(d, 0), "count": day_count.get(d, 0),
                "speechS": round(day_speech.get(d, 0.0), 1), "apps": len(day_apps.get(d, ())),
                "topApp": top[0][0] if top else None}
    heat = [[cell(first + timedelta(weeks=w, days=k)) for k in range(7)] for w in range(HEATMAP_WEEKS)]

    lat = sorted(int(e["latency_ms"]) for e in entries if e.get("latency_ms"))
    pct = (lambda q: lat[min(len(lat) - 1, int(q * len(lat)))]) if lat else (lambda q: 0)
    return {
        "count": len(entries),
        "words": words,
        "wordsToday": by_day.get(today, 0),
        "wordsWeek": sum(v for d, v in by_day.items() if d >= monday),
        "wpm": round(wpm),
        "typingWpm": TYPING_WPM,
        "savedMinutes": saved_s / 60.0,
        "speechMinutes": sum(float(e.get("speech_s") or 0) for e in entries) / 60.0,
        "dailyStreak": streak(days, timedelta(days=1), today),
        "longestStreak": longest,
        "weeklyStreak": streak(weeks, timedelta(weeks=1), monday),
        "apps": [{"name": n, "words": w, "count": app_count[n]} for n, w in apps.most_common(6)],
        "appsUsed": len(apps),
        "hours": hours,
        "heatmap": heat,
        "latencyMedianMs": pct(0.5),
        "latencyP90Ms": pct(0.9),
        "handsFreeShare": round(100 * sum(1 for e in entries if e.get("mode") == "handsfree") / len(entries)),
        "enhancedCount": sum(1 for e in entries if e.get("enhance")),
        "enhanceMedianMs": (sorted(e["llm_ms"] for e in entries if e.get("enhance") and e.get("llm_ms"))
                            or [0])[len([e for e in entries if e.get("enhance") and e.get("llm_ms")]) // 2],
        "since": datetime.fromtimestamp(min(float(e["t"]) for e in entries)).date().isoformat(),
    }
