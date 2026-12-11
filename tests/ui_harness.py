"""UI harness: the real window UI (ui/) in a real browser engine, wired to the
real app controller (EchoWriteApp.handle_ui), in an isolated copy of the app:
synthetic recording, default settings, temp home folder. Nothing of yours is
read or changed.

It visits every view (Recordings, a recording, Record, Stats tabs, Settings,
the delete dialog), fails on any JavaScript error, and writes a screenshot
and the rendered HTML of each step to --out.

    python tests/ui_harness.py --out DIR                  # this platform
    python tests/ui_harness.py --out DIR --app-js OLD.js  # render another app.js
    python tests/ui_harness.py --out DIR --as-windows     # on a Mac: preview the
                                                          # Windows wording/controls

Browser: Google Chrome on macOS, Microsoft Edge on Windows (the engine of the
Windows app's WebView2). Needs `pip install playwright` (dev only; no
browser download — it uses the installed one).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
# A "slow tab" UI log line counts as an error only past this — a real stall,
# not a slow CI runner (see handle()).
SLOW_TAB_ERROR_MS = 3000

STEPS = [  # (name, how to get there)
    ("recordings", "nav:recordings"),
    ("detail", "open-first"),
    ("delete-dialog", "click:[data-d='trash']"),
    ("record", "nav:live"),
    ("stats-dictation", "nav:stats|tab:dictation"),
    ("stats-meetings", "tab:meetings"),
    ("settings", "nav:settings"),
    ("dictation-page", "nav:dictation"),
    ("dictionary-page", "nav:dictionary"),
    ("voices-page", "nav:voices"),
]

TRANSCRIPT = """# 2026-11-01 10:00:00
[10:00:01 / 00:01] ME: Good morning, thanks for joining the planning call.
[10:00:04 / 00:04] OTHERS: Morning. Shall we start with the release dates?
[10:00:08 / 00:08] ME: Yes. The beta goes out on Friday and the final build next Thursday.
[10:00:13 / 00:13] OTHERS: Great, I will share the checklist after this meeting.
"""


def make_copy(app_js: Path | None) -> Path:
    root = Path(tempfile.mkdtemp(prefix="echowrite_ui_")).resolve()
    app = root / "app"
    files = subprocess.run(["git", "-C", str(REPO), "ls-files"], capture_output=True, text=True,
                           check=True).stdout.split("\n")
    for f in filter(None, files):
        src = REPO / f
        if src.is_file() and not f.startswith(("tests/", ".github/", "docs/")):
            (app / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, app / f)
    if app_js is not None:
        shutil.copy2(app_js, app / "ui" / "app.js")
    rec = app / "recordings"
    rec.mkdir()
    with wave.open(str(rec / "meeting_20261101_100000.wav"), "wb") as w:   # 16 s of silence
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\0\0\0\0" * 16000 * 16)
    (rec / "meeting_20261101_100000.transcript.txt").write_text(TRANSCRIPT, encoding="utf-8")
    when = time.mktime((2026, 11, 1, 10, 0, 16, 0, 0, -1))   # fixed dates: comparable renders
    for f in rec.iterdir():
        os.utime(f, (when, when))
    # Dictation stats (counts only, like the real file): ~2 months, seeded, relative
    # to now so the activity grid and the day card have something to show.
    import random
    lt = time.localtime()
    midnight = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))   # not "now": two renders must match
    r, lines = random.Random(7), []
    for day in range(70, 0, -1):
        if r.random() < 0.45:
            continue
        for _ in range(r.randint(1, 9)):
            t = midnight - day * 86400 + r.randint(8 * 3600, 22 * 3600)
            w = r.randint(4, 90)
            lines.append(json.dumps({"t": round(t, 1), "words": w, "speech_s": round(w / 2.4, 2), "latency_ms": r.randint(300, 1400),
                                     "app": r.choice(["Slack", "Notes", "Mail", "Safari", "Code"]), "bundle": "", "mode": "ptt",
                                     "enhance": True, "enhanced": r.random() < 0.6, "llm_ms": r.randint(150, 700)}))
    (app / "dictation_stats.jsonl").write_text("\n".join(lines) + "\n")
    hist = app / "dictation_history"                  # two kept dictations for the History tab
    hist.mkdir()
    for i, (pasted, plain, heard, enh) in enumerate([
            ("Let's meet at 6 pm.", "Let's meet at five P. M. Actually make it six.",
             "Let's meet at five P. M. actually make it six.", True),
            ("Thanks, see you tomorrow.", "Thanks, see you tomorrow.", "Thanks, see you tomorrow.", False)]):
        hid = f"20261101_09{30 + i:02d}00_000"
        with wave.open(str(hist / f"{hid}.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\0\0" * 16000)
        (hist / f"{hid}.json").write_text(json.dumps({"id": hid, "t": midnight - 86400 + 9 * 3600 + i * 60, "app": "Slack",
            "words": len(pasted.split()), "pasted": pasted, "plain": plain, "heard": heard, "enhanced": enh}))
    home = root / "home"
    home.mkdir()
    return app


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--app-js", type=Path, default=None)
    ap.add_argument("--as-windows", action="store_true")
    ap.add_argument("--step", action="append", default=[],
                    help="extra NAME=ACTIONS step after the standard ones, e.g. day=nav:stats|tab:dictation|click:i.hm.l4")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    app_dir = make_copy(a.app_js.resolve() if a.app_js else None)
    home = app_dir.parent / "home"
    os.environ["HOME"] = os.environ["USERPROFILE"] = str(home)
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.chdir(app_dir)
    sys.path.insert(0, str(app_dir))
    import echowrite_menubar as mb                     # noqa: E402 — the copy, with temp home
    assert Path(mb.HERE).resolve() == app_dir, mb.HERE

    app = mb.EchoWriteApp()
    app._launch_timer.stop()
    events: list = []

    class FakeWindow:                                  # stands in for the WebView window
        def push(self, event, payload):
            events.append((event, payload))

        def show(self):
            pass

    app.main_window = FakeWindow()
    errors: list[str] = []
    notes: list[str] = []

    def handle(cmd: str, args: dict):
        if cmd == "log":                                # the UI reports its own JS errors this way
            msg = str(args.get("msg"))
            # "slow tab A -> B: N ms" (ui/app.js, > 120 ms) is a timing diagnostic
            # for the real app, not a rendering error: CI's macOS runner crosses
            # 120 ms on its own and failed every run on it (2026-12-11). Shown as
            # a note; only a real stall (> SLOW_TAB_ERROR_MS) still fails.
            m = re.match(r"slow tab .*?: (\d+) ms", msg)
            if m and int(m.group(1)) <= SLOW_TAB_ERROR_MS:
                notes.append(f"ui log: {msg}")
            else:
                errors.append(f"ui log: {msg}")
            return None
        if mb.IS_WINDOWS:
            import echowrite_shell_win as shell
            res = shell.call_sync(app.handle_ui, cmd, args)
        else:
            res = app.handle_ui(cmd, args)
        if a.as_windows and isinstance(res, dict) and "config" in res or cmd == "getConfig":
            cfg = res["config"] if cmd != "getConfig" else res
            as_windows(cfg)
        return res

    def as_windows(cfg: dict) -> None:
        cfg["platform"], cfg["enhanceSupported"], cfg["hotkeys"] = "windows", False, []
        cfg["models"].pop("parakeet", None)
        cfg["settings"]["engine"] = "whisper"
        if cfg["settings"]["model"] not in {m["id"] for m in cfg["models"]["whisper"]}:
            cfg["settings"]["model"] = cfg["models"]["whisper"][0]["id"]
        cfg["devices"]["systemName"] = "Windows system audio"
        cfg["devices"]["systemPresent"] = True
        d = cfg["dictation"]
        d["shortcuts"], d["shortcut"] = ["Right Ctrl"], "Right Ctrl"   # (simulation; CI renders the real thing)
        d["gestures"] = [{"label": g["label"], "keys": g["keys"].replace("fn", "Right Ctrl")
                          .replace("⌃⌘V", "Ctrl+Alt+V").replace("⌃⌘C", "Ctrl+Alt+C")} for g in d["gestures"]]

    def host(msg: str) -> dict:
        m = json.loads(msg)
        try:
            payload, ok = handle(m["cmd"], m.get("args") or {}), True
            json.dumps(payload)
        except Exception as e:  # noqa: BLE001
            payload, ok = str(e) or e.__class__.__name__, False
            if m["cmd"] not in ("trashPreview",):
                errors.append(f"command {m['cmd']} failed: {payload}")
        return {"id": m["id"], "ok": ok, "payload": payload}

    from playwright.sync_api import sync_playwright
    snaps: dict = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge" if mb.IS_WINDOWS else "chrome")
        page = browser.new_page(viewport={"width": 1180, "height": 800}, device_scale_factor=1)
        page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
        page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))
        page.expose_function("__host", host)
        page.add_init_script("""
          window.webkit = {messageHandlers: {echowrite: {postMessage: (m) =>
            window.__host(m).then((r) => window.echowrite._reply(r.id, r.ok, r.payload))}}};
        """)
        from datetime import datetime
        page.clock.set_fixed_time(datetime(2026, 11, 2, 9, 30))   # "Now · 9:30": comparable renders
        page.goto((app_dir / "ui" / "index.html").as_uri())
        page.wait_for_selector("#nav button", timeout=15000)

        def settle() -> None:
            for _ in range(6):
                page.wait_for_timeout(150)
                while events:
                    ev, payload = events.pop(0)
                    if a.as_windows and ev == "config":
                        as_windows(payload)
                    page.evaluate("([n, p]) => window.echowrite._event(n, p)", [ev, payload])
            page.wait_for_timeout(250)

        settle()
        for name, how in list(STEPS) + [tuple(x.split("=", 1)) for x in a.step]:
            for part in how.split("|"):
                kind, _, arg = part.partition(":")
                if kind == "nav":
                    page.click(f"#nav [data-nav='{arg}']")
                elif kind == "tab":
                    page.click(f"[data-tab='{arg}']")
                elif kind == "open-first":
                    page.click("[data-open]")
                elif kind == "click":
                    page.click(arg)
                elif kind == "fill":                    # fill:#selector=text
                    sel, _, text = arg.partition("=")
                    page.fill(sel, text)
                elif kind == "press":                   # press:#selector=Enter
                    sel, _, key = arg.partition("=")
                    page.press(sel, key)
                elif kind == "event":                   # event:rec={"rec":…,"job":…} — a pushed event
                    ev, _, payload = arg.partition("=")
                    page.evaluate("([n, p]) => window.echowrite._event(n, JSON.parse(p))", [ev, payload])
                settle()
            page.screenshot(path=str(out / f"{name}.png"))
            snaps[name] = page.evaluate("""() => ({
                title: document.querySelector('#title')?.textContent,
                subtitle: document.querySelector('#subtitle')?.textContent,
                nav: document.querySelector('#nav')?.innerHTML,
                view: document.querySelector('#view')?.innerHTML,
                modal: document.querySelector('#modal-root')?.innerHTML })""")
            if name == "settings":                     # long page: one shot per screenful
                h = page.evaluate("document.querySelector('#view').scrollHeight")
                for i, y in enumerate(range(0, h, 650)):
                    page.evaluate(f"document.querySelector('#view').scrollTop = {y}")
                    page.wait_for_timeout(100)
                    page.screenshot(path=str(out / f"settings-{i + 1}.png"))
            if page.query_selector("#modal-root .modal, #modal-root [class*=modal]"):
                page.keyboard.press("Escape")
                settle()
                if page.evaluate("document.querySelector('#modal-root').innerHTML.trim()"):
                    page.evaluate("document.querySelector('#modal-root').innerHTML = ''")
        browser.close()

    text = json.dumps(snaps, indent=1, ensure_ascii=False)
    for form in sorted({str(app_dir), app_dir.as_uri(), json.dumps(str(app_dir))[1:-1]}, key=len, reverse=True):
        text = text.replace(form, "<APP>")                # comparable across runs
    (out / "snapshots.json").write_text(text, encoding="utf-8")
    for n in notes:
        print("NOTE", n)
    for e in errors:
        print("ERROR", e)
    print(f"{len(STEPS)} views rendered, {len(errors)} errors -> {out}")
    try:
        app.dictation.stop()
    except Exception:  # noqa: BLE001
        pass
    return 1 if errors else 0


if __name__ == "__main__":
    t0 = time.time()
    rc = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(rc)
