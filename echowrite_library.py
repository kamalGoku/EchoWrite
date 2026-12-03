"""
Recordings library for the EchoWrite app window.

Scans recordings/ and turns loose WAV + transcript files into "recordings"
the UI can list, open, search, and chart. Stdlib only: the py2app bundle
excludes numpy/soundfile, so WAV durations come from parsing the RIFF/RF64
header directly.

Pairing rules (a transcript can be renamed by hand, e.g. Aman_Interview.txt):
  1. Same stem: X.wav <-> X.transcript.txt / X.txt (newest wins if both).
  2. Otherwise by start time: a transcript whose "# YYYY-MM-DD HH:MM:SS"
     header matches meeting_YYYYMMDD_HHMMSS.wav belongs to that WAV. A
     renamed transcript's stem becomes the recording's display title.
Anything left over is a transcript-only recording.
"""

from __future__ import annotations

import json
import os
import re
import struct
from datetime import datetime, timedelta
from pathlib import Path

from echowrite_voices import LIVE_NAMES_SUFFIX, NEW_VOICE, SPEAKERS_SUFFIX, read_speakers

LIBRARY_FILE = ".echowrite_library.json"   # inside recordings/: titles, etc.
NOTES_SUFFIX = ".notes.txt"              # record_meeting.notes_path_for()
IMPORT_SUFFIX = ".import.json"           # record_meeting.IMPORT_SUFFIX: an imported file

_HEADER = re.compile(r"^# (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\s*$")
_LINE = re.compile(
    r"^\[(\d\d:\d\d:\d\d) / ((?:\d+:)?\d\d:\d\d)\] "
    r"(?:(ME|OTHERS|NOTE)(?:\(([^)]*)\))?: )?(.*)$"   # OTHERS(Name): a recognised voice
)
_MEETING_STEM = re.compile(r"^meeting_(\d{8}_\d{6})$")


# ---------- low-level parsing ----------

def wav_info(path: Path) -> tuple[float | None, int | None]:
    """(duration_s, channels) from a RIFF/RF64 WAVE header, or (None, None)."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[8:12] != b"WAVE":
                return None, None
            rf64 = head[:4] == b"RF64"
            file_size = path.stat().st_size
            data_size = None
            channels = rate = block_align = None
            while True:
                hdr = f.read(8)
                if len(hdr) < 8:
                    break
                cid, size = hdr[:4], struct.unpack("<I", hdr[4:])[0]
                if cid == b"ds64":
                    body = f.read(size)
                    if len(body) >= 16:
                        data_size = struct.unpack("<Q", body[8:16])[0]
                    continue
                if cid == b"fmt ":
                    body = f.read(size)
                    if len(body) < 14:
                        return None, None
                    channels, rate = struct.unpack("<HI", body[2:8])
                    block_align = struct.unpack("<H", body[12:14])[0]
                elif cid == b"data":
                    if not (rf64 and size == 0xFFFFFFFF):
                        data_size = size
                    # A crashed writer can leave 0 / 0xFFFFFFFF: trust the file size.
                    avail = max(0, file_size - f.tell())
                    if data_size is None or data_size == 0 or data_size > avail:
                        data_size = avail
                    break
                else:
                    f.seek(size, 1)
                if size % 2:
                    f.seek(1, 1)
            if not (rate and block_align) or data_size is None:
                return None, channels
            return data_size / (rate * block_align), channels
    except (OSError, struct.error, ValueError, ZeroDivisionError):
        return None, None       # one damaged file must not break the whole library


def _elapsed_to_s(s: str) -> float:
    parts = [int(p) for p in s.split(":")]
    secs = 0
    for p in parts:
        secs = secs * 60 + p
    return float(secs)


def parse_transcript(path: Path) -> dict:
    """Parse a EchoWrite transcript. Unrecognised lines are kept as text-only
    lines so older/hand-edited files still display."""
    start = None
    lines = []
    try:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")   # -sig: drop a BOM
    except OSError:
        raw = ""
    for i, ln in enumerate(raw.splitlines()):
        if i == 0:
            m = _HEADER.match(ln)
            if m:
                try:
                    start = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
                except ValueError:  # "# 2026-13-01 …": keep the lines, skip the date
                    start = None
                continue
        if not ln.strip():
            continue
        m = _LINE.match(ln)
        if m:
            lines.append({
                "t": _elapsed_to_s(m.group(2)),
                "wall": m.group(1),
                "speaker": m.group(3),
                "name": m.group(4) or None,
                "text": m.group(5).strip(),
            })
        else:
            lines.append({"t": None, "wall": None, "speaker": None,
                          "name": None, "text": ln.strip()})
    words = {"ME": 0, "OTHERS": 0, "total": 0}
    voices: dict[str, int] = {}   # OTHERS(Name) -> words
    notes = 0
    for ln in lines:
        if ln["speaker"] == "NOTE":   # typed notes aren't speech
            notes += 1
            continue
        n = len(ln["text"].split())
        words["total"] += n
        if ln["speaker"] in ("ME", "OTHERS"):
            words[ln["speaker"]] += n
        if ln["name"]:
            voices[ln["name"]] = voices.get(ln["name"], 0) + n
    last_t = max((ln["t"] for ln in lines if ln["t"] is not None), default=None)
    return {"start": start, "lines": lines, "words": words, "last_t": last_t,
            "notes": notes, "voices": voices}


def _rewrite_note(path: Path, t: int, old_text: str, new_text: str) -> bool:
    """Replace (or drop, if new_text is empty) the first NOTE line at elapsed
    second t whose text is old_text. Atomic: temp file + rename."""
    try:
        lines = path.read_text(encoding="utf-8").split("\n")
    except OSError:
        return False
    for i, ln in enumerate(lines):
        m = _LINE.match(ln)
        if not (m and m.group(3) == "NOTE" and m.group(5).strip() == old_text):
            continue
        if int(_elapsed_to_s(m.group(2))) != t:
            continue
        if new_text:
            lines[i] = f"[{m.group(1)} / {m.group(2)}] NOTE: {new_text}"
        else:
            del lines[i]
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text("\n".join(lines), encoding="utf-8")
        tmp.replace(path)
        return True
    return False


def _txt_stem(p: Path) -> str:
    name = p.name
    if name.endswith(".transcript.txt"):
        return name[: -len(".transcript.txt")]
    return p.stem


def _humanize(stem: str) -> str:
    return re.sub(r"[_+]+", " ", stem).strip()


def _meeting_start(stem: str) -> datetime | None:
    m = _MEETING_STEM.match(stem)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%Y%m%d_%H%M%S")
    except ValueError:
        return None


# ---------- library ----------

class Library:
    def __init__(self, recordings_dir: Path):
        self.dir = recordings_dir
        self._tcache: dict[Path, tuple[tuple, dict]] = {}
        self._wcache: dict[Path, tuple[tuple, tuple]] = {}
        self._items: dict[str, dict] = {}

    # -- persisted metadata (titles) --

    def _meta_path(self) -> Path:
        return self.dir / LIBRARY_FILE

    def _load_meta(self) -> dict:
        p = self._meta_path()
        try:
            data = json.loads(p.read_text())
            return data if isinstance(data, dict) else {}
        except OSError:
            return {}
        except ValueError:
            # Damaged: keep a copy rather than silently replacing every title.
            try:
                p.replace(p.with_name(p.name + ".corrupt"))
            except OSError:
                pass
            return {}

    def set_title(self, rec_id: str, title: str) -> None:
        meta = self._load_meta()
        titles = meta.setdefault("titles", {})
        title = title.strip()
        if title:
            titles[rec_id] = title
        else:
            titles.pop(rec_id, None)
        self.dir.mkdir(exist_ok=True)
        p = self._meta_path()
        tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")   # atomic: a crash can't truncate it
        tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        tmp.replace(p)

    # -- cached file parsing --

    @staticmethod
    def _sig(p: Path) -> tuple:
        st = p.stat()
        return (st.st_mtime_ns, st.st_size)

    def _transcript(self, p: Path) -> dict:
        sig = self._sig(p)
        hit = self._tcache.get(p)
        if hit and hit[0] == sig:
            return hit[1]
        parsed = parse_transcript(p)
        self._tcache[p] = (sig, parsed)
        return parsed

    def _wav(self, p: Path) -> tuple:
        sig = self._sig(p)
        hit = self._wcache.get(p)
        if hit and hit[0] == sig:
            return hit[1]
        info = wav_info(p)
        self._wcache[p] = (sig, info)
        return info

    # -- scanning --

    def scan(self) -> list[dict]:
        if not self.dir.exists():
            self._items = {}
            return []
        wavs = {p.stem: p for p in self.dir.iterdir()
                if p.suffix.lower() == ".wav" and p.is_file()}   # .WAV too
        # *.notes.txt are typed-note sidecars, not transcripts.
        txts = [p for p in self.dir.glob("*.txt")
                if p.is_file() and not p.name.endswith(NOTES_SUFFIX)]
        titles = self._load_meta().get("titles", {})

        same_stem: dict[str, Path] = {}
        leftovers: list[Path] = []
        for t in txts:
            stem = _txt_stem(t)
            if stem in wavs:
                cur = same_stem.get(stem)
                if cur is None or t.stat().st_mtime > cur.stat().st_mtime:
                    if cur is not None:
                        leftovers.append(cur)
                    same_stem[stem] = t
                else:
                    leftovers.append(t)
            else:
                leftovers.append(t)

        renamed_for: dict[str, Path] = {}   # wav stem -> renamed transcript
        # Every text file belonging to a WAV (displayed or not), so deleting
        # the recording leaves nothing behind to resurface as an orphan.
        related: dict[str, list[Path]] = {}
        orphans: list[Path] = []
        for t in leftovers:
            start = self._transcript(t)["start"]
            key = f"meeting_{start:%Y%m%d_%H%M%S}" if start else None
            if key in wavs and _txt_stem(t) != key and key not in renamed_for:
                renamed_for[key] = t
                related.setdefault(key, []).append(t)
            elif _txt_stem(t) in wavs:
                related.setdefault(_txt_stem(t), []).append(t)
                continue  # older duplicate of a same-stem transcript
            else:
                orphans.append(t)

        items = []
        for stem, wav in wavs.items():
            tpath = same_stem.get(stem) or renamed_for.get(stem)
            items.append(self._make_item(
                rec_id=stem, wav=wav, transcript=tpath,
                title_src=renamed_for.get(stem), titles=titles,
                related=related.get(stem, []),
            ))
        for t in orphans:
            items.append(self._make_item(
                rec_id="txt:" + t.name, wav=None, transcript=t,
                title_src=t, titles=titles,
            ))
        items.sort(key=lambda it: it["startTs"], reverse=True)
        self._items = {it["id"]: it for it in items}
        return items

    def _make_item(self, rec_id, wav, transcript, title_src, titles,
                   related=()) -> dict:
        duration = channels = None
        size = 0
        if wav is not None:
            duration, channels = self._wav(wav)
            size += wav.stat().st_size
        parsed = self._transcript(transcript) if transcript else None
        if transcript is not None:
            size += transcript.stat().st_size

        start = _meeting_start(wav.stem) if wav is not None else None
        # Imported file: listed by when it was imported; its own date is shown too.
        imported = None
        import_path = wav.with_name(wav.stem + IMPORT_SUFFIX) if wav is not None else None
        if import_path is not None and import_path.exists():
            try:
                imported = json.loads(import_path.read_text(encoding="utf-8"))
                start = datetime.fromisoformat(imported["imported"])
            except (OSError, ValueError, KeyError, TypeError):
                imported = None
        if start is None and parsed and parsed["start"]:
            start = parsed["start"]
        if start is None:
            src = wav if wav is not None else transcript
            start = datetime.fromtimestamp(src.stat().st_mtime)
            if duration:
                start -= timedelta(seconds=duration)

        if duration is None and parsed and parsed["last_t"] is not None:
            duration = parsed["last_t"]

        auto_title = ""
        if title_src is not None:
            auto_title = _humanize(_txt_stem(title_src))
        elif wav is not None and not _MEETING_STEM.match(wav.stem):
            auto_title = _humanize(wav.stem)

        if wav is None:
            mode = "transcript"
        elif channels == 1:
            mode = "system"
        else:
            mode = "call"

        words = parsed["words"] if parsed else {"ME": 0, "OTHERS": 0, "total": 0}
        preview = ""
        if parsed:
            texts = [ln["text"] for ln in parsed["lines"]
                     if ln["text"] and ln["speaker"] != "NOTE"][:3]
            preview = " · ".join(texts)[:220]

        # Notes: merged into the transcript once it exists; before that (or
        # while transcribing) only the sidecar has them.
        notes_path = wav.with_name(wav.stem + NOTES_SUFFIX) if wav else None
        if notes_path is not None and not notes_path.exists():
            notes_path = None
        if parsed and parsed["notes"]:
            note_count = parsed["notes"]
        elif notes_path is not None:
            note_count = self._transcript(notes_path)["notes"]
        else:
            note_count = 0

        # Voices recognised on OTHERS (record_meeting.identify_voices): named
        # ones by speech, plus how many are still "Speaker N" to be named.
        speakers_path = (wav.with_name(wav.stem + SPEAKERS_SUFFIX)
                         if wav else None)
        if speakers_path is not None and not speakers_path.exists():
            speakers_path = None
        live_names = wav.with_name(wav.stem + LIVE_NAMES_SUFFIX) if wav else None
        voice_words = parsed["voices"] if parsed else {}
        voices = sorted((n for n in voice_words if not NEW_VOICE.match(n)),
                        key=lambda n: -voice_words[n])
        new_voices = sum(1 for s in read_speakers(speakers_path)
                         if not s.get("known") and s["label"] in voice_words)

        return {
            "id": rec_id,
            "title": titles.get(rec_id) or auto_title,
            "autoTitle": auto_title,
            "start": start.isoformat(timespec="seconds"),
            "startTs": start.timestamp(),
            "duration": duration,
            "channels": channels,
            "mode": mode,
            "audioPath": str(wav) if wav is not None else None,
            "transcriptPath": str(transcript) if transcript is not None else None,
            "notesPath": str(notes_path) if notes_path is not None else None,
            "speakersPath": str(speakers_path) if speakers_path is not None else None,
            "voices": voices,
            "newVoices": new_voices,
            # Other files of this recording not shown (renamed copy of the
            # transcript, older duplicates) — included when deleting.
            "extraPaths": [str(p) for p in related if p != transcript]
                          + ([str(live_names)] if live_names and live_names.exists() else [])
                          + ([str(import_path)] if imported is not None else []),
            "imported": ({"source": imported.get("source", ""), "fileDate": imported.get("fileDate")}
                         if imported else None),
            "noteCount": note_count,
            "lineCount": len(parsed["lines"]) if parsed else 0,
            "words": words,
            "preview": preview,
            "sizeBytes": size,
        }

    def get(self, rec_id: str) -> dict | None:
        if rec_id not in self._items:
            self.scan()
        return self._items.get(rec_id)

    def transcript_lines(self, rec_id: str) -> list[dict]:
        """Transcript lines; for a recording not transcribed yet, its notes."""
        it = self.get(rec_id)
        if not it:
            return []
        if it["transcriptPath"]:
            return self._transcript(Path(it["transcriptPath"]))["lines"]
        if it.get("notesPath"):
            return self._transcript(Path(it["notesPath"]))["lines"]
        return []

    def update_note(self, rec_id: str, t: float, old_text: str,
                    new_text: str) -> int:
        """Fix (or, with empty new_text, delete) one typed note after the
        recording — in the transcript *and* the .notes.txt sidecar, so a
        later re-transcribe keeps the fix. The note is found by its elapsed
        second + original text (wall-clock stamps can differ between the two
        files when the transcript was regenerated). Returns files changed."""
        it = self.get(rec_id)
        if not it:
            raise ValueError("Recording not found")
        new_text = " ".join(new_text.split())
        changed = 0
        for p in (it.get("notesPath"), it.get("transcriptPath")):
            if p and _rewrite_note(Path(p), int(t), old_text.strip(), new_text):
                changed += 1
        if not changed:
            raise ValueError("Couldn't find that note — the file may have changed")
        self._tcache.clear()
        return changed

    def transcript_text(self, rec_id: str) -> str:
        it = self.get(rec_id)
        if not it or not it["transcriptPath"]:
            return ""
        try:
            return Path(it["transcriptPath"]).read_text(encoding="utf-8",
                                                        errors="replace")
        except OSError:
            return ""

    # -- search --

    def search(self, query: str, limit_snippets: int = 3) -> list[dict]:
        q = query.strip().lower()
        if not q:
            return []
        if not self._items:
            self.scan()
        out = []
        for it in self._items.values():
            # A person's name finds their meetings, like a title would.
            title_hit = (q in (it["title"] or "").lower()
                         or any(q in v.lower() for v in it["voices"]))
            snippets, hits = [], 0
            if it["transcriptPath"]:
                for ln in self.transcript_lines(it["id"]):
                    if q in ln["text"].lower():
                        hits += 1
                        if len(snippets) < limit_snippets:
                            snippets.append(ln)
            if title_hit or hits:
                out.append({"id": it["id"], "hits": hits,
                            "titleHit": title_hit, "snippets": snippets})
        out.sort(key=lambda r: (r["titleHit"], r["hits"]), reverse=True)
        return out

    # -- stats --

    def stats(self, weeks: int = 8) -> dict:
        items = list(self._items.values()) or self.scan()
        total_s = sum(it["duration"] or 0 for it in items)
        words_me = sum(it["words"]["ME"] for it in items)
        words_others = sum(it["words"]["OTHERS"] for it in items)
        words_total = sum(it["words"]["total"] for it in items)
        storage = sum(it["sizeBytes"] for it in items)
        audio_bytes = sum(Path(it["audioPath"]).stat().st_size
                          for it in items if it["audioPath"]
                          and Path(it["audioPath"]).exists())
        untranscribed = sum(1 for it in items
                            if it["audioPath"] and not it["transcriptPath"])

        today = datetime.now().date()
        this_monday = today - timedelta(days=today.weekday())
        buckets = []
        for i in range(weeks - 1, -1, -1):
            wk = this_monday - timedelta(weeks=i)
            buckets.append({"week": wk.isoformat(), "hours": 0.0, "count": 0})
        first = this_monday - timedelta(weeks=weeks - 1)
        for it in items:
            d = datetime.fromisoformat(it["start"]).date()
            if d < first:
                continue
            idx = (d - first).days // 7
            if 0 <= idx < weeks:
                buckets[idx]["hours"] += (it["duration"] or 0) / 3600.0
                buckets[idx]["count"] += 1
        timed = [it["duration"] for it in items if it["duration"]]
        return {
            "count": len(items),
            "hours": total_s / 3600.0,
            "avgMinutes": (sum(timed) / len(timed) / 60.0) if timed else 0.0,
            "words": words_total,
            "wordsMe": words_me,
            "wordsOthers": words_others,
            "storageBytes": storage,
            "audioBytes": audio_bytes,
            "untranscribed": untranscribed,
            "weekly": buckets,
        }
