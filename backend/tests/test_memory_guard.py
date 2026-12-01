from app.services import memory_guard


def test_trim_never_raises_and_reports_sizes():
    junk = [bytearray(1024 * 1024) for _ in range(30)]
    del junk
    r = memory_guard.trim()
    assert set(r) == {"before", "after"}
    if r["before"] is not None:          # Linux: sizes are real numbers
        assert isinstance(r["after"], int)


def test_trim_survives_a_missing_libc(monkeypatch):
    import ctypes
    monkeypatch.setattr(ctypes, "CDLL", lambda *a, **k: (_ for _ in ()).throw(OSError("no libc")))
    assert "before" in memory_guard.trim()


def test_guard_is_off_during_tests():
    from app.config import settings
    assert settings.memory_guard_enabled is False
