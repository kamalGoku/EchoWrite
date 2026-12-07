"""
EchoWrite app: menu-bar item + main window shell over record_meeting.py.

Recording runs as a subprocess of record_meeting.py (with --no-prompt) so
MLX's main-thread GPU stream and the NSApp run loop don't fight. This
process owns the UI: the rumps menu-bar item, the main window (local web UI
in ui/, see echowrite_window.py), the floating live-transcript window, global
hotkeys, and background transcription jobs (--transcribe-only subprocesses).

Launch:
    ./venv/bin/python echowrite_menubar.py
"""

from __future__ import annotations

import json
import os
import plistlib
import queue
import re
import tempfile
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import sounddevice as sd

import echowrite_update as updates

IS_WINDOWS = sys.platform == "win32"
if IS_WINDOWS:
    # Same controller, Windows shell: tray (pystray) + window (pywebview).
    import echowrite_shell_win as rumps
    import echowrite_win as winplat
    import echowrite_hotkey_win as hk       # RegisterHotKey: Ctrl+Alt+Shift+R / P / M / N
else:
    import rumps
    import echowrite_hotkey as hk

# System audio (the other people on the call) is always this computer's own
# capture, no virtual driver: a Core Audio process tap on macOS 14.2+, WASAPI
# loopback on Windows. Same strings as record_meeting.
SYSTEM_TAP_NAME = "Windows system audio" if IS_WINDOWS else "macOS system audio"
MLX_OK = sys.platform == "darwin" and __import__("platform").machine() == "arm64"
DEFAULT_SHORTCUT = {"codes": [163], "label": "Right Ctrl"} if IS_WINDOWS else {"codes": [63], "label": "fn"}


def _spawn_kwargs() -> dict:
    """Detach children (so quitting the app doesn't kill a transcription) —
    and on Windows, no console window popping up for each one."""
    if IS_WINDOWS:
        return {"creationflags": 0x08000000 | 0x00000200}   # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    return {"start_new_session": True}


def _open(path) -> None:
    if IS_WINDOWS:
        winplat.open_path(str(path))
    else:
        subprocess.Popen(["open", str(path)])


def tap_supported() -> bool:
    if IS_WINDOWS:
        return True
    import platform
    try:
        major, minor = (int(x) for x in (platform.mac_ver()[0].split(".") + ["0"])[:2])
    except ValueError:
        return False
    return (major, minor) >= (14, 2)
from echowrite_dictation import DictationPill, DictationService, NullPill, dictation_stats
from echowrite_library import Library
from echowrite_meetings import apps_using_mic, meeting_app
from echowrite_voices import (VOICE_MODEL_PATH, VOICE_MODEL_URL, VOICES_FILE,
                            Voices, check_name, name_speaker, read_speakers)

# Live preview lines from record_meeting.py look like "  ~ ME: text" or
# "  ~ OTHERS: text" (system-only mode emits "  ~ text" without a label).
# The prefix is exactly two spaces + "~ " — keep the match tight so an ASR
# model echoing a literal "~ foo" in stdout doesn't get mis-parsed as a
# preview line. If the CLI's print format changes, update both sides.
_LIVE_LINE = re.compile(r"^  ~ (?:#(\d+) )?(?:(ME|OTHERS)(?:\(([^)]*)\))?: )?(.+?)\s*$")
# Interim draft of the utterance in progress ("  ~~ ME: so you're navi…",
# --live-interim). Each replaces the previous draft for that speaker; an
# empty draft means "discard". Checked before _LIVE_LINE.
_INTERIM_LINE = re.compile(r"^  ~~ (?:#(\d+) )?(?:(ME|OTHERS)(?:\(([^)]*)\))?:)? ?(.*?)\s*$")
# "  ~# <id> <name>": the voice of live line <id> is now <name> (the user named
# it, or an earlier line matches a voice they just named).
_RELABEL_LINE = re.compile(r"^  ~# (\d+) (.+?)\s*$")
# Status lines from record_meeting.py that drive the recording phase. Same
# rule: if the CLI's wording changes, update these.
_LEVELS_LINE = re.compile(r"^  @levels ([0-9.]+)(?: ([0-9.]+))?\s*$")
_RECORDING_LINE = re.compile(r"^  recording")
_AUTOSTOP_LINE = re.compile(r"^  auto-stopped")
_WAITING_LINE = re.compile(r"^  waiting for the microphone")
_SAVED_LINE = re.compile(r"^saved (.+\.wav)  \(")

# Delegate class for the live window, registered exactly once. An
# Objective-C class name must be unique in the runtime, so defining the
# delegate inside LiveTranscriptWindow.__init__ (as this used to) blew up
# the *second* time a live window was created ("overriding existing
# Objective-C class") — reopen live after closing it once and it errored.
# Register lazily (keeps AppKit/Foundation off the launch path) and cache.
_LIVE_WINDOW_DELEGATE_CLASS = None


def _live_window_delegate_class():
    global _LIVE_WINDOW_DELEGATE_CLASS
    if _LIVE_WINDOW_DELEGATE_CLASS is None:
        from Foundation import NSObject

        class _LiveWindowDelegate(NSObject):
            # `outer` is set as a plain Python attribute after alloc/init so
            # one class definition can back every window instance.
            def windowWillClose_(self, _notification):  # noqa: N802
                outer = getattr(self, "outer", None)
                if outer is not None:
                    outer._closed = True

        _LIVE_WINDOW_DELEGATE_CLASS = _LiveWindowDelegate
    return _LIVE_WINDOW_DELEGATE_CLASS

# When launched as a `.app` bundle (via py2app), __file__ lives inside
# Contents/Resources/ — not the project directory. The bundle's Info.plist
# sets ECHOWRITE_PROJECT_DIR via LSEnvironment to point at the real project
# (where the venv and record_meeting.py live). Fall back to __file__'s
# parent for terminal launches.
_env_project = os.environ.get("ECHOWRITE_PROJECT_DIR")
HERE = Path(_env_project).resolve() if _env_project else Path(__file__).resolve().parent
RECORD_SCRIPT = HERE / "record_meeting.py"
DICTATE_SCRIPT = HERE / "echowrite_dictate.py"
DICTIONARY_PATH = HERE / "echowrite_dictionary.json"
DICTATION_STATS_PATH = HERE / "dictation_stats.jsonl"
CONFIG_PATH = HERE / "meeting_config.json"
SETTINGS_PATH = HERE / "echowrite_settings.json"
RECORDINGS_DIR = HERE / "recordings"
UI_DIR = HERE / "ui"
ICON_PATH = HERE / "assets" / "echowrite.png"
LOG_PATH = Path.home() / ".echowrite_menubar.log"
PYTHON = HERE / "venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
LAUNCH_AGENT_LABEL = "com.kamal.echowrite"
LAUNCH_AGENT_PATH = Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT_LABEL}.plist"
VERSION = "0.2.0"

IDLE_TITLE = "🎙"
RECORDING_PREFIX = "● "
PAUSED_PREFIX = "⏸ "
STARTING_TITLE = "● …"
STOPPING_TITLE = "… stopping"
TRANSCRIBING_TITLE = "… transcribing"
HISTORY_LIMIT = 10
TICK_S = 0.25   # fast enough for level meters; the timer only runs when needed
# Typewriter effect for live preview: frames/s, and how long a batch of new
# text takes to type out (live batches arrive every LIVE_INTERVAL_S = 2 s).
TYPE_FPS = 30
TYPE_DRAIN_S = 1.6

PARAKEET_V2 = "mlx-community/parakeet-tdt-0.6b-v2"
ENHANCE_MODEL = "mlx-community/Qwen2.5-7B-Instruct-4bit"   # keep in sync with echowrite_dictate.py
ENHANCE_CPU_MODEL = ("Qwen/Qwen2.5-1.5B-Instruct-GGUF", "qwen2.5-1.5b-instruct-q4_k_m.gguf")   # Windows; same
ENHANCE_MODEL_LEGACY = "mlx-community/Llama-3.2-3B-Instruct-4bit"   # the pre-2026-11-18 model: used until the new one lands
MODELS = {
    "parakeet": [
        {"id": PARAKEET_V2, "repo": PARAKEET_V2,
         "label": "Parakeet TDT v2 · English",
         "note": "Recommended. Best accuracy on English calls, including quiet speech."},
        {"id": "mlx-community/parakeet-tdt-0.6b-v3",
         "repo": "mlx-community/parakeet-tdt-0.6b-v3",
         "label": "Parakeet TDT v3 · 25 languages",
         "note": "Multilingual (European languages). One-time ~2.5 GB download."},
    ],
    "whisper": [
        {"id": "large-v3-turbo", "repo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
         "label": "large-v3-turbo", "note": "Near large-v3 accuracy, much faster. 99 languages."},
        {"id": "large-v3", "repo": "Systran/faster-whisper-large-v3",
         "label": "large-v3", "note": "Most accurate Whisper model; slowest on CPU."},
        {"id": "medium", "repo": "Systran/faster-whisper-medium",
         "label": "medium", "note": "Balanced speed and accuracy."},
        {"id": "small", "repo": "Systran/faster-whisper-small",
         "label": "small", "note": "Fast, lower accuracy."},
        {"id": "base", "repo": "Systran/faster-whisper-base",
         "label": "base", "note": "Fastest, lowest accuracy."},
    ],
}
DEFAULT_MODEL = {"parakeet": PARAKEET_V2, "whisper": "large-v3-turbo"}
DEFAULT_SETTINGS = {
    "engine": "parakeet",
    "model": PARAKEET_V2,
    "live": False,
    "float_live_window": False,
    "system_only": False,
    "auto_stop_minutes": 15,
    "detect_meetings": True,       # macOS 14.2+: offer to record when Zoom / Teams / FaceTime… open the mic
    "auto_record_meetings": False, # …or start (and stop after the call) by itself
    "open_window_on_launch": True,
    "voices": True,          # recognize voices on OTHERS (needs the voice model)
    "echo_cancel": "auto",   # remove the other side's voice the mic hears from speakers: auto | on | off
    # Local dictation (hold fn) — echowrite_dictate.py subprocess
    "dictation": False,
    "dictation_mic": None,   # None = macOS default input
    "dictation_fillers": True,   # remove um / uh / you know (off = verbatim)
    "dictation_history_days": 0, # keep each dictation (audio + text) on this Mac for N days; 0 = off
    "dictation_context": True,   # fit case/spaces/punctuation to the text around the cursor (AX / UI Automation)
    # Style per app type (echowrite_dictate.apply_style): formal | casual | very_casual
    "dictation_styles": {"personal": "casual", "work": "casual", "email": "formal", "other": "formal"},
    "dictation_sounds": True,
    "dictation_mute_audio": False,
    "dictation_press_enter": False,
    "dictation_stats": True, # per-dictation numbers (no text) for Stats → Dictation
    "dictation_enhance": False,  # Enhance: local LLM cleanup (Qwen2.5 7B), opt-in
    # Recorded in Settings → Dictation → Shortcut (macOS key codes + a label
    # from the daemon, which owns the key-name table). Default: fn.
    # Several allowed (any of them works) — e.g. fn on the MacBook keyboard
    # and Left ⌥ on an external one whose fn macOS can't see.
    "dictation_shortcuts": [dict(DEFAULT_SHORTCUT)],
}
# Older settings picked one extra key from a list; map it to a shortcut once.
_OLD_EXTRA_KEYS = {"left_control": ([59], "Left ⌃"), "left_option": ([58], "Left ⌥"),
                   "left_command": ([55], "Left ⌘"), "right_option": ([61], "Right ⌥"),
                   "right_command": ([54], "Right ⌘"), "right_control": ([62], "Right ⌃")}
MAX_SHORTCUTS = 4
HISTORY_DIR = HERE / "dictation_history"     # keep in sync with echowrite_dictate.HISTORY_DIR
TEST_CASES_DIR = HERE / "test_cases"         # History → "Test case": your own eval cases (tools/eval_enhance.py --test-cases)


def _history_items(limit: int = 300) -> list[dict]:
    """Newest first: what the dictation daemon kept (only when history is on)."""
    if not HISTORY_DIR.is_dir():
        return []
    out = []
    for f in sorted(HISTORY_DIR.glob("*.json"), reverse=True)[:limit]:
        try:
            e = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        wav = f.with_suffix(".wav")
        e["audioUrl"] = wav.resolve().as_uri() if wav.exists() else None
        out.append(e)
    return out


def _clear_history() -> None:
    if HISTORY_DIR.is_dir():
        for f in HISTORY_DIR.iterdir():
            if f.suffix in (".json", ".wav", ".part"):
                f.unlink(missing_ok=True)


def _screen_locked() -> bool:
    """Is the screen locked? macOS: CGSessionCopyCurrentDictionary; Windows: the input desktop."""
    if IS_WINDOWS:
        return winplat.screen_locked()
    try:
        import ctypes
        import objc
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cg.CGSessionCopyCurrentDictionary.restype = ctypes.c_void_p
        ref = cg.CGSessionCopyCurrentDictionary()
        if not ref:
            return False
        d = objc.objc_object(c_void_p=ref)
        locked = bool(d.get("CGSSessionScreenIsLocked", False))
        ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation").CFRelease(ctypes.c_void_p(ref))
        return locked
    except Exception:  # noqa: BLE001
        return False


JOB_PROGRESS = Path(tempfile.gettempdir()) / "echowrite_job_progress.json"


def _read_progress(path) -> dict:
    """{stage, pct} from a CLI --progress-file ({"stage": "", "pct": None} if none yet)."""
    out = {"stage": "", "pct": None}
    if path is None:
        return out
    try:
        d = json.loads(Path(path).read_text())
        out.update({k: d[k] for k in ("stage", "pct") if k in d})
    except (OSError, ValueError, TypeError):
        pass
    return out


def _last_imported_stem() -> str | None:
    """The recording id of the last `imported <wav>  (…s)` line the import job
    wrote to the log (record_meeting.import_media)."""
    try:
        with open(LOG_PATH, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 200_000))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    hits = re.findall(r"^imported (.+?\.wav)  \(", tail, re.M)
    return Path(hits[-1]).stem if hits else None


MEETING_POLL_S = 3.0      # how often to look at who holds the microphone
MEETING_END_S = 15.0      # the call app released the mic this long ago = the call ended
_APP = None               # the EchoWriteApp, for the notification click handler


if not IS_WINDOWS:
    @rumps.notifications
    def _on_notification(info) -> None:
        """A click on "Zoom is using your microphone — click to record"."""
        try:
            if _APP is not None and info and info.get("echowrite") == "record-meeting" and _APP.proc is None:
                _APP.on_start(None)
        except Exception:  # noqa: BLE001
            pass


_STYLE_CATS = ("personal", "work", "email", "other")
_STYLE_NAMES = ("formal", "casual", "very_casual")


MEDIA_TYPES = ("wav", "mp3", "m4a", "aac", "flac", "ogg", "opus", "wma", "aiff", "aif", "caf",
               "mp4", "mov", "m4v", "mkv", "webm", "avi", "wmv", "3gp")


def choose_media_files() -> list[str]:
    """The system file picker for audio / video files to import."""
    if IS_WINDOWS:
        import webview
        import echowrite_window_win as ww
        if ww._window is None:
            return []
        pat = ";".join(f"*.{e}" for e in MEDIA_TYPES)
        got = ww._window.create_file_dialog(webview.OPEN_DIALOG, allow_multiple=True,
                                            file_types=(f"Audio and video ({pat})", "All files (*.*)"))
        return [str(x) for x in (got or [])]
    from AppKit import NSApp, NSOpenPanel
    panel = NSOpenPanel.openPanel()
    panel.setAllowsMultipleSelection_(True)
    panel.setCanChooseDirectories_(False)
    panel.setAllowedFileTypes_(list(MEDIA_TYPES))
    panel.setMessage_("Choose audio or video files to transcribe")
    panel.setPrompt_("Import")
    NSApp.activateIgnoringOtherApps_(True)
    if panel.runModal() != 1:                         # NSModalResponseOK
        return []
    return [str(u.path()) for u in panel.URLs()]


def _styles_spec(styles) -> str:
    """keep in sync with echowrite_dictate.format_styles"""
    d = DEFAULT_SETTINGS["dictation_styles"]
    st = styles if isinstance(styles, dict) else {}
    return ",".join(f"{c}={st.get(c) if st.get(c) in _STYLE_NAMES else d[c]}" for c in _STYLE_CATS)


_DICTATION_KEYS = ("dictation", "dictation_mic", "dictation_sounds", "dictation_fillers", "dictation_context",
                   "dictation_mute_audio", "dictation_press_enter", "dictation_stats",
                   "dictation_enhance")
DICTATION_GESTURES = [
    ("Dictate (push-to-talk)", "Hold fn"),
    ("Dictate hands-free", "Double-tap fn  or  fn Space"),
    ("Finish hands-free dictation", "Tap fn"),
    ("Cancel dictation", "Esc"),
    ("Paste last dictation", "Ctrl+Alt+V" if IS_WINDOWS else "⌃⌘V"),
    ("Copy last dictation", "Ctrl+Alt+C" if IS_WINDOWS else "⌃⌘C"),
    ("Undo AI edit (paste it without AI cleanup)", "Ctrl+Alt+Z" if IS_WINDOWS else "⌃⌘Z"),
    ("Start / stop a meeting recording", "Triple-tap fn"),
]
_DICTIONARY_TEMPLATE = {
    "_help": "Applied to every dictation, on this Mac only. 'words': names and terms the speech "
             "model should listen for. 'replacements': what the model hears -> what you want typed. "
             "'snippets': say the phrase, get the text.",
    "words": [],
    "replacements": {"clawed": "Claude", "echo write": "EchoWrite"},
    "snippets": {},
}

_CTRL_OPT_CMD = (hk.CONTROL | hk.OPTION | hk.CMD) if hk else 0
HOTKEYS = [
    ("toggle_record", "Start / stop recording", _CTRL_OPT_CMD, "R"),
    ("pause", "Pause / resume recording", _CTRL_OPT_CMD, "P"),
    ("open_window", "Open EchoWrite", _CTRL_OPT_CMD, "M"),
    ("note", "Add a note (during a recording)", _CTRL_OPT_CMD, "N"),
]


# Set by the py2app launcher for the bundle's own embedded Python. Inherited
# by the venv Python we spawn, they make it import the bundle's stdlib (whose
# _ssl.so can't find its dylibs) and the recorder dies loading the model.
_BUNDLE_ENV_VARS = (
    "PYTHONPATH", "PYTHONHOME", "PYTHONEXECUTABLE", "PYTHONDONTWRITEBYTECODE",
    "PYTHONDEBUG", "PYTHONDUMPREFS", "PYTHONIOENCODING", "PYTHONMALLOCSTATS",
    "PYTHONOPTIMIZE", "RESOURCEPATH", "ARGVZERO", "EXECUTABLEPATH",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "__PYVENV_LAUNCHER__",
)


def _child_env(**extra: str) -> dict:
    """Environment for venv-Python subprocesses: ours minus the bundle's
    Python variables (see _BUNDLE_ENV_VARS), plus `extra`."""
    env = {k: v for k, v in os.environ.items()
           if k not in _BUNDLE_ENV_VARS and not k.startswith("DYLD_")}
    env.update(extra)
    return env


def _refresh_portaudio() -> None:
    """PortAudio snapshots the device list (and the default output) at init.
    Re-init so hot-plugged headsets and a just-switched output show up. Safe
    here: this process never holds an open stream (recording is a subprocess)."""
    try:
        sd._terminate()
        sd._initialize()
    except Exception:  # noqa: BLE001
        pass


def list_input_devices(min_channels: int = 1) -> list[dict]:
    return [d for d in sd.query_devices() if d["max_input_channels"] >= min_channels]


def read_config() -> dict:
    if CONFIG_PATH.exists():
        return json.loads(CONFIG_PATH.read_text())
    return {}


def write_config(cfg: dict) -> None:
    merged = read_config()
    merged.update(cfg)
    saved = {k: v for k, v in merged.items() if v is not None}
    CONFIG_PATH.write_text(json.dumps(saved, indent=2))


def migrate_from_meetcap(project: Path) -> list[str]:
    """The app was called meetcap until 2026-11-12. Move its data to the new
    names once, so nothing is lost: settings, voiceprints, dictionary,
    recording titles, the voice model cache. Never overwrites a new file.
    Same list as record_meeting.migrate_from_meetcap — keep in sync."""
    moved = []
    pairs = [(project / "meetcap_settings.json", project / "echowrite_settings.json"),
             (project / "meetcap_voices.json", project / "echowrite_voices.json"),
             (project / "meetcap_dictionary.json", project / "echowrite_dictionary.json"),
             (project / "recordings" / ".meetcap_library.json",
              project / "recordings" / ".echowrite_library.json"),
             (Path.home() / ".cache" / "meetcap", Path.home() / ".cache" / "echowrite")]
    for old, new in pairs:
        try:
            if old.exists() and not new.exists():
                old.rename(new)
                moved.append(old.name)
        except OSError:
            pass
    return moved


def load_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    saved: dict = {}
    try:
        saved = json.loads(SETTINGS_PATH.read_text())
        if not isinstance(saved, dict):
            saved = {}
    except (OSError, ValueError):
        pass
    s.update(saved)
    if IS_WINDOWS and not saved.get("onnx_parakeet_default"):
        # Windows used to be forced to Whisper (no Parakeet there): move to
        # Parakeet (ONNX) once — closer to the Mac's transcripts, ~10x faster.
        s["engine"], s["model"], s["onnx_parakeet_default"] = "parakeet", PARAKEET_V2, True
    if s["engine"] not in MODELS or (s["engine"] == "parakeet" and not MLX_OK and not IS_WINDOWS):
        s["engine"] = "parakeet" if MLX_OK else "whisper"   # Parakeet needs MLX, or the ONNX build on Windows
    if s["model"] not in {m["id"] for m in MODELS[s["engine"]]}:
        s["model"] = DEFAULT_MODEL[s["engine"]]
    # Older settings: one extra key from a list, then one recorded shortcut.
    # Both become a list that keeps fn too (fn = the MacBook keyboard).
    old_extra = s.pop("dictation_extra_key", None)
    old_one = s.pop("dictation_shortcut", None)
    if "dictation_shortcuts" not in saved:
        lst = [dict(DEFAULT_SHORTCUT)]
        if isinstance(old_one, dict) and old_one.get("codes") not in (None, [63]):
            lst.append({"codes": list(old_one["codes"]), "label": str(old_one.get("label") or "")})
        elif old_extra in _OLD_EXTRA_KEYS:
            codes, label = _OLD_EXTRA_KEYS[old_extra]
            lst.append({"codes": codes, "label": label})
        s["dictation_shortcuts"] = lst
    lst = [sc for sc in (s.get("dictation_shortcuts") or [])
           if isinstance(sc, dict) and isinstance(sc.get("codes"), list) and sc["codes"]
           and all(isinstance(c, int) for c in sc["codes"])]
    s["dictation_shortcuts"] = lst[:MAX_SHORTCUTS] or [dict(DEFAULT_SHORTCUT)]
    return s


def save_settings(s: dict) -> None:
    SETTINGS_PATH.write_text(json.dumps(s, indent=2))


def _hf_hub_dir() -> Path:
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"])
    home = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface"))
    return home / "hub"


_WEIGHT_SUFFIXES = (".safetensors", ".bin", ".npz", ".gguf", ".onnx")


# Without MLX (Windows): Parakeet for meetings is the ONNX build dictation uses
# (record_meeting._OnnxParakeet). On a 12-min call it was closer to the Mac's
# MLX transcript than Whisper large-v3-turbo (6.7 / 13.8 % vs 9.8 / 20.4 %
# word difference) and ~10x faster on CPU (2026-12-05).
PARAKEET_ONNX_DIR = Path.home() / ".cache" / "echowrite" / "models" / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
PARAKEET_ONNX_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
                     "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8.tar.bz2")
if not MLX_OK:
    MODELS["parakeet"] = [
        {"id": PARAKEET_V2, "repo": "onnx:" + PARAKEET_ONNX_DIR.name,
         "label": "Parakeet TDT v2 · English",
         "note": "Recommended. Closest to the Mac's transcripts and ~10x faster than Whisper on this PC "
                 "(the model dictation uses)."},
    ]


def _parakeet_onnx_ready() -> bool:
    return (PARAKEET_ONNX_DIR / "encoder.int8.onnx").exists()


def _enhance_supported() -> bool:
    """Enhance runs here: MLX on Apple Silicon, llama.cpp (CPU) on Windows."""
    if MLX_OK:
        return True
    if IS_WINDOWS:
        import importlib.util
        return importlib.util.find_spec("llama_cpp") is not None
    return False


def _enhance_ready() -> bool:
    """This platform's Enhance model is downloaded."""
    if IS_WINDOWS:
        p = _hf_hub_dir() / ("models--" + ENHANCE_CPU_MODEL[0].replace("/", "--")) / "snapshots"
        try:
            return any((snap / ENHANCE_CPU_MODEL[1]).is_file() for snap in p.iterdir())
        except OSError:
            return False
    return model_cached(ENHANCE_MODEL)


def model_cached(repo: str) -> bool:
    """Fully downloaded = a snapshot with a weights file that resolves, and no
    half-written blob. (huggingface_hub creates snapshots/ before the first
    file lands, so 'the folder exists' said yes mid-download.)"""
    if repo.startswith("onnx:"):
        return _parakeet_onnx_ready()
    root = _hf_hub_dir() / ("models--" + repo.replace("/", "--"))
    try:
        if any((root / "blobs").glob("*.incomplete")):
            return False
        for snap in (root / "snapshots").iterdir():
            for f in snap.iterdir():
                if f.suffix in _WEIGHT_SUFFIXES and f.exists() and f.stat().st_size > 0:
                    return True
    except OSError:
        pass
    return False


def _model_entry(engine: str, model: str) -> dict | None:
    return next((m for m in MODELS.get(engine, []) if m["id"] == model), None)


def latest_recording() -> Path | None:
    if not RECORDINGS_DIR.exists():
        return None
    wavs = sorted(RECORDINGS_DIR.glob("meeting_*.wav"))
    return wavs[-1] if wavs else None


def _is_bundled() -> bool:
    return bool(getattr(sys, "frozen", False))


class LiveTranscriptWindow:
    """Native Cocoa window that shows rough live-preview lines as they
    stream in. Uses NSWindow + NSTextView via pyobjc — no Tk dependency.

    One window per recording. The recording subprocess (run with --live)
    prints lines like '  ~ ME: text' to stdout; the reader thread parses
    them and tick() forwards (label, text) onto self.q, then calls drain()
    to render queued lines on the main thread.

    Cocoa runs in the same NSApp run loop rumps already owns, so there's
    no separate pump call needed — appending to NSTextView from the main
    thread is enough.
    """

    def __init__(self) -> None:
        # Lazy import: pyobjc-framework-Cocoa is brought in by rumps as a
        # transitive dep, but importing it at module top would slow every
        # launch. Importing inside __init__ keeps the cost on the live path.
        from AppKit import (
            NSWindow,
            NSTextView,
            NSScrollView,
            NSColor,
            NSFont,
            NSBackingStoreBuffered,
            NSWindowStyleMaskTitled,
            NSWindowStyleMaskClosable,
            NSWindowStyleMaskResizable,
            NSWindowStyleMaskMiniaturizable,
            NSFloatingWindowLevel,
            NSMakeRect,
        )
        from Foundation import NSAttributedString, NSMakeRange

        # Stash AppKit symbols as named attrs so _append/drain can reference
        # them without positional indexing into a tuple.
        self._NSAttributedString = NSAttributedString
        self._NSFont = NSFont
        self._NSMakeRange = NSMakeRange
        self.q: queue.Queue = queue.Queue()
        self._typing: deque = deque()   # [label, text, chars_shown, voice name]
        self._closed = False
        self._wrote_real_line = False

        # Catch the user closing the window. The delegate class is registered
        # once (module-level, see _live_window_delegate_class) because an
        # Objective-C class name must be unique — redefining it per window
        # broke reopening the live window. Each instance is wired to its
        # window via the plain `outer` attribute.
        self._delegate = _live_window_delegate_class().alloc().init()
        self._delegate.outer = self

        style = (
            NSWindowStyleMaskTitled
            | NSWindowStyleMaskClosable
            | NSWindowStyleMaskResizable
            | NSWindowStyleMaskMiniaturizable
        )
        rect = NSMakeRect(200.0, 200.0, 560.0, 380.0)
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, style, NSBackingStoreBuffered, False
        )
        self.window.setTitle_("EchoWrite — live transcript")
        self.window.setReleasedWhenClosed_(False)
        self.window.setLevel_(NSFloatingWindowLevel)  # float above other apps
        self.window.setDelegate_(self._delegate)

        # NSScrollView wrapping an NSTextView — the standard text-display combo.
        content = self.window.contentView()
        scroll_rect = content.bounds()
        scroll = NSScrollView.alloc().initWithFrame_(scroll_rect)
        scroll.setHasVerticalScroller_(True)
        scroll.setHasHorizontalScroller_(False)
        scroll.setAutoresizingMask_(0x12)  # width + height resizable

        text_rect = NSMakeRect(0.0, 0.0, scroll_rect.size.width, scroll_rect.size.height)
        self.text_view = NSTextView.alloc().initWithFrame_(text_rect)
        self.text_view.setEditable_(False)
        self.text_view.setSelectable_(True)  # let user copy
        self.text_view.setRichText_(True)
        self.text_view.setBackgroundColor_(
            NSColor.colorWithCalibratedRed_green_blue_alpha_(0.12, 0.12, 0.12, 1.0)
        )
        self.text_view.setTextColor_(
            NSColor.colorWithCalibratedRed_green_blue_alpha_(0.90, 0.90, 0.90, 1.0)
        )
        self.text_view.setFont_(NSFont.fontWithName_size_("Menlo", 13.0))
        self.text_view.setMinSize_((0.0, 0.0))
        self.text_view.setMaxSize_((1.0e7, 1.0e7))
        self.text_view.setVerticallyResizable_(True)
        self.text_view.setHorizontallyResizable_(False)
        self.text_view.setAutoresizingMask_(0x02)  # width resizable
        tc = self.text_view.textContainer()
        tc.setContainerSize_((scroll_rect.size.width, 1.0e7))
        tc.setWidthTracksTextView_(True)

        scroll.setDocumentView_(self.text_view)
        content.addSubview_(scroll)

        # Color tags. We build NSAttributedString fragments per append.
        self._color_me = NSColor.colorWithCalibratedRed_green_blue_alpha_(
            0.5, 0.83, 1.0, 1.0
        )
        self._color_others = NSColor.colorWithCalibratedRed_green_blue_alpha_(
            1.0, 0.82, 0.5, 1.0
        )
        self._color_muted = NSColor.colorWithCalibratedRed_green_blue_alpha_(
            0.55, 0.55, 0.55, 1.0
        )
        self._color_default = NSColor.colorWithCalibratedRed_green_blue_alpha_(
            0.90, 0.90, 0.90, 1.0
        )

        self._append("(waiting for live transcript...)\n", color="muted")
        self.window.makeKeyAndOrderFront_(None)

    @property
    def closed(self) -> bool:
        return self._closed

    def _append(self, text: str, color: str = "default") -> None:
        if self._closed:
            return
        ns_color = {
            "ME": self._color_me,
            "OTHERS": self._color_others,
            "muted": self._color_muted,
            "default": self._color_default,
        }[color]
        attrs = {
            "NSColor": ns_color,
            "NSFont": self._NSFont.fontWithName_size_("Menlo", 13.0),
        }
        frag = self._NSAttributedString.alloc().initWithString_attributes_(text, attrs)
        storage = self.text_view.textStorage()
        storage.appendAttributedString_(frag)
        # Scroll to end.
        length = storage.length()
        self.text_view.scrollRangeToVisible_(self._NSMakeRange(length, 0))

    def drain(self) -> None:
        """Move queued lines onto the typewriter queue (see type_step)."""
        if self._closed:
            return
        while True:
            try:
                label, line, name = self.q.get_nowait()
            except queue.Empty:
                break
            self._typing.append([label, line + "\n", 0, name])

    def pending(self) -> bool:
        return bool(self._typing) and not self._closed

    def type_step(self) -> bool:
        """Reveal the next few characters; returns True while text remains.
        Speed adapts so a ~2 s live batch finishes before the next arrives."""
        if self._closed or not self._typing:
            return False
        if not self._wrote_real_line:
            # Clear the placeholder on first real line.
            self.text_view.textStorage().setAttributedString_(
                self._NSAttributedString.alloc().initWithString_("")
            )
            self._wrote_real_line = True
        remaining = sum(len(t) - pos for _, t, pos, _n in self._typing)
        budget = max(1, int(remaining / (TYPE_DRAIN_S * TYPE_FPS)) + 1)
        while budget > 0 and self._typing:
            item = self._typing[0]
            label, text, pos, name = item
            if pos == 0 and label:
                self._append(f"{name or label}: ", color=label)
            take = text[pos:pos + budget]
            self._append(take, color="default")
            item[2] += len(take)
            budget -= len(take)
            if item[2] >= len(text):
                self._typing.popleft()
        return bool(self._typing)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.window.close()
        except Exception:  # noqa: BLE001
            pass


def _stdout_reader(stream, events: queue.Queue, log_handle) -> None:
    """Read recording subprocess stdout line by line. Tee everything except
    level-meter lines to the log file, and turn live-preview and status lines
    into events for tick() (which runs on the main thread)."""
    try:
        for raw in iter(stream.readline, b""):
            try:
                line = raw.decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                continue
            m = _LEVELS_LINE.match(line)
            if m:
                events.put(("levels", [float(m.group(1)),
                                       float(m.group(2) or 0.0)]))
                continue
            m = _INTERIM_LINE.match(line)
            if m:   # drafts are high-volume and superseded; not logged
                events.put(("interim", m.group(2), m.group(4), m.group(3),
                            int(m.group(1)) if m.group(1) else None))
                continue
            try:
                log_handle.write(raw)
                log_handle.flush()
            except (OSError, ValueError):
                pass
            m = _LIVE_LINE.match(line)
            if m:
                uid = int(m.group(1)) if m.group(1) else None
                label, name, text = m.group(2), m.group(3), m.group(4)
                if text:
                    events.put(("live", label, text, name, uid))
                continue
            m = _RELABEL_LINE.match(line)
            if m:
                events.put(("relabel", int(m.group(1)), m.group(2)))
                continue
            if _RECORDING_LINE.match(line):
                events.put(("started",))
            elif _WAITING_LINE.match(line):
                events.put(("waiting_mic",))
            elif _AUTOSTOP_LINE.match(line):
                events.put(("autostop",))
            else:
                m = _SAVED_LINE.match(line.strip("\n"))
                if m:
                    events.put(("saved", m.group(1)))
    finally:
        try:
            stream.close()
        except Exception:  # noqa: BLE001
            pass


class EchoWriteApp(rumps.App):
    def __init__(self) -> None:
        super().__init__("EchoWrite", title=IDLE_TITLE, quit_button=None)
        self.proc: subprocess.Popen | None = None
        self.start_time: datetime | None = None
        self.log_handle = None

        # Recording phase. "starting" = subprocess loading the model, not yet
        # capturing; "stopping" = Stop sent (or auto-stop fired), writing the
        # WAV; "transcribing" = WAV saved, post-hoc transcription running.
        # Stop/Pause are only live in "starting"/"recording" — once stopping,
        # nothing may re-enable them until the subprocess exits.
        self.phase = "idle"
        self.rec_stem: str | None = None
        self.rec_opts: dict = {}
        self.rec_notes: list[dict] = []   # this recording's notes, for the UI

        # Pause state. `paused_total` accumulates the time spent paused so
        # the elapsed-time label in tick() reflects recorded time rather
        # than wall-clock time. `pause_started_at` is set on enter-pause and
        # cleared on resume; while it's not None the timer label freezes.
        self.paused: bool = False
        self.pause_started_at: datetime | None = None
        self.paused_total_s: float = 0.0

        self.events: queue.Queue = queue.Queue()
        # Recorder processes that saved their WAV and are still transcribing
        # (see _handoff_to_background): [{proc, stem, reader, log, events, since}]
        self.background: list[dict] = []
        self.levels = [0.0, 0.0]
        self.job: dict | None = None   # background --transcribe-only / model download
        self._imports: list[str] = []  # files waiting for an import job (one job at a time)
        self._import_src = ""          # source path of the running import (for the status pill)
        self._failed_import = ""       # last failed import, offered for Retry in the pill

        self.settings = load_settings()
        cfg = read_config()
        self.mic_name: str | None = cfg.get("mic_name")
        self.system_name: str = SYSTEM_TAP_NAME     # the only system-audio source
        if cfg.get("system_name") != SYSTEM_TAP_NAME or "previous_system_name" in cfg:
            # Older configs may name a virtual audio device: replaced.
            cfg = {k: v for k, v in cfg.items() if k != "previous_system_name"}
            cfg["system_name"] = SYSTEM_TAP_NAME
            CONFIG_PATH.write_text(json.dumps(cfg, indent=2))
        self.live_window: LiveTranscriptWindow | None = None
        self.reader_thread: threading.Thread | None = None
        self.library = Library(RECORDINGS_DIR)
        self.voices = Voices(HERE / VOICES_FILE)
        self.main_window = None

        self.open_item = rumps.MenuItem("Open EchoWrite…", callback=self.on_open_window)
        self.start_item = rumps.MenuItem("Start recording", callback=self.on_start)
        self.pause_item = rumps.MenuItem("Pause recording", callback=self.on_toggle_pause)
        self.pause_item.set_callback(None)  # disabled until recording
        self.stop_item = rumps.MenuItem("Stop recording", callback=self.on_stop)
        self.stop_item.set_callback(None)  # disabled until recording

        self.mic_menu = rumps.MenuItem("Mic device")
        self.history_menu = rumps.MenuItem("Recent recordings")

        self.system_only_item = rumps.MenuItem(
            "System audio only (no mic)", callback=self.on_toggle_system_only
        )
        self.live_item = rumps.MenuItem(
            "Live transcript preview", callback=self.on_toggle_live
        )
        self.dictation_item = rumps.MenuItem(
            "Dictation", callback=self.on_toggle_dictation
        )
        self.system_only_item.state = int(self.settings["system_only"])
        self.live_item.state = int(self.settings["live"])
        self.dictation_item.state = int(self.settings["dictation"])
        self.dictation_item.title = f"Dictation (hold {self._shortcut_names()})"
        self.pill: DictationPill | None = None
        self.dictation = DictationService(PYTHON, DICTATE_SCRIPT, HERE, LOG_PATH,
                                          _child_env, self._on_dictation_event)

        # Use rumps's nested-list syntax so the submenus' NSMenu is built
        # at the same time as the parent menu. Calling clear() on an empty
        # MenuItem before this point fails because _menu is still None.
        self.menu = [
            self.open_item,
            None,
            self.start_item,
            self.pause_item,
            self.stop_item,
            None,
            [self.mic_menu, self._build_device_items("mic", self.mic_name)],
            None,
            self.system_only_item,
            self.live_item,
            None,
            self.dictation_item,
            None,
            [self.history_menu, self._build_history_items()],
            None,
            rumps.MenuItem("Refresh devices", callback=self.on_refresh_devices),
            rumps.MenuItem("Open recordings folder", callback=self.on_open_folder),
            None,
            rumps.MenuItem("Check for Updates…", callback=self.on_check_updates),
            rumps.MenuItem("Quit", callback=self.on_quit),
        ]
        self.timer = rumps.Timer(self.tick, TICK_S)
        # Only runs while the floating live window has text left to type.
        self._type_timer = rumps.Timer(self._type_tick, 1.0 / TYPE_FPS)

        self.hotkeys = None
        self.hotkey_status: list[dict] = []
        if not IS_WINDOWS:
            # Carbon hotkeys attach to the application event target, so NSApp
            # must exist first (rumps would create it in run() anyway).
            from AppKit import NSApplication
            NSApplication.sharedApplication()
        try:
            self.hotkeys = hk.HotkeyManager()
        except OSError as e:
            print(f"hotkeys unavailable: {e}")
        actions = {
            "toggle_record": self.on_hotkey_record,
            "pause": lambda: self.on_toggle_pause(None),
            "open_window": self.show_window,
            "note": self.on_hotkey_note,
        }
        for action, label, mods, key in (HOTKEYS if hk else []):
            ok = bool(self.hotkeys) and self.hotkeys.register(mods, key, actions[action])
            self.hotkey_status.append(
                {"label": label, "keys": hk.describe(mods, key), "ok": ok}
            )

        self._launch_timer = rumps.Timer(self._on_launch, 0.2)
        self._launch_timer.start()
        # Call detection: which apps hold the microphone (Core Audio process
        # objects, macOS 14.2+). Identity only, no audio. A 3 s timer of its own.
        self._meeting = None              # name of the calling app holding the mic
        self._meeting_gone_at = 0.0       # when it released the mic (debounce)
        self._meeting_auto = False        # this recording was started by detection
        self._meeting_prompted = None     # app we already offered to record for this call
        global _APP
        _APP = self
        if not IS_WINDOWS:
            self._meeting_timer = rumps.Timer(self._meeting_tick, MEETING_POLL_S)
            self._meeting_timer.start()
        else:                             # call detection + warm-up after sleep / unlock, as on the Mac
            self._meeting_timer = rumps.Timer(self._meeting_tick, MEETING_POLL_S)
            self._meeting_timer.start()

    def _meeting_tick(self, _timer) -> None:
        self._notice_return()
        if not self.settings.get("detect_meetings", True):
            self._meeting = None
            return
        own = {p.pid for p in (self.proc, getattr(self.dictation, "proc", None)) if p is not None}   # our recorder / dictation
        name = meeting_app(apps_using_mic(), own)
        now = time.monotonic()
        if name:
            self._meeting_gone_at = 0.0
            if self._meeting != name:
                self._meeting = name
                if self.proc is None and self.phase == "idle" and self._meeting_prompted != name:
                    self._meeting_prompted = name
                    if self.settings.get("auto_record_meetings"):
                        self.on_start(None)
                        self._meeting_auto = self.proc is not None
                        self._notify(f"Recording your {name} call", "It stops by itself when the call ends.", kind="ok")
                    else:
                        try:
                            rumps.notification("EchoWrite", f"{name} is using your microphone",
                                               "Click to record this call.", data={"echowrite": "record-meeting"})
                        except Exception:  # noqa: BLE001
                            pass
                        keys = next((h["keys"] for h in self.hotkey_status if h["ok"]), "")
                        where = "the tray icon" if IS_WINDOWS else "the menu bar"
                        self._push("toast", {"text": f"{name} is using your microphone — Record from {where}"
                                                     + (f" or press {keys}" if keys else "") + " to record this call",
                                             "kind": "ok"})
            return
        if self._meeting is None:
            return
        if not self._meeting_gone_at:
            self._meeting_gone_at = now
        elif now - self._meeting_gone_at >= MEETING_END_S:        # the call app let go of the mic
            ended, self._meeting, self._meeting_prompted = self._meeting, None, None
            if self._meeting_auto and self.proc is not None and self.phase in ("starting", "recording"):
                self.on_stop(None)
                self._notify(f"{ended} call ended", "Recording stopped and transcribing.", kind="ok")
            self._meeting_auto = False

    def _notice_return(self) -> None:
        """Every 3 s (the call-detection timer): did the Mac just wake (the
        wall clock jumped) or the screen unlock? Then warm dictation up before
        the first key press — after hours or hibernation it took seconds."""
        now = time.time()
        last, self._last_tick_wall = getattr(self, "_last_tick_wall", now), now
        locked = _screen_locked()
        was = getattr(self, "_was_locked", locked)
        self._was_locked = locked
        if (now - last > 60 or (was and not locked)) and self.dictation.running:
            self.dictation.send("w")

    def _on_launch(self, timer) -> None:
        timer.stop()
        self._sync_dictation()
        if self.settings.get("open_window_on_launch", True):
            self.show_window()

    # ---------- dictation ----------

    def on_toggle_dictation(self, _item):
        self._set_setting("dictation", not self.settings["dictation"])

    def _dictation_model_ready(self) -> bool:
        if MLX_OK:
            return model_cached(PARAKEET_V2)
        onnx = Path.home() / ".cache" / "echowrite" / "models" / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"
        return (onnx / "encoder.int8.onnx").exists()

    def _dictation_args(self) -> list[str]:
        s = self.settings
        args = ["--model", PARAKEET_V2]
        if s.get("dictation_mic"):
            args += ["--mic", s["dictation_mic"]]
        if not s.get("dictation_sounds", True):
            args.append("--no-sounds")
        if s.get("dictation_mute_audio"):
            args.append("--mute-audio")
        if s.get("dictation_press_enter"):
            args.append("--press-enter")
        if not s.get("dictation_stats", True):
            args.append("--no-stats")
        if not s.get("dictation_fillers", True):
            args.append("--keep-fillers")
        if not s.get("dictation_context", True):
            args.append("--no-context")
        if s.get("dictation_enhance") and IS_WINDOWS and _enhance_ready():
            args.append("--enhance")                  # the daemon finds the GGUF itself
        elif s.get("dictation_enhance") and MLX_OK:
            # A local model folder (a fine-tuned Enhance model)
            # wins if set and present; else the older model keeps Enhance working
            # until the new one is downloaded.
            custom = Path(str(s.get("dictation_enhance_model") or "")).expanduser()
            model = str(custom) if str(custom) not in ("", ".") and (custom / "config.json").exists() else \
                next((m for m in (ENHANCE_MODEL, ENHANCE_MODEL_LEGACY) if model_cached(m)), None)
            if model:
                args.append("--enhance")
                if model != ENHANCE_MODEL:
                    args += ["--enhance-model", model]
        spec = self._shortcut_spec()
        if spec != "63":
            args += ["--shortcut", spec]
        if float(s.get("dictation_history_days") or 0) > 0:
            args += ["--history-days", str(float(s["dictation_history_days"]))]
        styles = _styles_spec(s.get("dictation_styles"))
        if styles != _styles_spec(DEFAULT_SETTINGS["dictation_styles"]):
            args += ["--styles", styles]
        return args

    def _sync_dictation(self) -> None:
        """Start, restart (settings changed) or stop the dictation process."""
        if not DICTIONARY_PATH.exists():       # what Settings shows is what the daemon applies
            try:
                DICTIONARY_PATH.write_text(json.dumps(_DICTIONARY_TEMPLATE, indent=2, ensure_ascii=False))
            except OSError:
                pass
        if not self.settings.get("dictation"):
            self.dictation.stop()
            if self.pill is not None:
                self.pill.close()
            return
        if not self._dictation_model_ready():
            self.dictation.status = "error"
            self.dictation.error = ("Dictation needs its speech model — run install.ps1 again to download it."
                                    if IS_WINDOWS else
                                    "Dictation needs Parakeet TDT v2 — download it in Settings → Transcription.")
            self._notify("Dictation unavailable", self.dictation.error)
            return
        try:
            self.dictation.ensure(self._dictation_args())
        except OSError as e:
            self.dictation.status, self.dictation.error = "error", str(e)
            self._notify("Dictation failed to start", str(e))

    def _on_dictation_event(self, kind: str, arg: str) -> None:
        """Main thread (hopped by DictationService)."""
        if kind == "exited" and self.pill is not None:
            self.pill.set_state("idle")         # a crashed daemon must not leave the pill up
        if self.pill is None and kind in ("state", "level", "hint", "pasted", "error"):
            try:
                if IS_WINDOWS:
                    from echowrite_pill_win import WinPill
                    self.pill = WinPill()
                else:
                    self.pill = DictationPill()
            except Exception as e:  # noqa: BLE001
                print(f"dictation pill unavailable: {e}")
                return
        if kind == "state":
            self.pill.set_state(arg)
        elif kind == "level":
            try:
                self.pill.level(float(arg))
            except ValueError:
                pass
        elif kind == "hint":
            self.pill.flash(arg)
        elif kind == "pasted":
            words, _, ms = arg.partition(" ")
            self.pill.flash(f"✓  {words} words · {int(ms or 0) / 1000:.1f}s", 0.9)
            self._push("dictated", {})
        elif kind == "meeting":
            self.on_hotkey_record()
        elif kind == "shortcut-recording":
            self._push("shortcut", {"state": "recording"})
        elif kind == "shortcut":
            why = self._shortcut_from_daemon(arg)
            self._push("shortcut", {"state": "rejected", "reason": why} if why
                       else {"state": "saved", "label": arg.partition(" ")[2]})
        elif kind == "shortcut-rejected":
            self._push("shortcut", {"state": "rejected", "reason": arg})
        elif kind == "shortcut-cancelled":
            self._push("shortcut", {"state": "cancelled"})
        elif kind == "error":
            self.pill.flash(arg[:60], 4.0)
            self._notify("Dictation", arg)
        if kind in ("ready", "error", "exited"):
            self._push("config", self._config())
            # The error line already notified; only an exit without one needs a notice.
            if kind == "exited" and self.dictation.status == "error" \
                    and not self.dictation.error_notified:
                self._notify("Dictation stopped", self.dictation.error)

    def _shortcuts(self) -> list[dict]:
        return self.settings.get("dictation_shortcuts") or [dict(DEFAULT_SHORTCUT)]

    def _shortcut_spec(self) -> str:
        return ";".join(",".join(str(c) for c in sc["codes"]) for sc in self._shortcuts())

    def _shortcut_names(self) -> str:
        """"fn or Left ⌥" — for menus, gesture rows and status text."""
        names = [sc.get("label") or "?" for sc in self._shortcuts()]
        return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]

    def _gesture_rows(self) -> list[dict]:
        """The gesture list with the user's shortcut(s) in place of fn."""
        key = self._shortcut_names()
        mod_codes = (160, 161, 162, 163, 164, 165, 91, 92) if IS_WINDOWS else (63, 55, 54, 58, 61, 59, 62, 56, 60)
        all_mods = all(all(c in mod_codes for c in sc["codes"])
                       for sc in self._shortcuts())
        rows = []
        for label, keys in DICTATION_GESTURES:
            if keys == "Double-tap fn  or  fn Space":
                keys = "Double-tap fn  or  hold it + Space" if all_mods else "Double-tap fn"
            rows.append({"label": label, "keys": keys.replace("fn", key)})
        return rows

    def _apply_shortcuts(self, lst: list[dict]) -> None:
        """Save the list and hand it to the running daemon (no restart, so
        the models stay loaded)."""
        self.settings["dictation_shortcuts"] = lst[:MAX_SHORTCUTS] or [dict(DEFAULT_SHORTCUT)]
        save_settings(self.settings)
        if self.dictation.send("s " + self._shortcut_spec()):
            self.dictation.args = self._dictation_args()
        self.dictation_item.title = f"Dictation (hold {self._shortcut_names()})"
        self._push("config", self._config())

    def _shortcut_from_daemon(self, arg: str) -> str | None:
        """"<codes> <label>" — a newly recorded shortcut: add it to the list.
        Returns a message if it wasn't added."""
        codes_s, _, label = arg.partition(" ")
        try:
            codes = [int(c) for c in codes_s.split(",") if c]
        except ValueError:
            return "Couldn't read that shortcut"
        lst = list(self._shortcuts())
        if not codes:
            return "No key pressed"
        if any(sorted(sc["codes"]) == sorted(codes) for sc in lst):
            return f"{label.strip()} is already a shortcut"
        if len(lst) >= MAX_SHORTCUTS:
            return f"Up to {MAX_SHORTCUTS} shortcuts — remove one first"
        lst.append({"codes": codes, "label": label.strip() or "?"})
        self._apply_shortcuts(lst)
        return None

    def _dictionary(self) -> dict:
        try:
            return json.loads(DICTIONARY_PATH.read_text())
        except (OSError, ValueError):
            return dict(_DICTIONARY_TEMPLATE)

    # ---------- main window ----------

    def show_window(self) -> None:
        if self.main_window is None:
            if IS_WINDOWS:
                from echowrite_window_win import MainWindow
            else:
                from echowrite_window import MainWindow
            self.main_window = MainWindow(
                UI_DIR, HERE, self.handle_ui,
                on_quit=lambda: self.on_quit(None), icon_path=ICON_PATH,
            )
        _refresh_portaudio()
        self.main_window.show()
        self._push("config", self._config())
        self.timer.start()

    def on_open_window(self, _):
        self.show_window()

    def _window_visible(self) -> bool:
        return self.main_window is not None and self.main_window.visible

    def _push(self, event: str, payload) -> None:
        if self.main_window is not None:
            self.main_window.push(event, payload)

    @staticmethod
    def _banner(title: str, message: str) -> None:
        """macOS notification; never raises (rumps raises RuntimeError on a
        Python without a bundle id, e.g. pyenv/uv builds run from a terminal)."""
        try:
            rumps.notification("EchoWrite", title, message)
        except Exception as e:  # noqa: BLE001
            print(f"notification unavailable: {e}", file=sys.stderr)

    def _notify(self, title: str, message: str, kind: str = "err") -> None:
        self._banner(title, message)
        self._push("toast", {"text": f"{title}. {message}" if message else title,
                             "kind": kind})

    # ---------- device menus ----------

    def _build_device_items(self, kind: str, current: str | None) -> list[rumps.MenuItem]:
        """Mic menu items (system audio has no choice: it's always the tap /
        loopback)."""
        items = []
        for d in list_input_devices(min_channels=1):
            label = f"{d['name']}  (in={d['max_input_channels']})"
            item = rumps.MenuItem(
                label, callback=self._make_device_pick(kind, d["name"])
            )
            item.state = 1 if d["name"] == current else 0
            items.append(item)
        return items

    def rebuild_device_menus(self) -> None:
        """Rebuild submenu items. Safe to call only after self.menu has been
        assigned (i.e. after __init__ completes), because clear() needs the
        underlying NSMenu to exist."""
        for menu, current, kind in (
            (self.mic_menu, self.mic_name, "mic"),
        ):
            menu.clear()
            for item in self._build_device_items(kind, current):
                menu.add(item)

    def _set_device(self, kind: str, name: str) -> None:
        if kind != "mic":
            raise ValueError("System audio is always recorded from this computer directly")
        self.mic_name = name
        write_config({"mic_name": self.mic_name, "system_name": self.system_name})
        self.rebuild_device_menus()
        self._push("config", self._config())

    def _make_device_pick(self, kind: str, name: str):
        def cb(_):
            self._set_device(kind, name)
        return cb

    def on_refresh_devices(self, _):
        _refresh_portaudio()
        self.rebuild_device_menus()
        self._push("config", self._config())

    # ---------- recordings history ----------

    def _build_history_items(self) -> list[rumps.MenuItem]:
        items_data = self.library.scan()[:HISTORY_LIMIT]
        if not items_data:
            empty = rumps.MenuItem("(no recordings yet)")
            empty.set_callback(None)
            return [empty]
        items = []
        for it in items_data:
            dt = datetime.fromisoformat(it["start"])
            label = f"{dt:%Y-%m-%d %H:%M}"
            if it["title"]:
                label += f"  {it['title'][:40]}"
            if it["transcriptPath"]:
                label += "  [T]"
            items.append(rumps.MenuItem(label, callback=self._make_history_pick(it["id"])))
        return items

    def _make_history_pick(self, rec_id: str):
        def cb(_):
            self.show_window()
            self._push("navigate", {"view": "detail", "id": rec_id})
        return cb

    def rebuild_history_menu(self) -> None:
        self.history_menu.clear()
        for item in self._build_history_items():
            self.history_menu.add(item)

    # ---------- toggles / settings ----------

    def on_toggle_system_only(self, _item):
        self._set_setting("system_only", not self.settings["system_only"])

    def on_toggle_live(self, _item):
        self._set_setting("live", not self.settings["live"])

    def _set_setting(self, key: str, value) -> None:
        if key == "dictation_enhance" and value and not _enhance_supported():
            raise ValueError("Enhance needs a Mac with Apple Silicon (or Windows)" if not IS_WINDOWS else
                             "Enhance needs llama-cpp-python — run install.cmd again")
        s = self.settings
        if key == "engine":
            if value not in MODELS:
                raise ValueError(f"unknown engine {value!r}")
            s["engine"] = value
            if not _model_entry(value, s["model"]):
                s["model"] = DEFAULT_MODEL[value]
        elif key == "model":
            if not _model_entry(s["engine"], value):
                raise ValueError(f"unknown model {value!r}")
            s["model"] = value
        elif key in ("live", "float_live_window", "system_only",
                     "open_window_on_launch", "voices", "dictation", "dictation_sounds",
                     "dictation_mute_audio", "dictation_press_enter", "dictation_stats",
                     "dictation_enhance", "dictation_fillers", "dictation_context",
                     "detect_meetings", "auto_record_meetings"):
            s[key] = bool(value)
        elif key == "dictation_mic":
            s[key] = str(value) if value else None
        elif key == "dictation_history_days":
            days = float(value or 0)
            if days not in (0, 1, 7, 30):
                raise ValueError("history: 0, 1, 7 or 30 days")
            s[key] = days
        elif key == "dictation_styles":
            if not isinstance(value, dict):
                raise ValueError("styles must be an object")
            s[key] = {c: (value.get(c) if value.get(c) in _STYLE_NAMES else DEFAULT_SETTINGS[key][c])
                      for c in _STYLE_CATS}

        elif key == "auto_stop_minutes":
            s[key] = max(0, min(240, int(value)))
        elif key == "echo_cancel":
            if value not in ("auto", "on", "off"):
                raise ValueError("echo cancellation: auto, on or off")
            s[key] = value
        elif key == "open_at_login":
            self._set_login_item(bool(value))
        else:
            raise ValueError(f"unknown setting {key!r}")
        save_settings(s)
        if key == "dictation_enhance" and value and not _enhance_ready():
            self._download_enhance_model()     # dictation restarts with --enhance when it lands
        self.system_only_item.state = int(s["system_only"])
        self.live_item.state = int(s["live"])
        self.dictation_item.state = int(s["dictation"])
        if key in _DICTATION_KEYS:
            self._sync_dictation()
        elif key == "dictation_styles" and self.dictation.send("y " + _styles_spec(s[key])):
            self.dictation.args = self._dictation_args()       # applied live: the models stay loaded
        elif key == "dictation_history_days":
            if not s[key]:
                _clear_history()                               # off = nothing kept, including what was kept
            if self.dictation.send(f"h {s[key]}"):
                self.dictation.args = self._dictation_args()
        self._push("config", self._config())

    def _set_login_item(self, enabled: bool) -> None:
        if IS_WINDOWS:
            pythonw = PYTHON.with_name("pythonw.exe")
            winplat.set_login_item(enabled, f'"{pythonw}" "{HERE / "echowrite_menubar.py"}"')
            return
        if not enabled:
            LAUNCH_AGENT_PATH.unlink(missing_ok=True)
            return
        if _is_bundled():
            from Foundation import NSBundle
            program = ["/usr/bin/open", "-a", str(NSBundle.mainBundle().bundlePath())]
        else:
            program = [str(PYTHON), str(HERE / "echowrite_menubar.py")]
        LAUNCH_AGENT_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(LAUNCH_AGENT_PATH, "wb") as f:
            plistlib.dump({
                "Label": LAUNCH_AGENT_LABEL,
                "ProgramArguments": program,
                "RunAtLoad": True,
                "ProcessType": "Interactive",
                "WorkingDirectory": str(HERE),
            }, f)

    # ---------- recording ----------

    def on_hotkey_note(self) -> None:
        self.show_window()
        self._push("navigate", {"view": "live", "focusNote": True})

    def add_note(self, text: str) -> dict:
        """Send 'n <text>' to the recorder, which stamps it with recorded
        time and writes the .notes.txt sidecar (see record_meeting)."""
        text = " ".join(text.split())          # one line on the wire
        if not text:
            raise ValueError("Note is empty")
        if self.proc is None or self.proc.stdin is None or \
                self.phase not in ("starting", "recording"):
            raise RuntimeError("Notes can be added while recording")
        try:
            self.proc.stdin.write(f"n {text}\n".encode("utf-8"))
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            raise RuntimeError("The recorder isn't accepting input") from e
        note = {"t": self._elapsed(), "text": text}
        self.rec_notes.append(note)
        return note

    def name_live_voice(self, uid: int, name: str) -> str:
        """Name the voice of live line `uid` ('v <id> <name>' to the recorder):
        it's labelled for the rest of the call, and after the meeting the
        recorder saves the voiceprint under that name."""
        name = check_name(name)
        if self.proc is None or self.proc.stdin is None or \
                self.phase not in ("starting", "recording"):
            raise RuntimeError("The recording has ended — name the voice in the transcript")
        try:
            self.proc.stdin.write(f"v {int(uid)} {name}\n".encode("utf-8"))
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            raise RuntimeError("The recorder isn't accepting input") from e
        return name

    def edit_live_note(self, index: int, text: str) -> list[dict]:
        """Fix/delete note `index` (0-based) of the recording in progress.
        The recorder owns the .notes.txt file while recording, so the edit
        goes over stdin ('e <n> <text>', 1-based) rather than touching it."""
        text = " ".join(text.split())
        if self.proc is None or self.proc.stdin is None or \
                self.phase not in ("starting", "recording"):
            raise RuntimeError("The recording has ended — edit the note in the transcript")
        if not 0 <= index < len(self.rec_notes):
            raise ValueError("Note not found")
        try:
            self.proc.stdin.write(f"e {index + 1} {text}\n".encode("utf-8"))
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as e:
            raise RuntimeError("The recorder isn't accepting input") from e
        if text:
            self.rec_notes[index]["text"] = text
        else:
            del self.rec_notes[index]
        return self.rec_notes

    def on_hotkey_record(self) -> None:
        if self.phase == "idle":
            self.on_start(None)
        elif self.phase in ("starting", "recording"):
            self.on_stop(None)

    def on_start(self, _):
        if self.proc is not None:
            return
        system_only = self.settings["system_only"]
        live = self.settings["live"]
        engine, model = self.settings["engine"], self.settings["model"]
        if not system_only and not self.mic_name:
            self._notify("Mic not chosen", "Pick your microphone first.")
            self.show_window()
            self._push("navigate", {"view": "settings"})
            return

        # Verify the devices still exist (hot-swapped headset, stale config)
        # before spawning, so failures surface here instead of as a cryptic
        # "exited with code 1" from the subprocess.
        # A USB headset appears twice under one name (output half + input
        # half), so match on name *and* input channels, like the CLI's
        # find_device_by_name does.
        _refresh_portaudio()
        devices = sd.query_devices()
        if not tap_supported():
            self._notify("System audio unavailable",
                         "Recording the other side of a call needs macOS 14.2 or later.")
            return
        if not system_only:
            mic_dev = next((d for d in devices if d["name"] == self.mic_name
                            and d["max_input_channels"] >= 1), None)
            if mic_dev is None:
                self._notify(
                    "Mic device unavailable",
                    f"{self.mic_name!r} is not connected or has no input "
                    "channels. Pick a mic from the menu.",
                )
                return

        entry = _model_entry(engine, model)
        if entry and not model_cached(entry["repo"]):
            self._notify("Model not downloaded",
                         f"{entry['label']} isn't on this {'PC' if IS_WINDOWS else 'Mac'} yet. Download it "
                         "in Settings → Transcription first.")
            self.show_window()
            self._push("navigate", {"view": "settings"})
            return

        args = [str(PYTHON), str(RECORD_SCRIPT), "--no-prompt", "--emit-levels",
                "--engine", engine, "--model", model]
        if system_only:
            args.append("--system-only")
        if live:
            args += ["--live", "--live-interim"]
        auto_stop = self.settings["auto_stop_minutes"]
        if auto_stop:
            args += ["--auto-stop-minutes", str(auto_stop)]
        if not self.settings["voices"]:
            args.append("--no-voices")
        args += ["--echo-cancel", self.settings.get("echo_cancel", "auto")]
        # The recorder transcribes by itself after "saved"; one file per process.
        self._rec_progress = Path(tempfile.gettempdir()) / f"echowrite_rec_{os.getpid()}_{time.time_ns()}.json"
        args += ["--progress-file", str(self._rec_progress)]

        # Close any leftover window from the previous recording so we get a
        # fresh transcript pane per session.
        if self.live_window is not None:
            self.live_window.close()
            self.live_window = None

        if live and self.settings.get("float_live_window"):
            try:
                if IS_WINDOWS:
                    import echowrite_window_win as ww
                    self.live_window = ww.LiveWindow()
                else:
                    self.live_window = LiveTranscriptWindow()
            except Exception as e:  # noqa: BLE001
                self._notify("Live window unavailable",
                             f"{e}. Recording will still proceed without it.")
                self.live_window = None

        self.log_handle = open(LOG_PATH, "ab")
        # stdout is always read by a thread: besides live-preview lines it
        # carries the status lines (recording started / auto-stopped / saved)
        # and level meters that drive the UI. The thread tees to the log.
        # start_new_session=True puts the recording subprocess in its own
        # session so on_quit can detach it: when the menu-bar app exits the
        # subprocess keeps running and finishes transcription on its own.
        # Killing it on quit would leave a .wav with no .transcript.txt.
        try:
            self.proc = subprocess.Popen(
                args,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                cwd=str(HERE),
                bufsize=-1,     # buffered: readline() was one syscall per byte; writes flush()
                **_spawn_kwargs(),
                # A piped stdout is block-buffered; status lines must arrive
                # as they're printed or the UI phase lags behind.
                env=_child_env(PYTHONUNBUFFERED="1"),
            )
        except OSError as e:
            self.log_handle.close()
            self.log_handle = None
            if self.live_window is not None:
                self.live_window.close()
                self.live_window = None
            self._notify("Failed to start recording", str(e))
            return
        self.events = queue.Queue()
        self.reader_thread = threading.Thread(
            target=_stdout_reader,
            args=(self.proc.stdout, self.events, self.log_handle),
            daemon=True,
        )
        self.reader_thread.start()

        self.phase = "starting"
        self.rec_stem = None
        self.rec_notes = []
        self.rec_opts = {"systemOnly": system_only, "live": live,
                         "autoStop": auto_stop}
        self.levels = [0.0, 0.0]
        self.start_time = datetime.now()
        self.paused = False
        self.pause_started_at = None
        self.paused_total_s = 0.0
        self.title = STARTING_TITLE
        self.start_item.set_callback(None)
        self.pause_item.title = "Pause recording"
        self.pause_item.set_callback(None)  # enabled once capture starts
        self.stop_item.set_callback(self.on_stop)
        self.timer.start()
        self._push_rec()

    def _enter_stopping(self) -> None:
        # The subprocess now writes the WAV and runs transcription, which
        # can take minutes. Disable Stop/Pause so the user can't re-trigger
        # them, and freeze the title so the timer doesn't keep ticking past
        # the recorded duration. tick() detects exit and restores idle.
        if self.paused and self.pause_started_at is not None:
            self.paused_total_s += (datetime.now() - self.pause_started_at).total_seconds()
            self.pause_started_at = None
        self.frozen_elapsed = self._elapsed()
        self.phase = "stopping"
        self.stop_item.set_callback(None)
        self.pause_item.set_callback(None)
        self.title = STOPPING_TITLE
        self._push_rec()

    def on_stop(self, _):
        if self.proc is None or self.proc.stdin is None:
            return
        if self.phase not in ("starting", "recording"):
            return
        try:
            self.proc.stdin.write(b"\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError):
            pass
        self._enter_stopping()

    def on_toggle_pause(self, _):
        # Send the pause toggle to the recording subprocess. The CLI's
        # stdin protocol accepts 'p\n' for pause/resume and '\n' for stop.
        # If the write fails (subprocess gone), tick() will clean up.
        if self.proc is None or self.proc.stdin is None or self.phase != "recording":
            return
        try:
            self.proc.stdin.write(b"p\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError):
            return
        now = datetime.now()
        if self.paused:
            # Resume: fold the paused interval into paused_total_s.
            if self.pause_started_at is not None:
                self.paused_total_s += (now - self.pause_started_at).total_seconds()
            self.pause_started_at = None
            self.paused = False
            self.pause_item.title = "Pause recording"
        else:
            self.paused = True
            self.pause_started_at = now
            self.pause_item.title = "Resume recording"
        self._push_rec()

    def _elapsed(self) -> float:
        if self.phase in ("stopping", "transcribing"):
            return getattr(self, "frozen_elapsed", 0.0)
        if self.phase != "recording" or self.start_time is None:
            return 0.0
        now = datetime.now()
        # Recorded time = wall clock − completed pauses − current pause.
        # Without this the timer would race ahead of the WAV's actual
        # duration, since paused audio is dropped before write.
        elapsed_s = (now - self.start_time).total_seconds() - self.paused_total_s
        if self.paused and self.pause_started_at is not None:
            elapsed_s -= (now - self.pause_started_at).total_seconds()
        return max(0.0, elapsed_s)

    def _drain_events(self) -> None:
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                return
            kind = ev[0]
            if kind == "levels":
                self.levels = ev[1]
            elif kind == "live":
                _, label, text, name, uid = ev
                if self.live_window is not None and not self.live_window.closed:
                    self.live_window.q.put((label, text, name))
                self._push("live", {"speaker": label, "text": text, "name": name, "id": uid})
            elif kind == "interim":
                _, label, text, name, uid = ev
                self._push("interim", {"speaker": label, "text": text, "name": name, "id": uid})
            elif kind == "relabel":
                _, uid, name = ev
                self._push("liveVoice", {"id": uid, "name": name})
            elif kind == "started" and self.phase == "starting":
                # Model loaded, capture running: start the clock now so the
                # timer matches the WAV instead of counting model-load time.
                self.phase = "recording"
                self.start_time = datetime.now()
                self.pause_item.set_callback(self.on_toggle_pause)
                self._push_rec()
            elif kind == "waiting_mic" and self.phase == "starting":
                self.title = "● headset…"
                self._push("toast", {"text": "Connecting to your headset's mic — Bluetooth headsets take a few seconds…",
                                     "kind": "ok"})
            elif kind == "autostop" and self.phase in ("starting", "recording"):
                self._enter_stopping()
                mins = self.settings["auto_stop_minutes"]
                self._notify("Recording auto-stopped",
                             f"No audio for {mins} min. Saving and transcribing.",
                             kind="ok")
            elif kind == "saved":
                self.rec_stem = Path(ev[1]).stem
                if self.proc is not None and self.phase in ("starting", "recording", "stopping"):
                    self._handoff_to_background(self.rec_stem)
                    return              # self.events was swapped: the rest belongs to the old process
                self._push("library", {})
                self._push_rec()

    def _reset_recording_state(self) -> None:
        """Back to idle: Start enabled, timers and pause accounting cleared."""
        self.proc = None
        self.phase = "idle"
        self.start_time = None
        self.paused = False
        self.pause_started_at = None
        self.paused_total_s = 0.0
        self.levels = [0.0, 0.0]
        self.title = IDLE_TITLE + (" ⋯" if self.background else "")
        self.start_item.set_callback(self.on_start)
        self.pause_item.title = "Pause recording"
        self.pause_item.set_callback(None)
        self.stop_item.set_callback(None)

    def _handoff_to_background(self, stem: str) -> None:
        """The WAV is on disk: the recorder process goes on transcribing by
        itself while the app is free to record again. Each process has its
        own stdout reader, log handle and event queue, so a new recording
        never sees the old one's output."""
        proc = self.proc
        try:
            proc.stdin.close()          # it no longer reads commands
        except (OSError, AttributeError):
            pass
        self.background.append({"proc": proc, "stem": stem, "reader": self.reader_thread,
                                "log": self.log_handle, "events": self.events,
                                "since": datetime.now(),
                                "progress": getattr(self, "_rec_progress", None)})
        self._rec_progress = None
        self.reader_thread = None
        self.log_handle = None
        self.events = queue.Queue()
        self._reset_recording_state()
        self.rebuild_history_menu()
        self._push("library", {})
        self._push_rec()
        self._push("toast", {"text": "Saved — transcribing in the background. You can start another recording.",
                             "kind": "ok"})

    def _poll_background(self) -> None:
        """Finish up recordings whose background transcription has ended."""
        for entry in list(self.background):
            rc = entry["proc"].poll()
            if rc is None:
                continue
            self.background.remove(entry)
            if entry.get("progress") is not None:
                entry["progress"].unlink(missing_ok=True)
            if entry["reader"] is not None:
                entry["reader"].join(timeout=1.0)
            if entry["log"] is not None:
                try:
                    entry["log"].close()
                except OSError:
                    pass
            stem = entry["stem"]
            try:
                self.rebuild_history_menu()     # rescans, so the new transcript pairs up
            except Exception as e:  # noqa: BLE001
                print(f"history menu refresh failed: {e!r}", file=sys.stderr)
            item = self.library.get(stem)
            if rc == 0 and item and item["transcriptPath"]:
                self._banner("Transcript ready", self._new_voices_hint(stem) or (item.get("title") or stem))
                self._push("toast", {"text": "Transcript ready", "kind": "ok"})
                if self.phase == "idle":        # don't pull someone out of a new recording
                    self._push("finished", {"id": stem})
            else:
                self._notify("Transcription failed", f"{stem}.wav is saved — use Transcribe to retry. See {LOG_PATH}")
            self._push("library", {})
            if self.phase == "idle":
                self.title = IDLE_TITLE + (" ⋯" if self.background else "")
            self._push_rec()

    def _type_tick(self, _) -> None:
        lw = self.live_window
        if lw is None or lw.closed or not lw.type_step():
            self._type_timer.stop()

    def _rec_state(self) -> dict:
        return {
            "status": self.phase,
            "paused": self.paused,
            "elapsed": self._elapsed(),
            "stem": self.rec_stem,
            "background": [e["stem"] for e in self.background],   # still transcribing
            "progress": self._progress_map(),                      # {stem: {stage, pct}}
            "noteCount": len(self.rec_notes),
            **self.rec_opts,
        }

    def _progress_map(self) -> dict:
        out = {e["stem"]: _read_progress(e.get("progress")) for e in self.background}
        if self.job is not None and self.job.get("id") and self.job["kind"] == "transcribe":
            out[self.job["id"]] = _read_progress(JOB_PROGRESS)
        return out

    def _job_state(self):
        if self.job is None:
            return None
        st = {"id": self.job.get("id"), "kind": self.job["kind"], "what": self.job.get("what"),
              "label": self.job.get("label") or "", "queued": len(self._imports),
              "stage": "", "pct": None}
        if self.job["kind"] == "transcribe":
            st.update(_read_progress(JOB_PROGRESS))
        return st

    def _push_rec(self) -> None:
        if self.main_window is not None:
            self._push("rec", {"rec": self._rec_state(), "job": self._job_state()})

    def tick(self, _):
        self._drain_events()

        # Drain live preview lines into the floating window if it's open.
        # Pumping AppKit here (rather than a separate run loop) keeps it
        # cooperative with rumps's NSApp run loop on the same main thread.
        if self.live_window is not None:
            if self.live_window.closed:
                self.live_window = None
            else:
                self.live_window.drain()
                if self.live_window.pending():
                    self._type_timer.start()

        self._poll_job()
        self._poll_background()

        if self.proc is None and (self.job is not None or self.background) and self._window_visible():
            now = time.monotonic()
            if now - getattr(self, "_progress_pushed", 0.0) >= 0.5:   # the % on screen
                self._progress_pushed = now
                self._push_rec()
        if self.proc is None:
            # Nothing recording. Keep the timer running only while there's
            # a window, a background job, or a background transcription.
            if self.live_window is None and self.job is None and not self.background \
                    and not self._window_visible():
                self.timer.stop()
            return
        rc = self.proc.poll()
        if rc is None:
            if self.phase == "recording":
                secs = int(self._elapsed())
                h, rem = divmod(secs, 3600)
                m, s = divmod(rem, 60)
                label = f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
                prefix = PAUSED_PREFIX if self.paused else RECORDING_PREFIX
                self.title = f"{prefix}{label}"
                if self._window_visible():
                    self._push("levels", self.levels)
            if self._window_visible():
                self._push_rec()
            return

        # finished

        # Wait briefly for the reader thread to flush remaining output,
        # then drain once more so final preview/status lines land. The live
        # window stays open — user closes it manually so they can copy text.
        if self.reader_thread is not None:
            self.reader_thread.join(timeout=1.0)
            self.reader_thread = None
        self._drain_events()
        if self.live_window is not None and not self.live_window.closed:
            self.live_window.drain()
            if self.live_window.pending():
                self._type_timer.start()

        if self.log_handle is not None:
            self.log_handle.close()
            self.log_handle = None
        stem = self.rec_stem
        self._reset_recording_state()
        # The state above is already reset; if refreshing the library fails
        # (a file vanished mid-scan), the window must still leave "Transcribing…".
        try:
            self.rebuild_history_menu()
        except Exception as e:  # noqa: BLE001
            print(f"history menu refresh failed: {e!r}", file=sys.stderr)
        self._push("library", {})
        self._push_rec()

        if rc == 0 and stem:
            item = self.library.get(stem)
            what = "Recording and transcript saved" if item and item["transcriptPath"] else "Recording saved"
            self._banner(what, self._new_voices_hint(stem) or f"{stem}.wav")
            self._push("toast", {"text": what, "kind": "ok"})
            self._push("finished", {"id": stem})
        elif rc == 0:
            self._notify("No audio captured", "Nothing was recorded.")
        else:
            self._notify(f"Recording exited with code {rc}", f"See {LOG_PATH}")

        if self.live_window is None and self.job is None and not self.background \
                and not self._window_visible():
            self.timer.stop()

    # ---------- background jobs ----------

    def _start_job(self, kind: str, args: list[str], rec_id: str | None = None,
                   env: dict | None = None, what: str | None = None, label: str = "") -> None:
        if self.job is not None:
            raise RuntimeError("Another transcription or download is already running")
        if kind == "transcribe":                     # the app shows its stage and %
            JOB_PROGRESS.unlink(missing_ok=True)
            args = [*args, "--progress-file", str(JOB_PROGRESS)]
        # Popen dups the fd for the child; close ours right away.
        with open(LOG_PATH, "ab") as log:
            proc = subprocess.Popen(
                args, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                cwd=str(HERE), **_spawn_kwargs(),
                env=env if env is not None else _child_env(),
            )
        self.job = {"kind": kind, "proc": proc, "id": rec_id, "what": what, "label": label}
        self.timer.start()
        self._push_rec()

    def _poll_job(self) -> None:
        if self.job is None:
            return
        rc = self.job["proc"].poll()
        if rc is None:
            return
        job, self.job = self.job, None
        if job["kind"] == "update":
            self._update_installed(rc == 0)
            self._push_rec()
            return
        if job["kind"] == "transcribe":
            self.rebuild_history_menu()
            opened = None
            if job.get("what") == "import":
                label = getattr(self, "jobs_label", "")
                if rc == 0:
                    # An import is dated like the file (often months ago), so it
                    # sorts far down the list and looked like nothing happened:
                    # open it instead.
                    opened = _last_imported_stem()
                    self._banner("Imported and transcribed", label)
                    # If more files are queued, _next_import() (below) pushes the
                    # next "processing" state; only show the final check here.
                    if not self._imports:
                        self._push("import", {"state": "done", "label": label})
                else:
                    self._banner("Import failed", f"{label} — see {LOG_PATH}")
                    self._failed_import = getattr(self, "_import_src", "")
                    self._push("import", {"state": "failed", "label": label,
                                          "path": self._failed_import})
            elif rc == 0:
                self._notify("Transcript ready", self._new_voices_hint(job["id"]),
                             kind="ok")
            else:
                self._notify("Transcription failed", f"See {LOG_PATH}")
            self.library.scan()
            self._push("library", {})
            if opened and self.library.get(opened) and not self._imports:
                self.show_window()
                self._push("navigate", {"view": "detail", "id": opened})
        else:
            label = {"voice": "Voice model", "enhance": "Enhance model"}.get(job["what"], "Model")
            if rc == 0:
                self._notify(f"{label} downloaded", "Ready to use.", kind="ok")
                self._sync_dictation()          # dictation may have been waiting for this model
            else:
                self._notify(f"{label} download failed", f"See {LOG_PATH}")
            self._push("config", self._config())
        # Enhance was switched on while another job ran (its download was
        # refused then): start it now. Not after a failed Enhance download,
        # so a broken network can't loop.
        if job.get("what") != "enhance" and self.settings.get("dictation_enhance") \
                and _enhance_supported() and not _enhance_ready():
            self._download_enhance_model()
        self._next_import()
        self._push_rec()

    # ---------- updates ----------

    def on_check_updates(self, _):
        self.check_updates(interactive=True)

    def check_updates(self, interactive: bool = False) -> None:
        """Fetch from GitHub off the main thread; the result lands in
        _update_checked (main thread). Only runs when the user asks."""
        if getattr(self, "_update_checking", False):
            return
        self._update_checking = True
        self._push("update", {"state": "checking"})

        def work():
            from PyObjCTools import AppHelper
            info = updates.check(HERE)
            if info.get("available") and not info.get("error"):
                try:
                    info["plan"] = updates.plan(HERE)
                except Exception as e:  # noqa: BLE001
                    info["plan"] = {"rebuild": True, "pip": True, "files": [], "error": str(e)}
            AppHelper.callAfter(self._update_checked, info, interactive)
        threading.Thread(target=work, daemon=True).start()

    def _update_checked(self, info: dict, interactive: bool) -> None:
        self._update_checking = False
        self.update_info = info
        state = "error" if info.get("error") else "available" if info.get("available") else "current"
        self._push("update", {"state": state, **info})
        if not interactive:
            return
        if state == "error":
            rumps.alert("Couldn't check for updates", info["error"])
        elif state == "current":
            rumps.alert("EchoWrite is up to date", f"You have the latest version ({info.get('current')}).")
        else:
            what = "\n".join(f"• {c['subject']}" for c in info["commits"][:6])
            more = f"\n…and {info['count'] - 6} more" if info["count"] > 6 else ""
            restart = ("EchoWrite will be rebuilt and restart (about a minute); you'll need to switch "
                       "it off and on under Accessibility again.") if info.get("plan", {}).get("rebuild") \
                else "No restart of the app needed."
            if rumps.alert(f"{info['count']} update{'s' if info['count'] != 1 else ''} available",
                           f"{what}{more}\n\n{restart}", ok="Update now", cancel="Later") == 1:
                try:
                    self.apply_update()
                except Exception as e:  # noqa: BLE001
                    rumps.alert("Update not started", str(e))

    def apply_update(self) -> str:
        """Pull and install the fetched update. Refuses while anything is
        running that an update would interrupt."""
        info = getattr(self, "update_info", None) or {}
        if not info.get("available"):
            raise RuntimeError("No update to install — check for updates first")
        if info.get("error"):
            raise RuntimeError(info["error"])
        if info.get("dirty"):
            raise RuntimeError("This copy has local edits (git status) — commit or discard them first")
        if self.phase != "idle":
            raise RuntimeError("Finish the recording first — updating would interrupt it")
        if self.job is not None:
            raise RuntimeError("A transcription or download is running — try again when it finishes")
        if self.pill is not None and self.pill.state not in ("idle",):
            raise RuntimeError("Finish the dictation first")
        plan = info.get("plan") or updates.plan(HERE)
        if IS_WINDOWS:
            # No app bundle to rebuild: pull (+ pip), then restart the app if
            # its own files changed (_update_installed).
            script = ("import subprocess, sys; "
                      f"r = subprocess.run(['git', '-C', {str(HERE)!r}, 'pull', '--ff-only', '--quiet', 'origin', {updates.BRANCH!r}]); "
                      "sys.exit(r.returncode) if r.returncode else None; "
                      + (f"sys.exit(subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', '-r', {str(HERE / 'requirements.txt')!r}]).returncode)"
                         if plan.get("pip") else "pass"))
            self._update_restart = bool(plan.get("rebuild"))
            self._start_job("update", [str(PYTHON), "-c", script],
                            env=_child_env(GIT_TERMINAL_PROMPT="0"), what="update")
            self._push("update", {"state": "installing", "restart": self._update_restart})
            return "restart" if self._update_restart else "inplace"
        pull = f"git -C {str(HERE)!r} pull --ff-only --quiet origin {updates.BRANCH}"
        if plan.get("rebuild"):
            # install.sh quits this app, rebuilds, installs and relaunches it.
            # Detached (own session) so it survives the quit.
            cmd = f"{pull} && cd {str(HERE)!r} && ./install.sh --no-models --relaunch"
            with open(LOG_PATH, "ab") as log:
                subprocess.Popen(["/bin/bash", "-c", cmd], stdin=subprocess.DEVNULL, stdout=log,
                                 stderr=log, cwd=str(HERE), start_new_session=True,
                                 env=_child_env(GIT_TERMINAL_PROMPT="0"))
            self._notify("Updating EchoWrite",
                         "It will restart in about a minute. Then switch it off and on under "
                         "Accessibility again.", kind="ok")
            self._push("update", {"state": "installing", "restart": True})
            return "restart"
        pip = (f" && {str(PYTHON)!r} -m pip install -q -r {str(HERE / 'requirements.txt')!r}"
               if plan.get("pip") else "")
        self._start_job("update", ["/bin/bash", "-c", pull + pip],
                        env=_child_env(GIT_TERMINAL_PROMPT="0"), what="update")
        self._push("update", {"state": "installing", "restart": False})
        return "inplace"

    def _update_installed(self, ok: bool) -> None:
        """An in-place update (no app rebuild) finished."""
        if not ok:
            self._notify("Update failed", f"See {LOG_PATH}")
            self._push("update", {"state": "error", "error": f"Update failed — see {LOG_PATH}"})
            return
        self.update_info = {}
        if IS_WINDOWS and getattr(self, "_update_restart", False):
            # The app's own code changed: start the new version, quit this one.
            pythonw = PYTHON.with_name("pythonw.exe")
            subprocess.Popen([str(pythonw if pythonw.exists() else PYTHON), str(HERE / "echowrite_menubar.py")],
                             cwd=str(HERE), env=_child_env(ECHOWRITE_REPLACES=str(os.getpid())), **_spawn_kwargs())
            self.on_quit(None)
            return
        self.dictation.stop()                 # restart dictation on the new code
        self._sync_dictation()
        self._notify("EchoWrite updated", "You're on the latest version.", kind="ok")
        self._push("update", {"state": "current", "current": updates.current_version(HERE)})
        self._push("reload", {})              # the window reloads the new ui/

    def _transcribe(self, rec_id: str) -> None:
        it = self.library.get(rec_id)
        if not it or not it["audioPath"]:
            raise ValueError("This recording has no audio to transcribe")
        if rec_id == self.rec_stem and self.phase != "idle":
            raise RuntimeError("This recording is still being transcribed")
        engine, model = self.settings["engine"], self.settings["model"]
        entry = _model_entry(engine, model)
        if entry and not model_cached(entry["repo"]):
            raise RuntimeError(f"{entry['label']} isn't downloaded yet — download it in Settings")
        args = [str(PYTHON), str(RECORD_SCRIPT), "--transcribe-only", it["audioPath"],
                "--engine", engine, "--model", model]
        if not self.settings["voices"]:
            args.append("--no-voices")
        args += ["--echo-cancel", self.settings.get("echo_cancel", "auto")]
        self._start_job("transcribe", args, rec_id=rec_id)

    def _next_import(self) -> None:
        """Start the next queued import (record_meeting.py --import) when no
        other background job runs; called again when each job ends."""
        if self.job is not None or not self._imports:
            return
        engine, model = self.settings["engine"], self.settings["model"]
        entry = _model_entry(engine, model)
        if entry and not model_cached(entry["repo"]):
            self._imports.clear()
            self._notify("Import paused", f"{entry['label']} isn't downloaded yet — download it in Settings")
            self._push("import", {"state": "failed",
                                  "label": f"{entry['label']} isn't downloaded — open Settings",
                                  "path": ""})
            return
        path = self._imports.pop(0)
        self._start_job("transcribe", [str(PYTHON), str(RECORD_SCRIPT), "--import", path,
                                       "--engine", engine, "--model", model, "--no-voices"], what="import",
                        label=Path(path).name)
        self.jobs_label = Path(path).name
        self._import_src = path            # kept so a failed import can be retried
        # OS banner for when the window is closed; the in-window status is the
        # upload pill, fed by the "import" event (not a transient toast).
        self._banner("Importing", Path(path).name + (f" (+{len(self._imports)} more)" if self._imports else ""))
        self._push("import", {"state": "processing", "label": Path(path).name,
                              "queued": len(self._imports)})
        self._push_rec()

    def _download_model(self) -> None:
        entry = _model_entry(self.settings["engine"], self.settings["model"])
        if entry is None or model_cached(entry["repo"]):
            return
        if entry["repo"].startswith("onnx:"):       # Windows Parakeet: the sherpa-onnx release (same as install.ps1)
            self._start_job("download", [
                str(PYTHON), "-c",
                "import sys, pathlib, tarfile, tempfile, urllib.request\n"
                "dest = pathlib.Path(sys.argv[1]).parent; dest.mkdir(parents=True, exist_ok=True)\n"
                "with tempfile.TemporaryDirectory() as td:\n"
                "    f = pathlib.Path(td) / 'm.tar.bz2'; urllib.request.urlretrieve(sys.argv[2], f)\n"
                "    with tarfile.open(f, 'r:bz2') as t: t.extractall(dest, filter='data')\n",
                str(PARAKEET_ONNX_DIR), PARAKEET_ONNX_URL,
            ], what="asr")
            self._push("config", self._config())
            return
        # The one deliberate network call: an explicit, user-initiated model
        # download. Recording/transcription stay offline (HF_HUB_OFFLINE=1).
        env = _child_env(HF_HUB_OFFLINE="0")
        self._start_job("download", [
            str(PYTHON), "-c",
            "import sys; from huggingface_hub import snapshot_download; "
            "snapshot_download(sys.argv[1])",
            entry["repo"],
        ], env=env, what="asr")
        self._push("config", self._config())

    def _download_enhance_model(self) -> None:
        if _enhance_ready() or (self.job and self.job.get("what") == "enhance"):
            return
        if self.job is not None:
            self._notify("Enhance model", "Another download or transcription is running — try again when it finishes.")
            return
        if IS_WINDOWS:                              # one GGUF file, not the whole repo (every quant)
            self._start_job("download", [
                str(PYTHON), "-c",
                "import sys; from huggingface_hub import hf_hub_download; hf_hub_download(sys.argv[1], sys.argv[2])",
                *ENHANCE_CPU_MODEL,
            ], env=_child_env(HF_HUB_OFFLINE="0"), what="enhance")
        else:
            self._start_job("download", [
                str(PYTHON), "-c",
                "import sys; from huggingface_hub import snapshot_download; snapshot_download(sys.argv[1])",
                ENHANCE_MODEL,
            ], env=_child_env(HF_HUB_OFFLINE="0"), what="enhance")
        self._push("config", self._config())

    def _download_voice_model(self) -> None:
        if VOICE_MODEL_PATH.exists():
            return
        # Explicit, user-initiated like the ASR download: the voice model
        # (TitaNet-large, ~100 MB ONNX) from the sherpa-onnx releases.
        if self.job is not None:
            raise RuntimeError("Another download or transcription is running — try again when it finishes")
        if IS_WINDOWS:                      # no sh/curl: the same steps in Python
            self._start_job("download", [
                str(PYTHON), "-c",
                "import sys, os, pathlib, urllib.request; dest = pathlib.Path(sys.argv[1]); "
                "dest.parent.mkdir(parents=True, exist_ok=True); part = str(dest) + '.part'; "
                "urllib.request.urlretrieve(sys.argv[2], part); os.replace(part, dest)",
                str(VOICE_MODEL_PATH), VOICE_MODEL_URL,
            ], what="voice")
            self._push("config", self._config())
            return
        self._start_job("download", [
            "/bin/sh", "-c",
            'mkdir -p "$(dirname "$1")" && curl -fsSL --retry 2 -o "$1.part" "$2"'
            ' && mv "$1.part" "$1"',
            "sh", str(VOICE_MODEL_PATH), VOICE_MODEL_URL,
        ], what="voice")
        self._push("config", self._config())

    def _new_voices_hint(self, rec_id: str | None) -> str:
        self.library.scan()
        it = self.library.get(rec_id) if rec_id else None
        n = it["newVoices"] if it else 0
        if not n:
            return ""
        return (f"{n} new voice{'s' if n > 1 else ''} — open the recording to "
                "name them, and EchoWrite will recognize them next time.")

    def _detail_speakers(self, it: dict) -> list[dict]:
        """The recording's voices for the UI — sample clip and speech time,
        not the embeddings. Only voices still present in the transcript."""
        words = {}
        for ln in self.library.transcript_lines(it["id"]):
            if ln.get("name"):
                words[ln["name"]] = words.get(ln["name"], 0) + len(ln["text"].split())
        return [{"label": s["label"], "known": bool(s.get("known")),
                 "seconds": s.get("seconds", 0), "lines": s.get("lines", 0),
                 "sample": s.get("sample"), "words": words.get(s["label"], 0)}
                for s in read_speakers(Path(it["speakersPath"]) if it.get("speakersPath") else None)
                if s["label"] in words]

    # ---------- UI bridge ----------

    def _config(self) -> dict:
        mics = [{"name": d["name"], "ch": d["max_input_channels"]}
                for d in list_input_devices(1)]
        engine = self.settings["engine"]
        return {
            "settings": dict(self.settings),
            "devices": {
                "mic": mics,
                "micName": self.mic_name,
                "systemName": self.system_name,
                "micPresent": any(d["name"] == self.mic_name for d in mics),
                "systemPresent": tap_supported(),
            },
            "models": {
                eng: [{"id": m["id"], "label": m["label"], "note": m["note"],
                       "cached": model_cached(m["repo"])} for m in ms]
                for eng, ms in MODELS.items() if MLX_OK or IS_WINDOWS or eng != "parakeet"
            },
            "download": bool(self.job and self.job["kind"] == "download"
                             and self.job["what"] == "asr"),
            "voices": {
                "modelReady": VOICE_MODEL_PATH.exists(),
                "downloading": bool(self.job and self.job["what"] == "voice"),
                "saved": self.voices.list(),
            },
            "hotkeys": self.hotkey_status,
            "dictation": {
                "status": self.dictation.status,
                "error": self.dictation.error,
                "gestures": self._gesture_rows(),
                "shortcuts": [sc.get("label") or "?" for sc in self._shortcuts()],
                "shortcut": self._shortcut_names(),
                "enhanceReady": _enhance_ready(),
                "enhanceDownloading": bool(self.job and self.job.get("what") == "enhance"),
                "dictionary": self._dictionary(),
            },
            "loginItem": winplat.login_item_enabled() if IS_WINDOWS else LAUNCH_AGENT_PATH.exists(),
            "recordingsDir": str(RECORDINGS_DIR),
            "version": VERSION,
            "platform": "windows" if IS_WINDOWS else "mac",
            "enhanceSupported": _enhance_supported(),
            "build": updates.current_version(HERE),
            "engineLabel": "Parakeet" if engine == "parakeet" else "Whisper",
        }

    def _item_paths(self, rec_id: str) -> list[str]:
        it = self.library.get(rec_id)
        if not it:
            raise ValueError("Recording not found")
        paths = [it["audioPath"], it["transcriptPath"], it.get("notesPath"),
                 it.get("speakersPath"), *it.get("extraPaths", [])]
        return [p for p in paths if p]

    def _busy_ids(self) -> set[str]:
        busy = set()
        if self.rec_stem and self.phase != "idle":
            busy.add(self.rec_stem)
        if self.job and self.job.get("id"):
            busy.add(self.job["id"])
        busy.update(e["stem"] for e in self.background)
        return busy

    def trash_recordings(self, ids: list[str]) -> dict:
        """Move each recording's files (audio, transcript, notes, renamed or
        duplicate transcripts) to the Trash. Synchronous, so the list never
        shows a half-deleted "ghost", and per-file errors are reported."""
        if not IS_WINDOWS:
            from AppKit import NSFileManager
            from Foundation import NSURL
            fm = NSFileManager.defaultManager()
        self.library.scan()                 # paths must reflect what's on disk now
        busy = self._busy_ids()
        trashed, errors = [], []
        for rec_id in ids:
            if rec_id in busy:
                errors.append({"id": rec_id, "error": "still being recorded or transcribed"})
                continue
            if not self.library.get(rec_id):
                trashed.append(rec_id)      # already gone — nothing left to do
                continue
            failure = None
            for p in self._item_paths(rec_id):
                if not Path(p).exists():
                    continue
                if IS_WINDOWS:
                    why = winplat.trash(p)
                    if why:
                        failure = f"{Path(p).name}: {why}"
                        break
                    continue
                ok, _, err = fm.trashItemAtURL_resultingItemURL_error_(
                    NSURL.fileURLWithPath_(p), None, None)
                if not ok:
                    failure = f"{Path(p).name}: {err.localizedDescription() if err else 'unknown error'}"
                    break
            if failure:
                errors.append({"id": rec_id, "error": failure})
            else:
                trashed.append(rec_id)
                self.library.set_title(rec_id, "")
        self.library.scan()
        self.rebuild_history_menu()
        self._push("library", {})
        return {"trashed": trashed, "errors": errors}

    def handle_ui(self, cmd: str, args: dict):
        try:
            return self._handle_ui(cmd, args)
        except Exception as e:
            # The bundled app has no visible stderr; keep failures in the log.
            with open(LOG_PATH, "a") as f:
                f.write(f"[app {datetime.now():%H:%M:%S}] {cmd} failed: {e!r}\n")
            raise

    def _handle_ui(self, cmd: str, args: dict):
        if cmd == "ready":
            return {"config": self._config(), "rec": self._rec_state(),
                    "job": self._job_state()}
        if cmd == "getConfig":
            return self._config()
        if cmd == "log":
            line = f"[ui {datetime.now():%H:%M:%S}] {args.get('msg', '')}\n"
            sys.stderr.write(line)
            with open(LOG_PATH, "a") as f:
                f.write(line)
            return None
        if cmd == "list":
            return self.library.scan()
        if cmd == "detail":
            self.library.scan()
            it = self.library.get(args["id"])
            if not it:
                raise ValueError("Recording not found")
            audio_url = None
            if it["audioPath"]:
                audio_url = Path(it["audioPath"]).resolve().as_uri()
            return {"item": it, "lines": self.library.transcript_lines(it["id"]),
                    "audioUrl": audio_url, "speakers": self._detail_speakers(it)}
        if cmd == "search":
            return self.library.search(args.get("q", ""))
        if cmd == "stats":
            self.library.scan()
            return self.library.stats()
        if cmd == "dictationStats":
            return dictation_stats(DICTATION_STATS_PATH)
        if cmd == "clearDictationStats":
            DICTATION_STATS_PATH.unlink(missing_ok=True)
            return None
        if cmd == "start":
            return self.on_start(None)
        if cmd == "stop":
            return self.on_stop(None)
        if cmd == "pause":
            return self.on_toggle_pause(None)
        if cmd == "addNote":
            return self.add_note(args.get("text", ""))
        if cmd == "notes":
            return self.rec_notes
        if cmd == "nameLiveVoice":
            return self.name_live_voice(int(args["id"]), args.get("name", ""))
        if cmd == "editLiveNote":
            return self.edit_live_note(int(args["index"]), args.get("text", ""))
        if cmd == "editNote":
            changed = self.library.update_note(
                args["id"], float(args["t"]), args["old"], args.get("text", ""))
            self.library.scan()
            self._push("library", {})
            return changed
        if cmd == "setSetting":
            return self._set_setting(args["key"], args["value"])
        if cmd == "setDevice":
            return self._set_device(args["kind"], args["name"])
        if cmd == "refreshDevices":
            return self.on_refresh_devices(None)
        if cmd == "rename":
            self.library.set_title(args["id"], args.get("title", ""))
            self.library.scan()
            self.rebuild_history_menu()
            return None
        if cmd == "transcribe":
            return self._transcribe(args["id"])
        if cmd in ("importFiles", "importPaths"):
            paths = choose_media_files() if cmd == "importFiles" else [str(x) for x in args.get("paths") or []]
            if paths:
                self._imports += paths
                # Show the pill right away, even if this import waits behind
                # another job; _next_import() refines the label/count when it
                # actually starts.
                self._push("import", {"state": "processing",
                                      "label": Path(paths[0]).name,
                                      "queued": len(self._imports) - 1})
                self._next_import()
            return len(paths)
        if cmd == "retryImport":
            path = getattr(self, "_failed_import", "")
            if path:
                self._failed_import = ""
                self._imports.append(path)
                self._push("import", {"state": "processing",
                                      "label": Path(path).name, "queued": 0})
                self._next_import()
            return None
        if cmd == "downloadModel":
            return self._download_model()
        if cmd == "downloadVoiceModel":
            return self._download_voice_model()
        if cmd == "nameVoice":
            it = self.library.get(args["id"])
            if not it or not it.get("speakersPath"):
                raise ValueError("This recording has no voice data — re-transcribe it")
            if args["id"] in self._busy_ids():
                raise RuntimeError("This recording is still being transcribed")
            n = name_speaker(self.voices, Path(it["speakersPath"]),
                             Path(it["transcriptPath"]) if it["transcriptPath"] else None,
                             args["label"], args.get("name", ""))
            self.library.scan()
            self._push("library", {})
            self._push("config", self._config())
            return n
        if cmd == "forgetVoice":
            self.voices.forget(args["name"])
            self._push("config", self._config())
            return None
        if cmd == "trashPreview":
            self.library.scan()
            ids = args.get("ids") or [args["id"]]
            files, total = [], 0
            for rec_id in ids:
                if self.library.get(rec_id):
                    for p in self._item_paths(rec_id):
                        if Path(p).exists():
                            files.append(p)
                            total += Path(p).stat().st_size
            return {"files": files, "bytes": total,
                    "busy": [i for i in ids if i in self._busy_ids()]}
        if cmd == "trash":
            return self.trash_recordings(args.get("ids") or [args["id"]])
        if cmd == "reveal":
            paths = self._item_paths(args["id"])
            if IS_WINDOWS:
                winplat.reveal(paths[0])
            else:
                subprocess.Popen(["open", "-R", paths[0]])
            return None
        if cmd == "openTranscript":
            it = self.library.get(args["id"])
            if it and it["transcriptPath"]:
                _open(it["transcriptPath"])
            return None
        if cmd == "copyTranscript" and IS_WINDOWS:
            winplat.copy_text(self.library.transcript_text(args["id"]))
            return None
        if cmd == "copyTranscript":
            from AppKit import NSPasteboard, NSPasteboardTypeString
            pb = NSPasteboard.generalPasteboard()
            pb.clearContents()
            pb.setString_forType_(self.library.transcript_text(args["id"]),
                                  NSPasteboardTypeString)
            return None
        if cmd == "openFolder":
            return self.on_open_folder(None)
        if cmd == "dictationHistory":
            return {"days": float(self.settings.get("dictation_history_days") or 0), "items": _history_items()}
        if cmd == "deleteHistory":
            if args.get("all"):
                _clear_history()
            else:
                hid = re.sub(r"[^0-9_]", "", str(args.get("id", "")))
                for ext in (".json", ".wav"):
                    (HISTORY_DIR / f"{hid}{ext}").unlink(missing_ok=True)
            return None
        if cmd == "saveTestCase":
            hid = re.sub(r"[^0-9_]", "", str(args.get("id", "")))
            src = HISTORY_DIR / f"{hid}.json"
            if not src.exists():
                raise ValueError("That dictation is no longer in the history")
            e = json.loads(src.read_text())
            e["expect"] = " ".join(str(args.get("expect", "")).split()) or e.get("pasted", "")
            TEST_CASES_DIR.mkdir(exist_ok=True)
            (TEST_CASES_DIR / f"{hid}.json").write_text(json.dumps(e, ensure_ascii=False, indent=1))
            wav = HISTORY_DIR / f"{hid}.wav"
            if wav.exists():
                shutil.copy2(wav, TEST_CASES_DIR / f"{hid}.wav")
            return len(list(TEST_CASES_DIR.glob("*.json")))
        if cmd == "copyText":
            text = str(args.get("text", ""))
            if IS_WINDOWS:
                winplat.copy_text(text)
            else:
                from AppKit import NSPasteboard, NSPasteboardTypeString
                pb = NSPasteboard.generalPasteboard()
                pb.clearContents()
                pb.setString_forType_(text, NSPasteboardTypeString)
            return None
        if cmd == "saveDictionary":
            d = {"_help": _DICTIONARY_TEMPLATE["_help"]}
            d["words"] = []
            for x in [y for z in (args.get("words") or []) for y in re.split(r"[\n,;]+", str(z))]:
                w = " ".join(str(x).split())[:40]
                if w and w.lower() not in {y.lower() for y in d["words"]}:
                    d["words"].append(w)
            for part in ("replacements", "snippets"):
                rows = args.get(part) or {}
                d[part] = {str(k).strip(): str(v) for k, v in rows.items() if str(k).strip()}
            DICTIONARY_PATH.write_text(json.dumps(d, indent=2, ensure_ascii=False))
            self._push("config", self._config())
            return None
        if cmd == "checkUpdates":
            self.check_updates(interactive=False)
            return None
        if cmd == "applyUpdate":
            return self.apply_update()
        if cmd == "recordShortcut":
            if not self.dictation.send("r"):
                raise RuntimeError("Turn on Dictation first — the shortcut is recorded by it")
            return None
        if cmd == "cancelShortcut":
            self.dictation.send("x")
            return None
        if cmd == "removeShortcut":
            lst = list(self._shortcuts())
            i = int(args.get("index", -1))
            if len(lst) <= 1:
                raise ValueError("Keep at least one shortcut")
            if not 0 <= i < len(lst):
                raise ValueError("Shortcut not found")
            del lst[i]
            self._apply_shortcuts(lst)
            return None
        if cmd == "resetShortcut":
            self._apply_shortcuts([dict(DEFAULT_SHORTCUT)])
            return None
        if cmd == "downloadEnhanceModel":
            return self._download_enhance_model()
        if cmd == "restartDictation":
            self.dictation.stop()
            self._sync_dictation()
            self._push("config", self._config())
            return None
        if cmd == "showLog":
            LOG_PATH.touch(exist_ok=True)
            if IS_WINDOWS:
                subprocess.Popen(["notepad", str(LOG_PATH)])
            else:
                subprocess.Popen(["open", "-a", "Console", str(LOG_PATH)])
            return None
        raise ValueError(f"unknown command {cmd!r}")

    # ---------- folder + quit ----------

    def on_open_folder(self, _):
        RECORDINGS_DIR.mkdir(exist_ok=True)
        _open(RECORDINGS_DIR)

    def on_quit(self, _):
        if self.live_window is not None:
            self.live_window.close()
            self.live_window = None
        if self.hotkeys is not None:
            self.hotkeys.unregister_all()
        self.dictation.stop()        # nothing to save: in-memory only
        if self.pill is not None:
            self.pill.close()
        if self.proc is not None:
            # Stop recording first. After receiving '\n' the subprocess writes
            # the WAV and then runs transcription, which can take minutes for
            # long meetings (Whisper especially is slow on CPU). We must NOT
            # kill it during transcription — that would leave a WAV with no
            # .transcript.txt and force the user to recover via
            # --transcribe-only. Detach instead: let the recording subprocess
            # finish on its own after we exit. Its stdout reader dies with us;
            # the CLI keeps running (its prints just go nowhere).
            # Background --transcribe-only jobs are detached the same way.
            try:
                self.proc.stdin.write(b"\n")
                self.proc.stdin.flush()
                self.proc.stdin.close()
            except (BrokenPipeError, OSError):
                pass
        if self.log_handle is not None:
            self.log_handle.close()
        for entry in self.background:   # keep transcribing after we quit (own session)
            try:
                entry["log"].close()
            except (OSError, AttributeError):
                pass
        rumps.quit_application()


def _migrate_login_item(app) -> None:
    """A meetcap login item (com.kamal.meetcap) becomes EchoWrite's."""
    old = LAUNCH_AGENT_PATH.with_name("com.kamal.meetcap.plist")
    if old.exists():
        try:
            app._set_login_item(True)
            old.unlink()
        except OSError:
            pass


APP_PID_FILE = HERE / ".echowrite_app.pid"   # Windows: install.ps1 closes this process tree


def _claim_single_instance() -> bool:
    """Windows: one EchoWrite per checkout (a second Start-menu click would
    add a second tray icon). The PID file also lets install.ps1 close the app
    before it updates the venv."""
    import atexit
    try:
        other = int(APP_PID_FILE.read_text().strip())
    except (OSError, ValueError):
        other = 0
    if other and os.environ.get("ECHOWRITE_REPLACES") == str(other):
        deadline = time.time() + 20           # an update restart: let the old app quit first
        while winplat.process_image(other) and time.time() < deadline:
            time.sleep(0.25)
    if other and other != os.getpid() and "python" in winplat.process_image(other).lower():
        rumps.alert("EchoWrite is already running",
                    "Look for its icon in the system tray (bottom right, maybe under the ^ arrow).")
        return False
    APP_PID_FILE.write_text(str(os.getpid()))

    def _release() -> None:
        try:
            if APP_PID_FILE.read_text().strip() == str(os.getpid()):
                APP_PID_FILE.unlink()
        except OSError:
            pass
    atexit.register(_release)
    return True


def main() -> None:
    if not RECORD_SCRIPT.exists():
        sys.exit(f"record script not found: {RECORD_SCRIPT}")
    if not PYTHON.exists():
        sys.exit(f"venv python not found: {PYTHON} — create the venv first")
    migrate_from_meetcap(HERE)
    if IS_WINDOWS and not _claim_single_instance():
        return
    app = EchoWriteApp()
    _migrate_login_item(app)
    app.run()


if __name__ == "__main__":
    main()
