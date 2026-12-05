<#
Keep this file plain ASCII: Windows PowerShell 5.1 reads BOM-less scripts as ANSI.

EchoWrite installer for Windows - run from the repo folder (double-click install.cmd,
or from PowerShell):

    powershell -ExecutionPolicy Bypass -File .\install.ps1

Installs the EchoWrite app: the meeting recorder (your mic + what the PC plays, WASAPI
loopback, no virtual audio driver) and dictation (hold Right Ctrl, speak, the text is
typed), as a tray app with the same window as on the Mac.

  1. Python 3.12 (installed with winget if it's missing)
  2. .\venv with requirements.txt (the Windows subset is chosen automatically)
  3. Speech models: Parakeet ONNX for dictation (~640 MB) and Whisper for meetings
     (large-v3-turbo, ~1.6 GB; -Model small = ~0.5 GB)
  4. The app: Start-menu and desktop shortcuts "EchoWrite", then starts it

Options:
  -Model <name>        Whisper model to download: large-v3-turbo (default), small, base, tiny
  -NoModels            skip the model download
  -WithEnhance         also download the Enhance model (Qwen2.5 1.5B, ~1 GB)
  -NoDesktopShortcut   only the Start-menu shortcut
  -NoLaunch            don't start EchoWrite at the end
  -Uninstall           remove the shortcuts and the login item (keeps recordings and settings)
Safe to re-run (e.g. after git pull): every step skips what's already done, and a
running EchoWrite is closed first and started again at the end.
#>
param(
    [string]$Model = "large-v3-turbo",
    [switch]$NoModels,
    [switch]$WithEnhance,
    [switch]$NoDesktopShortcut,
    [switch]$NoLaunch,
    [switch]$Uninstall
)
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot
$env:PYTHONUTF8 = "1"

function Say($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Warn($msg) { Write-Host "!! $msg" -ForegroundColor Yellow }

if (-not $IsWindows -and $env:OS -ne "Windows_NT") { throw "install.ps1 is for Windows. On a Mac use ./install.sh" }

$StartMenuLnk = Join-Path ([Environment]::GetFolderPath("Programs")) "EchoWrite.lnk"
$DesktopLnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "EchoWrite.lnk"

function Get-ProcessTree([int]$Root) {
    $all = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
    $tree = @($all | Where-Object { $_.ProcessId -eq $Root })
    $frontier = @($Root)
    while ($frontier.Count) {
        $kids = @($all | Where-Object { $frontier -contains $_.ParentProcessId -and $_.ProcessId -ne $_.ParentProcessId })
        $tree += $kids
        $frontier = @($kids | ForEach-Object { $_.ProcessId })
    }
    return $tree
}

function Stop-EchoWrite {
    # The running app (its PID file) with its dictation / recorder children:
    # pip can't replace files a running Python holds open.
    $pidFile = Join-Path $PSScriptRoot ".echowrite_app.pid"
    if (-not (Test-Path $pidFile)) { return $false }
    $appPid = 0
    if (-not [int]::TryParse((Get-Content $pidFile -Raw).Trim(), [ref]$appPid)) { return $false }
    $tree = @(Get-ProcessTree $appPid | Where-Object { $_.Name -match "python" })
    if (-not $tree.Count) { Remove-Item $pidFile -Force -ErrorAction SilentlyContinue; return $false }
    if ($tree | Where-Object { $_.CommandLine -match "record_meeting" }) {
        throw "A recording or transcription is running in EchoWrite - let it finish (or stop it), then run the installer again."
    }
    & taskkill /PID $appPid /T /F | Out-Null
    Start-Sleep -Milliseconds 800
    Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
    return $true
}

if ($Uninstall) {
    Say "Removing EchoWrite shortcuts and login item"
    [void](Stop-EchoWrite)
    foreach ($l in @($StartMenuLnk, $DesktopLnk)) { if (Test-Path $l) { Remove-Item $l -Force; Write-Host "   removed $l" } }
    Remove-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "EchoWrite" -ErrorAction SilentlyContinue
    Write-Host "Recordings, settings and models are kept. Delete this folder to remove everything."
    exit 0
}
$wasRunning = Stop-EchoWrite
if ($wasRunning) { Write-Host "closed the running EchoWrite (it starts again at the end)" }

Say "Python 3.12"
function Find-Python {
    foreach ($cand in @(@("py", "-3.12"), @("python3.12"), @("python"))) {
        $exe = $cand[0]; $args_ = @($cand | Select-Object -Skip 1)
        if (Get-Command $exe -ErrorAction SilentlyContinue) {
            $ver = & $exe @args_ -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
            # Leading comma: return the string[] as one object (PowerShell unrolls arrays).
            if ($LASTEXITCODE -eq 0 -and $ver -eq "3.12") { return ,([string[]](@($exe) + $args_)) }
        }
    }
    return $null
}
$py = Find-Python
if (-not $py) {
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Write-Host "Installing Python 3.12 with winget (may ask for permission)..."
        winget install --id Python.Python.3.12 -e --accept-package-agreements --accept-source-agreements --silent
        $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
        $py = Find-Python
    }
    if (-not $py) { throw "Python 3.12 is needed: install it from https://www.python.org/downloads/ (tick 'Add to PATH'), then re-run." }
}
Write-Host "using $($py -join ' ')"

Say "Python environment (.\venv)"
$venvPy = Join-Path $PSScriptRoot "venv\Scripts\python.exe"
$ok = $false
if (Test-Path $venvPy) {
    $v = & $venvPy -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
    $ok = ($LASTEXITCODE -eq 0 -and $v -eq "3.12")
}
if (-not $ok) {
    if (Test-Path venv) { Remove-Item -Recurse -Force venv }
    $exe = $py[0]; $rest = @($py | Select-Object -Skip 1)
    & $exe @rest -m venv venv
    if ($LASTEXITCODE -ne 0) { throw "couldn't create the venv" }
}
& $venvPy -m pip install -q --upgrade pip
& $venvPy -m pip install -q -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw "pip install failed - see the messages above" }
& $venvPy -c "import faster_whisper, sounddevice, soundfile, soundcard, sherpa_onnx, llama_cpp; print('dependencies OK')"
if ($LASTEXITCODE -ne 0) { throw "a dependency didn't import - see the messages above" }

if (-not $NoModels) {
    Say "Dictation speech model (Parakeet TDT v2, ONNX, ~640 MB, one-time)"
    & $venvPy -c @"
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
"@
    if ($LASTEXITCODE -ne 0) { throw "dictation model download failed" }

    Say "Whisper model '$Model' for meeting transcripts (one-time download, cached in your user folder)"
    $repo = @{ "large-v3-turbo" = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"; "large-v3" = "Systran/faster-whisper-large-v3";
               "medium" = "Systran/faster-whisper-medium"; "small" = "Systran/faster-whisper-small";
               "base" = "Systran/faster-whisper-base"; "tiny" = "Systran/faster-whisper-tiny" }[$Model]
    if (-not $repo) { throw "unknown model '$Model' (large-v3-turbo, large-v3, medium, small, base, tiny)" }
    & $venvPy -c "import sys; from huggingface_hub import snapshot_download; snapshot_download(sys.argv[1]); print('  ', sys.argv[1])" $repo
    if ($LASTEXITCODE -ne 0) { throw "model download failed" }

    if ($WithEnhance) {
        Say "Enhance model (Qwen2.5 1.5B Instruct, GGUF, ~1 GB, one-time)"
        & $venvPy -c "from huggingface_hub import hf_hub_download; print('  ', hf_hub_download('Qwen/Qwen2.5-1.5B-Instruct-GGUF', 'qwen2.5-1.5b-instruct-q4_k_m.gguf'))"
        if ($LASTEXITCODE -ne 0) { throw "Enhance model download failed" }
    }
}

Say "EchoWrite app (Start menu + desktop shortcut)"
$pythonw = Join-Path $PSScriptRoot "venv\Scripts\pythonw.exe"
$ico = Join-Path $PSScriptRoot "assets\echowrite_win.ico"
& $venvPy -c "import echowrite_win; echowrite_win.ensure_icon()"
if ($LASTEXITCODE -ne 0) { Warn "couldn't make the icon - the shortcuts get Python's icon"; $ico = $pythonw }
$shell = New-Object -ComObject WScript.Shell
$links = @($StartMenuLnk)
if (-not $NoDesktopShortcut) { $links += $DesktopLnk }
foreach ($l in $links) {
    $lnk = $shell.CreateShortcut($l)
    $lnk.TargetPath = $pythonw
    $lnk.Arguments = '"' + (Join-Path $PSScriptRoot "echowrite_menubar.py") + '"'
    $lnk.WorkingDirectory = $PSScriptRoot
    $lnk.IconLocation = "$ico,0"
    $lnk.Description = "EchoWrite - local meeting recorder and dictation"
    $lnk.Save()
    Write-Host "   $l"
}

if (-not $NoLaunch) {
    Start-Process -FilePath $pythonw -ArgumentList ('"' + (Join-Path $PSScriptRoot "echowrite_menubar.py") + '"') -WorkingDirectory $PSScriptRoot
    Write-Host "   started EchoWrite - look for its icon in the system tray (bottom right, maybe under ^)"
}

Say "Done."
@"
  Open EchoWrite from the Start menu or the desktop shortcut. It lives in the system tray
  (bottom right, maybe under the ^ arrow): right-click it for Record / Dictation / Open EchoWrite.
  Settings > General > Open at login starts it with Windows.

  Dictation: hold Right Ctrl in any app, speak, let go - the text is typed there.
  Double-tap Right Ctrl = hands-free (tap again to finish), Esc cancels, Ctrl+Alt+V pastes the last one.

  Windows asks once to allow microphone access for Python - allow it
  (Settings > Privacy & security > Microphone > "Let desktop apps access your microphone").

  Updating: in EchoWrite, Settings > General > Updates (or: git pull, then run install.cmd again).

  Command line (optional):
"@ | Write-Host
$m = if ($Model -ne "large-v3-turbo") { " --model $Model" } else { "" }
@"
      .\venv\Scripts\python record_meeting.py$m              record a meeting (Enter stops)
      .\venv\Scripts\python record_meeting.py --transcribe-only recordings\<file>.wav$m
      .\venv\Scripts\python echowrite_dictate.py               dictation without the app
"@ | Write-Host
