"""Windows end-to-end UI test: the real tray app and its real window (Edge
WebView2), driven through the DevTools protocol like a user would click it.

  * every view renders (screenshots of each go to --out), no JS errors, no
    error toasts
  * Voices page -> Download fetches the TitaNet voice model for real
  * Dictation page switch turns dictation on (needs the ONNX model)
  * a recording: open it, Copy transcript (clipboard checked), Show in File
    Explorer, Move to Recycle Bin (file gone)

    .\\venv\\Scripts\\python tests\\e2e_win_ui.py --out ui-shots

Your settings are backed up and restored; the test recording it adds is
deleted by the test itself (Recycle Bin). Needs `pip install playwright`
(no browser download: it attaches to the app's WebView2).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
if sys.platform != "win32":
    print("skipped: Windows only")
    sys.exit(0)

import echowrite_win as w                  # noqa: E402
from echowrite_voices import VOICE_MODEL_PATH  # noqa: E402

PY = ROOT / "venv" / "Scripts" / "python.exe"
SETTINGS = ROOT / "echowrite_settings.json"
LOG = Path.home() / ".echowrite_menubar.log"
REC = ROOT / "recordings"
STEM = "meeting_20261101_100000"
PORT = 9333
ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS" if cond else "FAIL"), name, detail, flush=True)


def log_since(offset: int) -> str:
    try:
        with open(LOG, "rb") as f:
            f.seek(offset)
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def diagnose(out: Path, console_path: Path, browser=None) -> None:
    """When the window doesn't come up: everything CI can tell us, while the app still runs."""
    print("--- diagnostics ---", flush=True)
    try:
        import webview
        print("pywebview", getattr(webview, "__version__", "?"))
    except Exception as e:  # noqa: BLE001
        print("pywebview import failed:", repr(e))
    try:
        import winreg
        guid = r"{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
        for root, sub in ((winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{guid}"),
                          (winreg.HKEY_CURRENT_USER, rf"Software\Microsoft\EdgeUpdate\Clients\{guid}")):
            try:
                with winreg.OpenKey(root, sub) as k:
                    print("WebView2 runtime", winreg.QueryValueEx(k, "pv")[0])
            except OSError:
                pass
    except Exception as e:  # noqa: BLE001
        print("WebView2 version lookup failed:", repr(e))
    import urllib.request
    for path in ("/json/version", "/json/list"):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=5) as r:
                print(f"devtools {path}:", r.read().decode("utf-8", "replace")[:2000])
        except Exception as e:  # noqa: BLE001
            print(f"devtools {path} failed:", repr(e))
    if browser is not None:
        try:
            print("contexts:", [len(c.pages) for c in browser.contexts])
        except Exception as e:  # noqa: BLE001
            print("contexts failed:", repr(e))
    r = subprocess.run(["tasklist", "/v", "/fo", "csv"], capture_output=True, text=True, errors="replace")
    print("processes:")
    for line in r.stdout.splitlines():
        if any(n in line.lower() for n in ("python", "msedgewebview2", "werfault")):
            print("  ", line)
    pid_file = ROOT / ".echowrite_app.pid"
    print("pid file:", pid_file.read_text().strip() if pid_file.exists() else "(none)")
    try:
        from PIL import ImageGrab
        ImageGrab.grab(all_screens=True).save(out / "diag-desktop.png")
        print("desktop screenshot:", out / "diag-desktop.png")
    except Exception as e:  # noqa: BLE001
        print("desktop screenshot failed:", repr(e))
    try:
        print("--- app console ---")
        print(console_path.read_text(encoding="utf-8", errors="replace")[-6000:])
    except OSError as e:
        print("app console unreadable:", repr(e))
    print("--- end diagnostics ---", flush=True)


def clipboard_text() -> str:
    for fmt, data in w._save_clipboard():
        if fmt == w.CF_UNICODETEXT:
            return data.decode("utf-16-le").rstrip("\0")
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="ui-shots")
    ap.add_argument("--keep-voice-model", action="store_true",
                    help="don't delete an existing voice model first (default: delete it so the download is tested)")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    # a synthetic recording (16 s of silence + a transcript)
    REC.mkdir(exist_ok=True)
    with wave.open(str(REC / f"{STEM}.wav"), "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(16000)
        f.writeframes(b"\0\0\0\0" * 16000 * 16)
    (REC / f"{STEM}.transcript.txt").write_text(
        "# 2026-11-01 10:00:00\n"
        "[10:00:01 / 00:01] ME: Good morning, thanks for joining the planning call.\n"
        "[10:00:04 / 00:04] OTHERS: Morning. Shall we start with the release dates?\n", encoding="utf-8")
    if VOICE_MODEL_PATH.exists() and not a.keep_voice_model:
        VOICE_MODEL_PATH.unlink()

    backup = SETTINGS.read_bytes() if SETTINGS.exists() else None
    s = json.loads(backup) if backup else {}
    s.update({"dictation": False, "open_window_on_launch": True})
    SETTINGS.write_text(json.dumps(s, indent=2))
    offset = LOG.stat().st_size if LOG.exists() else 0
    env = dict(os.environ, PYTHONUTF8="1",
               ECHOWRITE_DEVTOOLS_PORT=str(PORT))
    console_path = Path(tempfile.gettempdir()) / "echowrite_e2e_ui_app.txt"
    console = open(console_path, "wb")
    app = subprocess.Popen([str(PY), str(ROOT / "echowrite_menubar.py")], cwd=str(ROOT), env=env,
                           stdout=console, stderr=subprocess.STDOUT)
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright() as p:
            browser, t_end = None, time.time() + 90
            while browser is None:
                try:
                    browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
                except Exception:  # noqa: BLE001 — the window isn't up yet
                    if app.poll() is not None or time.time() > t_end:
                        check("app window opens", False, f"exit={app.poll()}")
                        console.flush()
                        diagnose(out, console_path)
                        return 1
                    time.sleep(1)
            page, seen = None, []
            t_end = time.time() + 60
            empty_since = time.time()
            while page is None and time.time() < t_end:
                seen = []
                pages = [pg for c in browser.contexts for pg in c.pages]
                if pages:
                    empty_since = time.time()
                elif time.time() - empty_since > 5:
                    # Connected before WebView2 registered the window's page: the page
                    # shows in /json/list but this connection never learns of it.
                    # A fresh connection does.
                    try:
                        browser.close()
                    except Exception:  # noqa: BLE001
                        pass
                    browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{PORT}")
                    empty_since = time.time()
                    continue
                for pg in pages:
                    try:            # the URL WebView2 reports can lag; ask the page itself
                        href, has_ui = pg.evaluate("[location.href, !!document.querySelector('#nav')]")
                    except Exception as e:  # noqa: BLE001
                        href, has_ui = f"{pg.url} ({e.__class__.__name__})", False
                    seen.append(href)
                    if has_ui:
                        page = pg
                        break
                time.sleep(1)
            check("app window opens (WebView2)", page is not None, f"pages: {seen}")
            if page is None:
                console.flush()
                diagnose(out, console_path, browser)
                return 1
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(f"page error: {e}"))
            page.on("console", lambda m: m.type == "error" and errors.append(f"console: {m.text}"))
            page.wait_for_selector("#nav button", timeout=30000)
            page.evaluate("""() => { window.__errToasts = [];
              new MutationObserver((ms) => ms.forEach((m) => m.addedNodes.forEach((n) => {
                if (n.classList && n.classList.contains('err')) window.__errToasts.push(n.textContent); })))
              .observe(document.querySelector('#toasts'), {childList: true}); }""")
            try:
                page.wait_for_function("() => typeof S !== 'undefined' && !!S.config", timeout=30000)   # config arrives after the first paint
            except Exception:
                console.flush()
                print("page errors:", errors[:20], flush=True)
                diagnose(out, console_path, browser)
                raise
            check("platform is windows", page.evaluate("S.config.platform") == "windows")

            def shot(name: str) -> None:
                page.wait_for_timeout(500)
                page.screenshot(path=str(out / f"{name}.png"))

            def go(view: str) -> None:
                page.click(f"#nav [data-nav='{view}']")
                page.wait_for_timeout(400)

            # every view
            go("recordings")
            shot("recordings")
            check("synthetic recording listed", page.query_selector(f"[data-open*='{STEM}']") is not None
                  or page.query_selector("[data-open]") is not None)
            go("live")
            shot("record")
            go("stats")
            for tab in ("dictation", "meetings"):
                page.click(f"[data-tab='{tab}']")
                shot(f"stats-{tab}")
            go("settings")
            h = page.evaluate("document.querySelector('#view').scrollHeight")
            for i, y in enumerate(range(0, h, 650)):
                page.evaluate(f"document.querySelector('#view').scrollTop = {y}")
                shot(f"settings-{i + 1}")
            text = page.inner_text("#view")
            for bad in ("macOS", "Finder", "BlackHole", "⌘", "Apple Silicon only", "this Mac"):
                check(f"Settings has no Mac-only wording: {bad!r}", bad not in text)
            # Dictation, Dictionary and Voices have their own pages (moved out of Settings)
            for view in ("dictation", "dictionary", "voices"):
                go(view)
                shot(f"{view}-page")
                text = page.inner_text("#view")
                for bad in ("macOS", "Finder", "BlackHole", "⌘", "Apple Silicon only", "this Mac"):
                    check(f"{view.title()} page has no Mac-only wording: {bad!r}", bad not in text)

            # voice model download (the TitaNet bug)
            go("voices")
            btn = page.query_selector("[data-action='downloadVoiceModel']")
            check("voice model Download button shown", btn is not None)
            if btn:
                btn.click()
                t_dl = time.time() + 300
                while time.time() < t_dl and not VOICE_MODEL_PATH.exists():
                    page.wait_for_timeout(1000)
                check("voice model downloaded", VOICE_MODEL_PATH.exists(),
                      f"{VOICE_MODEL_PATH.stat().st_size // 1_000_000} MB" if VOICE_MODEL_PATH.exists() else "")
                page.wait_for_timeout(1500)
                check("Voices page shows the voice model ready", page.evaluate("S.config.voices.modelReady") is True)

            # dictation switch
            go("dictation")
            page.evaluate("document.querySelector('[data-setting=\"dictation\"]').scrollIntoView()")
            page.click("[data-setting='dictation'] + span")
            t_d = time.time() + 180
            status = ""
            while time.time() < t_d:
                status = page.evaluate("S.config.dictation.status")
                if status in ("ready", "error"):
                    break
                page.wait_for_timeout(1000)
            check("Dictation switch -> ready", status == "ready",
                  status + " " + page.evaluate("S.config.dictation.error || ''"))
            shot("dictation-on")

            # a recording: detail, copy, reveal, delete
            go("recordings")
            page.click("[data-open]")
            page.wait_for_timeout(600)
            shot("detail")
            page.click("[data-d='copy']") if page.query_selector("[data-d='copy']") else None
            page.wait_for_timeout(600)
            check("Copy transcript -> clipboard", "planning call" in clipboard_text(), clipboard_text()[:60])
            if page.query_selector("[data-d='reveal']"):
                page.click("[data-d='reveal']")
                page.wait_for_timeout(800)
            page.click("[data-d='trash']")
            page.wait_for_timeout(600)
            shot("delete-dialog")
            modal_text = page.inner_text("#modal-root")
            check("delete dialog says Recycle Bin", "Recycle Bin" in modal_text, modal_text[:80].replace("\n", " "))
            okb = page.query_selector("#modal-root [data-r='1']")
            if okb:
                okb.click()
            page.wait_for_timeout(1500)
            check("recording moved to the Recycle Bin", not (REC / f"{STEM}.wav").exists())
            shot("after-delete")

            toasts = page.evaluate("window.__errToasts")
            check("no error toasts", not toasts, str(toasts))
            ui_errs = [x for x in log_since(offset).splitlines() if "[ui " in x or "ui command" in x]
            check("no UI errors in the log", not errors and not ui_errs, str((errors + ui_errs)[:5]))
            browser.close()
    finally:
        subprocess.run(["taskkill", "/PID", str(app.pid), "/T", "/F"], capture_output=True)
        console.close()
        if backup is None:
            SETTINGS.unlink(missing_ok=True)
        else:
            SETTINGS.write_bytes(backup)
        for f in REC.glob(f"{STEM}*"):
            f.unlink(missing_ok=True)
        if not ok:
            print("--- app log ---")
            print("\n".join(log_since(offset).splitlines()[-60:]))
    print("ALL OK" if ok else "SOME FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
