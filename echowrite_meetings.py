"""Which apps are using the microphone right now (macOS 14.2+ Core Audio
process objects), so EchoWrite can offer to record a call when Zoom, Teams,
FaceTime… open the mic. Stdlib + ctypes + pyobjc only (runs in the .app).

Only the *identity* of apps holding an input stream is read — no audio.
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


def apps_using_mic() -> list[tuple[int, str]]:
    """[(pid, bundle id)] of processes with a running input stream. [] off macOS
    or before 14.2 (no process objects) — never raises."""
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
        for prefix, name in MEETING_APPS.items():
            if bid == prefix or bid.startswith(prefix + "."):
                return name
    return None
