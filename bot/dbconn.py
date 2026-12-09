"""اتصال قاعدة البيانات في وضعين:

- ملف SQLite محلي (زي الأول، للدوكر وللتشغيل على أي سيرفر عادي).
- Turso (libSQL) عبر HTTPS، للسيرفرات اللي ملهاش قرص دايم (Vercel).

الغلاف هنا بيقلّد الجزء الصغير اللي بنستخدمه من sqlite3.Connection
(execute / executescript / commit / close) عشان باقي الكود ما يتغيرش.
"""
from __future__ import annotations

import base64
import json
import sqlite3
import urllib.error
import urllib.request

TURSO_TIMEOUT = 30


class RemoteError(RuntimeError):
    """مشكلة في الاتصال بقاعدة البيانات البعيدة."""


class Cursor:
    """نفس الشكل اللي الكود مستنيه من مؤشر sqlite3."""

    def __init__(
        self,
        rows: list[dict] | None = None,
        lastrowid: int | None = None,
        rowcount: int = -1,
    ) -> None:
        self._rows = rows or []
        self.lastrowid = lastrowid
        self.rowcount = rowcount

    def fetchone(self) -> dict | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[dict]:
        return list(self._rows)

    def __iter__(self):
        return iter(self._rows)

    def __len__(self) -> int:
        return len(self._rows)


def _encode(value):
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "integer", "value": "1" if value else "0"}
    if isinstance(value, int):
        return {"type": "integer", "value": str(value)}
    if isinstance(value, float):
        return {"type": "float", "value": value}
    if isinstance(value, (bytes, bytearray)):
        return {"type": "blob", "base64": base64.b64encode(bytes(value)).decode("ascii")}
    return {"type": "text", "value": str(value)}


def _decode(cell) -> object:
    kind = cell.get("type")
    if kind == "null":
        return None
    if kind == "integer":
        return int(cell.get("value") or 0)
    if kind == "float":
        return float(cell.get("value") or 0.0)
    if kind == "blob":
        return base64.b64decode(cell.get("base64") or "")
    return cell.get("value")


def _http_url(db_url: str) -> str:
    url = db_url.strip()
    if url.startswith("libsql://"):
        url = "https://" + url[len("libsql://") :]
    elif url.startswith("http://") or url.startswith("https://"):
        pass
    else:
        url = "https://" + url
    return url.rstrip("/") + "/v2/pipeline"


class TursoConn:
    """اتصال Turso. كل تنفيذ = طلب HTTP واحد (autocommit)."""

    is_remote = True
    row_factory = None

    def __init__(self, db_url: str, token: str, timeout: int = TURSO_TIMEOUT) -> None:
        if not db_url or not token:
            raise RemoteError("DB_URL و DB_TOKEN مطلوبين لوضع Turso.")
        self.url = _http_url(db_url)
        self.token = token
        self.timeout = timeout
        self.path = db_url

    # ---------------------------------------------------------------- http
    def _post(self, payload: dict) -> dict:
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.url,
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:  # 4xx/5xx من Turso
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise RemoteError(f"قاعدة البيانات رجّعت خطأ {exc.code}: {detail}") from None
        except urllib.error.URLError as exc:
            raise RemoteError(f"مش قادر أوصل لقاعدة البيانات: {exc.reason}") from None
        except TimeoutError:
            raise RemoteError("قاعدة البيانات خدت وقت أطول من المسموح.") from None

    # ------------------------------------------------------------ interface
    def execute(self, sql: str, params: tuple | list = ()) -> Cursor:
        stmt = {"sql": sql, "args": [_encode(value) for value in (params or ())]}
        data = self._post({"requests": [{"type": "execute", "stmt": stmt}]})
        results = data.get("results") or []
        if not results:
            raise RemoteError("رد غير مفهوم من قاعدة البيانات.")
        first = results[0]
        if first.get("type") == "error":
            raise RemoteError(str(first.get("error") or first))
        response = first.get("response") or {}
        result = response.get("result") or {}
        columns = [col.get("name") for col in result.get("cols") or []]
        rows = [
            {name: _decode(cell) for name, cell in zip(columns, raw)}
            for raw in result.get("rows") or []
        ]
        last = result.get("last_insert_rowid")
        lastrowid = int(last) if last not in (None, "", "0") else (0 if last == "0" else None)
        affected = result.get("affected_row_count")
        rowcount = int(affected) if affected is not None else -1
        return Cursor(rows, lastrowid=lastrowid, rowcount=rowcount)

    def executemany(self, sql: str, rows: list[tuple]) -> None:
        """إدخال دفعة في طلب واحد (مهم للاسترجاع عشان ما نعملش آلاف الطلبات)."""
        requests = [
            {"type": "execute", "stmt": {"sql": sql, "args": [_encode(v) for v in row]}}
            for row in rows
        ]
        if not requests:
            return
        data = self._post({"requests": requests})
        for item in data.get("results") or []:
            if item.get("type") == "error":
                raise RemoteError(str(item.get("error") or item))

    def executescript(self, script: str) -> None:
        statements = [part.strip() for part in script.split(";") if part.strip()]
        if not statements:
            return
        self.executemany_sql(statements)

    def executemany_sql(self, statements: list[str]) -> None:
        requests = [
            {"type": "execute", "stmt": {"sql": sql, "args": []}} for sql in statements
        ]
        data = self._post({"requests": requests})
        for item in data.get("results") or []:
            if item.get("type") == "error":
                raise RemoteError(str(item.get("error") or item))

    def commit(self) -> None:  # كل جملة بتتنفذ لوحدها
        return None

    def close(self) -> None:
        return None


def connect_sqlite(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn
