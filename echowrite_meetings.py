"""Which apps are using the microphone right now, so EchoWrite can offer to
record a call when Zoom, Teams, FaceTime… open the mic.

  macOS 14.2+: Core Audio process objects (stdlib + ctypes + pyobjc; runs in the .app)
  Windows 10/11: the privacy "microphone in use" records Windows keeps per app
                 (HKCU CapabilityAccessManager ConsentStore — the same data that
                 lights the mic icon in the taskbar)

Only the *identity* of apps holding the microphone is read — no audio.
"""

from __future__ import annotations

import ctypes
import sys

# Calling apps (bundle-id prefixes; helpers like "com.google.Chrome.helper" match their parent).
MEETING_APPS = {
    "us.zoom.xos": "Zoom",
    "com.microsoft.teams2": "Microsoft Teams",
    "com.microsoft.teams": "Microsoft Teams",
    "com.apple.FaceTime": "FaceTime",
    "com.cisco.webexmeetingsapp": "Webex",
    "com.webex.meetingmanager": "Webex",
    "com.amazon.Chime": "Amazon Chime",
    "com.tinyspeck.slackmacgap": "Slack",
    "com.hnc.Discord": "Discord",
    "net.whatsapp.WhatsApp": "WhatsApp",
    "com.google.Chrome": "Google Chrome",
    "com.microsoft.edgemac": "Microsoft Edge",
    "com.apple.Safari": "Safari",
    "org.mozilla.firefox": "Firefox",
    "company.thebrowser.Browser": "Arc",
}

# Windows: the executable (NonPackaged) or package-family prefix (Store apps).
MEETING_APPS_WIN = {
    "zoom.exe": "Zoom",
    "ms-teams.exe": "Microsoft Teams", "teams.exe": "Microsoft Teams", "msteams_": "Microsoft Teams",
    "ciscocollabhost.exe": "Webex", "webex.exe": "Webex", "atmgr.exe": "Webex",
    "chime.exe": "Amazon Chime",
    "slack.exe": "Slack",
    "discord.exe": "Discord",
    "whatsapp.exe": "WhatsApp", "5319275a.whatsappdesktop_": "WhatsApp",
    "skype.exe": "Skype", "microsoft.skypeapp_": "Skype",
    "chrome.exe": "Google Chrome", "msedge.exe": "Microsoft Edge", "firefox.exe": "Firefox",
    "brave.exe": "Brave", "opera.exe": "Opera", "arc.exe": "Arc",
}
_MIC_KEY = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"

_ca = None


def _fc(s: str) -> int:
    return int.from_bytes(s.encode("ascii"), "big")


class _Addr(ctypes.Structure):
    _fields_ = [("mSelector", ctypes.c_uint32), ("mScope", ctypes.c_uint32), ("mElement", ctypes.c_uint32)]


def _lib():
    global _ca
    if _ca is None:
        ca = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
        ca.AudioObjectGetPropertyDataSize.argtypes = [ctypes.c_uint32, ctypes.POINTER(_Addr), ctypes.c_uint32,
                                                      ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        ca.AudioObjectGetPropertyDataSize.restype = ctypes.c_int32
        ca.AudioObjectGetPropertyData.argtypes = [ctypes.c_uint32, ctypes.POINTER(_Addr), ctypes.c_uint32,
                                                  ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
        ca.AudioObjectGetPropertyData.restype = ctypes.c_int32
        _ca = ca
    return _ca


def _get(obj: int, sel: str, ctype):
    ca, addr = _lib(), _Addr(_fc(sel), _fc("glob"), 0)
    val = ctype()
    size = ctypes.c_uint32(ctypes.sizeof(val))
    if ca.AudioObjectGetPropertyData(obj, ctypes.byref(addr), 0, None, ctypes.byref(size), ctypes.byref(val)) != 0:
        return None
    return val


def _bundle_id(obj: int) -> str:
    ref = _get(obj, "pbid", ctypes.c_void_p)              # kAudioProcessPropertyBundleID (CFStringRef)
    if ref is None or not ref.value:
        return ""
    try:
        import objc
        s = str(objc.objc_object(c_void_p=ref.value))
        ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation").CFRelease(ctypes.c_void_p(ref.value))
        return s
    except Exception:  # noqa: BLE001
        return ""


def _win_apps_using_mic() -> list[tuple[int, str]]:
    """Windows: [(-1, app key)] — exe name (lowercase) for desktop apps, the
    package family name for Store apps — whose microphone use hasn't ended
    (LastUsedTimeStop == 0). No pids: the registry keeps none."""
    import winreg
    out: list[tuple[int, str]] = []

    def in_use(k) -> bool:
        try:
            start = winreg.QueryValueEx(k, "LastUsedTimeStart")[0]
            stop = winreg.QueryValueEx(k, "LastUsedTimeStop")[0]
            return bool(start) and stop == 0
        except OSError:
            return False

    try:
        root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _MIC_KEY)
    except OSError:
        return out
    with root:
        i = 0
        while True:
            try:
                name = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            with winreg.OpenKey(root, name) as k:
                if name == "NonPackaged":       # desktop apps: one subkey per exe path, '\' written as '#'
                    j = 0
                    while True:
                        try:
                            sub = winreg.EnumKey(k, j)
                        except OSError:
                            break
                        j += 1
                        with winreg.OpenKey(k, sub) as sk:
                            if in_use(sk):
                                out.append((-1, sub.replace("#", "\\").lower()))
                elif in_use(k):
                    out.append((-1, name.lower()))
    return out


def apps_using_mic() -> list[tuple[int, str]]:
    """[(pid, bundle id)] of processes with a running input stream (macOS), or
    [(-1, exe path / package)] (Windows). [] elsewhere or before macOS 14.2 —
    never raises."""
    if sys.platform == "win32":
        try:
            return _win_apps_using_mic()
        except Exception:  # noqa: BLE001 — detection is a nicety
            return []
    if sys.platform != "darwin":
        return []
    try:
        ca, addr = _lib(), _Addr(_fc("prs#"), _fc("glob"), 0)   # kAudioHardwarePropertyProcessObjectList
        size = ctypes.c_uint32(0)
        if ca.AudioObjectGetPropertyDataSize(1, ctypes.byref(addr), 0, None, ctypes.byref(size)) != 0 or not size.value:
            return []
        n = size.value // 4
        ids = (ctypes.c_uint32 * n)()
        if ca.AudioObjectGetPropertyData(1, ctypes.byref(addr), 0, None, ctypes.byref(size), ids) != 0:
            return []
        out = []
        for obj in ids:
            running = _get(obj, "piri", ctypes.c_uint32)           # kAudioProcessPropertyIsRunningInput
            if running is None or not running.value:
                continue
            pid = _get(obj, "ppid", ctypes.c_int32)                # kAudioProcessPropertyPID
            out.append((int(pid.value) if pid is not None else -1, _bundle_id(obj)))
        return out
    except Exception:  # noqa: BLE001 — detection is a nicety
        return []


def meeting_app(using: list[tuple[int, str]], exclude_pids: set[int] = frozenset()) -> str | None:
    """The calling app's name if one of them holds the mic (helpers count for
    their parent app), else None."""
    for pid, bid in using:
        if pid in exclude_pids or not bid:
            continue
        exe = bid.rsplit("\\", 1)[-1].lower()            # Windows: an exe path or a package family name
        for key, name in MEETING_APPS_WIN.items():
            if exe == key or (key.endswith("_") and bid.lower().startswith(key)):
                return name
        for prefix, name in MEETING_APPS.items():
            if bid == prefix or bid.startswith(prefix + "."):
                return name
    return None
