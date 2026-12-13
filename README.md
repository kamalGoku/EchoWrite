<div align="center">

<img src="assets/echowrite.png" width="112" alt="EchoWrite icon">

# EchoWrite

**Record every meeting. Dictate into any app. Nothing leaves your computer.**

A local meeting recorder **and** hold-a-key dictation for macOS and Windows: one free, open-source install that does both, entirely offline.

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![macOS 14.2+](https://img.shields.io/badge/macOS-14.2%2B-black?logo=apple)
![Windows 10/11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?logo=windows)
![100% offline](https://img.shields.io/badge/AI-100%25%20on--device-2ea44f)
![No account](https://img.shields.io/badge/account-none-lightgrey)

[Why EchoWrite](#why-echowrite) · [Features](#features) · [Install](#quick-install-mac) · [Meetings](#recording-a-meeting) · [Dictation](#dictation-hold-fn-type-anywhere) · [Privacy](#privacy-note) · [Credits](#licence--credits)

Developed by Kamal.

</div>

---

## Why EchoWrite

Most tools do one of two jobs. Dictation apps type what you say. Meeting note-takers record calls. The popular commercial dictation apps also send your voice to a server. EchoWrite does **both jobs on your own machine** and shares one speech model between them.

- 🔒 **Private by design, not by setting.** Speech-to-text (NVIDIA Parakeet), the optional AI cleanup (Qwen2.5 7B) and voice recognition (TitaNet) all run on your Mac. There's no account, telemetry or cloud API. The app window's content-security policy blocks all network access. EchoWrite only goes online when you ask it to: model downloads and *Check for Updates*.
- 🎧 **Knows who spoke, without guessing.** Your mic and what your computer plays are recorded on **separate stereo channels**, so *you* vs *everyone else* is exact. That split comes from how the audio is captured, not from a diarization model that can get it wrong.
- 🗣️ **Remembers voices across meetings.** Name a new voice once. EchoWrite saves a voiceprint on your Mac and labels that person automatically in every later meeting, live while the call is still going. Search a name to find every meeting they were in.
- ⚡ **Fast, and light when idle.** Dictation transcribes a 5-second phrase in **~0.15 s** on an M1 Pro. Stopping a recording saves it in about a second, and the transcript is made in the background. When idle, the dictation daemon uses **~0.05 % CPU**.
- ✍️ **Dictation that knows what you meant.** It understands self-corrections ("Friday at 3, no actually 4" → "Friday at 4"). Spoken lists become numbered lists, and a personal dictionary steers the speech model itself. It writes casual in chat apps and formal in email, and fits the text around your cursor.
- 🧰 **Yours to change.** MIT-licensed Python with a plain HTML/JS window and no framework or Electron. Transcripts are plain text files you can pipe into any summarizer.

### How it compares

| | **EchoWrite** | Cloud dictation apps (e.g. Wispr Flow) | Open-source dictation apps (e.g. [Handy](https://github.com/cjpais/Handy)) | Open-source meeting note-takers (e.g. [Meetily](https://github.com/Zackriya-Solutions/meetily)) |
|---|:-:|:-:|:-:|:-:|
| Speech recognition runs on your device | ✅ | ❌ cloud | ✅ | ✅ |
| Works with no internet | ✅ | ❌ | ✅ | ✅ |
| Free, open source | ✅ MIT | ❌ closed source, paid plans | ✅ | ✅ |
| Dictation into any app | ✅ | ✅ | ✅ | — |
| Records meetings (mic + system audio) | ✅ | — | — | ✅ |
| Remembers people's voices between meetings | ✅ | — | — | varies |
| Local LLM cleanup with a safety guard (never answers or obeys what you dictate) | ✅ | cloud | experimental | — |

<sub>Based on each project's public pages as of November 2026; features change, so check them yourself. Wispr Flow is a trademark of its owner and is named here only for comparison. Handy, Meetily, OpenWhispr and other open-source projects are great tools. EchoWrite's niche is doing meetings and dictation together in one local install.</sub>

### Performance at a glance

| What | Measured |
|---|---|
| Dictation, speech → text (5 s phrase, M1 Pro) | ~0.15 s |
| Enhance (local Qwen2.5 7B cleanup), median | ~0.45 s |
| Dictionary word hints (second Parakeet pass, in parallel) | ~0 s extra in practice (the paste waits ≤ 0.15 s) |
| Idle CPU, dictation daemon | ~0.05 % |
| Stop → recording saved | ~1 s (transcript follows in the background) |
| Parakeet vs Whisper on Apple Silicon | ~5× faster |
| App bundle | ~40 MB (a thin shell; the models live in your `venv`) |
| First dictation after sleep / unlock | models are warmed on wake and unlock, before you press the key |

Compare two Macs yourself: `./venv/bin/python tools/bench_dictation.py`.

## Features

**Meetings**
- Records **your mic + what your computer plays** on two channels. There's no virtual audio driver: it uses a Core Audio tap on macOS 14.2+ and WASAPI loopback on Windows.
- Transcribes each channel separately (Parakeet-TDT v2 on MLX, the same Parakeet as ONNX on Windows, or faster-whisper) and merges them into a `ME:` / `OTHERS:` conversation.
- **Saved voices**: tells the people on the call apart, names them from voiceprints you saved earlier, and does it live during the call.
- **Detects calls** (macOS): when Zoom, Teams, FaceTime, Slack, Webex or a browser call opens your mic, EchoWrite offers to record. It can also start and stop recording by itself.
- **Imports** any audio or video file (mp3, m4a, mp4, mov, webm…) and transcribes it, with live progress.
- **Works on speakers too**: when your mic hears the other side through your speakers, EchoWrite removes their voice from your channel (WebRTC echo cancellation, on your machine).
- Timestamped notes while you record, a live transcript, level meters, auto-stop after silence, and full-text search across every meeting.

**Dictation**
- Hold **fn** (Mac) or **Right Ctrl** (Windows), speak, let go: the text is pasted where your cursor is. Double-tap for hands-free.
- Filler removal, voice commands ("new line", "press enter"), a dictionary of words, replacements and snippets, and spoken lists → numbered lists.
- Optional **Enhance**: a local LLM for self-corrections, numbers and punctuation, behind a guard that rejects any output that answers, obeys or copies the prompt. **⌃⌘Z** undoes the AI's edit.
- **Style per app** (casual chats, formal email) and **match the text around the cursor** (case, spaces, final period).
- Opt-in **dictation history** that deletes itself after 1, 7 or 30 days, and lets you turn a bad dictation into a test case.
- Stats: words per minute, streaks, time saved, an activity heatmap and your top apps. Counts only, never the text.

## Quick install (Mac)

```bash
git clone https://github.com/kamalGoku/EchoWrite.git ~/Desktop/EchoWrite
cd ~/Desktop/EchoWrite
./install.sh                 # add --with-enhance to also fetch the Enhance model (~4.3 GB)
```

`install.sh` installs Homebrew's python@3.12 and ffmpeg, creates `./venv` from `requirements.txt`, downloads the Parakeet model (~600 MB), builds `EchoWrite.app` and copies it to `/Applications`. It's safe to re-run, for example after `git pull`. Afterwards, follow the one-time macOS steps it prints: allow the microphone, turn on Accessibility for dictation, set the Globe key to Do Nothing, and allow System Audio Recording for meetings. There's **no audio driver or device to set up**: EchoWrite records what your Mac plays directly (macOS 14.2 or later). Options: `./install.sh --help`.

**Keep permissions across rebuilds (optional, once):** run `./tools/make_signing_identity.sh`. It creates a self-signed "EchoWrite Local Signing" identity in your login keychain (on this Mac only). `install.sh` then signs the app with it, so macOS keeps Accessibility and Microphone permission after every update. Without it the app is ad-hoc signed, and you re-toggle EchoWrite under Accessibility after each rebuild.

Check the install: `./venv/bin/python tests/test_dictation.py` → `ALL OK`.

**Updating** (any Mac): menu bar → **Check for Updates…** (or Settings → General → Updates). It shows what's new on GitHub and pulls it when you click **Update now**:
- If only the recorder, dictation or window UI changed, the update applies in seconds without restarting the app.
- If the app itself changed, it rebuilds, reinstalls and relaunches EchoWrite (about a minute). Re-toggle EchoWrite under Accessibility afterwards, unless you set up the local signing identity.

It won't update during a recording or a dictation, or when the checkout has local edits. By hand: `git pull && ./install.sh`.

**Moving to another Mac.** The code, settings defaults and installer come from git. Your personal data doesn't: it's gitignored on purpose. To bring it along, copy these from the old checkout into the new one before opening the app:

| File / folder | What it is |
|---|---|
| `recordings/` | your meetings (WAV + transcripts + notes) |
| `echowrite_voices.json` | voiceprints of people you named |
| `echowrite_dictionary.json` | dictation words, replacements + snippets |
| `echowrite_settings.json`, `meeting_config.json` | app settings, device names |
| `dictation_stats.jsonl` | Stats → Dictation history (counts only) |
| `dictation_history/`, `test_cases/` | opt-in dictation history and your saved test cases (if you use them) |

Models aren't copied; `install.sh` downloads them:
- Parakeet (~600 MB), plus the same model as ONNX (~640 MB) for dictation word hints.
- `--with-enhance` adds Qwen2.5 7B (~4.3 GB).
- The voice model (~100 MB) is a button in the **Voices** page.

The built app isn't committed to git on purpose. It's a ~40 MB thin shell that points at *this* checkout's `venv`, with the path baked in at build time, so a copy built on one Mac won't run from another path. `install.sh` builds it in about a minute.

Summarization is deliberately **not** built in. Pipe `meeting_<ts>.transcript.txt` into whatever summarizer you prefer (Ollama, Claude, ChatGPT, a script of your own).

**The problem it solves.** A single-mic recorder (Voice Memos, QuickTime mic input) only captures *you* when you're wearing a headset, because the other person's voice goes straight to your headphones and never reaches the mic. EchoWrite also records what your computer *plays* (the call app's audio) on a separate stereo channel. It does that natively (a Core Audio tap on macOS 14.2+, WASAPI loopback on Windows), so your headset stays your normal output and the volume keys keep working. There's nothing to install or route.

```
Zoom/Meet --> headset (you hear it) ......... macOS system audio tap --> right channel (OTHERS)
your headset mic ................................................... --> left channel  (ME)
                                                                         |
                                                       recordings/meeting_<ts>.wav + .transcript.txt
```

## Quick install (Windows 10 / 11)

```powershell
git clone https://github.com/kamalGoku/EchoWrite.git
cd EchoWrite
install.cmd                  # or double-click install.cmd in File Explorer; -Model small for a ~0.5 GB Whisper model
```

`install.cmd` runs `install.ps1`, which:
1. installs Python 3.12 with winget if needed and creates `.\venv`;
2. downloads Parakeet ONNX (~640 MB; it transcribes both dictation and meetings) and a Whisper model as the alternative meeting engine (large-v3-turbo, ~1.6 GB); `-WithEnhance` also fetches the Enhance model (Qwen2.5 1.5B, ~1 GB);
3. adds **EchoWrite** to the Start menu and the desktop, and starts it.

EchoWrite lives in the **system tray** (bottom right, maybe under the ^ arrow) and has the same window as on the Mac. It records your mic and what the PC plays (WASAPI loopback, **no virtual audio driver**). To dictate, **hold Right Ctrl**, speak and let go. The global shortcuts are **Ctrl+Alt+Shift** + R / P / M / N (the Mac's ⌃⌥⌘), and the floating live transcript stays on top while you record. Windows asks once to let desktop apps use the microphone; allow it.

It's safe to re-run after `git pull`: it closes EchoWrite first and starts it again, and won't run during a recording.
- **Updating:** Settings → General → Updates in the app.
- **Uninstall:** `install.cmd -Uninstall` removes the shortcuts and login item and keeps your recordings.

Windows has the same features as the Mac: Enhance (Qwen2.5 1.5B on the CPU via llama.cpp: 19/20 targeted cases, 10/10 safety, ~0.6 s median), call detection and auto-record, matching the text around the cursor (UI Automation), muting the speakers while you dictate, warm-up after sleep, file import and dictation history. Details: [Windows port](docs/windows-port.md).

**Using an AI coding agent?** Ask it to "install EchoWrite". [AGENTS.md](AGENTS.md) tells it to detect the OS and run `install.sh` (Mac) or `install.cmd` (Windows).

## Output

For each recording you get these files in `recordings/`:

- **`meeting_<timestamp>.wav`**: stereo, 48 kHz, 16-bit (~0.7 GB per hour). Left = your mic, Right = system audio.
- **`meeting_<timestamp>.transcript.txt`**: the transcript. It starts with a `# YYYY-MM-DD HH:MM:SS` header line. Each line is tagged `ME:` or `OTHERS:` (or `NOTE:` for notes you typed) and stamped `[HH:MM:SS / MM:SS]` (wall clock + elapsed offset). With voice recognition on, others' lines carry the person: `OTHERS(Alex):`, or `OTHERS(Speaker 1):` for a voice you haven't named yet.
- **`meeting_<timestamp>.notes.txt`**: only if you added notes; same line format.
- **`meeting_<timestamp>.speakers.json`**: the voices heard on the Others channel (voiceprint, speech time, a sample clip), used to name them.

Imported files are saved as a mono WAV named after the original file, with a transcript next to it.

## Requirements

- macOS 14.2 or later (to record the other side of a call); tested on Apple Silicon, macOS 15+
- **Apple Silicon for the default Parakeet engine** (MLX). Use `--engine whisper` on Intel Macs.
- Python 3.12 (installed by `install.sh` via Homebrew)
- [Homebrew](https://brew.sh/)
- About 1–2 GB of free disk for ASR models (Parakeet ~600 MB, Whisper `large-v3-turbo` ~1.5 GB), plus 4.3 GB for dictation Enhance
- Dictation: ~1 GB RAM (Parakeet), ~4 GB with Enhance

`install.sh` does steps 1–2 below for you; the rest is reference for doing it by hand. System audio needs no setup: allow the System Audio Recording prompt on the first recording.

## One-time setup

### 1. Install ffmpeg

Parakeet uses it to decode audio for recordings longer than 10 minutes:

```bash
brew install ffmpeg
```

### 2. Install Python dependencies

```bash
cd EchoWrite/
/opt/homebrew/bin/python3.12 -m venv venv
./venv/bin/python -m pip install -r requirements.txt
```

The first time you run `record_meeting.py`, the default engine downloads Parakeet-TDT v2 (~600 MB), which is cached after that. Pass `--engine whisper` to use faster-whisper instead (~1.5 GB for `large-v3-turbo`, the Whisper default), or `--engine whisper --model small` for a smaller download.

### 3. Pick your mic

```bash
./venv/bin/python record_meeting.py
```

The first run lists audio devices and asks for your **mic**: your headset's microphone (look for the headset name with `(in=1)` or `(in=2)`). System audio is always what this computer plays, so there's nothing to pick.

The choice is saved to `meeting_config.json` by name, so a reboot that reorders devices won't break it. Press Ctrl+C after configuring if you don't want to record yet.

## Recording a meeting

You can record with the **app** (recommended for daily use) or the **CLI**. Both produce identical output.

### The app

```bash
./venv/bin/python echowrite_menubar.py      # or build EchoWrite.app, see below
```

A 🎙 item appears in the menu bar and the main window opens (turn that off in Settings to start quietly). The sidebar has **Recordings**, **Record**, **Stats**, **Dictation**, **Dictionary**, **Voices** and **Settings**.

- **Recordings**: every recording grouped by day, with its title, duration, transcript status and a *talk-share* bar (how much of the conversation was you).
  - **Search** titles **and full transcript text** (⌘F); results show the matching lines. Recordings you renamed by hand (e.g. `Client_Interview.txt`) are matched back to their WAV through the transcript's timestamp header, and the file name becomes the title.
  - **Open** one to read it as a conversation (You / Others) and **play the audio**: click any line to jump there, Space plays/pauses, speed goes from 1× to 2×, and "Follow" keeps the spoken line in view. From there you can also find within it, rename it (click the title), copy it, re-transcribe it, or move it to the Trash.
  - **Import** audio or video files (several at once; mp3, m4a, wav, mp4, mov, webm…). Each one is decoded locally to a WAV named after the file and transcribed, one after another. No ffmpeg is needed for this. A progress bar above the list shows each step and the files still waiting. When an import finishes, it opens. It's listed by when you imported it, with an **Imported** chip that shows the file's own date.
  - **Delete several at once**: click **Select** (or ⌘-click a row), ⇧-click for a range, ⌘A for all, then **Move to Trash** (or ⌫). Every file of each recording (audio, transcript, notes, renamed copies) goes to the macOS Trash, so you can restore it.
  - Recordings without a transcript get a **Transcribe** button, which runs `--transcribe-only` in the background. While a transcript is being made, its **Transcribing** chip shows the percentage done.
- **Notes while you record**: type in the Notes box on the Record view (or press ⌃⌥⌘N from any app to jump there) and press Enter. Each note is stamped with the current recording time and lands in the transcript at that moment, between what was said:
  ```
  [15:12:40 / 12:31] OTHERS: we can probably get it out by end of week
  [15:12:44 / 12:35] NOTE: Decision: ship Friday. I own the release checklist.
  [15:12:51 / 12:42] ME: okay, I'll take the checklist
  ```
  Notes are also saved as you go in `meeting_<ts>.notes.txt`, and they survive re-transcribing. In the CLI, type `n your note` + Enter.
  - **Fix a typo** with the ✎ pencil next to any note, either in the Notes list while recording or on the note card in the transcript afterwards. The fix is written into the actual `.transcript.txt` and the notes file, so it survives re-transcribing. Clear the text to delete the note. CLI: `e 2 corrected text` fixes note 2, `e 2` deletes it.
- **Voices: who said what among the others.** After transcription, EchoWrite tells the people on the Others channel apart by voice.
  - **Name a voice once.** A new voice shows up as *Speaker 1*. On the recording's **Voices** card, play a sample, type the name and Save. That relabels the transcript (`OTHERS(Alex): …`) and saves the voiceprint, so the next meeting with that person is labelled automatically.
  - **Live labels.** With the live preview on, people you've already named are labelled during the call (`ALEX` instead of `OTHERS`) as soon as they've said a sentence. For someone new, or someone labelled wrong, click their chip on a live line and type the name. The rest of the call uses it, and their voice is saved when the meeting ends.
  - **Fix and find.** Wrong person? **Rename** fixes it. Searching a person's name finds their meetings.
  - **Manage** saved voices on the **Voices** page (Forget removes one). Voiceprints are numbers describing a voice, not recordings, and they stay on your computer.

  This needs the voice model (TitaNet-large, ~100 MB), a one-time download on the Voices page. Your own mic channel is always `ME`; recognition only splits the Others channel.
- **Record**: a pre-flight checklist (mic connected? system audio available?), then a big timer, **live input level meters** for You and Others (with a warning if a channel stays silent), and the live transcript when it's turned on.
- **Stats**: recordings, hours, words, your talk share, hours per week and storage used. Dictation stats and history are on their own tabs.
- **Settings**: mic, system-audio-only, live preview, call detection, speaker echo removal, auto-stop, engine + model (with a one-click download for models not yet on disk), shortcuts, open at login and updates.

**Detect calls** (macOS 14.2+ and Windows, Settings → Recording, on by default): when Zoom, Teams, FaceTime, Slack, Webex, Discord, WhatsApp or a browser call starts using your microphone, a notification offers to record it; click it to start. Turn on **Record calls automatically** and EchoWrite starts by itself, then stops 15 s after the call app lets go of the mic. EchoWrite only checks *which* app holds the mic, never its audio.

**Global shortcuts** (work in any app, no Accessibility permission needed):

| Shortcut | Action |
|---|---|
| ⌃⌥⌘R | Start / stop recording |
| ⌃⌥⌘P | Pause / resume |
| ⌃⌥⌘M | Open the EchoWrite window |
| ⌃⌥⌘N | Add a note (jumps to the Notes box) |

**Auto-stop after silence** (default 15 min, set in Settings): if no audio is heard on any channel for that long, the recording stops and saves by itself, and the silent tail is trimmed from the WAV. Handy when you forget to hit Stop after a call.

The menu-bar menu still has everything for quick use:
- Start / Pause / Stop (the title shows `● MM:SS` / `⏸ MM:SS`)
- mic picker, plus system-audio-only and live-preview toggles
- recent recordings (they open in the window)
- Quit

Paused audio is *dropped*, not muted: the WAV leaves paused intervals out entirely and the timestamps stay accurate. Quit sends Stop, then detaches the recording subprocess so transcription finishes after the app exits.

### CLI

1. Run:
   ```bash
   ./venv/bin/python record_meeting.py
   ```
2. Press Enter to start. Have your meeting.
3. Type `p` then Enter at any time to pause, and `p` then Enter again to resume. Paused audio is dropped, not muted: the WAV leaves paused intervals out.
4. Press Enter on its own to stop.
5. Wait ~10–60 seconds for transcription.

The WAV and the transcript are written to `recordings/`. Pipe the transcript into your summarizer of choice; EchoWrite doesn't include one.

### Back-to-back meetings

Stop saves the recording in about a second, and EchoWrite is ready for the next one right away. The transcript is made in the background: the library shows it as *Transcribing…* and you get a "Transcript ready" notification. Several recordings can transcribe at once; each uses its own copy of the speech model (~1–2 GB of memory). A recording can't be deleted or re-transcribed until its transcript is done.

## Dictation (hold fn, type anywhere)

EchoWrite can also type for you in any app, fully offline. Turn it on in the **Dictation** page (or with the menu-bar item **Dictation (hold fn)**).

| Gesture | Does |
|---|---|
| Hold **fn**, speak, release | Push-to-talk: the text is pasted where your cursor is |
| Double-tap **fn** (or **fn Space**) | Hands-free; tap **fn** again to finish |
| **Esc** | Cancel |
| **⌃⌘V** / **⌃⌘C** | Paste / copy the last dictation again |
| **⌃⌘Z** | Undo the AI edit: replaces the last Enhance result with the plain text (within 2 min) |
| Triple-tap **fn** | Start / stop a meeting recording |

**Your own shortcuts, several at once:** on the **Dictation** page, click **Shortcuts → Add shortcut** and press the key(s). Any of them starts dictation, so add one per keyboard (fn on the MacBook, Left ⌥ on a Logitech). You can use:
- a modifier on either side (Left ⌃, Right ⌥…)
- a combination (Left ⌃ + Left ⌥)
- a modifier + key (⌥ Space)
- an F-key (F5)

All gestures work with it. On a Logitech or other external keyboard, macOS usually can't see fn, so pick another key.

- **One-time setup:** allow EchoWrite in **System Settings → Privacy & Security → Accessibility** (needed to see fn and to paste). Set **System Settings → Keyboard → "Press 🌐 key to" → Do Nothing** so the emoji picker doesn't pop up.
- **Quit other fn-based dictation apps**, or both would type.
- **Startup:** dictation is ready a few seconds after EchoWrite starts (~7 s with Enhance; ~15–20 s the very first time after an install, while the models are compiled for your Mac). The **Dictation** page shows "On — hold fn to dictate" when it is. The models are warmed again when your Mac wakes or you unlock the screen, so the first dictation of the morning is as quick as the rest.
- **Speech-to-text:** Parakeet transcribes on your Mac (~0.15 s for a 5 s phrase on an M1 Pro). Filler words are removed (turn **Remove filler words** off for verbatim), and "new line" / "new paragraph" insert breaks. A spoken list ("first…, second…, third…") becomes a numbered list.
- **Dictionary** page:
  - **Words** (names and terms such as Zoya, Siobhan, iOS) are added as chips. They steer the speech model itself: a second, hinted Parakeet pass (ONNX, CPU, in parallel, with no extra wait) proposes them. They replace a similar-looking misheard word ("Zoia" → "Zoya"), but never a real English word.
  - **Replacements** fix words the model mishears.
  - **Snippets** expand a spoken phrase ("my email" → you@example.com).
  - Every change saves at once.
- **Enhance** (**Dictation** page, off by default): a local AI model (Qwen2.5 7B, a one-time ~4.3 GB download) also fixes self-corrections ("Friday at 3, no actually 4" → "Friday at 4"), numbers, stutters and punctuation. It adds ~0.15–0.5 s per dictation and still runs 100% on your Mac. A guard checks every result: if the model answered your words instead of cleaning them ("Sure! Here is a poem…"), dropped a request you dictated, or echoed its own instructions, you get the rule-based text instead.
- **Style per app:** chats are casual (short messages lose the final period), email and everything else are formal; "very casual" also lowercases sentence starts. EchoWrite uses only the front app's name, nothing from its window.
- **Match the text around the cursor** (Accessibility on macOS, UI Automation on Windows): at paste time, EchoWrite reads only the text just before and after the cursor to fit the first letter's case, the spaces and the final period. That text is never stored and never read from password fields.
- **The pill:** while you dictate, a small dark pill at the bottom of the screen shows a live waveform of your voice (a red dot = hands-free), then a wave of dots while transcribing, then "✓ N words · 0.3s". It never takes focus, shows over full-screen apps, animates at your display's refresh rate and is hidden from screen sharing. Short start / stop / paste sounds (≤ 0.2 s, quiet) confirm each step.
- **Clipboard:** it's restored after each paste (a password manager's copied password is left cleared). By default nothing is stored except the last dictation, in memory.
- **Dictation history (opt-in):** under **Keep dictation history**, pick 1, 7 or 30 days to keep each dictation's audio and text on this Mac. **Stats → History** plays, copies or deletes them, and everything older is deleted automatically. **Off** deletes everything kept so far.
  - Did a dictation come out wrong? Click **Test case**, type what it should have pasted, and `./venv/bin/python tools/eval_enhance.py --test-cases` will score future changes against your own voice.
- **Stats → Dictation:** words dictated, words per minute, daily/weekly streaks, time saved vs typing, a 12-week activity heatmap (click a day for its details), the apps you dictate into, peak hours and latency. Only counts are kept (`dictation_stats.jsonl`), never what you said. **Keep stats** on the Dictation page turns it off; Stats → Reset stats clears it.

## Common flags

```bash
# Re-pick mic / system devices (e.g. after switching headsets)
./venv/bin/python record_meeting.py --reconfigure

# Live preview transcript (rough) while recording, every 2s.
# Reuses the main engine (Parakeet) by default; with --engine whisper, loads `whisper small`.
# The final transcript on disk is still the more accurate post-hoc pass with --model.
./venv/bin/python record_meeting.py --live

# Just transcribe an existing WAV (e.g. one from a different tool)
./venv/bin/python record_meeting.py --transcribe-only path/to/file.wav

# Import any audio/video file (decoded locally to a 48 kHz WAV, then transcribed)
./venv/bin/python record_meeting.py --import path/to/interview.m4a

# Use the Whisper engine instead of the Parakeet default
./venv/bin/python record_meeting.py --engine whisper                    # large-v3-turbo, the Whisper default
./venv/bin/python record_meeting.py --engine whisper --model large-v3   # most accurate, slowest
./venv/bin/python record_meeting.py --engine whisper --model small      # smaller download (~500 MB), CPU-friendly
./venv/bin/python record_meeting.py --engine whisper --model tiny       # very fast, less accurate

# Record only system audio, no mic (for podcasts, lectures, webinars)
./venv/bin/python record_meeting.py --system-only

# Stop and save automatically after 15 minutes of silence on all channels
./venv/bin/python record_meeting.py --auto-stop-minutes 15

# Multilingual Parakeet (25 European languages)
./venv/bin/python record_meeting.py --model mlx-community/parakeet-tdt-0.6b-v3

# Plain OTHERS: lines, no voice recognition
./venv/bin/python record_meeting.py --no-voices
```

Engine notes:
- **Parakeet-TDT v2** (default): `mlx-community/parakeet-tdt-0.6b-v2`, ~600 MB. It runs on the Apple Silicon GPU/Neural Engine via MLX, ~5× faster than Whisper on M-series chips. English only.
- **Parakeet-TDT v3**: `mlx-community/parakeet-tdt-0.6b-v3`, same speed, 25 languages. Download it once from Settings (or run with `HF_HUB_OFFLINE=0` the first time).
- **Whisper sizes** (faster-whisper, CPU int8): `tiny` (~75 MB) · `base` (~150 MB) · `small` (~500 MB) · `medium` (~1.5 GB) · `large-v3-turbo` (~1.5 GB, Whisper default) · `large-v3` (~3 GB). Multilingual, slower than Parakeet.

Both engines transcribe each channel separately, then merge by start time, so `ME:` and `OTHERS:` lines interleave in the order they were spoken.

## Troubleshooting

**Right channel is silent / transcript only has `ME:` lines**
Was anything playing? On a Mac, EchoWrite also needs System Audio Recording permission: System Settings → Privacy & Security → **Screen & System Audio Recording** → *System Audio Recording Only* → turn on **EchoWrite**, then record again. (macOS older than 14.2 can't record system audio at all.) On Windows, check that the call plays on your default output device.

**Left channel is silent**
The wrong mic was picked, or your headset's mic is muted at the OS level. Check System Settings → Sound → Input, then run `--reconfigure`.

**On speakers (no headset), the other side's words also show up as ME**
The mic hears your speakers. EchoWrite detects that and removes the other side's voice from your channel, in the transcript and in the live preview. You can set this in Settings → Recording → **Speaker echo removal**: Automatic / Always / Off. The WAV keeps the raw mic, so Re-transcribe also works on older recordings. Words you say *while* someone else talks can be partly lost, so a headset is still the best setup.

**"Transcription failed" with `FFmpeg is not installed or not in your PATH`**
Recordings over 10 minutes need ffmpeg (`brew install ffmpeg`). The recorder adds `/opt/homebrew/bin` and `/usr/local/bin` to its own PATH, because apps launched from the Dock don't inherit your shell's PATH. The WAV is kept, so you can re-transcribe it from the app or with `--transcribe-only`.

**Dictation: holding fn does nothing**
EchoWrite needs Accessibility permission. Go to System Settings → Privacy & Security → Accessibility → turn on **EchoWrite**, then **Dictation** page → **Retry**. If the app is ad-hoc signed, macOS silently drops this permission **after every rebuild** (`./install.sh`, `setup_app.py`); switch EchoWrite off and on again, or run `./tools/make_signing_identity.sh` once so it survives rebuilds. When running `echowrite_dictate.py` from a terminal, the terminal app needs the permission instead.

**Dictation: the first one after a long break feels slow**
Models are warmed when the Mac wakes and when you unlock the screen, and kept warm for an hour after the last use. If the pill appears but text takes a second or two, the Mac was probably still bringing the models back from disk; the next dictation is fast.

**Dictation: the emoji picker / input-source switcher pops up**
System Settings → Keyboard → "Press 🌐 key to" → **Do Nothing**.

**Dictation with a Bluetooth headset: a beep, then a delay before it listens**
This is normal for every Bluetooth headset. Dictating opens its mic, which switches it from music to call mode (~1–2 s, often with a beep). EchoWrite only shows *Listening* once the mic is really live. For instant dictation, set **Dictation** page → Microphone → **MacBook Pro Microphone**. The headset then stays in music mode (no beep, full-quality audio), and meetings can keep using the headset mic.

**Dictation types everything twice**
Another fn-dictation app is running. Quit it or change its shortcut.

**Dictation: fn does nothing on a Logitech / external keyboard**
Most third-party keyboards (Logitech, Keychron, …) handle fn inside the keyboard and never send it to macOS, so no app can see it.
- On the **Dictation** page, click **Shortcuts → Add shortcut** and press another key or combination (e.g. Left ⌥, or Left ⌃ + Left ⌥). Keep fn too: both work, and fn on the MacBook keyboard keeps working.
- Every gesture works the same with that key: hold, double-tap or key+Space for hands-free, triple-tap for a meeting.
- To check what a key sends, run `./venv/bin/python tools/keyprobe.py 20` from a terminal and press it. Seeing the raw level needs Input Monitoring for the terminal. On a Logitech MX keyboard, fn shows nothing at all.

**Enhance is on but nothing changes**
Short phrases (under 3 words) skip Enhance, and the model only changes what needs it. If the **Dictation** page shows a **Download** button next to Enhance, the model isn't on this Mac yet. Check `~/.echowrite_menubar.log` for `[dictation]` lines.

**Dictation is slower on one Mac than another**
Run the same fixed benchmark on both and compare: `./venv/bin/python tools/bench_dictation.py`. It prints:
- the chip, GPU cores, macOS/package versions, power source and busy processes;
- timings for an identical test sentence;
- your own dictations, split by how long the Mac was idle before (counts only).

Reference on an M1 Pro (16-core GPU): speech-to-text ~180 ms, Enhance ~450 ms. If only Enhance is slow, turn it off on that Mac.

**Bluetooth headset: recording takes a moment to start**
When you press Record, a Bluetooth headset switches from music mode to call mode so its mic can work, which takes about 1–2 s. EchoWrite waits for real mic audio before the timer starts (the app shows "● headset…"), so the recording begins with your voice. Music sounds lower quality while the mic is in use; that's Bluetooth, not EchoWrite.

**Recording ended with "padded with silence" / one side missing**
A device stopped mid-call (for example, the headset was unplugged). EchoWrite keeps the other channel and pads the missing one with silence instead of discarding it.

**Mic clipping (peaks at 1.0)**
Lower the input gain in System Settings → Sound → Input. It doesn't break transcription, but you'll get cleaner audio.

## Building `EchoWrite.app`

To launch EchoWrite from Spotlight or the Dock without keeping a terminal open (and to get reliable macOS notifications), bundle it with py2app:

```bash
./install.sh            # builds, signs and installs to /Applications (or: --build-only)
# by hand:
./venv/bin/python setup_app.py py2app && open dist/EchoWrite.app
```

`install.sh` copies the app into `/Applications`; by hand, drag `dist/EchoWrite.app` there.
- **Signing:** if you ran `./tools/make_signing_identity.sh` once, `install.sh` signs the app with that local identity, and Accessibility and Microphone permission survive rebuilds. Otherwise the app is ad-hoc signed and **macOS drops the Accessibility permission after every rebuild**: go to System Settings → Privacy & Security → Accessibility, switch EchoWrite off and on, then **Dictation** page → Retry.
- **Icon:** generated by `tools/make_icon.py` (output in `assets/`).
- **Dictation sounds:** synthesised from sine tones by `tools/make_sounds.py` (output in `assets/sounds/`).

The bundle is a thin shell (~40 MB). It ships only the app code (`rumps`, pyobjc + WebKit, sounddevice). The window UI is loaded from the project's `ui/` folder, and recording still runs as a subprocess of your project's `venv/bin/python record_meeting.py`. Bundling parakeet-mlx + numba + faster-whisper would push the `.app` past 1 GB; this way it stays small and the recording engine reuses what already works.

The project path is baked into the bundle via `LSEnvironment.ECHOWRITE_PROJECT_DIR`. **If you move the project folder, rebuild.**

First-launch caveats:
- **Gatekeeper warning**: right-click the `.app` → **Open** the first time (it isn't signed with an Apple Developer ID).
- **Mic permission prompt**: macOS asks for microphone access the first time you record from the bundled app. Grant it.
- **Dock icon only while the window is open**: EchoWrite starts as a menu-bar app (`LSUIElement=true`). Opening the window adds the Dock icon, the Cmd-Tab entry and the menus; closing it removes them again.

## Privacy note

**Meetings.** Everything is local: the audio file and transcript never leave your machine.

**Dictation** runs on this Mac too.
- The mic opens only while you hold fn (or while hands-free is on).
- The text goes straight into your app via the clipboard, and your previous clipboard is restored.
- By default EchoWrite stores no dictated text. The log and `dictation_stats.jsonl` hold counts only. If you turn on **dictation history**, audio and text are kept in `dictation_history/` on this Mac for the period you chose (gitignored, deleted automatically; Off deletes everything).
- Enhance's LLM runs locally: Qwen2.5 7B via MLX on a Mac, Qwen2.5 1.5B via llama.cpp on Windows.

**Call detection** reads only which app is using the microphone, through Core Audio's process list (Mac) or Windows' own "microphone in use" privacy records. It never reads that app's audio or windows.

**Network.** No cloud APIs are called. The app window is a local page (`ui/`) whose content-security policy blocks all network access. The only network calls EchoWrite ever makes are ones you ask for:
- Check for Updates (GitHub);
- model downloads, from `install.sh` or a **Download** button for a model you don't have yet. Transcription and Enhance models come from Hugging Face, the voice model from the sherpa-onnx GitHub releases.

**Your files.** Voiceprints of people you name are stored only in `echowrite_voices.json` on this Mac (gitignored); the **Voices** page → Forget deletes one. The `recordings/` folder and config files are gitignored. Meetings are personal data, so don't accidentally commit them. (If you wire up an external summarizer that calls a cloud LLM, the summarizer's privacy is your responsibility, not EchoWrite's.)

## File layout

```
EchoWrite/
├── record_meeting.py          # CLI: recording, import + transcription (the engine)
├── echowrite_menubar.py       # app controller: menu bar, recording subprocess, jobs, UI commands
├── echowrite_window.py        # main window: NSWindow + WKWebView + JS bridge
├── echowrite_library.py       # recordings index: pairing, transcript parsing, search, stats
├── echowrite_hotkey.py        # global hotkeys (Carbon RegisterEventHotKey)
├── echowrite_voices.py        # saved voices: name a voice, relabel transcript, voiceprints
├── echowrite_meetings.py      # call detection: which app holds the mic (identity only)
├── echowrite_dictate.py       # dictation daemon: fn gestures, mic, Parakeet, cleanup, Enhance, paste, history
├── echowrite_dictation.py     # app side of dictation: process service, recording pill, stats
├── echowrite_pill_host.py     # the dictation pill in its own process (shows over full-screen apps)
├── echowrite_update.py        # Check for Updates (git fetch / pull from GitHub)
├── echowrite_*_win.py         # Windows shell, window, pill and helpers
├── install.sh / install.ps1   # one-command setup / update (Mac / Windows)
├── tests/                     # test_dictation.py, test_core.py, … (no models needed)
├── tools/bench_dictation.py   # same-input speed benchmark to compare Macs
├── tools/eval_enhance.py      # Enhance eval (targeted + safety cases, --test-cases for your own)
├── tools/keyprobe.py          # shows what a key sends to macOS (is an external fn visible?)
├── tools/make_signing_identity.sh  # local code-signing identity (permissions survive rebuilds)
├── docs/windows-port.md       # Windows port: status and macOS → Windows mapping
├── ui/                        # window UI (index.html, styles.css, app.js), local only
│   └── fonts/                 # Google Sans Flex (SIL OFL 1.1, from google/fonts)
├── assets/                    # generated app icon + dictation sounds (tools/make_icon.py, tools/make_sounds.py)
├── data/                      # SCOWL English word list (word hints, styles)
├── setup_app.py               # py2app config for building EchoWrite.app
├── requirements.txt
├── README.md                  # this file
├── CONTRIBUTING.md            # developer guide (architecture, protocols, rules)
├── AGENTS.md                  # install instructions for AI coding agents
├── LICENSE                    # MIT
├── meeting_config.json        # device names, auto-generated (gitignored)
├── echowrite_settings.json    # app settings (gitignored)
├── echowrite_voices.json      # voiceprints of people you named (gitignored)
├── echowrite_dictionary.json  # dictation words, replacements + snippets (gitignored)
├── dictation_stats.jsonl      # per-dictation counts for Stats (gitignored)
├── dictation_history/         # opt-in dictation history, auto-deleted (gitignored)
├── test_cases/                # your saved Enhance test cases (gitignored)
├── dist/                      # py2app output (gitignored)
│   └── EchoWrite.app
└── recordings/                # output (gitignored)
    ├── meeting_<ts>.wav
    ├── meeting_<ts>.transcript.txt
    └── meeting_<ts>.speakers.json   # voices on the Others channel
```

## Contributing

Issues and pull requests are welcome. Start with [CONTRIBUTING.md](CONTRIBUTING.md): it covers the architecture, the recorder and dictation rules that must hold (never lose a recording, never send audio anywhere), and how to run the tests (`tests/test_dictation.py` and `tests/test_core.py` both end with `ALL OK`).

## Licence & credits

EchoWrite's code is released under the [MIT licence](LICENSE).

Bundled in this repository:

| What | Licence |
|---|---|
| Google Sans Flex font (`ui/fonts/`, from [google/fonts](https://github.com/google/fonts)) | SIL Open Font License 1.1 ([`ui/fonts/OFL.txt`](ui/fonts/OFL.txt)) |
| SCOWL English word list (`data/words_en.txt.gz`, size 70) | SCOWL licence ([`data/SCOWL-LICENSE.txt`](data/SCOWL-LICENSE.txt)) |

Downloaded on your machine by the installer or a Download button (not part of this repository; each keeps its own licence):

| Model / library | Used for | Licence |
|---|---|---|
| [NVIDIA Parakeet TDT 0.6B v2](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v2) (MLX conversion by mlx-community; int8 ONNX by sherpa-onnx) | speech-to-text (meetings + dictation) | CC BY 4.0 |
| [OpenAI Whisper](https://github.com/openai/whisper) via [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | speech-to-text fallback | MIT |
| [Qwen2.5-7B-Instruct](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct) (4-bit MLX) | dictation Enhance (optional) | Apache-2.0 |
| [Qwen2.5-1.5B-Instruct](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF) (Q4_K_M GGUF) via [llama-cpp-python](https://github.com/abetlen/llama-cpp-python) / [llama.cpp](https://github.com/ggml-org/llama.cpp) | dictation Enhance on Windows (optional) | Apache-2.0 (model), MIT (llama.cpp) |
| [Llama 3.2 3B Instruct](https://huggingface.co/meta-llama/Llama-3.2-3B-Instruct) (4-bit MLX) | older Enhance model, used only until Qwen is downloaded | Llama 3.2 Community License |
| NVIDIA TitaNet-large via [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) | voice recognition (optional) | CC BY 4.0 (model), Apache-2.0 (sherpa-onnx) |
| [parakeet-mlx](https://github.com/senstella/parakeet-mlx), [MLX](https://github.com/ml-explore/mlx), [mlx-lm](https://github.com/ml-explore/mlx-lm) | running the models on Apple Silicon | Apache-2.0 / MIT |
| [PyAV](https://github.com/PyAV-Org/PyAV) (a faster-whisper dependency) | decoding imported audio/video files | BSD-3-Clause |
| [pycaw](https://github.com/AndreMiras/pycaw) + [comtypes](https://github.com/enthought/comtypes) | Windows: muting the speakers while dictating, text around the cursor | MIT |
| [LiveKit Python SDK](https://github.com/livekit/python-sdks) (its WebRTC AudioProcessingModule, used offline) | speaker echo removal | Apache-2.0 (SDK), BSD-3-Clause (WebRTC) |

Thanks also to the open-source dictation community: ideas from the FreeFlow and SpeakoFlow projects shaped EchoWrite's Enhance safety checks.

Product names mentioned in this README are trademarks of their respective owners and are used only for identification and comparison.
