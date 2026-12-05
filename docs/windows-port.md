# EchoWrite on Windows — port plan and status

Started 2026-11-13. macOS stays the reference; every Windows change is behind
a platform check, and macOS behaviour must not change.

| Stage | What | Status |
|---|---|---|
| 1 | Meeting recorder, command line: mic + what the PC plays (WASAPI loopback via `soundcard`, no driver), Whisper transcription, `install.ps1`, CI on Windows | **done** — CI green; verified on a real Windows PC 2026-11-13 (ME + OTHERS transcripts) |
| 2 | Dictation daemon: hotkey, record, transcribe, paste (command line; no pill yet) | **done** — CI green; verified on a real Windows PC 2026-11-13 (Right Ctrl → text in Notepad) |
| 3a | Tray app (pystray) + the existing window UI (`ui/`, pywebview/WebView2) on the same app controller (`echowrite_shell_win` stands in for rumps) | **built** — CI builds the controller and runs end-to-end dictation through the tray app (tests/e2e_win_dictation.py); recording verified on the PC, dictation fix waiting for the PC test |
| 3b | Recording pill, toast notifications, global hotkeys (Ctrl+Alt+Shift + R/P/M/N), Start-menu entry, floating live transcript, call detection + auto-record, text around the cursor (UI Automation), mute while dictating (pycaw), tray badge | **built** — CI covers the live window, the text around the cursor (a real Notepad) and Parakeet meetings |
| 4 | Installer: `install.cmd` / `install.ps1` set up the venv + models, add Start-menu and desktop shortcuts, start the tray app, close a running one first, `-Uninstall`; autostart = Settings → Open at login. A frozen PyInstaller bundle (no Python checkout) | **installer done** (CI-tested); bundle not planned unless needed |

## macOS → Windows mapping

| Part | macOS | Windows |
|---|---|---|
| Other side's audio | Core Audio process tap (`SystemAudioTap`) | WASAPI loopback of the default speakers (`WindowsLoopbackStream`, `soundcard`) — same "mic is the clock" gap padding |
| Speech-to-text | Parakeet TDT v2 on MLX | dictation: **the same Parakeet as int8 ONNX via sherpa-onnx** (identical text on real dictations, ~120 ms for 3 s on 4 CPU threads; `--engine onnx`); meetings: the same ONNX Parakeet by default (cut at pauses with Silero VAD, ≤ 30 s pieces; closer to the Mac's transcripts than Whisper and ~10× faster), faster-whisper as the alternative |
| Enhance (LLM) | Qwen2.5 7B on mlx-lm | Qwen2.5 1.5B Instruct Q4_K_M on llama.cpp (`llama-cpp-python` CPU wheel, pinned by URL + hash) — same prompt/guard; CI runs `tests/eval_enhance_cpu.py` (19/20 targeted, 10/10 safety) |
| Dictation key listener | CGEventTap (`KeyTap`) | `SetWindowsHookEx(WH_KEYBOARD_LL)` via ctypes on its own thread; fn is invisible on Windows too — default Right Ctrl / Right Alt; same `Shortcut` / `Gestures` logic (pure Python, reuse) |
| Paste | NSPasteboard + ⌘V | Win32 clipboard (save/restore all formats; skip restoring "ExcludeClipboardContentFromMonitorProcessing") + `SendInput` Ctrl+V |
| Recording pill | AppKit non-activating panel | layered, click-through, topmost window (`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE`), excluded from capture with `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` |
| Menu bar + window | rumps + WKWebView | `pystray` tray icon + `pywebview` (Edge WebView2) loading the same `ui/`; bridge = `window.echowrite.call` shim over `pywebview.api` |
| Notifications | NSUserNotification (rumps) | Windows toast (`win11toast` or WinRT) |
| Permissions | Accessibility, Microphone, System Audio Recording | Microphone privacy toggle for desktop apps; no Accessibility equivalent needed for a keyboard hook |
| Install | `install.sh` + py2app | `install.ps1` + PyInstaller (stage 4) |

## Testing

- CI (`.github/workflows/ci.yml`, `windows-latest`): runs `install.ps1 -Model tiny`,
  `tests/test_core.py` with an end-to-end Whisper transcription, and the CLI.
  GitHub's Windows machines have no audio devices, so the loopback test only
  checks that the reader starts and stops cleanly.
- Real PC: `git pull`, `.\install.ps1`, record a call, send the
  output. Each stage lands with a short checklist in this file.

### Stage 1 checklist (real PC)

1. `powershell -ExecutionPolicy Bypass -File .\install.ps1`
2. `.\venv\Scripts\python record_meeting.py --live` → pick the mic, press Enter for *Windows system audio*
3. Play a YouTube video and talk for ~30 s, press Enter to stop
4. Expect `recordings\meeting_<time>.transcript.txt` with both `ME:` and `OTHERS:` lines
5. Repeat with a Bluetooth headset

### Stage 2 checklist (real PC)

1. `git pull` then `powershell -ExecutionPolicy Bypass -File .\install.ps1` (adds the ~640 MB dictation model)
2. `.\venv\Scripts\python echowrite_dictate.py`  → wait for `dictation ready`
3. Open Notepad, **hold Right Ctrl**, say a sentence, let go → the text appears; your clipboard is unchanged afterwards
4. Double-tap Right Ctrl → hands-free; tap again to finish. Esc cancels. Ctrl+Alt+V pastes the last dictation again
5. Right Ctrl + C (copy) and Right Ctrl + V (paste) still work normally
6. Optional: `--shortcut 164,32` (Left Alt + Space) or `--shortcut 116` (F5)

### Stage 3a checklist (real PC)

1. `git pull` then `powershell -ExecutionPolicy Bypass -File .\install.ps1 -NoModels` (adds pystray, Pillow, pywebview)
2. `.\venv\Scripts\pythonw.exe echowrite_menubar.py` → a purple EchoWrite icon appears in the tray and the window opens
3. In the window: Recordings list shows your earlier recordings; open one, play it
4. Record view → Start recording → talk / play a video → Stop → it saves and transcribes in the background
5. Settings → Dictation → turn on Dictation → hold Right Ctrl in Notepad → text appears
6. Close the window (it stays in the tray); tray menu → Open EchoWrite; tray menu → Quit
