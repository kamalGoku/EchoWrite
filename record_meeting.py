"""
Developed by Kamal.

Record a stereo WAV during a meeting / call / interview:
  - left channel  = your mic (headset)                 -> labeled ME
  - right channel = what the computer plays (the call) -> labeled OTHERS

Then transcribe both channels with Parakeet (default) or faster-whisper
and write a transcript next to the WAV.

Usage:
    python record_meeting.py                 # record + transcribe
    python record_meeting.py --live          # show rough live transcript while recording
    python record_meeting.py --reconfigure   # re-pick the mic
    python record_meeting.py --system-only   # record only system audio (mono, no mic)
    python record_meeting.py --transcribe-only path/to/file.wav

System audio needs no setup and no virtual audio driver: a Core Audio
process tap on macOS (14.2 or later; asks once for System Audio Recording
permission) or WASAPI loopback on Windows. Keep your headset as the normal
output.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import platform
import queue
import re
import wave
import sys
import tempfile
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import sounddevice as sd
import soundfile as sf
from faster_whisper import WhisperModel
from faster_whisper.vad import VadOptions, get_speech_timestamps

# Parakeet is optional — only imported when --engine parakeet is selected.
# Avoids the ~5s import cost (mlx + numba) on Whisper-only runs.
def _import_parakeet():
    # Use the local HF cache only — skips the metadata round-trip and the
    # "unauthenticated requests" rate-limit warning. setdefault lets the
    # user override (e.g. HF_HUB_OFFLINE=0) for a one-off model pull.
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    # The chunked transcribe() (>10 min channels) shells out to ffmpeg. Apps
    # launched from the Dock / a login item get PATH=/usr/bin:/bin:..., which
    # misses Homebrew, so long recordings failed only when run from the app.
    path = os.environ.get("PATH", "").split(os.pathsep)
    for d in ("/opt/homebrew/bin", "/usr/local/bin"):
        if d not in path:
            path.append(d)
    os.environ["PATH"] = os.pathsep.join(p for p in path if p)
    import mlx.core as mx  # noqa: F401  (used by closures below)
    from parakeet_mlx import DecodingConfig, SentenceConfig, from_pretrained
    from parakeet_mlx.audio import get_logmel
    return mx, from_pretrained, get_logmel, DecodingConfig, SentenceConfig


_PARAKEET_DECODING_CONFIG_CACHE = None


def _parakeet_decoding_config():
    """SentenceConfig that splits run-on speech by silence/duration so each
    speaker's lines interleave correctly when merged across channels.

    Cached: live_tick calls this every 2s; building the config is stateless
    given the module constants, no need to reconstruct on every call."""
    global _PARAKEET_DECODING_CONFIG_CACHE
    if _PARAKEET_DECODING_CONFIG_CACHE is None:
        _, _, _, DecodingConfig, SentenceConfig = _import_parakeet()
        _PARAKEET_DECODING_CONFIG_CACHE = DecodingConfig(
            sentence=SentenceConfig(
                silence_gap=PARAKEET_SENTENCE_SILENCE_GAP_S,
                max_duration=PARAKEET_SENTENCE_MAX_DURATION_S,
            )
        )
    return _PARAKEET_DECODING_CONFIG_CACHE

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / "meeting_config.json"
LEGACY_CONFIG_PATH = HERE / "interview_config.json"
RECORDINGS_DIR = HERE / "recordings"
SAMPLE_RATE = 48000  # the system-audio devices' native rate; the ASR resamples
WHISPER_RATE = 16000
LIVE_INTERVAL_S = 2.0   # how often live preview transcribes
LIVE_MODEL = "small"    # small balances speed/quality for live preview

PARAKEET_MODEL = "mlx-community/parakeet-tdt-0.6b-v2"
# Chunk full-channel Parakeet passes longer than this. Single-pass mel for the
# whole channel scales O(n) in Metal buffer; ~10min already approaches the
# 16GB per-buffer limit on M-series. The library's transcribe(chunk_duration=)
# handles overlap+merge internally.
PARAKEET_CHUNK_DURATION_S = 120.0
PARAKEET_OVERLAP_DURATION_S = 15.0
PARAKEET_CHUNK_THRESHOLD_S = 600.0
# Split Parakeet "sentences" by silence/duration in addition to punctuation.
# Default tokens_to_sentences only splits on . ! ?, so a multi-minute run-on
# monologue becomes one "sentence" stamped with the first word's start time.
# When merged with the other channel by start time, everything the other
# channel said *during* the monologue gets sorted *after* it instead of
# interleaved chronologically.
PARAKEET_SENTENCE_SILENCE_GAP_S = 2.0
PARAKEET_SENTENCE_MAX_DURATION_S = 15.0

# Voice recognition on the OTHERS channel (after transcription): each line is
# embedded with TitaNet (sherpa-onnx), lines are clustered into voices, and
# each voice is matched against the saved voiceprints in VOICES_PATH. Lines
# become "OTHERS(Name): …" or "OTHERS(Speaker 1): …" for a voice not saved
# yet; the app asks for the name and saves the voiceprint (echowrite_voices.py
# reads/writes the same files — keep the names in sync).
# Measured on real calls: one person's voiceprint from either half of a
# meeting scores 0.92–0.99 cosine; different people ≤ 0.41.
VOICE_MODEL_PATH = (Path.home() / ".cache" / "echowrite" / "models"
                    / "nemo_en_titanet_large.onnx")
VOICES_PATH = HERE / "echowrite_voices.json"
SPEAKERS_SUFFIX = ".speakers.json"     # per-recording voices, next to the WAV
VOICE_MIN_LINE_S = 0.5      # shorter lines aren't embedded (left as OTHERS)
VOICE_CLUSTER_LINE_S = 2.0  # only lines this long shape the clusters
VOICE_CLUSTER_DIST = 0.45   # average-linkage distance for new voices (tight; merged after)
VOICE_MIN_SPEAKER_S = 15.0  # a "voice" with less speech folds into the nearest
VOICE_MATCH_SIM = 0.6       # a new voice's centroid is a saved person above this
# Lines are assigned to known people one by one (see _assign_voices). Voices
# on one team's calls can be close: measured 0.49–0.74 between different
# people's centroids on one call, vs 0.63–0.92 line-to-own-centroid.
VOICE_LINE_MATCH_SIM = 0.55   # line vs saved voiceprint / live-named lines
VOICE_LINE_REFINE_SIM = 0.5   # line vs a person's centroid in this meeting
VOICE_LINE_LEFTOVER_SIM = 0.45  # unclaimed line joins its nearest voice
VOICE_LINE_MARGIN = 0.05      # ...and must beat the next person by this
VOICE_SAME_VOICE_SIM = 0.75   # two voices' centroids this close are one person
# (measured: one person's sub-clusters 0.77-0.85; two teammates on one call 0.71)
VOICE_MIN_NEW_SPEAKER_S = 30.0  # speech a *new* voice needs (fragments fold in)
VOICE_SAVE_MIN_SPREAD = 0.55  # don't save a voiceprint whose lines disagree
LIVE_NAMES_SUFFIX = ".livenames.json"   # names given live, per recording
IMPORT_SUFFIX = ".import.json"           # imported file: source name, its date, when imported (echowrite_library)
VOICE_INHERIT_S = 10.0      # an unplaced line takes a labelled neighbour's voice
# Live preview (--live, Parakeet): each OTHERS utterance is matched against
# the saved voiceprints only — new voices stay plain OTHERS until named after
# the meeting. One utterance is noisier than a meeting-long centroid, so it
# must also beat the next-closest person by a margin.
VOICE_LIVE_MATCH_SIM = 0.5
VOICE_LIVE_MARGIN = 0.1
VOICE_LIVE_MIN_S = 1.5      # shorter utterances inherit the previous name
# Lines the user named live are averaged into an in-call centroid per person,
# scored like a voiceprint. Matched lines are NOT added (self-learning drifted
# one person's label onto two similar teammates in a replayed team call).
VOICE_LIVE_EXEMPLAR_MARGIN = 0.05  # margin when the winner has in-call evidence
VOICE_SAMPLE_MAX_S = 8.0    # length of the sample clip offered for naming

# Auto-stop (--auto-stop-minutes): a chunk counts as "sound" when its RMS is
# above this (~-54 dBFS). System audio is exact digital zero when nothing plays;
# a headset mic's room-noise floor sits below this. A noisy mic above the
# threshold just means auto-stop never fires — it fails safe, never early.
AUTO_STOP_RMS = 2e-3
# Audio kept after the last non-silent chunk when auto-stop trims the tail.
AUTO_STOP_TAIL_S = 2.0
# A channel more than this much shorter than the other stopped early (device
# unplugged): pad it with silence instead of trimming the other side.
ALIGN_PAD_THRESHOLD_S = 1.0
_WARNED: set[str] = set()


class _Progress:
    """--progress-file: a tiny JSON {"stage": …, "pct": 0-100 or null} the app
    polls to show what a background transcription / import is doing. Written
    at most twice a second; never raises."""
    path: Path | None = None
    stage = ""
    span = (0.0, 1.0)       # this stage's share of the whole job: one 0-100 % across stages
    offset = 0.0            # an import's conversion takes the first few %
    _last = 0.0

    @classmethod
    def set(cls, stage: str, frac: float | None = 0.0, span: tuple = (0.0, 1.0)) -> None:
        o = cls.offset
        cls.stage, cls.span = stage, (o + span[0] * (1 - o), o + span[1] * (1 - o))
        cls._write(frac, force=True)

    @classmethod
    def update(cls, frac: float | None) -> None:
        cls._write(frac)

    @classmethod
    def _write(cls, frac, force: bool = False) -> None:
        if cls.path is None:
            return
        now = time.time()
        if not force and now - cls._last < 0.5:
            return
        cls._last = now
        lo, hi = cls.span
        pct = None if frac is None else max(0, min(100, int((lo + frac * (hi - lo)) * 100)))
        try:
            tmp = cls.path.with_name(cls.path.name + ".tmp")
            tmp.write_text(json.dumps({"stage": cls.stage, "pct": pct}))
            os.replace(tmp, cls.path)
        except OSError:
            pass


def _warn_once(msg: str) -> None:
    """Print a recording-loop warning once (the loop runs 10x per second)."""
    key = msg.split(":", 1)[0]
    if key not in _WARNED:
        _WARNED.add(key)
        print(f"  warning: {msg}", file=sys.stderr, flush=True)
# --emit-levels: how often to print "  @levels <me_rms> <others_rms>".
LEVELS_INTERVAL_S = 0.25

# Parakeet live preview is utterance-based: an energy gate opens an utterance,
# the utterance-so-far is re-transcribed every LIVE_INTERIM_S (printed as an
# interim "  ~~ ME: …" line that replaces the previous one, with
# --live-interim), and a pause of LIVE_END_SILENCE_S (or LIVE_MAX_UTTERANCE_S
# of non-stop speech) finalizes it as a normal "  ~ ME: …" line. Cost is one
# generate() over <=12 s of audio (~70-190 ms) per interim, inline on the
# main thread (MLX can't run on a worker thread — see live_tick).
LIVE_TICK_S = 0.2
LIVE_INTERIM_S = 0.8
LIVE_END_SILENCE_S = 0.9
LIVE_MAX_UTTERANCE_S = 12.0
LIVE_PREROLL_S = 0.5
# The gate is adaptive: OPEN × the noise floor (10th percentile of chunk RMS
# over the last LIVE_FLOOR_S), clamped to [MIN, MAX]. A fixed 0.008 dropped
# most of a quiet headset mic (speech median ~0.005 RMS → only 14% of chunks
# passed, whole phrases never opened an utterance). Once open, an utterance
# stays open down to LIVE_VAD_HOLD × the gate, so soft trailing words count.
LIVE_VAD_MIN_RMS = 0.0015
LIVE_VAD_MAX_RMS = 0.008
LIVE_VAD_OPEN = 6.0
LIVE_VAD_HOLD = 0.6
LIVE_FLOOR_S = 6.0


class _LiveUtterances:
    """One channel's live-preview utterance tracker (Parakeet engine).
    Each utterance gets an id, printed as "  ~ #7 OTHERS: …", so the app can
    name the voice of a specific line ('v 7 Alex' on stdin)."""

    _ids = iter(range(1, 1 << 30))    # shared by both channels: ids are unique

    def __init__(self, label: str | None, transcribe, interim: bool,
                 voices: "_LiveVoices | None" = None):
        self._label = label
        self._tx = transcribe
        self._voices = voices     # OTHERS only: live voice labels
        self._uid = 0             # id of the utterance in progress
        self._start = 0           # its first sample (samples fed)
        self._name = None         # its voice, once known
        self._last_name = None    # previous utterance's voice ...
        self._last_end = 0        # ... and when it ended (samples fed)
        self._fed = 0
        self._interim = interim
        self._pre: list[np.ndarray] = []
        self._pre_n = 0
        self._buf: list[np.ndarray] = []
        self._n = 0
        self._active = False
        self._silence = 0
        self._since_interim = 0
        self._shown = ""          # last interim text printed
        self._recent: deque = deque()   # (rms, n) of recent chunks, for the floor
        self._recent_n = 0
        self._gate = LIVE_VAD_MAX_RMS

    def _update_gate(self, rms: float, n: int) -> None:
        self._recent.append((rms, n))
        self._recent_n += n
        while self._recent_n - self._recent[0][1] >= LIVE_FLOOR_S * SAMPLE_RATE:
            self._recent_n -= self._recent.popleft()[1]
        if len(self._recent) >= 8:
            floor = float(np.percentile([r for r, _ in self._recent], 10))
            self._gate = min(LIVE_VAD_MAX_RMS,
                             max(LIVE_VAD_MIN_RMS, floor * LIVE_VAD_OPEN))

    def feed(self, chunks) -> None:
        pre_max = int(LIVE_PREROLL_S * SAMPLE_RATE)
        end_silence = int(LIVE_END_SILENCE_S * SAMPLE_RATE)
        max_n = int(LIVE_MAX_UTTERANCE_S * SAMPLE_RATE)
        for c in chunks:
            x = c[:, 0]
            n = len(x)
            if n == 0:
                continue
            self._fed += n
            rms = float(np.sqrt(np.dot(x, x) / n))
            self._update_gate(rms, n)
            voiced = rms > (self._gate * (LIVE_VAD_HOLD if self._active else 1.0))
            if not self._active:
                self._pre.append(x)
                self._pre_n += n
                while self._pre and self._pre_n - len(self._pre[0]) >= pre_max:
                    self._pre_n -= len(self._pre.pop(0))
                if voiced:
                    self._buf, self._n = self._pre, self._pre_n
                    self._pre, self._pre_n = [], 0
                    self._active, self._silence, self._since_interim = True, 0, 0
                    self._uid = next(self._ids) if self._label else 0
                    self._start = self._fed - self._n
                continue
            self._buf.append(x)
            self._n += n
            self._since_interim += n
            self._silence = 0 if voiced else self._silence + n
            if self._silence >= end_silence or self._n >= max_n:
                self._finalize()

    def _prefix(self, name: str | None = None) -> str:
        if not self._label:
            return ""
        who = f"{self._label}({name})" if name else self._label
        return f"#{self._uid} {who}: "

    def maybe_interim(self) -> None:
        if not (self._active and self._interim):
            return
        if self._since_interim < int(LIVE_INTERIM_S * SAMPLE_RATE):
            return
        self._since_interim = 0
        audio = np.concatenate(self._buf)
        text = self._tx(audio)
        v = self._voices
        if v is not None:
            # A name the user gave this line wins; otherwise name the draft
            # once, as soon as there's enough voice to go on.
            if self._uid in v.pending:
                self._name = v.pending[self._uid]
            elif self._name is None and self._n >= VOICE_LIVE_MIN_S * SAMPLE_RATE:
                self._name = v.match(v.embed(audio))
        if text and text != self._shown:
            print(f"  ~~ {self._prefix(self._name)}{text}", flush=True)
            self._shown = text

    def _finalize(self) -> None:
        audio = np.concatenate(self._buf)
        text = self._tx(audio)
        name = None
        v = self._voices
        if v is not None and text:
            # The whole utterance is the best evidence; a short one ("Yeah.")
            # keeps the draft's name or the previous speaker's, if recent.
            emb = v.embed(audio, min_s=VOICE_MIN_LINE_S)
            forced = v.pending.pop(self._uid, None)
            auto = (v.match(emb) if self._n >= VOICE_LIVE_MIN_S * SAMPLE_RATE
                    else None) or self._name
            name = forced or auto
            if name is None and self._fed - self._last_end <= VOICE_INHERIT_S * SAMPLE_RATE:
                name = self._last_name
            if name:
                self._last_name, self._last_end = name, self._fed
            v.remember(self._uid, self._start / SAMPLE_RATE, self._fed / SAMPLE_RATE,
                       emb, name)
            if forced:
                v.correct(self._uid, forced, announce=False, was=auto)
        if text:
            print(f"  ~ {self._prefix(name)}{text}", flush=True)
        elif self._shown:
            print(f"  ~~ {self._prefix()}", flush=True)  # empty interim = clear draft
        self._buf, self._n, self._active = [], 0, False
        self._silence = self._since_interim = 0
        self._shown = ""
        self._name = None


class _LiveVoices:
    """Live voice labels for the OTHERS channel: each utterance is matched
    against the saved voiceprints, and the user can name the voice of any
    live line ('v <id> <name>' on stdin).

    A named line becomes an *exemplar* of that person for the rest of the
    call: a person scores the better of their saved voiceprint and the
    centroid of their corrected lines (a 30% nudge to a voiceprint was too
    weak to flip the next lines). Correcting a line away from someone also
    vetoes them for lines that sound more like the corrected line than like
    their voiceprint — so a look-alike saved voice stops claiming that person.
    Earlier lines that now match are relabelled with "  ~# <id> <name>".
    After the meeting, identify_voices() uses the named lines as fixed
    anchors and saves the voiceprints. CPU-only (onnxruntime), ~50-100 ms
    per embedding, at utterance edges."""

    def __init__(self, extractor, saved: dict[str, np.ndarray]):
        self._ex = extractor
        self.prints = dict(saved)
        self.exemplars: dict[str, list[np.ndarray]] = {}
        self.vetoes: dict[str, list[np.ndarray]] = {}   # name -> lines that weren't them
        self.q: queue.Queue = queue.Queue()      # from the stdin reader
        self.pending: dict[int, str] = {}        # named while still a draft
        self.named: list[tuple[float, float, str]] = []   # user's corrections
        self._utts: dict[int, list] = {}         # id -> [start, end, emb, name]

    @classmethod
    def create(cls) -> "_LiveVoices | None":
        if not VOICE_MODEL_PATH.exists():
            return None
        try:
            import sherpa_onnx
            ex = sherpa_onnx.SpeakerEmbeddingExtractor(
                sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                    model=str(VOICE_MODEL_PATH), num_threads=2))
        except Exception as e:  # noqa: BLE001 — preview only
            print(f"  (live voices off: {e})", file=sys.stderr)
            return None
        return cls(ex, _load_voiceprints())

    def embed(self, x: np.ndarray, min_s: float = VOICE_LIVE_MIN_S) -> np.ndarray | None:
        if len(x) < min_s * SAMPLE_RATE:
            return None
        try:
            s = self._ex.create_stream()
            s.accept_waveform(WHISPER_RATE, _resample_to_whisper(x))
            s.input_finished()
            e = np.asarray(self._ex.compute(s), dtype=np.float32)
        except Exception:  # noqa: BLE001
            return None
        n = np.linalg.norm(e)
        return e / n if n else None

    def _scores(self, e: np.ndarray) -> dict[str, tuple[float, bool]]:
        """name -> (score, has in-call evidence)."""
        out = {}
        for name in set(self.prints) | set(self.exemplars):
            p = float(self.prints[name] @ e) if name in self.prints else -1.0
            ex = self.exemplars.get(name)
            c = -1.0
            if ex:
                m = np.sum(ex, 0)
                c = float((m / np.linalg.norm(m)) @ e)
            score = max(p, c)
            veto = max((float(x @ e) for x in self.vetoes.get(name, ())), default=-1.0)
            if veto > score:    # sounds like a line the user said wasn't them
                score = -1.0
            out[name] = (score, bool(ex) and c >= p)
        return out

    def match(self, e: np.ndarray | None) -> str | None:
        if e is None:
            return None
        sc = self._scores(e)
        if not sc:
            return None
        ranked = sorted(sc.items(), key=lambda kv: kv[1][0], reverse=True)
        best, (b, evidence) = ranked[0]
        second = ranked[1][1][0] if len(ranked) > 1 else -1.0
        margin = VOICE_LIVE_EXEMPLAR_MARGIN if evidence else VOICE_LIVE_MARGIN
        if b < VOICE_LIVE_MATCH_SIM or b - second < margin:
            return None
        return best

    def remember(self, uid: int, start_s: float, end_s: float,
                 emb: np.ndarray | None, name: str | None) -> None:
        self._utts[uid] = [start_s, end_s, emb, name]

    def drain(self) -> None:
        while True:
            try:
                uid, name = self.q.get_nowait()
            except queue.Empty:
                return
            if uid in self._utts:
                self.correct(uid, name)
            else:                       # still a draft: applied when final
                self.pending[uid] = name
                print(f"  ~# {uid} {name}", flush=True)

    def correct(self, uid: int, name: str, announce: bool = True,
                was: str | None = None) -> None:
        u = self._utts[uid]
        was = was if was is not None else u[3]
        u[3] = name
        self.named.append((u[0], u[1], name))
        if announce:
            print(f"  ~# {uid} {name}", flush=True)
        if u[2] is None:
            return
        self.exemplars.setdefault(name, []).append(u[2])
        if was and was != name:
            self.vetoes.setdefault(was, []).append(u[2])
        for other, w in self._utts.items():
            if other != uid and w[2] is not None and w[3] != name \
                    and self.match(w[2]) == name:
                w[3] = name
                print(f"  ~# {other} {name}", flush=True)


# Parakeet without MLX (Windows, Intel Macs): the same Parakeet TDT v2 as int8
# ONNX on sherpa-onnx — the model dictation already uses (install.ps1 /
# install.sh download it; = echowrite_dictate.ONNX_MODEL_DIR). 2026-12-05.
PARAKEET_ONNX_DIR = (Path.home() / ".cache" / "echowrite" / "models"
                     / "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8")
ONNX_CHUNK_MAX_S = 30.0       # decode at most this much at once, cut at a pause (VAD)
ONNX_CHUNK_GAP_S = 2.0        # a pause this long always starts a new piece


def parakeet_onnx_available() -> bool:
    return (PARAKEET_ONNX_DIR / "encoder.int8.onnx").exists()


class _OnnxParakeet:
    """Parakeet on sherpa-onnx (CPU). There is no library chunker as on MLX:
    long audio is cut at pauses (Silero VAD, as the Whisper path) into pieces
    of ≤ ONNX_CHUNK_MAX_S, decoded in batches, and sentences are rebuilt from
    the token timestamps with the same rules as the MLX SentenceConfig
    (silence gap, max duration, terminal punctuation)."""

    onnx = True

    def __init__(self) -> None:
        import sherpa_onnx
        d = PARAKEET_ONNX_DIR
        n = os.cpu_count() or 4
        self.rec = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(d / "encoder.int8.onnx"), decoder=str(d / "decoder.int8.onnx"),
            joiner=str(d / "joiner.int8.onnx"), tokens=str(d / "tokens.txt"),
            num_threads=max(1, min(8, n if n <= 4 else n // 2)), model_type="nemo_transducer")

    def text(self, x16: np.ndarray) -> str:
        s = self.rec.create_stream()
        s.accept_waveform(WHISPER_RATE, x16)
        self.rec.decode_stream(s)
        return (s.result.text or "").strip()

    @staticmethod
    def _pieces(audio16: np.ndarray) -> list[tuple[int, int]]:
        r = WHISPER_RATE
        wins = get_speech_timestamps(audio16, vad_options=VadOptions(min_silence_duration_ms=300, speech_pad_ms=200))
        out: list[list[int]] = []
        for w in wins:
            a, b = int(w["start"]), int(w["end"])
            while b - a > ONNX_CHUNK_MAX_S * r:              # one long stretch of speech: hard cut
                out.append([a, a + int(ONNX_CHUNK_MAX_S * r)])
                a += int(ONNX_CHUNK_MAX_S * r)
            if out and a - out[-1][1] < ONNX_CHUNK_GAP_S * r and b - out[-1][0] <= ONNX_CHUNK_MAX_S * r:
                out[-1][1] = b
            else:
                out.append([a, b])
        return [(a, b) for a, b in out if b - a >= int(0.2 * r)]

    def segments(self, audio16: np.ndarray, label: str):
        pieces = self._pieces(audio16)
        batch = 8
        for i in range(0, len(pieces), batch):
            _Progress.update(i / max(1, len(pieces)))
            group = pieces[i:i + batch]
            streams = []
            for a, b in group:
                s = self.rec.create_stream()
                s.accept_waveform(WHISPER_RATE, audio16[a:b])
                streams.append(s)
            self.rec.decode_streams(streams)
            for (a, _b), s in zip(group, streams):
                yield from self._sentences(s.result, a / WHISPER_RATE, label)

    @staticmethod
    def _sentences(res, offset: float, label: str):
        toks, times = list(res.tokens), list(res.timestamps)
        cur: list[str] = []
        start = last = 0.0

        def flush():
            text = "".join(cur).replace("\u2581", " ").strip()
            cur.clear()
            return (start, last + 0.3, label, text) if text else None

        for tok, t in zip(toks, times):
            t = offset + float(t)
            word_start = tok.startswith((" ", "\u2581"))
            if cur and word_start and (t - last > PARAKEET_SENTENCE_SILENCE_GAP_S
                                       or t - start > PARAKEET_SENTENCE_MAX_DURATION_S):
                seg = flush()
                if seg:
                    yield seg
            if not cur:
                start = t
            cur.append(tok)
            last = t
            if tok.rstrip().endswith((".", "?", "!")):
                seg = flush()
                if seg:
                    yield seg
        seg = flush()
        if seg:
            yield seg


def _parakeet_live_transcriber(model):
    """48 kHz mono float32 -> text, for the live preview."""
    if getattr(model, "onnx", False):
        def transcribe_onnx(x: np.ndarray) -> str:
            if len(x) < SAMPLE_RATE // 4:
                return ""
            try:
                return model.text(_resample_to_whisper(x))
            except Exception as e:  # noqa: BLE001 — preview only, never fatal
                print(f"  (live skipped: {e})", file=sys.stderr)
                return ""
        return transcribe_onnx
    mx, _, get_logmel, _, _ = _import_parakeet()

    def transcribe(x: np.ndarray) -> str:
        if len(x) < SAMPLE_RATE // 4:
            return ""
        try:
            mel = get_logmel(mx.array(_resample_to_whisper(x)),
                             model.preprocessor_config)
            res = model.generate(mel, decoding_config=_parakeet_decoding_config())[0]
            return res.text.strip()
        except Exception as e:  # noqa: BLE001 — preview only, never fatal
            print(f"  (live skipped: {e})", file=sys.stderr)
            return ""
    return transcribe


class _CaptureMeter:
    """Per-channel bookkeeping for auto-stop and the GUI level meters.
    Main-thread only (fed from the recording loop, not the sd callbacks)."""

    def __init__(self, labels: tuple[str, ...]):
        self.samples = {lbl: 0 for lbl in labels}
        self._sq = {lbl: 0.0 for lbl in labels}
        self._n = {lbl: 0 for lbl in labels}
        self.last_sound_sample = 0
        self.last_sound_at = time.time()
        self._last_levels_at = time.time()

    def add(self, label: str, item: np.ndarray) -> None:
        self.samples[label] += len(item)
        x = item[:, 0]
        sq = float(np.dot(x, x))
        self._sq[label] += sq
        self._n[label] += len(x)
        if len(x) and sq > (AUTO_STOP_RMS ** 2) * len(x):
            self.last_sound_at = time.time()
            self.last_sound_sample = max(self.last_sound_sample,
                                         self.samples[label])

    def hold(self) -> None:
        """Paused time must not count toward the auto-stop window."""
        self.last_sound_at = time.time()

    def silent_for(self) -> float:
        return time.time() - self.last_sound_at

    def maybe_emit_levels(self) -> None:
        now = time.time()
        if now - self._last_levels_at < LEVELS_INTERVAL_S:
            return
        self._last_levels_at = now
        vals = []
        for lbl in self._sq:
            n = self._n[lbl]
            vals.append(float(np.sqrt(self._sq[lbl] / n)) if n else 0.0)
            self._sq[lbl] = 0.0
            self._n[lbl] = 0
        print("  @levels " + " ".join(f"{v:.5f}" for v in vals), flush=True)


class _SafeStream:
    """stdout/stderr wrapper for when a GUI shell reads us through a pipe.
    echowrite_menubar detaches on quit and lets us finish transcribing; once it
    exits, writes to the dead pipe raise BrokenPipeError and would kill the
    run before the transcript is written. Swallow that and drop output."""

    def __init__(self, stream):
        self._s = stream
        self._dead = False

    def write(self, s):
        if not self._dead:
            try:
                return self._s.write(s)
            except (BrokenPipeError, OSError):
                self._dead = True
        return len(s)

    def flush(self):
        if not self._dead:
            try:
                self._s.flush()
            except (BrokenPipeError, OSError):
                self._dead = True

    def __getattr__(self, name):
        return getattr(self._s, name)


def list_devices() -> list[dict]:
    return list(sd.query_devices())


IS_MAC = sys.platform == "darwin"
IS_WINDOWS = sys.platform == "win32"
# The default engine needs MLX (Apple Silicon); elsewhere Whisper (CPU).
MLX_PARAKEET = IS_MAC and platform.machine() == "arm64"
# Parakeet everywhere it can run: MLX on Apple Silicon, else ONNX (its model is
# what dictation downloads); Whisper otherwise.
DEFAULT_ENGINE = "parakeet" if (MLX_PARAKEET or (PARAKEET_ONNX_DIR / "encoder.int8.onnx").exists()) else "whisper"

# Windows: what the PC plays, via WASAPI loopback (the `soundcard` package) —
# no virtual driver, like the macOS tap. Same config sentinel idea.
WINDOWS_LOOPBACK_NAME = "Windows system audio"
LOOPBACK_INDEX = -2                              # "device index" meaning: WindowsLoopback


class WindowsLoopbackStream:
    """Context manager with the slice of sounddevice.InputStream that the
    record loops use. A thread reads the default speaker's WASAPI loopback
    and calls `callback(indata, frames, None, None)` with float32 (n, 2)
    blocks at SAMPLE_RATE. While nothing plays, WASAPI delivers nothing —
    record_stereo's keep_sys pads those gaps against the mic clock."""

    def __init__(self, callback, blocksize: int = 960) -> None:
        self.callback, self.blocksize = callback, blocksize
        self._stop = threading.Event()
        self._thread = None
        self.error: Exception | None = None

    def _run(self) -> None:
        try:
            import soundcard as sc
            speaker = sc.default_speaker()
            mic = sc.get_microphone(id=str(speaker.name), include_loopback=True)
            with mic.recorder(samplerate=SAMPLE_RATE, channels=2, blocksize=self.blocksize) as rec:
                while not self._stop.is_set():
                    data = rec.record(numframes=self.blocksize)
                    if len(data):
                        data = np.asarray(data, dtype=np.float32).reshape(len(data), -1)
                        if data.shape[1] == 1:
                            data = np.repeat(data, 2, axis=1)
                        self.callback(data[:, :2], len(data), None, None)
        except Exception as e:  # noqa: BLE001
            self.error = e
            print(f"  warning: Windows system audio stopped: {e}", file=sys.stderr, flush=True)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="wasapi-loopback", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def close(self) -> None:
        self.stop()

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()


def is_system_sentinel(name: str | None) -> bool:
    """Config names that mean "record what the computer plays, natively"."""
    return name in (SYSTEM_TAP_NAME, WINDOWS_LOOPBACK_NAME)


def open_system_input(system_index: int, callback):
    """The system-audio stream: the WASAPI reader on Windows, or the macOS
    tap's private aggregate device (SystemAudioTap.open() gives its index)."""
    if system_index == LOOPBACK_INDEX:
        return WindowsLoopbackStream(callback)
    return sd.InputStream(device=system_index, samplerate=SAMPLE_RATE, channels=2,
                          dtype="float32", callback=callback)


# The macOS system-audio source: a Core Audio process tap of
# everything the Mac plays (macOS 14.2+). Stored as the system device name in
# meeting_config.json; echowrite_menubar uses the same string — keep in sync.
SYSTEM_TAP_NAME = "macOS system audio"
_TAP_DEVICE_NAME = "EchoWrite system audio"      # the private aggregate PortAudio opens
# What "system audio" always is on this platform (the only system source).
NATIVE_SYSTEM_NAME = WINDOWS_LOOPBACK_NAME if IS_WINDOWS else SYSTEM_TAP_NAME


class SystemAudioTap:
    """Capture system output without a virtual driver. Creates a private,
    global, unmuted Core Audio tap (you still hear everything) wrapped in a
    private aggregate device, which PortAudio then opens like any 2-channel
    input — so record_stereo/record_system_only don't change. Both objects
    are private to this process and vanish if it dies; close() removes them.

    First use asks for "System Audio Recording" permission for the app that
    launched us (EchoWrite.app needs NSAudioCaptureUsageDescription). Without
    it the tap delivers silence; the near-silent-channel warning catches that."""

    def __init__(self) -> None:
        self.tap_id = self.agg_id = 0
        self._ca = None

    def open(self) -> int:
        import ctypes
        import objc
        from Foundation import NSArray, NSDictionary, NSNumber
        ca = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
        u32 = ctypes.c_uint32
        ca.AudioHardwareCreateProcessTap.argtypes = [ctypes.c_void_p, ctypes.POINTER(u32)]
        ca.AudioHardwareCreateProcessTap.restype = ctypes.c_int32
        ca.AudioHardwareCreateAggregateDevice.argtypes = [ctypes.c_void_p, ctypes.POINTER(u32)]
        ca.AudioHardwareCreateAggregateDevice.restype = ctypes.c_int32
        ca.AudioHardwareDestroyAggregateDevice.argtypes = [u32]
        ca.AudioHardwareDestroyProcessTap.argtypes = [u32]
        self._ca = ca
        try:
            tap_cls = objc.lookUpClass("CATapDescription")
        except objc.error as e:
            raise RuntimeError("recording system audio needs macOS 14.2 or later") from e
        desc = tap_cls.alloc().initStereoGlobalTapButExcludeProcesses_([])
        desc.setName_("EchoWrite system audio tap")
        desc.setPrivate_(True)
        desc.setMuteBehavior_(0)                  # CATapUnmuted
        tap = u32(0)
        st = ca.AudioHardwareCreateProcessTap(objc.pyobjc_id(desc), ctypes.byref(tap))
        if st != 0:
            raise RuntimeError(f"couldn't create the system audio tap (OSStatus {st})")
        self.tap_id = tap.value
        uid = str(desc.UUID().UUIDString())
        spec = NSDictionary.dictionaryWithDictionary_({
            "uid": "com.kamal.echowrite.systemaudio." + uid, "name": _TAP_DEVICE_NAME,
            "private": NSNumber.numberWithBool_(True),
            "tapautostart": NSNumber.numberWithBool_(True),
            "taps": NSArray.arrayWithArray_([{"uid": uid, "drift": NSNumber.numberWithBool_(True)}]),
        })
        agg = u32(0)
        st = ca.AudioHardwareCreateAggregateDevice(objc.pyobjc_id(spec), ctypes.byref(agg))
        if st != 0:
            self.close()
            raise RuntimeError(f"couldn't create the system audio device (OSStatus {st})")
        self.agg_id = agg.value
        # PortAudio snapshots devices at init: re-init so it sees the new one.
        # Core Audio publishes the aggregate asynchronously — usually at once,
        # but it can take a moment (e.g. while a Bluetooth headset switches
        # profiles), so poll briefly.
        deadline = time.time() + 3.0
        while True:
            sd._terminate()
            sd._initialize()
            for i, d in enumerate(sd.query_devices()):
                if d["name"] == _TAP_DEVICE_NAME and d["max_input_channels"] >= 2:
                    return i
            if time.time() > deadline:
                break
            time.sleep(0.2)
        self.close()
        raise RuntimeError("the system audio device didn't appear")

    def close(self) -> None:
        if self._ca is None:
            return
        if self.agg_id:
            self._ca.AudioHardwareDestroyAggregateDevice(self.agg_id)
            self.agg_id = 0
        if self.tap_id:
            self._ca.AudioHardwareDestroyProcessTap(self.tap_id)
            self.tap_id = 0


def find_device_by_name(devices: list[dict], name: str, want_input: bool) -> int | None:
    for i, d in enumerate(devices):
        if d["name"] == name:
            ch = d["max_input_channels"] if want_input else d["max_output_channels"]
            if ch > 0:
                return i
    return None


def pick_device(prompt: str, devices: list[dict], want_input: bool) -> tuple[int, str]:
    print(f"\n{prompt}")
    kind = "in" if want_input else "out"
    for i, d in enumerate(devices):
        ch = d["max_input_channels"] if want_input else d["max_output_channels"]
        if ch > 0:
            print(f"  [{i}] {d['name']}  ({kind}={ch})")
    while True:
        raw = input("device index> ").strip()
        try:
            idx = int(raw)
            d = devices[idx]
            d_ch = d["max_input_channels"] if want_input else d["max_output_channels"]
            if d_ch <= 0:
                print("  that device has no channels of the requested type, try again")
                continue
            return idx, d["name"]
        except (ValueError, IndexError):
            print("  not a valid index, try again")


def load_or_create_config(reconfigure: bool, system_only: bool = False,
                          no_prompt: bool = False) -> dict:
    devices = list_devices()

    # one-time migration from old filename
    if LEGACY_CONFIG_PATH.exists() and not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(LEGACY_CONFIG_PATH.read_text())
        LEGACY_CONFIG_PATH.unlink()

    if CONFIG_PATH.exists() and not reconfigure:
        cfg = json.loads(CONFIG_PATH.read_text())
        # System audio is always this computer's own capture (older configs
        # may still name a virtual audio device: replaced).
        cfg["system_name"] = NATIVE_SYSTEM_NAME
        cfg.pop("previous_system_name", None)
        sys_idx = -1                              # opened at record time (tap / WASAPI)
        mic_idx = (find_device_by_name(devices, cfg["mic_name"], want_input=True)
                   if cfg.get("mic_name") else None)
        if system_only or mic_idx is not None:
            cfg["system_index"] = sys_idx
            cfg["mic_index"] = mic_idx
            return cfg
        if no_prompt:
            # Launched by the app: nobody can answer a prompt (its Stop "\n"
            # would just re-ask). Fail so the app returns to idle.
            print("saved mic not found — pick the mic in EchoWrite Settings", flush=True)
            sys.exit(2)
        print("saved mic not found on this machine, reconfiguring...")

    mic_idx = mic_name = None
    if not system_only:
        mic_idx, mic_name = pick_device(
            "Pick your MIC device (the headset mic):", devices, want_input=True
        )
    sys_idx, sys_name = -1, NATIVE_SYSTEM_NAME
    cfg = {
        "mic_name": mic_name,
        "system_name": sys_name,
        "mic_index": mic_idx,
        "system_index": sys_idx,
    }
    saved = {k: v for k, v in cfg.items() if not k.endswith("_index") and v is not None}
    CONFIG_PATH.write_text(json.dumps(saved, indent=2))
    print(f"saved {CONFIG_PATH.name}")
    return cfg


def _resample_to_whisper(channel: np.ndarray, sr: int = SAMPLE_RATE) -> np.ndarray:
    """Resample a float32 mono channel from sr to WHISPER_RATE (16 kHz).
    Polyphase (48k -> 16k is exactly 3:1): anti-aliased and float32 — the old
    float64 linspace+interp peaked at ~5x the input (~7 GB for a 2 h channel)."""
    if sr == WHISPER_RATE or len(channel) == 0:
        return channel.astype(np.float32, copy=False)
    from math import gcd
    from scipy.signal import resample_poly
    g = gcd(int(sr), WHISPER_RATE)
    return resample_poly(channel.astype(np.float32, copy=False),
                         WHISPER_RATE // g, int(sr) // g).astype(np.float32, copy=False)


def _fmt_stamp(start_time: datetime, offset_s: float) -> str:
    """'HH:MM:SS / MM:SS' (wall clock / elapsed; hours added past 1 h)."""
    wall = (start_time + timedelta(seconds=offset_s)).strftime("%H:%M:%S")
    secs = int(offset_s)
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    elapsed = f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
    return f"{wall} / {elapsed}"


_NOTE_LINE = re.compile(r"^\[\d\d:\d\d:\d\d / ((?:\d+:)?\d\d:\d\d)\] NOTE: (.*)$")


def _sidecar(wav_path: Path, suffix: str) -> Path:
    """<stem><suffix> next to the WAV. with_name, not with_suffix: a renamed
    "Standup.v1.wav" must not share "Standup.notes.txt" with "Standup.v2.wav".
    Same rule as echowrite_library / echowrite_voices — keep in sync."""
    return wav_path.with_name(wav_path.stem + suffix)


def write_text_atomic(path: Path, text: str) -> None:
    """UTF-8 regardless of locale, via a temp file + rename, so a crash or a
    full disk can't leave a half-written transcript."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def notes_path_for(wav_path: Path) -> Path:
    return _sidecar(wav_path, ".notes.txt")


def read_notes(path: Path) -> list[tuple[float, str]]:
    """(elapsed_s, text) for each note in a .notes.txt sidecar."""
    if not path.exists():
        return []
    out = []
    for ln in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = _NOTE_LINE.match(ln)
        if m and m.group(2).strip():
            secs = 0
            for part in m.group(1).split(":"):
                secs = secs * 60 + int(part)
            out.append((float(secs), m.group(2).strip()))
    return out


class _NoteTaker:
    """Typed notes ('n <text>' on stdin) stamped with *recorded* time — the
    WAV timeline, which excludes paused intervals — and written to the
    .notes.txt sidecar immediately, so a crash mid-call loses nothing.
    'e <n> <text>' rewrites note n (1-based, in the order added); 'e <n>'
    with no text deletes it. transcribe() merges the sidecar into the
    transcript as NOTE: lines."""

    def __init__(self, path: Path, start_time: datetime):
        self.path = path
        self.start_time = start_time
        self.q: queue.Queue = queue.Queue()
        self._notes: list[list] = []   # [stamp, text], file order

    def _write(self) -> None:
        self.path.parent.mkdir(exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text("".join(f"[{st}] NOTE: {tx}\n" for st, tx in self._notes),
                       encoding="utf-8")
        os.replace(tmp, self.path)

    def drain(self, elapsed_s: float) -> None:
        # Adds and edits share one queue so they apply in the order sent.
        while True:
            try:
                op = self.q.get_nowait()
            except queue.Empty:
                return
            if op[0] == "add":
                stamp = _fmt_stamp(self.start_time, elapsed_s)
                self._notes.append([stamp, op[1]])
                self._write()
                print(f"  noted at {stamp.split(' / ')[1]}: {op[1]}", flush=True)
            elif op[0] == "edit" and 1 <= op[1] <= len(self._notes):
                if op[2]:
                    self._notes[op[1] - 1][1] = op[2]
                    print(f"  note {op[1]} edited: {op[2]}", flush=True)
                else:
                    del self._notes[op[1] - 1]
                    print(f"  note {op[1]} deleted", flush=True)
                self._write()


def _make_stdin_reader(stop: threading.Event, paused: threading.Event,
                       notes: _NoteTaker | None = None,
                       voices: "_LiveVoices | None" = None):
    """Single command channel for the recording loop. Empty line = stop,
    'p' = toggle pause, 'n <text>' = add a note, 'e <n> [<text>]' = edit / delete note n,
    'v <id> <name>' = name the voice of live line <id>. The menu-bar app writes the
    same bytes to the subprocess's stdin; both consumers share this protocol
    so they don't diverge. Returns a function to be run in a daemon thread."""
    def reader():
        try:
            _read_commands()
        except Exception as e:  # noqa: BLE001
            print(f"  command reader failed ({e}) — stopping and saving", flush=True)
        # stdin hit EOF without an explicit stop command — the parent
        # (menu-bar app) crashed or closed the pipe, or the user hit Ctrl-D
        # in a terminal — or the reader failed. Stop and save rather than
        # record forever with no way left to send commands.
        stop.set()

    def _read_commands() -> None:
        for line in sys.stdin:
            raw = line.strip()
            cmd = raw.lower()
            if cmd == "":
                stop.set()
                return
            if cmd.startswith("n ") and notes is not None:
                text = raw[2:].strip()
                if text:
                    notes.q.put(("add", text))   # stamped by the recording loop
                continue
            if cmd.startswith("e ") and notes is not None:
                num, _, text = raw[2:].strip().partition(" ")
                if num.isdecimal() and num.isascii():   # "²".isdigit() is True; int() isn't
                    notes.q.put(("edit", int(num), text.strip()))
                continue
            if cmd.startswith("v ") and voices is not None:
                num, _, name = raw[2:].strip().partition(" ")
                name = re.sub(r"[():\[\]#]", "", " ".join(name.split()))[:40].strip()
                if num.isdecimal() and num.isascii() and name:
                    voices.q.put((int(num), name))   # applied by the recording loop
                continue
            if cmd == "p":
                if paused.is_set():
                    paused.clear()
                    print("  resumed", flush=True)
                else:
                    paused.set()
                    print("  paused (p+Enter to resume, Enter to stop)",
                          flush=True)
    return reader


def record_stereo(
    mic_index: int,
    system_index: int,
    live_model=None,
    live_engine: str = "whisper",
    auto_stop_s: float = 0.0,
    emit_levels: bool = False,
    live_interim: bool = False,
    notes: "_NoteTaker | None" = None,
    live_voices: "_LiveVoices | None" = None,
    echo: str = "auto",
) -> np.ndarray:
    """Record from two input devices in parallel into a stereo float32 array.
    If live_model is provided, also stream rough live transcripts to stdout
    (preview only — not persisted): per utterance for Parakeet (with interim
    drafts if live_interim), every LIVE_INTERVAL_S seconds for Whisper.
    auto_stop_s > 0 stops after that long with both channels silent and trims
    the silent tail."""
    mic_q: queue.Queue = queue.Queue()
    sys_q: queue.Queue = queue.Queue()
    stop = threading.Event()
    paused = threading.Event()

    def mk_cb(q):
        def cb(indata, frames, time, status):
            if status:
                print(status, file=sys.stderr)
            # collapse to mono if device is multi-channel
            if indata.shape[1] > 1:
                q.put(indata.mean(axis=1, keepdims=True).copy())
            else:
                q.put(indata.copy())
        return cb

    mic_stream = sd.InputStream(
        device=mic_index, samplerate=SAMPLE_RATE, channels=1,
        dtype="float32", callback=mk_cb(mic_q),
    )

    def open_sys_stream():
        # Opened only after the mic delivers audio (see _wait_for_mic): opening
        # the system stream while a Bluetooth headset is still in its music
        # profile left the headset mic stuck on silence for the whole call
        # (measured: never vs 1.6 s). Don't move this back above the mic start.
        return open_system_input(system_index, mk_cb(sys_q))

    mic_chunks: list[np.ndarray] = []
    sys_chunks: list[np.ndarray] = []
    # No chunks_lock needed: only the main thread reads/writes these.
    # The sounddevice callbacks push into the queues; we drain them here.

    # Live-preview state lives at function scope so live_tick() is a closure
    # over it. We run live transcription on the main thread (not a daemon
    # thread) because MLX's GPU stream is thread-local — calling Parakeet
    # from a worker thread fails with "There is no Stream(gpu, 0) in current
    # thread." 85ms of inference between queue drains doesn't drop audio
    # because the sounddevice callbacks queue independently.
    #
    # Track per-chunk progress (not per-sample) so each tick only concatenates
    # the new chunks since the previous tick. Concatenating the full buffer
    # every tick was O(n²) in audio length — a 2h meeting did ~3600 ticks each
    # rebuilding ~2GB of stereo float32.
    mic_chunks_done = 0
    sys_chunks_done = 0
    last_live_at = 0.0
    utterances = None
    if live_model is not None and live_engine == "parakeet":
        tx = _parakeet_live_transcriber(live_model)
        utterances = (_LiveUtterances("ME", tx, live_interim),
                      _LiveUtterances("OTHERS", tx, live_interim, voices=live_voices))
    live_interval = LIVE_TICK_S if utterances else LIVE_INTERVAL_S
    live_echo: "_LiveEcho | None | bool" = None if echo != "off" else False

    def live_tick():
        nonlocal mic_chunks_done, sys_chunks_done, live_echo
        mic_pending = mic_chunks[mic_chunks_done:]
        sys_pending = sys_chunks[sys_chunks_done:]
        mic_chunks_done = len(mic_chunks)
        sys_chunks_done = len(sys_chunks)
        if live_echo is not False:
            try:
                if live_echo is None:          # first tick: load it here, not before "recording"
                    live_echo = _LiveEcho(echo)
                mic_pending = live_echo.feed(mic_pending, sys_pending)
            except Exception as e:  # noqa: BLE001 — preview only: fall back to the raw mic
                live_echo = False
                _warn_once(f"live echo cancellation off: {e!r}")
        if utterances:
            utterances[0].feed(mic_pending)
            utterances[1].feed(sys_pending)
            for u in utterances:
                u.maybe_interim()
            return
        mic_new = (np.concatenate(mic_pending, axis=0)[:, 0]
                   if mic_pending else np.zeros(0, np.float32))
        sys_new = (np.concatenate(sys_pending, axis=0)[:, 0]
                   if sys_pending else np.zeros(0, np.float32))
        batch: list[tuple[float, str, str]] = []
        for chan_label, new in (("ME", mic_new), ("OTHERS", sys_new)):
            if len(new) < SAMPLE_RATE:  # <1s, skip
                continue
            try:
                # Whisper live preview (Parakeet returned above via utterances).
                # vad_filter=True is fine here even though the post-hoc
                # path explicitly avoids it. The mega-segment timestamp
                # bug only matters when merging ME + OTHERS by start time;
                # live preview prints lines per-channel without merging.
                segs, _ = live_model.transcribe(
                    _resample_to_whisper(new),
                    beam_size=1,
                    language="en",
                    condition_on_previous_text=False,
                    vad_filter=True,
                    vad_parameters={"min_silence_duration_ms": 500},
                )
                for s in segs:
                    text = s.text.strip()
                    if text:
                        batch.append((s.start, chan_label, text))
            except Exception as e:  # noqa: BLE001
                print(f"  (live {chan_label} skipped: {e})", file=sys.stderr)
        for _, chan_label, text in sorted(batch, key=lambda x: x[0]):
            print(f"  ~ {chan_label}: {text}", flush=True)

    meter = _CaptureMeter(("ME", "OTHERS"))
    auto_stopped = False

    def keep_mic(item):
        mic_chunks.append(item)
        meter.add("ME", item)

    def keep_sys(item):
        # The mic is the clock. The system-audio tap sends nothing while the
        # Mac is silent in some states (right after a Bluetooth headset
        # switches profiles it can stay quiet until something plays), so when
        # OTHERS falls behind ME, the gap was silence: fill it, keeping every
        # OTHERS line stamped at the right time. Pauses drop both channels, so
        # they don't count; small queue jitter (< SYS_GAP_PAD_S) is ignored.
        behind = meter.samples["ME"] - meter.samples["OTHERS"] - len(item)
        if behind > SYS_GAP_PAD_S * SAMPLE_RATE:
            gap = np.zeros((behind, 1), np.float32)
            sys_chunks.append(gap)
            meter.add("OTHERS", gap)
        sys_chunks.append(item)
        meter.add("OTHERS", item)

    try:
        with contextlib.ExitStack() as streams:
            streams.enter_context(mic_stream)
            threading.Thread(
                target=_make_stdin_reader(stop, paused, notes,
                                          live_voices if utterances else None),
                daemon=True,
            ).start()
            controls = "Enter=stop, p+Enter=pause/resume, n <text>+Enter=note"
            _wait_for_mic(mic_q, sys_q, stop, keep_mic)
            _drain(mic_q)                 # recording starts now; keep_sys aligns OTHERS to the mic
            streams.enter_context(open_sys_stream())
            if live_model is not None:
                label = "parakeet" if live_engine == "parakeet" else f"whisper {LIVE_MODEL}"
                print(f"  recording with live preview ({label})... {controls}")
                last_live_at = time.time()
            else:
                print(f"  recording... {controls}")
            if auto_stop_s > 0:
                print(f"  auto-stop after {auto_stop_s / 60:g} min of silence")
            while not stop.is_set():
                # Always drain the queues so they don't grow unboundedly while
                # paused, but discard the chunks instead of appending them. The
                # WAV ends up with paused intervals omitted entirely (not muted).
                try:
                    item = mic_q.get(timeout=0.1)
                    if not paused.is_set():
                        keep_mic(item)
                except queue.Empty:
                    pass
                try:
                    while True:
                        item = sys_q.get_nowait()
                        if not paused.is_set():
                            keep_sys(item)
                except queue.Empty:
                    pass
                if paused.is_set():
                    meter.hold()
                try:
                    if notes is not None:
                        notes.drain(min(meter.samples.values()) / SAMPLE_RATE)
                    if live_voices is not None and utterances:
                        live_voices.drain()
                except Exception as e:  # noqa: BLE001 — notes/voices must never end the recording
                    _warn_once(f"notes/voices skipped: {e}")
                if emit_levels:
                    meter.maybe_emit_levels()
                if auto_stop_s > 0 and meter.silent_for() >= auto_stop_s:
                    print(f"  auto-stopped: no audio for {auto_stop_s / 60:g} min",
                          flush=True)
                    auto_stopped = True
                    break
                if (live_model is not None and not paused.is_set()
                        and time.time() - last_live_at >= live_interval):
                    try:
                        live_tick()
                    except Exception as e:  # noqa: BLE001 — preview only
                        _warn_once(f"live preview skipped: {e}")
                    last_live_at = time.time()
            # drain remaining (respecting pause: anything queued during a paused
            # window stays out of the recording)
            while not mic_q.empty():
                item = mic_q.get_nowait()
                if not paused.is_set():
                    keep_mic(item)
            while not sys_q.empty():
                item = sys_q.get_nowait()
                if not paused.is_set():
                    keep_sys(item)

    except KeyboardInterrupt:
        print("\n  interrupted — saving what was recorded", flush=True)
    except Exception as e:  # noqa: BLE001 — e.g. a device unplugged mid-call
        print(f"  recording stopped by an error ({e!r}) — saving what was recorded", flush=True)
    try:
        if notes is not None:
            notes.drain(min(meter.samples.values()) / SAMPLE_RATE)
    except Exception:  # noqa: BLE001
        pass

    if not mic_chunks and not sys_chunks:
        return np.zeros((0, 2), dtype=np.float32)

    mic = np.concatenate(mic_chunks, axis=0) if mic_chunks else np.zeros((0, 1), np.float32)
    mic_chunks.clear()                       # don't hold the audio twice
    sysa = np.concatenate(sys_chunks, axis=0) if sys_chunks else np.zeros((0, 1), np.float32)
    sys_chunks.clear()

    # Align lengths. A few ms of startup offset / drift: trim to the shorter.
    # A channel that stopped (headset unplugged, system audio gone) is padded with
    # silence instead — trimming would throw away the other side's audio.
    short, long_ = sorted((mic.shape[0], sysa.shape[0]))
    if long_ - short > ALIGN_PAD_THRESHOLD_S * SAMPLE_RATE:
        which = "mic" if mic.shape[0] < sysa.shape[0] else "system audio"
        print(f"  {which} had no audio for the last {(long_ - short) / SAMPLE_RATE:.0f}s "
              "(nothing playing, or a device stopped) — padded with silence", flush=True)
        n = long_
        mic = np.pad(mic, ((0, n - mic.shape[0]), (0, 0)))
        sysa = np.pad(sysa, ((0, n - sysa.shape[0]), (0, 0)))
    else:
        n = short
    if auto_stopped:
        n = min(n, meter.last_sound_sample + int(AUTO_STOP_TAIL_S * SAMPLE_RATE))
    if n == 0:
        return np.zeros((0, 2), dtype=np.float32)
    stereo = np.empty((n, 2), dtype=np.float32)
    stereo[:, 0] = mic[:n, 0]
    stereo[:, 1] = sysa[:n, 0]
    return stereo


SYS_GAP_PAD_S = 0.3   # OTHERS further behind ME than this = silence the tap didn't send: pad it

# Echo cancellation (2026-12-03): on speakers (no headset) the mic hears the
# other side, so every OTHERS line came back as a copy on ME. The OTHERS
# channel *is* the far-end reference, so WebRTC's AEC3 (livekit's
# AudioProcessingModule, Apache-2.0, local) removes it from ME. "auto" only
# cancels when the channels show speaker echo: measured envelope correlation
# 0.93 on a MacBook-speaker call vs <= 0.31 on 14 headset calls. The WAV keeps
# the raw mic; only the transcript (and the live preview) use the cleaned copy.
ECHO_MODES = ("auto", "on", "off")
ECHO_DETECT_SCORE = 0.6
ECHO_FRAME = SAMPLE_RATE // 100          # AEC3 works in 10 ms frames
ECHO_MAX_LAG_FRAMES = 30                 # speaker -> mic delay searched: 0-300 ms
ECHO_MIN_FRAMES = 500                    # need >= 5 s of the other side talking to judge
ECHO_LIVE_WINDOW_FRAMES = 3000           # live: judge over the last 30 s…
ECHO_LIVE_CHECK_S = 5.0                  # …every 5 s


def _echo_score_env(e_me: np.ndarray, e_oth: np.ndarray) -> float:
    """How much ME follows OTHERS (log-envelope correlation at the best lag
    0-300 ms, over frames where OTHERS is talking). ~0.9 = speaker echo."""
    n = min(len(e_me), len(e_oth))
    if n <= ECHO_MAX_LAG_FRAMES + ECHO_MIN_FRAMES:
        return 0.0
    a = np.log(e_me[:n] + 1e-5)
    b = np.log(e_oth[:n] + 1e-5)
    best = 0.0
    for k in range(ECHO_MAX_LAG_FRAMES + 1):
        x, y = a[k:], b[:n - k]
        m = y > np.log(0.005)
        if m.sum() < ECHO_MIN_FRAMES:
            return 0.0
        xs, ys = x[m], y[m]
        if xs.std() < 1e-6 or ys.std() < 1e-6:
            continue
        best = max(best, float(np.corrcoef(xs, ys)[0, 1]))
    return best


def _envelope(x: np.ndarray) -> np.ndarray:
    n = len(x) // ECHO_FRAME * ECHO_FRAME
    return np.sqrt(np.mean(x[:n].reshape(-1, ECHO_FRAME) ** 2, axis=1))


def echo_score(me: np.ndarray, others: np.ndarray) -> float:
    return _echo_score_env(_envelope(me), _envelope(others))


class _EchoCanceller:
    """Stateful AEC: feed aligned mic + reference (OTHERS) samples in any
    sizes; returns the cleaned mic for every complete 10 ms frame."""

    def __init__(self) -> None:
        from livekit import rtc          # lazy: ~1.4 s cold import
        self._rtc = rtc
        self._apm = rtc.AudioProcessingModule(echo_cancellation=True, noise_suppression=False,
                                              high_pass_filter=True, auto_gain_control=False)
        self._mic = np.zeros(0, np.float32)
        self._ref = np.zeros(0, np.float32)
        self.env_me: list[float] = []    # 10 ms RMS of what was processed (for live detection)
        self.env_oth: list[float] = []

    def process(self, mic: np.ndarray, ref: np.ndarray, flush: bool = False) -> np.ndarray:
        rtc, F = self._rtc, ECHO_FRAME
        self._mic = np.concatenate([self._mic, mic]) if len(self._mic) else mic
        self._ref = np.concatenate([self._ref, ref]) if len(self._ref) else ref
        if flush and len(self._ref) < len(self._mic):          # the rest of OTHERS was silence
            self._ref = np.concatenate([self._ref, np.zeros(len(self._mic) - len(self._ref), np.float32)])
        n = min(len(self._mic), len(self._ref)) // F * F
        if n == 0:
            return np.zeros(0, np.float32)
        m16 = (np.clip(self._mic[:n], -1, 1) * 32767).astype(np.int16)
        r16 = (np.clip(self._ref[:n], -1, 1) * 32767).astype(np.int16)
        out = np.empty(n, np.int16)
        report = n > 60 * SAMPLE_RATE
        for i in range(0, n, F):
            if report and i % (F * 500) == 0:
                _Progress.update(i / n)
            self._apm.process_reverse_stream(rtc.AudioFrame(r16[i:i + F].tobytes(), SAMPLE_RATE, 1, F))
            f = rtc.AudioFrame(m16[i:i + F].tobytes(), SAMPLE_RATE, 1, F)
            self._apm.process_stream(f)
            out[i:i + F] = np.frombuffer(f.data, np.int16)
        self.env_me.extend(_envelope(self._mic[:n]).tolist())
        self.env_oth.extend(_envelope(self._ref[:n]).tolist())
        self._mic, self._ref = self._mic[n:], self._ref[n:]
        return out.astype(np.float32) / 32767


def echo_cancel_channel(me: np.ndarray, others: np.ndarray, mode: str = "auto") -> np.ndarray:
    """The ME channel with the speaker echo of OTHERS removed (mode on, or
    auto when echo is detected); otherwise ME unchanged. Never raises."""
    if mode == "off" or len(me) < SAMPLE_RATE:
        return me
    try:
        score = echo_score(me, others)
        if mode == "auto" and score < ECHO_DETECT_SCORE:
            return me
        t0 = time.time()
        print(f"  removing speaker echo from ME (echo score {score:.2f})...", flush=True)
        _Progress.set("Removing speaker echo", 0.0, (0.0, 0.1))
        ec = _EchoCanceller()
        n = min(len(me), len(others))
        out = ec.process(np.ascontiguousarray(me[:n], np.float32),
                         np.ascontiguousarray(others[:n], np.float32))
        cleaned = np.zeros(len(me), np.float32)
        cleaned[:len(out)] = out
        print(f"  echo removed in {time.time() - t0:.0f} s", flush=True)
        return cleaned
    except Exception as e:  # noqa: BLE001 — never lose the transcript to it
        print(f"  echo cancellation skipped: {e!r}", flush=True)
        return me


class _LiveEcho:
    """Live preview: runs the canceller on the incoming audio and, once echo
    is detected (auto) or always (on), hands the live ME transcriber the
    cleaned mic instead of the raw one."""

    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.ec = _EchoCanceller()
        self.on = mode == "on"
        self._checked = time.time()
        self._ref_skip = 0          # OTHERS samples already stood in for by silence
        self._raw_out = 0           # mic samples handed out raw (before echo was detected)
        self._clean_pos = 0         # mic samples the canceller has produced

    def feed(self, mic_pending: list, sys_pending: list) -> list:
        mic = (np.concatenate(mic_pending, axis=0)[:, 0] if mic_pending else np.zeros(0, np.float32))
        ref = (np.concatenate(sys_pending, axis=0)[:, 0] if sys_pending else np.zeros(0, np.float32))
        if self._ref_skip:
            k = min(self._ref_skip, len(ref))
            ref, self._ref_skip = ref[k:], self._ref_skip - k
        ec = self.ec
        ahead = len(ec._mic) + len(mic) - len(ec._ref) - len(ref)
        if ahead > SAMPLE_RATE:     # the tap sends nothing in silence: don't stall ME
            ref = np.concatenate([ref, np.zeros(ahead, np.float32)])
            self._ref_skip += ahead  # keep_sys will pad this same gap later; drop it then
        out = ec.process(mic, ref)
        start, self._clean_pos = self._clean_pos, self._clean_pos + len(out)
        del ec.env_me[:-ECHO_LIVE_WINDOW_FRAMES], ec.env_oth[:-ECHO_LIVE_WINDOW_FRAMES]
        if not self.on and time.time() - self._checked >= ECHO_LIVE_CHECK_S:
            self._checked = time.time()
            score = _echo_score_env(np.array(ec.env_me), np.array(ec.env_oth))
            if score >= ECHO_DETECT_SCORE:
                self.on = True
                print(f"  speaker echo on the mic (score {score:.2f}) — removing it from ME", flush=True)
        if not self.on:
            self._raw_out += len(mic)
            return mic_pending
        if self._raw_out > start:   # just switched: those samples already went out raw
            out = out[self._raw_out - start:]
            self._raw_out = 0
        return [out[:, None]] if len(out) else []
MIC_WARMUP_S = 10.0   # measured: a Bluetooth headset (BW-FYE7) took ~6.5 s to switch profiles


def _wait_for_mic(mic_q, sys_q, stop, keep_mic) -> float:
    """Bluetooth headsets switch from their music profile to their headset
    (call) profile when the mic opens; for ~1-3 s the mic delivers exact
    digital zeros. Wait (up to MIC_WARMUP_S) for real input — any real mic has
    a noise floor above 0. Nothing from the wait is kept; record_stereo then
    opens system audio and starts recording (keep_sys keeps OTHERS aligned)."""
    t0 = time.time()
    told = False
    while time.time() - t0 < MIC_WARMUP_S and not stop.is_set():
        try:
            item = mic_q.get(timeout=0.1)
        except queue.Empty:
            item = None
        if item is not None and np.any(item):
            return time.monotonic()
        if not told and time.time() - t0 > 0.6:
            print("  waiting for the microphone (Bluetooth headsets take a few seconds)...", flush=True)   # app: _WAITING_LINE
            told = True
    _drain(sys_q)
    return time.monotonic()


def _drain(q) -> None:
    try:
        while True:
            q.get_nowait()
    except queue.Empty:
        pass


def record_system_only(
    system_index: int,
    live_model=None,
    live_engine: str = "whisper",
    auto_stop_s: float = 0.0,
    emit_levels: bool = False,
    live_interim: bool = False,
    notes: "_NoteTaker | None" = None,
) -> np.ndarray:
    """Record only system audio into a mono float32 array.
    Use when you're not speaking — e.g. capturing a podcast, lecture, or
    webinar. Output is single-channel so
    transcribe()'s mono fallback runs (no ME/OTHERS labeling)."""
    sys_q: queue.Queue = queue.Queue()
    stop = threading.Event()
    paused = threading.Event()

    def cb(indata, frames, time_info, status):
        if status:
            print(status, file=sys.stderr)
        if indata.shape[1] > 1:
            sys_q.put(indata.mean(axis=1, keepdims=True).copy())
        else:
            sys_q.put(indata.copy())

    sys_stream = open_system_input(system_index, cb)

    sys_chunks: list[np.ndarray] = []
    # See record_stereo for rationale: track chunks-done, not samples-done,
    # so each tick concatenates only new chunks instead of the full buffer.
    sys_chunks_done = 0
    last_live_at = 0.0
    utterance = None
    if live_model is not None and live_engine == "parakeet":
        utterance = _LiveUtterances(None, _parakeet_live_transcriber(live_model),
                                    live_interim)
    live_interval = LIVE_TICK_S if utterance else LIVE_INTERVAL_S

    def live_tick():
        nonlocal sys_chunks_done
        pending = sys_chunks[sys_chunks_done:]
        sys_chunks_done = len(sys_chunks)
        if utterance:
            utterance.feed(pending)
            utterance.maybe_interim()
            return
        new = (np.concatenate(pending, axis=0)[:, 0]
               if pending else np.zeros(0, np.float32))
        if len(new) < SAMPLE_RATE:
            return
        try:
            # vad_filter=True is OK in the live preview path — see the
            # equivalent comment in record_stereo.live_tick.
            segs, _ = live_model.transcribe(
                _resample_to_whisper(new),
                beam_size=1,
                language="en",
                condition_on_previous_text=False,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 500},
            )
            for s in segs:
                text = s.text.strip()
                if text:
                    print(f"  ~ {text}", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"  (live skipped: {e})", file=sys.stderr)

    meter = _CaptureMeter(("OTHERS",))
    auto_stopped = False

    def keep(item):
        sys_chunks.append(item)
        meter.add("OTHERS", item)

    try:
        with sys_stream:
            threading.Thread(
                target=_make_stdin_reader(stop, paused, notes), daemon=True
            ).start()
            controls = "Enter=stop, p+Enter=pause/resume, n <text>+Enter=note"
            if live_model is not None:
                label = "parakeet" if live_engine == "parakeet" else f"whisper {LIVE_MODEL}"
                print(f"  recording (system audio only) with live preview ({label})... {controls}")
                last_live_at = time.time()
            else:
                print(f"  recording (system audio only)... {controls}")
            if auto_stop_s > 0:
                print(f"  auto-stop after {auto_stop_s / 60:g} min of silence")
            while not stop.is_set():
                # See record_stereo: drop chunks while paused so the WAV omits
                # paused intervals entirely instead of muting them.
                try:
                    item = sys_q.get(timeout=0.1)
                    if not paused.is_set():
                        keep(item)
                except queue.Empty:
                    pass
                try:
                    while True:
                        item = sys_q.get_nowait()
                        if not paused.is_set():
                            keep(item)
                except queue.Empty:
                    pass
                if paused.is_set():
                    meter.hold()
                try:
                    if notes is not None:
                        notes.drain(meter.samples["OTHERS"] / SAMPLE_RATE)
                except Exception as e:  # noqa: BLE001
                    _warn_once(f"notes skipped: {e}")
                if emit_levels:
                    meter.maybe_emit_levels()
                if auto_stop_s > 0 and meter.silent_for() >= auto_stop_s:
                    print(f"  auto-stopped: no audio for {auto_stop_s / 60:g} min",
                          flush=True)
                    auto_stopped = True
                    break
                if (live_model is not None and not paused.is_set()
                        and time.time() - last_live_at >= live_interval):
                    try:
                        live_tick()
                    except Exception as e:  # noqa: BLE001
                        _warn_once(f"live preview skipped: {e}")
                    last_live_at = time.time()
            while not sys_q.empty():
                item = sys_q.get_nowait()
                if not paused.is_set():
                    keep(item)

    except KeyboardInterrupt:
        print("\n  interrupted — saving what was recorded", flush=True)
    except Exception as e:  # noqa: BLE001 — e.g. a device unplugged mid-call
        print(f"  recording stopped by an error ({e!r}) — saving what was recorded", flush=True)
    try:
        if notes is not None:
            notes.drain(meter.samples["OTHERS"] / SAMPLE_RATE)
    except Exception:  # noqa: BLE001
        pass

    if not sys_chunks:
        return np.zeros((0, 1), dtype=np.float32)
    audio = np.concatenate(sys_chunks, axis=0)
    if auto_stopped:
        audio = audio[:meter.last_sound_sample + int(AUTO_STOP_TAIL_S * SAMPLE_RATE)]
    return audio


def _infer_start_time(wav_path: Path) -> datetime:
    """Infer recording start: prefer meeting_YYYYMMDD_HHMMSS.wav filename,
    else fall back to mtime - duration."""
    stem = wav_path.stem
    if stem.startswith("meeting_"):
        try:
            return datetime.strptime(stem[len("meeting_"):], "%Y%m%d_%H%M%S")
        except ValueError:
            pass
    info = sf.info(str(wav_path))
    return datetime.fromtimestamp(wav_path.stat().st_mtime) - timedelta(seconds=info.duration)


def _whisper_chan_segments(channel: np.ndarray, sr: int, label: str, model: WhisperModel):
    """Per-window VAD + faster-whisper. Yields (start, end, label, text)
    with timestamps offset back to the original timeline. Per-window VAD
    avoids faster-whisper's vad_filter=True returning a single mega-segment
    whose `start` timestamp doesn't reflect when the text was spoken."""
    audio16 = _resample_to_whisper(channel, sr)
    windows = get_speech_timestamps(
        audio16, vad_options=VadOptions(min_silence_duration_ms=500)
    )
    for i, w in enumerate(windows):
        _Progress.update(i / max(1, len(windows)))
        offset = w["start"] / WHISPER_RATE
        clip = audio16[w["start"]:w["end"]]
        if len(clip) < int(WHISPER_RATE * 0.2):  # skip <200ms blips
            continue
        segs, _ = model.transcribe(
            clip,
            beam_size=1,
            language="en",
            condition_on_previous_text=False,
            vad_filter=False,
        )
        for s in segs:
            text = s.text.strip()
            if text:
                yield offset + s.start, offset + s.end, label, text


def _parakeet_chan_segments(channel: np.ndarray, sr: int, label: str, model):
    """Parakeet-MLX path. The model produces well-aligned sentence-level
    timestamps over the whole channel in one pass — no per-window VAD needed.
    For long channels (>PARAKEET_CHUNK_THRESHOLD_S), route through the library's
    chunked transcribe() to avoid Metal buffer OOM on a single full-length mel.
    Without MLX (model is an _OnnxParakeet): see that class."""
    if getattr(model, "onnx", False):
        yield from model.segments(_resample_to_whisper(channel, sr), label)
        return
    mx, _, get_logmel, _, _ = _import_parakeet()
    audio16 = _resample_to_whisper(channel, sr)
    duration_s = len(audio16) / WHISPER_RATE
    decoding_config = _parakeet_decoding_config()

    if duration_s > PARAKEET_CHUNK_THRESHOLD_S:
        # transcribe() takes a path; write a temp 16k mono wav.
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            tmp_path = Path(tf.name)
        try:
            sf.write(str(tmp_path), audio16, WHISPER_RATE, subtype="FLOAT")
            res = model.transcribe(
                tmp_path,
                chunk_duration=PARAKEET_CHUNK_DURATION_S,
                overlap_duration=PARAKEET_OVERLAP_DURATION_S,
                decoding_config=decoding_config,
                chunk_callback=lambda cur, total: _Progress.update(cur / max(1, total)),
            )
        finally:
            tmp_path.unlink(missing_ok=True)
    else:
        x = mx.array(audio16)  # float32
        mel = get_logmel(x, model.preprocessor_config)
        res = model.generate(mel, decoding_config=decoding_config)[0]

    for s in res.sentences:
        text = s.text.strip()
        if text:
            yield float(s.start), float(s.end), label, text


def speakers_path_for(wav_path: Path) -> Path:
    return _sidecar(wav_path, SPEAKERS_SUFFIX)


def _load_voiceprints() -> dict[str, np.ndarray]:
    try:
        voices = json.loads(VOICES_PATH.read_text()).get("voices", {})
    except (OSError, ValueError):
        return {}
    out = {}
    for name, v in voices.items():
        e = np.asarray(v.get("embedding") or [], dtype=np.float32)
        if e.size and np.linalg.norm(e) > 0:
            out[name] = e / np.linalg.norm(e)
    return out


def _save_voiceprint(name: str, emb: np.ndarray, seconds: float,
                     source: str) -> None:
    """Save `source`'s (a recording stem's) voice for `name`. A voiceprint
    keeps one entry per recording and is their speech-weighted mean, so
    re-transcribing a meeting replaces its contribution instead of counting
    it twice. Same format as echowrite_voices.Voices.add — keep in sync."""
    try:
        data = json.loads(VOICES_PATH.read_text())
    except OSError:
        data = {}
    except ValueError:
        # Damaged file: saving now would replace every voiceprint with one.
        print(f"  {VOICES_PATH.name} is damaged — voiceprint for {name} not saved "
              "(fix or remove the file)", flush=True)
        return
    if not isinstance(data, dict):
        return
    voices = data.setdefault("voices", {})
    cur = voices.get(name) or {}
    sources = dict(cur.get("sources") or {})
    if cur and not sources and cur.get("embedding"):   # saved before sources
        sources["legacy"] = {"embedding": cur["embedding"],
                             "seconds": cur.get("seconds", 0)}
    sources[source] = {"embedding": [round(float(x), 5) for x in emb / np.linalg.norm(emb)],
                       "seconds": round(float(seconds), 1)}
    mean = sum(np.asarray(v["embedding"], dtype=np.float32) * max(float(v["seconds"]), 1.0)
               for v in sources.values())
    voices[name] = {
        "embedding": [round(float(x), 5) for x in mean / np.linalg.norm(mean)],
        "seconds": round(sum(float(v["seconds"]) for v in sources.values()), 1),
        "meetings": len(sources),
        "updated": datetime.now().isoformat(timespec="seconds"),
        "sources": sources,
    }
    data["model"] = VOICE_MODEL_PATH.stem
    fd, tmp = tempfile.mkstemp(dir=VOICES_PATH.parent, prefix=VOICES_PATH.name + ".",
                               suffix=".tmp")   # unique: the app may write it too
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, VOICES_PATH)


def live_names_path_for(wav_path: Path) -> Path:
    return _sidecar(wav_path, LIVE_NAMES_SUFFIX)


def read_live_names(path: Path) -> list[tuple[float, float, str]]:
    try:
        return [(float(n["start"]), float(n["end"]), str(n["name"]))
                for n in json.loads(path.read_text()).get("named", [])]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _assign_voices(E: np.ndarray, dur: np.ndarray, saved: dict[str, np.ndarray],
                   fixed: dict[int, str]) -> tuple[list, dict]:
    """Who said each embedded line. E: unit embeddings, dur: their seconds,
    saved: voiceprints, fixed: {row: name} for lines the user named live.

    Known people first: every line is scored against the saved voiceprints
    and the in-meeting centroids of the user's live-named lines; then each
    person's centroid *in this meeting* is recomputed from their lines and
    lines are re-assigned (same mic, same call — much sharper than a
    voiceprint from another meeting). Only what's left is clustered into new
    voices. Lines the user named are never moved, so two people they named
    apart can't be merged. Returns (label per row or None, {label: info})."""
    from scipy.cluster.hierarchy import fcluster, linkage
    n = len(E)

    def centroid(rows):
        c = (E[rows] * dur[rows][:, None]).sum(0)
        return c / np.linalg.norm(c)

    def pick(scores: dict[str, np.ndarray], thr: float, margin: float):
        names = list(scores)
        if not names:
            return [None] * n
        S = np.stack([scores[k] for k in names], 1)
        order = np.argsort(S, 1)[:, ::-1]
        best = S[np.arange(n), order[:, 0]]
        second = S[np.arange(n), order[:, 1]] if len(names) > 1 else np.full(n, -1.0)
        return [names[order[i, 0]] if best[i] >= thr and best[i] - second[i] >= margin
                else None for i in range(n)]

    fixed_by = {}
    for r, who in fixed.items():
        fixed_by.setdefault(who, []).append(r)
    anchors = {who: centroid(np.array(rows)) for who, rows in fixed_by.items()}
    scores = {}
    for who in set(saved) | set(anchors):
        cands = [E @ v for v in (saved.get(who), anchors.get(who)) if v is not None]
        scores[who] = np.max(np.stack(cands), 0)
    label = pick(scores, VOICE_LINE_MATCH_SIM, VOICE_LINE_MARGIN)
    for r, who in fixed.items():
        label[r] = who

    for _ in range(3):   # refine with this meeting's own centroids
        rows_of: dict[str, list] = {}
        for r, who in enumerate(label):
            if who:
                rows_of.setdefault(who, []).append(r)
        present = {who: centroid(np.array(rows)) for who, rows in rows_of.items()
                   if who in fixed_by or dur[rows].sum() >= VOICE_MIN_SPEAKER_S}
        new = pick({w: E @ c for w, c in present.items()},
                   VOICE_LINE_REFINE_SIM, VOICE_LINE_MARGIN)
        for r, who in fixed.items():
            new[r] = who
        if new == label:
            break
        label = new

    # New voices: cluster the longer lines nobody claimed — tightly, so two
    # similar people start apart — then merge clusters (and clusters and
    # known people) whose *centroids* are the same voice. Centroids separate
    # far better than single lines: the same person's halves of a meeting
    # score 0.92-0.99, two teammates on one call ~0.5.
    groups: dict[str, list] = {}
    for r, who in enumerate(label):
        if who:
            groups.setdefault(who, []).append(r)
    rest = np.array([r for r in range(n) if label[r] is None and dur[r] >= VOICE_CLUSTER_LINE_S])
    if len(rest) >= 2:
        cl = fcluster(linkage(E[rest], "average", metric="cosine"),
                      VOICE_CLUSTER_DIST, "distance")
        for k in np.unique(cl):
            groups[f"\0new{k}"] = list(rest[cl == k])
    elif len(rest) == 1:
        groups["\0new0"] = list(rest)
    while True:
        keys = [k for k in groups if groups[k]]
        cents = {k: centroid(np.array(groups[k])) for k in keys}
        best = None
        for i, a_ in enumerate(keys):
            for b_ in keys[i + 1:]:
                if a_.startswith("\0") or b_.startswith("\0"):   # never merge two named people
                    sim = float(cents[a_] @ cents[b_])
                    if sim >= VOICE_SAME_VOICE_SIM and (best is None or sim > best[0]):
                        best = (sim, a_, b_)
        if best is None:
            break
        _, a_, b_ = best
        keep, drop = (b_, a_) if a_.startswith("\0") else (a_, b_)
        groups[keep] += groups.pop(drop)
    # Drop new voices with too little speech, then give every unfixed line
    # its nearest voice — clearly nearest only — and recompute, twice.
    pool = {k: centroid(np.array(v)) for k, v in groups.items()
            if v and (not k.startswith("\0") or dur[np.array(v)].sum() >= VOICE_MIN_NEW_SPEAKER_S)}
    for _ in range(2):
        if not pool:
            break
        names = list(pool)
        S = E @ np.stack([pool[k] for k in names]).T
        o = np.argsort(S, 1)[:, ::-1]
        b1 = S[np.arange(n), o[:, 0]]
        b2 = S[np.arange(n), o[:, 1]] if len(names) > 1 else np.full(n, -1.0)
        label = [names[o[r, 0]] if b1[r] >= VOICE_LINE_LEFTOVER_SIM and b1[r] - b2[r] >= VOICE_LINE_MARGIN
                 else None for r in range(n)]
        for r, who in fixed.items():
            label[r] = who
        pool = {}
        for who in {w for w in label if w}:
            rows = np.array([r for r in range(n) if label[r] == who])
            if not who.startswith("\0") or dur[rows].sum() >= VOICE_MIN_NEW_SPEAKER_S:
                pool[who] = centroid(rows)
    label = [w if w in pool else None for w in label]
    for r, who in fixed.items():
        label[r] = who

    info: dict[str, dict] = {}
    for r, who in enumerate(label):
        if who:
            info.setdefault(who, {"rows": []})["rows"].append(r)
    for who, v in info.items():
        rows = np.array(v["rows"])
        c = centroid(rows)
        v.update(rows=rows, emb=c, user=who in fixed_by,
                 spread=float(np.median(E[rows] @ c)))
        v["name"] = None if who.startswith("\0") else who
        v["score"] = round(float(c @ saved[who]), 3) if who in saved else None
    # A new voice can still be a saved person whose lines weren't claimed.
    for who, v in info.items():
        if v["name"] is None and saved:
            sims = sorted(((float(v["emb"] @ e), k) for k, e in saved.items()), reverse=True)
            if sims[0][0] >= VOICE_MATCH_SIM and (len(sims) == 1 or sims[0][0] - sims[1][0] >= VOICE_LINE_MARGIN) \
                    and sims[0][1] not in info:
                v["name"], v["score"] = sims[0][1], round(sims[0][0], 3)
    return label, info


def identify_voices(channel: np.ndarray, sr: int, segs: list, wav_path: Path,
                    live_names: list | None = None) -> list:
    """Label OTHERS lines by voice: "OTHERS(Name)" for a known person (saved
    voiceprint, or named live by the user), "OTHERS(Speaker N)" for a new
    one. Writes the recording's voices (centroid embedding, speech time, how
    consistent its lines are, a sample clip) to <stem>.speakers.json so the
    app can ask who a new voice is. Voices the user named live are saved as
    voiceprints. Returns segs relabelled; on any problem returns them as-is."""
    spk_path = speakers_path_for(wav_path)
    spk_path.unlink(missing_ok=True)     # stale from an earlier transcribe
    if not VOICE_MODEL_PATH.exists():
        print("  voice recognition skipped: voice model not downloaded "
              "(Settings → Voices)")
        return segs
    try:
        import sherpa_onnx
    except ImportError as e:
        print(f"  voice recognition skipped: {e}")
        return segs
    print("  recognizing voices...", flush=True)
    audio16 = _resample_to_whisper(channel, sr)
    ex = sherpa_onnx.SpeakerEmbeddingExtractor(
        sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(VOICE_MODEL_PATH), num_threads=4))

    idx, embs = [], []          # segs index -> unit embedding
    for i, (start, end, _lbl, _t) in enumerate(segs):
        if end - start < VOICE_MIN_LINE_S:
            continue
        s = ex.create_stream()
        s.accept_waveform(WHISPER_RATE,
                          audio16[int(start * WHISPER_RATE):int(end * WHISPER_RATE)])
        s.input_finished()
        e = np.asarray(ex.compute(s), dtype=np.float32)
        if np.linalg.norm(e) > 0:
            idx.append(i)
            embs.append(e / np.linalg.norm(e))
    if not embs:
        return segs
    E = np.stack(embs)
    dur = np.array([segs[i][1] - segs[i][0] for i in idx])

    # Lines the user named live ((start, end, name) in recorded time): each
    # such span names the embedded lines it covers most of.
    fixed: dict[int, str] = {}
    best_ov: dict[int, float] = {}
    for t0, t1, who in live_names or ():
        for r, i in enumerate(idx):
            s0, s1 = segs[i][0], segs[i][1]
            ov = max(0.0, min(t1, s1) - max(t0, s0))
            if ov >= 0.5 * min(s1 - s0, t1 - t0) and ov > best_ov.get(r, 0.0):
                fixed[r], best_ov[r] = who, ov

    label, info = _assign_voices(E, dur, _load_voiceprints(), fixed)
    voices = sorted(info.values(), key=lambda v: segs[idx[v["rows"][0]]][0])
    n_new = 0
    for v in voices:
        if v["name"] is None:
            n_new += 1
            v["label"] = f"Speaker {n_new}"
        else:
            v["label"] = v["name"]

    # Two entries can share a label (a new voice matched a saved person).
    by_label: dict[str, dict] = {}
    labels = {}
    for v in voices:
        for r in v["rows"]:
            labels[idx[r]] = v["label"]
        e = by_label.setdefault(v["label"], {
            "label": v["label"], "known": v["name"] is not None,
            "score": v["score"], "rows": [], "user": False})
        e["rows"].extend(v["rows"].tolist())
        e["user"] = e["user"] or v["user"]

    def centroid(rows):
        c = (E[rows] * dur[rows][:, None]).sum(0)
        return c / np.linalg.norm(c)

    out_speakers = []
    for e in by_label.values():
        rows = np.array(e.pop("rows"))
        c = centroid(rows)
        spread = float(np.median(E[rows] @ c))
        if e.pop("user"):     # named live by the user: remember the voice
            if spread >= VOICE_SAVE_MIN_SPREAD:
                _save_voiceprint(e["label"], c, float(dur[rows].sum()), wav_path.stem)
            else:
                print(f"  not saving {e['label']}'s voice: its lines don't sound "
                      f"like one person (consistency {spread:.2f})", flush=True)
        longest = idx[rows[dur[rows].argmax()]]
        s0, s1 = segs[longest][0], segs[longest][1]
        out_speakers.append({
            **e,
            "embedding": [round(float(x), 5) for x in c],
            "seconds": round(float(dur[rows].sum()), 1),
            "lines": int(len(rows)),
            "spread": round(spread, 3),
            "sample": [round(s0, 2), round(min(s1, s0 + VOICE_SAMPLE_MAX_S), 2)],
        })
    spk_path.write_text(json.dumps({"model": VOICE_MODEL_PATH.stem,
                                    "speakers": out_speakers}, indent=1))
    # Lines too short to embed ("Yeah.") or unlike every voice: with one voice
    # it's them; otherwise take the nearest labelled line's voice if close.
    labelled = sorted(labels)
    for i in range(len(segs)):
        if i in labels or not labelled:
            continue
        if len(by_label) == 1:
            labels[i] = next(iter(by_label))
            continue
        j = min(labelled, key=lambda k: abs(segs[k][0] - segs[i][0]))
        if abs(segs[j][0] - segs[i][0]) <= VOICE_INHERIT_S:
            labels[i] = labels[j]
    names = ", ".join(f"{s['label']} ({s['seconds']:.0f}s)" for s in out_speakers)
    print(f"  voices: {names}", flush=True)
    return [(s, e, f"{lbl}({labels[i]})" if i in labels else lbl, t)
            for i, (s, e, lbl, t) in enumerate(segs)]


def transcribe(
    wav_path: Path,
    model,
    start_time: datetime | None = None,
    engine: str = "whisper",
    voices: bool = True,
    live_names: list | None = None,
    echo: str = "auto",
) -> str:
    """Transcribe each channel separately, label as ME (mic/left)
    and OTHERS (system/right), then merge by start time. Lines are stamped
    with wall-clock time relative to start_time (inferred if not provided).
    Notes from the .notes.txt sidecar (if any) are merged in as NOTE: lines,
    so re-transcribing a recording keeps its notes."""
    if start_time is None:
        start_time = _infer_start_time(wav_path)
    audio, sr = sf.read(str(wav_path), dtype="float32", always_2d=True)

    def fmt(offset_s: float) -> str:
        return _fmt_stamp(start_time, offset_s)

    header = f"# {start_time.strftime('%Y-%m-%d %H:%M:%S')}\n"

    def load_notes():
        # Read *after* ASR so a note fixed in the app while a long meeting
        # was transcribing still lands in the transcript. Notes are stamped
        # to the whole second; +0.5 sorts a note after speech that began
        # earlier in that same second.
        return [(t + 0.5, t + 0.5, "NOTE", text)
                for t, text in read_notes(notes_path_for(wav_path))]

    if audio.shape[1] != 2:
        _Progress.set("Transcribing", 0.0)
        # mono fallback: transcribe whole thing as one speaker
        print("  transcribing (system audio)...")
        if engine == "parakeet":
            segs = list(_parakeet_chan_segments(audio[:, 0], sr, "", model))
        else:
            segs = list(_whisper_chan_segments(audio[:, 0], sr, "", model))
        merged = sorted(segs + load_notes(), key=lambda r: r[0])
        body = "\n".join(
            f"[{fmt(start)}] {label + ': ' if label else ''}{text}"
            for start, _e, label, text in merged if text
        )
        return header + body

    if engine == "parakeet":
        chan_fn = lambda ch, lbl: _parakeet_chan_segments(ch, sr, lbl, model)
    else:
        chan_fn = lambda ch, lbl: _whisper_chan_segments(ch, sr, lbl, model)

    me_raw = audio[:, 0]
    me_audio = echo_cancel_channel(me_raw, audio[:, 1], echo)
    first = 0.1 if me_audio is not me_raw else 0.0            # echo removal ran: it took 0-10 %
    del me_raw
    print("  transcribing ME (mic)...")
    _Progress.set("Transcribing your side", 0.0, (first, 0.5))
    me = list(chan_fn(me_audio, "ME"))
    del me_audio
    print("  transcribing OTHERS (system audio)...")
    _Progress.set("Transcribing the other side", 0.0, (0.5, 0.9 if voices else 1.0))
    others = list(chan_fn(audio[:, 1], "OTHERS"))
    if voices:
        if live_names is None:      # re-transcribe: names given while recording
            live_names = read_live_names(live_names_path_for(wav_path))
        _Progress.set("Recognising voices", 0.0, (0.9, 1.0))
        try:
            others = identify_voices(audio[:, 1], sr, others, wav_path,
                                     live_names=live_names)
        except Exception as e:  # noqa: BLE001 — never lose the transcript to it
            print(f"  voice recognition failed: {e!r}", flush=True)

    merged = sorted(me + others + load_notes(), key=lambda r: r[0])
    body = "\n".join(f"[{fmt(start)}] {label}: {text}"
                     for start, end, label, text in merged if text)
    return header + body


def migrate_from_meetcap(project: Path) -> list[str]:
    """The app was called meetcap until 2026-11-12. Move its data to the new
    names once, so nothing is lost: settings, voiceprints, dictionary,
    recording titles, the voice model cache. Never overwrites a new file.
    Same list as echowrite_menubar.migrate_from_meetcap — keep in sync."""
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


def import_media(src: Path, dest_dir: Path = RECORDINGS_DIR) -> Path:
    """Decode any audio/video file (PyAV, which faster-whisper already
    depends on — no ffmpeg needed) to a 48 kHz mono 16-bit WAV in recordings/,
    named after the file (its title in the library). The WAV's mtime is the
    source's, so the transcript's start time is when the file was made."""
    import av
    if not src.is_file():
        sys.exit(f"not found: {src}")
    stem = re.sub(r"[^\w .()-]+", "_", src.stem).strip(" ._") or "Imported"
    dest_dir.mkdir(parents=True, exist_ok=True)
    out, n = dest_dir / f"{stem}.wav", 2
    while out.exists() or _sidecar(out, ".transcript.txt").exists():
        out, n = dest_dir / f"{stem} ({n}).wav", n + 1
    print(f"importing {src.name}...")
    try:
        container = av.open(str(src))
    except Exception as e:  # noqa: BLE001
        sys.exit(f"can't read {src.name}: {e}")
    with container:
        streams = [x for x in container.streams if x.type == "audio"]
        if not streams:
            sys.exit(f"{src.name} has no audio track")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
        part = out.with_name(out.name + ".part")
        total_s = (container.duration / 1_000_000) if container.duration else 0.0
        _Progress.set("Converting", 0.0, (0.0, 0.05))
        frames = 0
        with wave.open(str(part), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SAMPLE_RATE)
            for frame in container.decode(streams[0]):
                for f in resampler.resample(frame):
                    a = f.to_ndarray()
                    frames += a.shape[-1]
                    w.writeframes(a.tobytes())
                if total_s:
                    _Progress.update(frames / SAMPLE_RATE / total_s)
            for f in resampler.resample(None):
                a = f.to_ndarray()
                frames += a.shape[-1]
                w.writeframes(a.tobytes())
    if frames < SAMPLE_RATE // 2:
        part.unlink(missing_ok=True)
        sys.exit(f"{src.name}: no audio to transcribe")
    part.replace(out)
    st = src.stat()
    os.utime(out, (st.st_atime, st.st_mtime))
    # The library lists an import by when you imported it (else a file from
    # May sorted to the bottom and looked lost); the file's own date is kept.
    write_text_atomic(_sidecar(out, IMPORT_SUFFIX), json.dumps({
        "source": src.name,
        "fileDate": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        "imported": datetime.now().isoformat(timespec="seconds")}, indent=1))
    _Progress.offset = 0.05                   # transcription: the remaining 5-100 %
    print(f"imported {out}  ({frames / SAMPLE_RATE:.0f} s)")   # not "saved …": that line is the recorder's protocol
    return out


def main():
    migrate_from_meetcap(HERE)
    ap = argparse.ArgumentParser()
    ap.add_argument("--reconfigure", action="store_true",
                    help="re-pick mic and system-audio devices")
    ap.add_argument("--system-only", action="store_true",
                    help="record only system audio (mono, no mic). For capturing "
                         "audio you're not speaking into — podcasts, lectures, "
                         "webinars. Output has no ME/OTHERS labels.")
    ap.add_argument("--no-prompt", action="store_true",
                    help="skip the 'press Enter to start' prompt. Used by GUI "
                         "shells (e.g. echowrite_menubar.py) that drive the "
                         "subprocess directly.")
    ap.add_argument("--transcribe-only", metavar="WAV",
                    help="skip recording, just transcribe an existing WAV")
    ap.add_argument("--import", dest="import_file", metavar="FILE",
                    help="import any audio/video file (mp3, m4a, mp4, mov, webm, …): saved as a WAV in "
                         "recordings/ under its own name, then transcribed")
    ap.add_argument("--live", action="store_true",
                    help="stream a rough live transcript to the console while recording. "
                         f"With --engine whisper, uses whisper {LIVE_MODEL}. "
                         "With --engine parakeet, reuses the main parakeet model. "
                         "Final transcript still uses --model.")
    ap.add_argument("--engine", default=DEFAULT_ENGINE, choices=["whisper", "parakeet"],
                    help=f"transcription engine (default here: {DEFAULT_ENGINE}). "
                         "'parakeet' uses NVIDIA Parakeet-TDT v2 via MLX on Apple Silicon — "
                         "~5x faster than whisper, English-only, no per-window VAD needed. "
                         "Use 'whisper' as fallback for non-English audio.")
    ap.add_argument("--model", default=None,
                    help="model id. Whisper: large-v3-turbo (default). "
                         f"Parakeet: {PARAKEET_MODEL} (default); for non-English "
                         "audio try mlx-community/parakeet-tdt-0.6b-v3 (25 languages).")
    ap.add_argument("--auto-stop-minutes", type=float, default=0.0, metavar="MIN",
                    help="stop and save automatically after MIN minutes with no "
                         "audio on any channel (trailing silence is trimmed). "
                         "0 = off (default).")
    ap.add_argument("--live-interim", action="store_true",
                    help="with --live and the Parakeet engine, also print draft "
                         "'  ~~ ME: …' lines for the utterance in progress (each "
                         "replaces the previous draft). For GUI shells.")
    ap.add_argument("--no-voices", action="store_true",
                    help="don't recognize voices on the OTHERS channel (lines "
                         "stay plain 'OTHERS:' instead of 'OTHERS(Name):').")
    ap.add_argument("--parakeet-onnx", action="store_true",
                    help="use the ONNX Parakeet (the Windows engine) even with MLX — for testing")
    ap.add_argument("--progress-file", metavar="PATH",
                    help="keep a small JSON {stage, pct} up to date for a GUI "
                         "(transcribe / import jobs).")
    ap.add_argument("--echo-cancel", choices=ECHO_MODES, default="auto",
                    help="remove the other side's voice that the mic picks up from "
                         "speakers (no headset) from ME: auto = only when detected "
                         "(default), on, off. The WAV always keeps the raw mic.")
    ap.add_argument("--emit-levels", action="store_true",
                    help="print '  @levels <rms...>' lines while recording, for "
                         "GUI level meters (echowrite_menubar.py).")
    args = ap.parse_args()
    if args.engine == "parakeet" and not MLX_PARAKEET and not parakeet_onnx_available():
        print("Parakeet needs Apple Silicon (MLX) or its ONNX model (install.ps1 downloads it) — "
              "using Whisper instead.", file=sys.stderr)
        args.engine = "whisper"

    if IS_WINDOWS:
        # Piped output on Windows defaults to the ANSI code page: "—" / "→"
        # in messages would raise and kill the run. Always UTF-8.
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, ValueError):
                pass

    if not sys.stdout.isatty():
        sys.stdout = _SafeStream(sys.stdout)
        sys.stderr = _SafeStream(sys.stderr)

    # Resolve engine-appropriate default for --model
    if args.model is None:
        args.model = PARAKEET_MODEL if args.engine == "parakeet" else "large-v3-turbo"

    if args.progress_file:
        _Progress.path = Path(args.progress_file)
    if args.import_file:                      # decode first: a bad file fails before the model loads
        args.transcribe_only = str(import_media(Path(args.import_file)))

    # Validate the input file before paying the model-load cost (~seconds).
    wav_path = None
    if args.transcribe_only:
        wav_path = Path(args.transcribe_only)
        if not wav_path.exists():
            sys.exit(f"not found: {wav_path}")

    if args.engine == "parakeet" and (not MLX_PARAKEET or args.parakeet_onnx):
        print("loading parakeet tdt v2 (onnx int8, cpu)...")
        model = _OnnxParakeet()
    elif args.engine == "parakeet":
        print(f"loading parakeet {args.model} (mlx, apple silicon)...")
        _, from_pretrained, _, _, _ = _import_parakeet()
        model = from_pretrained(args.model)
    else:
        print(f"loading whisper {args.model} (cpu int8)...")
        model = WhisperModel(args.model, device="cpu", compute_type="int8")

    if args.transcribe_only:
        transcript = transcribe(wav_path, model, engine=args.engine,
                                voices=not args.no_voices, echo=args.echo_cancel)
        tout = _sidecar(wav_path, ".transcript.txt")
        write_text_atomic(tout, transcript)
        print(f"\nwrote {tout}")
        return

    cfg = load_or_create_config(args.reconfigure, system_only=args.system_only,
                                no_prompt=args.no_prompt)
    if not args.system_only:
        print(f"\nmic    : [{cfg['mic_index']}] {cfg['mic_name']}")
    tap = None
    if IS_WINDOWS:
        cfg["system_index"] = LOOPBACK_INDEX
        print(f"system : {WINDOWS_LOOPBACK_NAME} (WASAPI loopback of the default speakers)")
    else:
        tap = SystemAudioTap()
        try:
            cfg["system_index"] = tap.open()
        except RuntimeError as e:
            print(f"system audio unavailable: {e}", flush=True)
            sys.exit(2)
        if cfg.get("mic_name"):            # tap.open() re-scanned devices: indices may have moved
            idx = find_device_by_name(list_devices(), cfg["mic_name"], want_input=True)
            if idx is not None:
                cfg["mic_index"] = idx
        print(f"system : {SYSTEM_TAP_NAME} (Core Audio tap)")
    try:
        _record_and_transcribe(args, cfg, model, tap)
    finally:
        if tap is not None:
            tap.close()


def _record_and_transcribe(args, cfg: dict, model, tap) -> None:

    live_model = None
    if args.live:
        if args.engine == "parakeet":
            # Parakeet has only one model; reuse it for live preview.
            live_model = model
        elif args.model == LIVE_MODEL:
            live_model = model  # avoid loading the same model twice
        else:
            print(f"loading whisper {LIVE_MODEL} for live preview (cpu int8)...")
            live_model = WhisperModel(LIVE_MODEL, device="cpu", compute_type="int8")

    # Live voice labels (and naming voices from the app) need the Parakeet
    # live preview, two channels, and the voice model.
    live_voices = None
    if (args.live and args.engine == "parakeet" and not args.system_only
            and not args.no_voices):
        live_voices = _LiveVoices.create()

    if not args.no_prompt:
        input("\npress Enter to START recording... ")

    start_time = datetime.now()
    auto_stop_s = max(0.0, args.auto_stop_minutes) * 60.0
    # Notes go next to the WAV this run will write (same meeting_<ts> stem).
    notes = _NoteTaker(
        notes_path_for(RECORDINGS_DIR / f"meeting_{start_time:%Y%m%d_%H%M%S}.wav"),
        start_time,
    )
    if args.system_only:
        audio = record_system_only(
            cfg["system_index"],
            live_model=live_model, live_engine=args.engine,
            auto_stop_s=auto_stop_s, emit_levels=args.emit_levels,
            live_interim=args.live_interim, notes=notes,
        )
    else:
        audio = record_stereo(
            cfg["mic_index"], cfg["system_index"],
            live_model=live_model, live_engine=args.engine,
            auto_stop_s=auto_stop_s, emit_levels=args.emit_levels,
            live_interim=args.live_interim, notes=notes,
            live_voices=live_voices, echo=args.echo_cancel,
        )
    if audio.size == 0:
        print("no audio captured")
        return

    RECORDINGS_DIR.mkdir(exist_ok=True)
    stamp = start_time.strftime("%Y%m%d_%H%M%S")
    base = RECORDINGS_DIR / f"meeting_{stamp}"
    wav_path = base.with_suffix(".wav")
    part = wav_path.with_name(wav_path.name + ".part")
    sf.write(str(part), audio, SAMPLE_RATE, format="WAV", subtype="PCM_16")
    part.replace(wav_path)          # the library never sees a half-written WAV
    dur = audio.shape[0] / SAMPLE_RATE
    print(f"\nsaved {wav_path}  ({dur:.1f}s)")

    # A near-silent channel usually means a setup slip: nothing played, the
    # System Audio Recording permission is off (macOS), or the wrong / muted
    # mic. Warn now, while re-recording is still an option.
    if not args.system_only:
        rms_me = float(np.sqrt(np.mean(audio[:, 0] ** 2)))
        rms_others = float(np.sqrt(np.mean(audio[:, 1] ** 2)))
        if rms_me < 1e-4:
            print("  warning: mic channel (ME) is near-silent — "
                  "check the mic device / mute switch", flush=True)
        if rms_others < 1e-4:
            hint = ("was anything playing?" if IS_WINDOWS else
                    "was anything playing? If so, allow EchoWrite under System Settings → Privacy & "
                    "Security → Screen & System Audio Recording → System Audio Recording Only")
            print(f"  warning: system channel (OTHERS) is near-silent — {hint}", flush=True)

    if live_voices is not None and live_voices.named:
        # Kept with the recording so a re-transcribe still knows them.
        write_text_atomic(live_names_path_for(wav_path), json.dumps({"named": [
            {"start": round(a, 2), "end": round(b, 2), "name": n}
            for a, b, n in live_voices.named]}, indent=1))
    del audio                       # transcribe() reads the WAV back; don't hold it twice
    transcript = transcribe(wav_path, model, start_time=start_time,
                            engine=args.engine, voices=not args.no_voices,
                            echo=args.echo_cancel)
    tout = _sidecar(wav_path, ".transcript.txt")
    write_text_atomic(tout, transcript)
    print(f"wrote {tout}")


if __name__ == "__main__":
    main()
