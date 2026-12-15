"""Shared fakes: a mocked Win32 layer and a .lnk builder for PC-control tests."""

from __future__ import annotations

import struct


class FakeWin:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.wins = [
            {"hwnd": 1, "title": "app.py - Visual Studio Code", "pid": 10, "process": "Code.exe", "minimized": False},
            {"hwnd": 2, "title": "Spotify Premium", "pid": 11, "process": "Spotify.exe", "minimized": False},
            {"hwnd": 3, "title": "Inbox - Outlook", "pid": 12, "process": "OUTLOOK.EXE", "minimized": True},
            {"hwnd": 4, "title": "Notes - Obsidian", "pid": 13, "process": "Obsidian.exe", "minimized": False},
        ]
        self.fg, self.vol, self.vol_ok, self.clip, self.caps = 1, 0.5, True, "copied text", 0

    def windows(self):
        return [dict(w) for w in self.wins]

    def foreground(self):
        return self.fg

    def info(self, h):
        return next(dict(w) for w in self.wins if w["hwnd"] == h)

    def focus(self, h):
        self.calls.append(("focus", h))
        return True

    def close(self, h):
        self.calls.append(("close", h))
        return True

    def minimize(self, h):
        self.calls.append(("min", h))
        return True

    def restore(self, h):
        self.calls.append(("restore", h))
        return True

    def vk(self, c):
        self.calls.append(("vk", c))

    def vol_get(self):
        return self.vol if self.vol_ok else None

    def vol_set(self, v):
        if not self.vol_ok:
            return False
        self.vol = v
        return True

    def clip_get(self):
        return self.clip

    def clip_set(self, t):
        self.clip = t

    def lock(self):
        self.calls.append(("lock",))
        return True

    def sysinfo(self):
        return {"uptime": "1h 0m", "gpu": ["Fake GPU"]}

    def capture(self, region, max_side):
        self.caps += 1
        self.calls.append(("capture", region))
        return 2, 1, bytes([0, 0, 255, 255, 0, 255, 0, 255])


def make_lnk(target: str = "", args: str = "", idlist: bytes = b"") -> bytes:
    flags, body = 0x80, b""
    if idlist:
        flags |= 0x1
        body += struct.pack("<H", len(idlist)) + idlist
    if target:
        flags |= 0x2
        vol = struct.pack("<IIII", 17, 3, 0, 16) + b"\0"
        lbp = target.encode("latin-1") + b"\0"
        lbo = 0x1C + len(vol)
        cso = lbo + len(lbp)
        li_body = vol + lbp + b"\0"
        body += struct.pack("<IIIIIII", 0x1C + len(li_body), 0x1C, 1, 0x1C, lbo, 0, cso) + li_body
    if args:
        flags |= 0x20
        body += struct.pack("<H", len(args)) + args.encode("utf-16-le")
    head = struct.pack("<I", 0x4C) + bytes.fromhex("0114020000000000c000000000000046") + struct.pack("<I", flags)
    return head + b"\0" * (76 - len(head)) + body + struct.pack("<I", 0)
