"""
Check for Updates: EchoWrite runs from its git checkout, so an update is
new commits on GitHub's main branch. Stdlib only (the .app bundle has no
third-party packages).

    check(project)  -> what's new (fetches; network only when the user asks)
    plan(project)   -> what applying it needs: pip? rebuild the .app?

Applying runs as a detached job (echowrite_menubar._apply_update): `git pull
--ff-only`, then either `./install.sh --relaunch` (app files changed: rebuild,
reinstall, relaunch) or just pip + restarting dictation and the window.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

BRANCH = "main"
# Files baked into the .app bundle (setup_app.py "includes" + the entry
# point + bundle config): if any changes, the app must be rebuilt.
APP_FILES = ("echowrite_menubar.py", "echowrite_window.py", "echowrite_library.py",
             "echowrite_hotkey.py", "echowrite_voices.py",
             "echowrite_dictation.py", "echowrite_pill_host.py", "echowrite_update.py", "echowrite_meetings.py", "setup_app.py", "assets/")


def _git(project: Path, *args: str, timeout: float = 30) -> subprocess.CompletedProcess:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")     # never hang on a credential prompt
    path = env.get("PATH", "")
    for d in ("/opt/homebrew/bin", "/usr/local/bin"):   # Dock launches get a minimal PATH
        if d not in path.split(os.pathsep):
            path = f"{path}{os.pathsep}{d}" if path else d
    env["PATH"] = path
    return subprocess.run(["git", "-C", str(project), *args], capture_output=True, text=True,
                          timeout=timeout, env=env)


def current_version(project: Path) -> str:
    try:
        r = _git(project, "rev-parse", "--short", "HEAD", timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def check(project: Path) -> dict:
    """{"available", "count", "commits": [{sha, subject, when}], "current",
    "latest", "dirty", "error"} — never raises."""
    out = {"available": False, "count": 0, "commits": [], "current": current_version(project),
           "latest": "", "dirty": False, "error": None}
    try:
        if not (project / ".git").exists():
            out["error"] = "This copy wasn't installed with git clone, so it can't update itself."
            return out
        branch = _git(project, "rev-parse", "--abbrev-ref", "HEAD", timeout=5).stdout.strip()
        if branch != BRANCH:
            out["error"] = f"On branch {branch!r} — updates follow {BRANCH}. Switch back with git checkout {BRANCH}."
            return out
        f = _git(project, "fetch", "--quiet", "origin", BRANCH, timeout=45)
        if f.returncode != 0:
            msg = (f.stderr or f.stdout).strip().splitlines()
            out["error"] = "Couldn't reach GitHub" + (f": {msg[-1][:160]}" if msg else "") + \
                ". Check your internet connection (and that git can sign in to GitHub)."
            return out
        out["latest"] = _git(project, "rev-parse", "--short", f"origin/{BRANCH}", timeout=5).stdout.strip()
        n = _git(project, "rev-list", "--count", f"HEAD..origin/{BRANCH}", timeout=5).stdout.strip()
        out["count"] = int(n or 0)
        out["available"] = out["count"] > 0
        if out["available"]:
            log = _git(project, "log", "--format=%h%x09%s%x09%cr", "-n", "12", f"HEAD..origin/{BRANCH}", timeout=5)
            for line in log.stdout.splitlines():
                sha, _, rest = line.partition("\t")
                subject, _, when = rest.partition("\t")
                out["commits"].append({"sha": sha, "subject": subject, "when": when})
        ahead = _git(project, "rev-list", "--count", f"origin/{BRANCH}..HEAD", timeout=5).stdout.strip()
        if int(ahead or 0) and out["available"]:
            out["error"] = "This copy has local commits that aren't on GitHub — update it by hand (git pull)."
        out["dirty"] = bool(_git(project, "status", "--porcelain", "--untracked-files=no", timeout=10).stdout.strip())
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        out["error"] = f"Update check failed: {e}"
    return out


def plan(project: Path) -> dict:
    """What applying the fetched update needs (call after check())."""
    r = _git(project, "diff", "--name-only", f"HEAD..origin/{BRANCH}", timeout=10)
    files = [f for f in r.stdout.splitlines() if f]
    return {
        "files": files,
        "rebuild": any(f == a or f.startswith(a) for f in files for a in APP_FILES),
        "pip": "requirements.txt" in files,
    }
