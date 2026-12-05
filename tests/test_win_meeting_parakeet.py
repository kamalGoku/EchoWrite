"""Windows: meeting transcripts with Parakeet (ONNX, the dictation model) —
a stereo recording made from two Windows-TTS clips (ME on the left, OTHERS on
the right) goes through record_meeting --transcribe-only --engine parakeet.

    .\\venv\\Scripts\\python tests\\test_win_meeting_parakeet.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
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

import numpy as np                 # noqa: E402
import soundfile as sf             # noqa: E402

import record_meeting as rm        # noqa: E402

ok = True


def check(name, cond, detail=""):
    global ok
    ok &= bool(cond)
    print(("PASS" if cond else "FAIL"), name, detail, flush=True)


check("Parakeet ONNX model present (install.ps1 downloads it)", rm.parakeet_onnx_available())
check("meetings default to Parakeet on Windows", rm.DEFAULT_ENGINE == "parakeet", rm.DEFAULT_ENGINE)

tmp = Path(tempfile.mkdtemp())


def tts(text: str, out: Path) -> np.ndarray:
    ps = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
          f"$s.SetOutputToWaveFile('{out}'); $s.Speak('{text}'); $s.Dispose()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, timeout=60)
    x, sr = sf.read(str(out), dtype="float32", always_2d=True)
    x = x.mean(axis=1)
    return np.interp(np.arange(int(len(x) * 48000 / sr)) * sr / 48000, np.arange(len(x)), x).astype(np.float32)


me = tts("Good morning everyone, thanks for joining the planning call.", tmp / "me.wav")
oth = tts("Morning. The beta release goes out on Friday afternoon.", tmp / "oth.wav")
gap = np.zeros(48000, np.float32)
left = np.concatenate([gap, me, gap, np.zeros(len(oth), np.float32), gap])
right = np.concatenate([gap, np.zeros(len(me), np.float32), gap, oth, gap])
wav = tmp / "meeting_20261205_093000.wav"
sf.write(str(wav), np.stack([left, right], axis=1), 48000, subtype="PCM_16")

t0 = time.time()
r = subprocess.run([sys.executable, str(ROOT / "record_meeting.py"), "--transcribe-only", str(wav),
                    "--engine", "parakeet", "--no-voices"],
                   capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                   env=dict(os.environ, PYTHONUTF8="1"))
secs = time.time() - t0
out = wav.with_name(wav.stem + ".transcript.txt")
text = out.read_text(encoding="utf-8") if out.exists() else ""
print(text)
check("transcribes with the ONNX engine", r.returncode == 0 and "onnx" in r.stdout,
      f"rc={r.returncode} {secs:.0f} s {r.stderr[-300:] if r.returncode else ''}")
lines = text.splitlines()[1:]
me_line = next((l for l in lines if " ME: " in l), "")
oth_line = next((l for l in lines if " OTHERS: " in l and "friday" in l.lower()), "")
check("ME line heard", "planning call" in me_line.lower(), me_line)
check("OTHERS line heard", "friday" in oth_line.lower(), oth_line)
check("in order (ME spoke first)", bool(me_line and oth_line) and lines.index(me_line) < lines.index(oth_line))
print("ALL OK" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
