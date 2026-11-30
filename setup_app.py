"""
py2app build config for the EchoWrite menu-bar app.

The bundle is a thin shell: it ships rumps + pyobjc + sounddevice and runs
echowrite_menubar.py. Recording itself stays in the project's venv — the
bundle invokes ./venv/bin/python record_meeting.py as a subprocess. Why:
bundling parakeet-mlx + numba + faster-whisper would push the .app past
1 GB and complicate code-signing for no real gain. The GUI shell stays
small (~30 MB) and the recording engine keeps using the venv that already
works for `./venv/bin/python record_meeting.py`.

Build:
    ./venv/bin/python -m pip install py2app
    ./venv/bin/python setup_app.py py2app
    open dist/EchoWrite.app

Then drag dist/EchoWrite.app to /Applications if you want it permanent.

Quirks:
- LSUIElement=true starts it as a menu-bar app; the main window switches the
  activation policy to Regular while it's open (Dock icon, Cmd-Tab, menus).
- LSEnvironment.ECHOWRITE_PROJECT_DIR is baked at build time so the bundled
  app knows where the venv, record_meeting.py, and ui/ live. If you move the
  project directory, rebuild.
- The app icon is generated: ./venv/bin/python tools/make_icon.py
"""

from pathlib import Path
from setuptools import setup

HERE = Path(__file__).resolve().parent

APP = ["echowrite_menubar.py"]
PLIST = {
    "CFBundleName": "EchoWrite",
    "CFBundleDisplayName": "EchoWrite",
    "CFBundleIdentifier": "com.kamal.echowrite",
    "CFBundleShortVersionString": "0.2.0",
    "CFBundleVersion": "0.2.0",
    # Starts as a menu-bar app; see "Quirks" above for the main window.
    "LSUIElement": True,
    # Bake the project path so the bundled app finds venv + record_meeting.py.
    "LSEnvironment": {
        "ECHOWRITE_PROJECT_DIR": str(HERE),
    },
    # Needed for "macOS system audio" (the Core Audio process tap).
    "NSAudioCaptureUsageDescription":
        "EchoWrite records the other people on your calls (what your Mac plays) "
        "for local transcription. Audio never leaves your machine.",
    "NSMicrophoneUsageDescription":
        "EchoWrite records your headset mic and system audio for local "
        "transcription. Audio never leaves your machine.",
    "NSHighResolutionCapable": True,
}

OPTIONS = {
    "argv_emulation": False,
    "plist": PLIST,
    "iconfile": str(HERE / "assets" / "echowrite.icns"),
    # _sounddevice_data must be in `packages` (not `includes`) so py2app
    # keeps it as a real directory. If zipped into python312.zip, dlopen()
    # can't load libportaudio.dylib from inside the zip — manifests as
    # "PortAudio library not found" on launch. Same logic for sounddevice
    # itself, which packages keeps unbundled and importable cleanly.
    "packages": ["rumps", "sounddevice", "_sounddevice_data", "WebKit"],
    "includes": ["cffi", "echowrite_window", "echowrite_library", "echowrite_hotkey",
                 "echowrite_voices", "echowrite_dictation", "echowrite_update", "echowrite_meetings"],
    # Keep the bundle small: don't bundle the heavy recording deps.
    "excludes": [
        "parakeet_mlx", "mlx", "numba", "llvmlite",
        "faster_whisper", "ctranslate2", "onnxruntime", "sherpa_onnx",
        "soundfile", "numpy", "scipy", "librosa",
    ],
}

setup(
    app=APP,
    name="EchoWrite",
    options={"py2app": OPTIONS},
    setup_requires=["py2app"],
)
