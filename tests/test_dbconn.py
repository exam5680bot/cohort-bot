"""اختبارات غلاف Turso: أهمها rowcount، اللي من غيره مسح كود الدعوة بيقع في الإنتاج."""
from __future__ import annotations

import io
import json

import pytest

from bot import dbconn


class _FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _install(monkeypatch, payload: dict) -> None:
    def fake_urlopen(request, timeout=None):
        return _FakeResponse(json.dumps(payload).encode())

    monkeypatch.setattr(dbconn.urllib.request, "urlopen", fake_urlopen)


def _ok(affected: int) -> dict:
    return {
        "results": [
            {
                "type": "ok",
                "response": {
                    "type": "execute",
                    "result": {"cols": [], "rows": [], "affected_row_count": affected},
                },
            }
        ]
    }


def test_cursor_exposes_rowcount_for_updates(monkeypatch):
    _install(monkeypatch, _ok(1))
    conn = dbconn.TursoConn("libsql://example.turso.io", "token")
    cur = conn.execute("UPDATE invites SET used_by=? WHERE code=?", (7, "ABC"))
    assert cur.rowcount == 1
    assert cur.fetchone() is None


def test_cursor_rowcount_zero_when_nothing_matched(monkeypatch):
    _install(monkeypatch, _ok(0))
    conn = dbconn.TursoConn("libsql://example.turso.io", "token")
    assert conn.execute("DELETE FROM users WHERE user_id=?", (1,)).rowcount == 0


def test_turso_error_is_raised(monkeypatch):
    _install(monkeypatch, {"results": [{"type": "error", "error": {"message": "boom"}}]})
    conn = dbconn.TursoConn("libsql://example.turso.io", "token")
    with pytest.raises(dbconn.RemoteError):
        conn.execute("SELECT 1")
