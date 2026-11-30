# Contributing to EchoWrite

Thanks for helping. This is the developer guide: how the pieces fit, the
protocols between them, and the design rules that keep recordings safe. User
documentation is in the [README](README.md); AI coding agents should also read
[AGENTS.md](AGENTS.md).

## Ground rules

- **Everything runs locally.** No cloud APIs for any feature. New ML
  capabilities need a local model. The only network calls are ones the user
  asks for (Check for Updates, model download buttons, the installers) — no
  implicit downloads, no background checks.
- **macOS first, Windows second.** Windows code lives behind `IS_WINDOWS` /
  `sys.platform` checks and must not change macOS behaviour (see "Platform
  layout"). No Linux support for now.
- **Apple Silicon for the default engine.** Parakeet runs on MLX (M-series
  only); `--engine whisper` is the Intel-Mac / Windows fallback.
- **No summarizer.** Transcripts are plain text so people can feed them to the
  summarizer of their choice; please don't add one to the tool.
- **No acoustic diarization library.** The stereo layout already separates
  you from everyone else (see below).
- **Original code and assets only.** Don't copy code, sounds, fonts or images
  from other apps.

## Setup

```bash
./install.sh --no-models          # macOS: Homebrew Python 3.12 + ffmpeg, ./venv, builds the app
install.cmd -NoModels             # Windows
```

Always run Python through the project's venv (`./venv/bin/python`,
`.\venv\Scripts\python`); system Python lacks the dependencies.

## Tests

```bash
./venv/bin/python tests/test_dictation.py     # gestures, cleanup, Enhance guard, word hints (no models / mic)
./venv/bin/python tests/test_core.py          # recorder + library core (both platforms)
./venv/bin/python tests/test_ui_mac_unchanged.py [BASE]   # macOS UI render diff vs BASE
./venv/bin/python tests/ui_harness.py [--as-windows]      # render the window UI with synthetic data
```

Static check:

```bash
./venv/bin/python -c "import ast,glob; [ast.parse(open(f).read()) for f in glob.glob('*.py')]"
```

Manual recorder check: record ~10 s while a video plays, stop, and confirm
`recordings/meeting_*.wav` has two non-silent channels and the transcript has
`ME:` and `OTHERS:` lines; then run `--transcribe-only` on that WAV.

CI (`.github/workflows/ci.yml`) runs the installers and tests on macOS and
Windows, including real end-to-end dictation on Windows. A commit that changes
the macOS UI on purpose needs `[mac-ui-change]` in its message.

## Architecture

```
record_meeting.py (single file — the engine; the CLI stays single-file on purpose)
├── load_or_create_config()   -> meeting_config.json (device *names*, not indices)
├── record_stereo()           -> mic + system audio streams, a queue per stream
├── record_system_only()      -> system audio only, mono (--system-only)
├── _make_stdin_reader()      -> the stdin command channel (stop / pause / notes / voice names)
├── _CaptureMeter             -> levels, auto-stop silence timer
├── _LiveUtterances           -> Parakeet live preview (utterance gate, drafts, finals)
├── _NoteTaker                -> typed notes stamped in recorded time
├── _whisper_chan_segments()  -> per-window VAD + faster-whisper
├── _parakeet_chan_segments() -> parakeet-mlx full-channel pass; chunked for > 10 min
├── identify_voices()         -> OTHERS lines -> TitaNet embeddings -> named people
└── transcribe()              -> per-channel ASR, merged by start time (+ NOTE lines)

echowrite_menubar.py   app controller (rumps on macOS; echowrite_shell_win.py on Windows)
echowrite_window.py    main window: WKWebView + JSON bridge (echowrite_window_win.py: pywebview/WebView2)
echowrite_library.py   recordings index: pairing, parsing, search, stats (stdlib only)
echowrite_voices.py    saved voiceprints, naming a voice (stdlib only)
echowrite_hotkey.py    global hotkeys (Carbon RegisterEventHotKey)
echowrite_dictate.py   dictation daemon: key gestures, mic, ASR, cleanup, Enhance, paste
echowrite_dictation.py app side of dictation: daemon service, recording pill, stats
echowrite_update.py    Check for Updates (git fetch / pull)
echowrite_meetings.py  call detection: which apps hold the mic (Core Audio process objects, identity only)
echowrite_win.py       Windows helpers: keyboard hook, clipboard + SendInput, Recycle Bin, sounds
ui/                    index.html + styles.css + app.js — no framework, no network
```

### Why subprocesses

The app is a thin shell. Start spawns
`./venv/bin/python record_meeting.py --no-prompt --emit-levels …` and
dictation runs `echowrite_dictate.py` as a long-lived daemon. MLX's GPU stream
is thread-local and can't be used from a worker thread, and the AppKit run loop
also needs the main thread — a subprocess gives the recorder its own main
thread. Don't import the recorder into the app or run it on a thread.

Every venv-Python child is spawned with `env=_child_env(...)` (the py2app
launcher's `PYTHONHOME`/`PYTHONPATH` would break the venv), with
`PYTHONUNBUFFERED=1`, and with `start_new_session=True` so quitting the app
never kills a transcription in progress. Open log files with
`with open(log) as f: Popen(..., stdout=f)` so the parent doesn't hold the fd.

### Stereo layout = diarization

Left channel = mic = `ME`, right channel = system audio = `OTHERS`. Voice
recognition only *subdivides* OTHERS into named people (`OTHERS(Name):`); it
never touches the ME/OTHERS split. Tools consume these labels — don't rename
`ME`, `OTHERS` or `NOTE`, and keep the `OTHERS(Name)` prefix.

### System audio

One source, no picker: a private Core Audio process tap in a private aggregate
device per recording on macOS 14.2+ (`SystemAudioTap`; needs the System Audio
Recording permission, `NSAudioCaptureUsageDescription` in `setup_app.py`), and
WASAPI loopback on Windows (`WindowsLoopbackStream`).

Bluetooth headsets: open the **mic first** and open the system stream only once
the mic delivers real audio (opening both while the headset is still in music
mode left the mic silent). After the profile switch the tap may deliver nothing
until something plays, so the record loop uses the **mic as the clock** and pads
OTHERS with silence when it falls more than `SYS_GAP_PAD_S` behind.

## Stdout protocol (recorder → app)

The app reads the recorder's stdout on a thread and matches exact lines (update
the regexes in `echowrite_menubar.py` if you change a print):

| Line | Meaning |
|---|---|
| `  recording…` | capture started; the timer starts now |
| `  @levels <me> [<others>]` | level meters (with `--emit-levels`; not logged) |
| `  ~ #7 ME: text` / `  ~ #7 OTHERS(Name): text` / `  ~ text` | live preview, one final line per utterance (`#7` = utterance id) |
| `  ~# 7 Name` | live line 7's voice is now Name |
| `  ~~ ME: text` | interim draft (replaces the previous draft; empty = discard) |
| `  waiting for the microphone…` | mic still delivering zeros (Bluetooth profile switch) |
| `  auto-stopped: …` | the recorder stopped itself |
| `saved <path>.wav  (` | WAV written; transcription follows in the background |

When stdout isn't a TTY the recorder wraps it in `_SafeStream`, so a closed
pipe (app quit) never kills a transcription.

## Stdin protocol (app → recorder)

One command channel, read by `_make_stdin_reader()` and shared by both record
loops:

| Command | Effect |
|---|---|
| empty line | stop and save |
| `p` | toggle pause — paused audio is **dropped**, not muted, so timestamps match the WAV |
| `n <text>` | add a note, stamped in recorded time, appended to `<stem>.notes.txt` at once |
| `e <n> [<text>]` | fix note n, or delete it without text |
| `v <id> <name>` | name the voice of live line `<id>` |

EOF on stdin also stops and saves. Don't add a second stop/pause mechanism
(signals, sentinel files).

## Dictation daemon

- Model on the **main thread**; the keyboard tap (CGEventTap / WH_KEYBOARD_LL)
  on its own thread, only queueing `(kind, t)` events. Slow tap callbacks get
  the tap disabled by macOS.
- Gestures (`Gestures`, `ShortcutMatcher`) are pure logic, testable with
  synthetic timestamps. Capture starts on the first key press so the first
  syllable isn't lost.
- Our own synthetic events carry `OUR_EVENT_MARK`; the tap ignores them.
- Insertion = clipboard + paste, then the previous clipboard is restored
  (deferred, and only if nothing else wrote to it).
- Cleanup is rule-based (`clean_text`); **Enhance** is an opt-in local LLM pass
  guarded by `enhance_guard()` (falls back to the rules text). The prompt
  wrapper, examples and guard are what make it safe against "answer / obey"
  inputs — run `tools/eval_enhance.py` and `tests/eval_enhance_cpu.py` before
  changing the prompt, examples, guard or model.
- **Word hints**: dictionary words drive a second, hinted Parakeet pass
  (sherpa-onnx) that only *proposes* replacements; `patch_terms()` never
  replaces common English words (`data/words_en.txt.gz`).
- **Privacy**: the daemon never prints or stores transcript text (counts only),
  keeps only the last dictation in memory, and opens the mic only while
  dictating. The one opt-in exception is **dictation history**
  (`dictation_history_days` 1/7/30; `save_history()` / `purge_history()`;
  git-ignored `dictation_history/`; Off deletes everything). Text around the
  cursor is read at paste time only, never stored, never from password fields.
- **Test cases**: Stats → History → *Test case* saves heard text + what it
  should have pasted to git-ignored `test_cases/`;
  `tools/eval_enhance.py --test-cases` scores them. Run it before changing Enhance.
- **Cold starts**: models are warmed at key press (after the pill shows) and
  again when the Mac wakes or the screen unlocks (stdin `w`); they stay warm
  for `KEEP_WARM_FOR_S` (60 min).
- Stdout lines: `  dictation ready|state …|@level …|hint …|pasted <words> <ms>|meeting|error …`.
  Stdin: `r` record shortcut, `x` cancel, `s <codes>` apply shortcut, `w` warm up (wake/unlock),
  `h <days>` history period, `y <spec>` styles per app, `q` quit.

## Recorder rules (load-bearing — please keep)

- **Never lose a recording.** Audio lives in memory until stop; both record
  loops fall through to writing the WAV on Ctrl-C, device errors, or a failing
  live preview / note / voice step. Keep new loop work inside those guards.
  WAVs are written to `.wav.part` and renamed.
- **Devices by name + input channels**, resolved at runtime (indices change;
  a USB headset is two devices with the same name).
- **48 kHz, mono per channel**, interleaved into stereo; channels are aligned by
  trimming to the shorter one unless it's > 1 s short (device stopped) — then
  it's padded.
- **Parakeet**: no per-window VAD; keep the `SentenceConfig(silence_gap,
  max_duration)` knobs (without them a monologue becomes one "sentence" and
  breaks the chronological merge); channels > 10 min go through parakeet-mlx's
  chunked `transcribe()` (needs ffmpeg; `_import_parakeet()` adds Homebrew to
  `PATH` for Dock launches); import `parakeet_mlx` lazily.
- **Whisper**: per-window VAD with `vad_filter=False` (the built-in VAD filter
  returned wrong segment start times). The live preview path uses
  `vad_filter=True` on purpose — it doesn't merge by time.
- **Live preview** runs inline on the recording loop (MLX thread rule) and only
  concatenates *new* chunks each tick.
- **Sidecars**: `_sidecar(wav, SUFFIX)` (= `wav.with_name(wav.stem + SUFFIX)`),
  never `with_suffix` (`Standup.v1.wav` would collide with `Standup.v2.wav`).
- The CLI doesn't import `echowrite_voices`: `VOICES_PATH`, the sidecar
  suffixes, the voice-model path, the save-spread guard and the voiceprint
  `sources` format are duplicated — keep them in sync.

## App rules

- Recording phases are an explicit state machine (`idle → starting →
  recording → stopping`, then hand-off to a background transcription so the
  next recording can start). `_reset_recording_state()` is the one way back to
  idle.
- `on_quit` sends Stop and **detaches** the recorder — no wait-and-kill.
- The window is a local page (`file://`, CSP `default-src 'none'`). JS → Python
  only through the bridge (`handle_ui`); Python → JS through
  `echowrite._event`.
- `HERE` comes from `ECHOWRITE_PROJECT_DIR` when set (the bundle's
  `__file__` is inside `Contents/Resources`).
- The tick timer runs only while something needs it.
- Deleting moves *every* file of a recording to the Trash synchronously.
- The `.app` is a thin shell (no numpy / ML libraries); the library and voices
  modules are stdlib-only for that reason. A module added to the bundle
  (`setup_app.py`) also goes into `APP_FILES` in `echowrite_update.py`.

## Platform layout

| Layer | macOS only | Windows only | Shared |
|---|---|---|---|
| App shell | rumps, `echowrite_window.py`, hotkeys, live window, dictation pill | `echowrite_shell_win.py`, `echowrite_window_win.py`, `echowrite_pill_win.py` | `echowrite_menubar.py` (branches behind `IS_WINDOWS`) |
| OS helpers | CoreGraphics / AppKit / Core Audio tap | `echowrite_win.py` | — |
| Dictation | `KeyTap`, MLX Parakeet, Enhance | `KeyHook`, Parakeet ONNX | `echowrite_dictate.py` |
| Recorder | Core Audio process tap | WASAPI loopback | `record_meeting.py` |
| UI | — | — | `ui/`; platform wording only via `WIN()` / `W(mac, win)` / `HOST()` / `TRASH()` / `CMD(e)` |

Status of the Windows port: [docs/windows-port.md](docs/windows-port.md).
The Windows dictation daemon avoids scipy (its BLAS deadlocked there).

## Pull requests

- Keep changes focused; match the surrounding code's style and comment density.
- Run the tests above (and the static check). For recorder changes, do the
  manual recording check; for UI changes, look at `tests/ui_harness.py`.
- Never commit personal data: `recordings/`, `echowrite_settings.json`,
  `echowrite_dictionary.json`, `echowrite_voices.json`, `meeting_config.json`,
  `dictation_stats.jsonl` are git-ignored — keep it that way.
