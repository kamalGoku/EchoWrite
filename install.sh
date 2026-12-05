#!/usr/bin/env bash
# EchoWrite installer — run from the repo root:   ./install.sh
#
# Installs everything EchoWrite needs on this Mac and builds EchoWrite.app:
#   1. Homebrew packages: python@3.12, ffmpeg (system audio is recorded by
#      macOS itself — Core Audio tap, macOS 14.2+ — no audio driver needed)
#   2. ./venv with requirements.txt
#   3. Speech model (Parakeet TDT v2, ~600 MB) — and Enhance's Qwen2.5 7B
#      (~4.3 GB) with --with-enhance
#   4. Builds dist/EchoWrite.app and installs it to /Applications
#
# Options:
#   --no-models      skip model downloads (download later in Settings)
#   --with-enhance   also download the Enhance model
#   --build-only     build dist/EchoWrite.app but don't copy it to /Applications
#   --relaunch       open EchoWrite after installing (used by Check for Updates)
#   --no-app         skip building the app (CLI only)
# Safe to re-run: every step skips what's already done.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"

MODELS=1 ENHANCE=0 APP=1 INSTALL_APP=1 RELAUNCH=0
for a in "$@"; do
  case "$a" in
    --no-models) MODELS=0 ;;
    --with-enhance) ENHANCE=1 ;;
    --build-only) INSTALL_APP=0 ;;
    --relaunch) RELAUNCH=1 ;;
    --no-app) APP=0 ;;
    -h|--help) awk 'NR > 1 && /^#/ { print; next } NR > 1 { exit }' "$0"; exit 0 ;;
    *) echo "unknown option: $a (see --help)"; exit 2 ;;
  esac
done

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33m!! %s\033[0m\n' "$*"; }

[[ "$(uname)" == "Darwin" ]] || { echo "This installer is for macOS (Windows: install.ps1)."; exit 1; }
IFS=. read -r MAJ MIN _ <<<"$(sw_vers -productVersion)"
if (( MAJ < 14 || (MAJ == 14 && ${MIN:-0} < 2) )); then
  warn "macOS $(sw_vers -productVersion): recording the other side of a call needs macOS 14.2 or later (dictation and your mic still work)."
fi
# The chip itself (uname -m says x86_64 in a Terminal running under Rosetta).
APPLE_SILICON=0; [[ "$(sysctl -n hw.optional.arm64 2>/dev/null)" == 1 ]] && APPLE_SILICON=1
if [[ $APPLE_SILICON == 0 ]]; then
  warn "Intel Mac: Parakeet, dictation and Enhance need Apple Silicon. Use the Whisper engine (Settings → Transcription)."
elif [[ "$(sysctl -n sysctl.proc_translated 2>/dev/null)" == 1 ]]; then
  warn "This Terminal runs under Rosetta (Intel mode). Turn off Finder → Get Info → \"Open using Rosetta\" for it and re-run, or the install below may stop."
fi

say "Homebrew packages"
if ! command -v brew >/dev/null 2>&1; then
  echo "Homebrew is required: https://brew.sh — install it, then re-run ./install.sh"; exit 1
fi
brew list python@3.12 >/dev/null 2>&1 || brew install python@3.12
brew list ffmpeg >/dev/null 2>&1 || brew install ffmpeg
PY="$(brew --prefix python@3.12)/bin/python3.12"
# pip picks packages for the Python's own architecture: an Intel (x86_64) Python
# on an Apple Silicon Mac silently skips Parakeet / MLX (they're arm64-only),
# and the app then can't transcribe. Usually an Intel Homebrew in /usr/local
# (migrated from an Intel Mac, or installed under Rosetta).
PY_ARCH="$("$PY" -c 'import platform; print(platform.machine())')"
if [[ $APPLE_SILICON == 1 && "$PY_ARCH" != "arm64" ]]; then
  echo
  echo "This Mac has Apple Silicon, but Homebrew's Python ($PY) is an Intel ($PY_ARCH) build."
  echo "EchoWrite's speech engine needs native (arm64) Python. To fix:"
  echo "  1. Use a Terminal that doesn't run under Rosetta (Finder → Applications → Utilities →"
  echo "     Terminal → Get Info → untick \"Open using Rosetta\")."
  echo "  2. Install native Homebrew (it goes to /opt/homebrew):"
  echo "       /bin/bash -c \"\$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)\""
  echo "     and put it first in your PATH:  eval \"\$(/opt/homebrew/bin/brew shellenv)\""
  echo "  3. Open a new Terminal window, check 'brew --prefix' prints /opt/homebrew, then re-run ./install.sh"
  exit 1
fi

say "Python environment (./venv)"
# Rebuild ./venv when it's not Python 3.12 or not this Python's architecture
# (a venv left by an earlier Intel/Rosetta attempt would keep missing Parakeet).
if [[ ! -x venv/bin/python ]] || ! venv/bin/python -c "import sys, platform; assert sys.version_info[:2] == (3, 12) and platform.machine() == '$PY_ARCH'" 2>/dev/null; then
  rm -rf venv
  "$PY" -m venv venv
fi
venv/bin/python -m pip install -q --upgrade pip
venv/bin/python -m pip install -q -r requirements.txt
ARM=0; [[ "$PY_ARCH" == "arm64" ]] && ARM=1
if [[ $ARM == 1 ]]; then
  venv/bin/python -c "import parakeet_mlx, mlx_lm, sounddevice, rumps; print('dependencies OK')"
else
  venv/bin/python -c "import faster_whisper, sounddevice, rumps; print('dependencies OK (Intel: Whisper engine)')"
fi

if [[ $MODELS == 1 ]]; then
  say "Models (one-time download, cached in ~/.cache/huggingface)"
  if [[ $ARM == 1 ]]; then
    REPOS=("mlx-community/parakeet-tdt-0.6b-v2")
    if [[ $ENHANCE == 1 ]]; then REPOS+=("mlx-community/Qwen2.5-7B-Instruct-4bit"); fi
  else
    REPOS=("mobiuslabsgmbh/faster-whisper-large-v3-turbo")
  fi
  HF_HUB_OFFLINE=0 venv/bin/python - "${REPOS[@]}" <<'PY'
import sys
from huggingface_hub import snapshot_download
for repo in sys.argv[1:]:
    print("  ", repo); snapshot_download(repo)
PY
  # Dictation word hints: the same Parakeet as int8 ONNX (sherpa-onnx), decoding with
  # your dictionary words (~640 MB). Same files as install.ps1 uses on Windows.
  say "Dictation word-hint model (Parakeet TDT v2, ONNX, ~640 MB, one-time)"
  venv/bin/python - <<'PY'
import pathlib, tarfile, tempfile, urllib.request
dest = pathlib.Path.home() / '.cache' / 'echowrite' / 'models'
name = 'sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8'
if (dest / name / 'encoder.int8.onnx').exists():
    print('   already downloaded')
else:
    dest.mkdir(parents=True, exist_ok=True)
    url = 'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/' + name + '.tar.bz2'
    with tempfile.TemporaryDirectory() as td:
        f = pathlib.Path(td) / 'm.tar.bz2'
        print('   downloading', url)
        urllib.request.urlretrieve(url, f)
        with tarfile.open(f, 'r:bz2') as t:
            t.extractall(dest, filter='data')
    print('   ', dest / name)
PY
fi

if [[ $APP == 1 ]]; then
  say "Building EchoWrite.app"
  rm -rf build dist
  venv/bin/python setup_app.py py2app > /tmp/echowrite_py2app.log 2>&1 || { echo "py2app failed — see /tmp/echowrite_py2app.log"; exit 1; }
  echo "built $ROOT/dist/EchoWrite.app ($(du -sh dist/EchoWrite.app | cut -f1)) — it runs this checkout's venv, so keep the repo where it is (rebuild if you move it)"
  # A stable signature keeps Accessibility / Microphone granted across rebuilds
  # (ad-hoc signing gives every build a new identity). tools/make_signing_identity.sh
  # creates the local identity once; without it the build stays ad-hoc.
  if security find-identity -v -p codesigning 2>/dev/null | grep -q '"EchoWrite Local Signing"'; then
    codesign --force --deep --sign "EchoWrite Local Signing" dist/EchoWrite.app >/tmp/echowrite_codesign.log 2>&1 \
      && echo "signed with EchoWrite Local Signing (permissions survive rebuilds)" \
      || warn "signing failed (see /tmp/echowrite_codesign.log) — the app stays ad-hoc signed"
  else
    echo "ad-hoc signed: Accessibility must be re-granted after each rebuild (run tools/make_signing_identity.sh once to avoid that)"
  fi
  if [[ $INSTALL_APP == 1 ]]; then
    if pgrep -f "/Applications/EchoWrite.app/Contents/MacOS/EchoWrite" >/dev/null; then
      if pgrep -f record_meeting.py >/dev/null; then
        warn "A recording is in progress — not replacing the running app. Re-run ./install.sh after it finishes."; exit 1
      fi
      osascript -e 'tell application "EchoWrite" to quit' || true
      for _ in 1 2 3 4 5 6 7 8 9 10; do
        pgrep -f "/Applications/EchoWrite.app/Contents/MacOS/EchoWrite" >/dev/null || break
        sleep 1
      done
      if pgrep -f "/Applications/EchoWrite.app/Contents/MacOS/EchoWrite" >/dev/null; then
        warn "EchoWrite didn't quit — quit it from the menu bar and re-run ./install.sh"; exit 1
      fi
    fi
    # The app used to be called meetcap: quit it and move it to the Trash
    # (recoverable) so only EchoWrite is left. Its data is migrated on launch.
    if [[ -d /Applications/meetcap.app ]]; then
      osascript -e 'tell application "meetcap" to quit' >/dev/null 2>&1 || true
      sleep 2
      mv /Applications/meetcap.app "$HOME/.Trash/meetcap-$(date +%Y%m%d%H%M%S).app" \
        && echo "moved the old meetcap.app to the Trash"
      rm -f "$HOME/Library/LaunchAgents/com.kamal.meetcap.plist.disabled"
    fi
    rm -rf /Applications/EchoWrite.app
    cp -R dist/EchoWrite.app /Applications/
    echo "installed /Applications/EchoWrite.app"
    if [[ $RELAUNCH == 1 ]]; then
      open /Applications/EchoWrite.app && echo "relaunched EchoWrite"
      exit 0
    fi
  fi
fi

say "Done. One-time macOS setup:"
cat <<TXT
  1. Open EchoWrite (Spotlight → EchoWrite). Allow the Microphone prompt.
  2. System Settings → Privacy & Security → Accessibility → turn on EchoWrite
     (needed for fn dictation). After every rebuild: switch it off and on again.
  3. System Settings → Keyboard → "Press 🌐 key to" → Do Nothing.
  4. Meetings: the first recording asks for System Audio Recording permission —
     allow it (that's how the other side of the call is captured).
  5. EchoWrite Settings → Dictation → turn on Dictation (and Enhance if you like).
TXT
exit 0
