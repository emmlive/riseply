"""Gives memory back to the operating system.

The server runs on a 512 MB plan. Python frees objects quickly but often keeps
the freed pages inside its own heap, so memory climbs with every resume built,
every job scored and every search, and never comes back down until Render
restarts the app. Render's memory graph showed exactly that: a staircase up to
100% over an hour of normal use, then a restart.

glibc can hand those unused pages back (malloc_trim). This runs a garbage
collection and a trim after heavy work and on a slow timer. It changes no
behavior; it only returns memory that nothing is using."""
import gc
import threading
import time

from app.config import settings

CHECK_EVERY = 90          # seconds between looks
TRIM_ABOVE_MB = 200       # only bother once the process is this big


def rss_mb() -> int | None:
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024)
    except OSError:
        pass
    return None


def trim() -> dict:
    """Collect garbage and return freed heap pages to the OS. Never raises."""
    before = rss_mb()
    try:
        gc.collect()
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except Exception:           # not glibc (macOS, Windows, musl): nothing to trim
        pass
    after = rss_mb()
    return {"before": before, "after": after}


def _loop() -> None:
    while True:
        time.sleep(CHECK_EVERY)
        try:
            now = rss_mb()
            if now is not None and now >= TRIM_ABOVE_MB:
                r = trim()
                if r["before"] and r["after"] is not None and r["before"] - r["after"] >= 20:
                    print(f"[mem] trimmed {r['before']}MB -> {r['after']}MB")
        except Exception as e:  # never let the guard die
            print(f"[memory-guard] {type(e).__name__}: {e}")


def start() -> None:
    if not settings.memory_guard_enabled:
        return
    threading.Thread(target=_loop, name="memory-guard", daemon=True).start()
