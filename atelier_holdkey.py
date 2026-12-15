"""Hold-to-talk on the orb hotkey (#13): a short press keeps the old toggle; holding the key past
HOLD_MS starts listening from any app and letting go sends what was said.

RegisterHotKey only reports the press, so after it fires we poll the key's state until it is released.
Windows-only key polling is guarded; the decision logic (watch) is plain Python and testable anywhere.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Callable

HOLD_MS = 350
POLL_S = 0.03
MAX_HOLD_S = 60.0
_BUSY = threading.Lock()


def key_down(vk: int) -> bool:
    if os.name != "nt":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.user32.GetAsyncKeyState(int(vk)) & 0x8000)
    except Exception:
        return False


def watch(is_down: Callable[[], bool], on_tap: Callable[[], None], on_hold: Callable[[], None], on_release: Callable[[], None],
          *, hold_ms: int = HOLD_MS, poll: float = POLL_S, max_s: float = MAX_HOLD_S,
          sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> str:
    """Follow one key press to its release. Returns 'tap', 'hold' or 'timeout'."""
    t0 = clock()
    held = False
    while True:
        el = clock() - t0
        if not is_down():
            if held:
                on_release()
                return "hold"
            on_tap()
            return "tap"
        if not held and el * 1000 >= hold_ms:
            held = True
            on_hold()
        if el >= max_s:
            if held:
                on_release()
            else:
                on_tap()
            return "timeout"
        sleep(poll)


def start(vk: int, on_tap: Callable[[], None], on_hold: Callable[[], None], on_release: Callable[[], None]) -> bool:
    """Run watch() for the hotkey's key on a helper thread. False (and an immediate tap) when one is already running
    or the key state can't be read."""
    if os.name != "nt":
        on_tap()
        return False
    if not _BUSY.acquire(blocking=False):
        return False

    def run() -> None:
        try:
            watch(lambda: key_down(vk), on_tap, on_hold, on_release)
        finally:
            _BUSY.release()

    threading.Thread(target=run, daemon=True, name="atelier-holdkey").start()
    return True
