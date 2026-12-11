"""Generate EchoWrite's dictation sounds (assets/sounds/*.wav).

Original, synthesised from sine tones — no recorded or third-party audio, so
they are ours to ship. Short on purpose (≤ 0.2 s; the paste tick 0.07 s): the
old macOS system sounds ran 0.56 s (Tink) to 2.16 s (Funk), so the stop sound
was still ringing while the text landed. Re-run after changing a recipe:

    ./venv/bin/python tools/make_sounds.py
"""
from pathlib import Path

import numpy as np
import soundfile as sf

RATE = 48000
OUT = Path(__file__).resolve().parents[1] / "assets" / "sounds"
PEAK = 0.5                     # -6 dBFS; the daemon plays them at SOUND_VOLUME on top


def tone(freq, dur, attack=0.004, decay=None, start=0.0, total=None):
    """A sine note with a soft attack and an exponential decay, placed at `start`."""
    total = total or (start + dur)
    t = np.arange(int(dur * RATE)) / RATE
    env = np.minimum(1.0, t / attack) * np.exp(-t / (decay or dur / 4))
    # a quiet octave on top gives it a glassy, less "beep" character
    note = (np.sin(2 * np.pi * freq * t) + 0.18 * np.sin(2 * np.pi * 2 * freq * t)) * env
    buf = np.zeros(int(total * RATE))
    i = int(start * RATE)
    buf[i:i + len(note)] += note[:len(buf) - i]
    return buf


def glide(f0, f1, dur, attack=0.004):
    """A short pitch glide (used for the rising start / falling stop)."""
    t = np.arange(int(dur * RATE)) / RATE
    f = f0 * (f1 / f0) ** (t / dur)                 # exponential sweep
    phase = 2 * np.pi * np.cumsum(f) / RATE
    env = np.minimum(1.0, t / attack) * np.exp(-t / (dur / 3.2))
    return (np.sin(phase) + 0.15 * np.sin(2 * phase)) * env


def finish(x):
    x = x / max(1e-9, np.max(np.abs(x))) * PEAK
    fade = int(0.006 * RATE)                        # no click at the end
    x[-fade:] *= np.linspace(1, 0, fade)
    return x.astype(np.float32)


SOUNDS = {
    # rising, bright: "I'm listening"
    "start": lambda: glide(660, 990, 0.14),
    # falling, softer: "got it"
    "stop": lambda: glide(880, 560, 0.16),
    # two quick notes up: hands-free locked on
    "lock": lambda: tone(784, 0.09, start=0.0, total=0.17) + tone(1175, 0.09, start=0.075, total=0.17),
    # low, muted: cancelled
    "cancel": lambda: tone(330, 0.18, decay=0.05),
    # a tiny high tick: the text landed
    "paste": lambda: tone(1568, 0.07, attack=0.002, decay=0.015),
}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, make in SOUNDS.items():
        path = OUT / f"{name}.wav"
        sf.write(path, finish(make()), RATE, subtype="PCM_16")
        print(f"{path.relative_to(OUT.parents[1])}  {sf.info(path).duration:.3f} s")


if __name__ == "__main__":
    main()
