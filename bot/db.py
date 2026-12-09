"""تخزين SQLite لكل حاجة: المستخدمين، الأكواد، الاختبارات، الإجابات، الملفات."""
from __future__ import annotations

import json
import shutil
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  user_id INTEGER PRIMARY KEY,
  username TEXT NOT NULL DEFAULT '',
  full_name TEXT NOT NULL DEFAULT '',
  display_name TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL DEFAULT 'student',
  approved INTEGER NOT NULL DEFAULT 0,
  joined_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settings(
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS invites(
  code TEXT PRIMARY KEY,
  label TEXT NOT NULL DEFAULT '',
  created_by INTEGER,
  created_at REAL NOT NULL,
  used_by INTEGER,
  used_at REAL,
  revoked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS subjects(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS files(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  file_id TEXT NOT NULL,
  file_name TEXT NOT NULL DEFAULT '',
  mime_type TEXT NOT NULL DEFAULT '',
  size INTEGER NOT NULL DEFAULT 0,
  uploaded_by INTEGER,
  uploaded_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS quizzes(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  time_limit_minutes INTEGER,
  status TEXT NOT NULL DEFAULT 'draft',
  created_by INTEGER,
  created_at REAL NOT NULL,
  published_at REAL
);
CREATE TABLE IF NOT EXISTS questions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  quiz_id INTEGER NOT NULL REFERENCES quizzes(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  text TEXT NOT NULL,
  options TEXT NOT NULL,
  correct TEXT NOT NULL,
  explanation TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT 'mcq',
  points REAL NOT NULL DEFAULT 1,
  model_answer TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS attempts(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  quiz_id INTEGER NOT NULL REFERENCES quizzes(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL,
  started_at REAL NOT NULL,
  submitted_at REAL,
  score REAL,
  total REAL NOT NULL,
  timed_out INTEGER NOT NULL DEFAULT 0,
  option_order TEXT NOT NULL DEFAULT '{}',
  finalized_at REAL
);
CREATE TABLE IF NOT EXISTS answers(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  attempt_id INTEGER NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
  question_id INTEGER NOT NULL,
  chosen TEXT NOT NULL,
  is_correct INTEGER NOT NULL,
  answered_at REAL NOT NULL,
  answer_text TEXT NOT NULL DEFAULT '',
  points_awarded REAL,
  submission_code TEXT NOT NULL DEFAULT '',
  graded_at REAL,
  graded_by INTEGER
);
CREATE INDEX IF NOT EXISTS idx_answers_attempt ON answers(attempt_id);
CREATE INDEX IF NOT EXISTS idx_attempts_quiz ON attempts(quiz_id);
CREATE INDEX IF NOT EXISTS idx_questions_quiz ON questions(quiz_id);
"""

STATUS_LABELS = {"draft": "مسودة", "published": "منشور", "closed": "مقفول"}


def _row(row) -> dict | None:
    return dict(row) if row is not None else None


class Database:
    """غلاف بسيط حوالين sqlite3. كل الدوال بتشتغل على اتصال واحد."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ---------------- users ----------------
    def upsert_user(self, user_id: int, username: str = "", full_name: str = "") -> dict:
        now = time.time()
        row = self.conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
        if row is None:
            display = full_name.strip() or (f"@{username}" if username else str(user_id))
            self.conn.execute(
                "INSERT INTO users(user_id, username, full_name, display_name, role, approved, joined_at)"
                " VALUES(?,?,?,?, 'student', 0, ?)",
                (user_id, username, full_name, display, now),
            )
            self.conn.commit()
        else:
            if username != row["username"] or full_name != row["full_name"]:
                self.conn.execute(
                    "UPDATE users SET username=?, full_name=? WHERE user_id=?",
                    (username, full_name, user_id),
                )
                self.conn.commit()
        return self.get_user(user_id)  # type: ignore[return-value]

    def get_user(self, user_id: int) -> dict | None:
        return _row(self.conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone())

    def set_display_name(self, user_id: int, name: str) -> None:
        self.conn.execute("UPDATE users SET display_name=? WHERE user_id=?", (name, user_id))
        self.conn.commit()

    def set_approved(self, user_id: int, approved: bool) -> None:
        self.conn.execute(
            "UPDATE users SET approved=? WHERE user_id=?", (1 if approved else 0, user_id)
        )
        self.conn.commit()

    def set_role(self, user_id: int, role: str) -> None:
        self.conn.execute("UPDATE users SET role=? WHERE user_id=?", (role, user_id))
        self.conn.commit()

    def list_users(self, role: str | None = None) -> list[dict]:
        if role:
            rows = self.conn.execute(
                "SELECT * FROM users WHERE role=? ORDER BY joined_at", (role,)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM users ORDER BY joined_at").fetchall()
        return [dict(r) for r in rows]

    def count_users(self, role: str | None = None) -> int:
        if role:
            row = self.conn.execute("SELECT COUNT(*) AS c FROM users WHERE role=?", (role,)).fetchone()
        else:
            row = self.conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
        return int(row["c"])

    # ---------------- settings ----------------
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO settings(key, value) VALUES(?,?)"
            " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )
        self.conn.commit()

    def get_flag(self, key: str, default: bool = False) -> bool:
        raw = self.get_setting(key)
        if raw is None:
            return default
        return raw == "1"

    def set_flag(self, key: str, value: bool) -> None:
        self.set_setting(key, "1" if value else "0")

    # ---------------- invites ----------------
    def create_invite(self, code: str, created_by: int | None, label: str = "") -> dict:
        self.conn.execute(
            "INSERT INTO invites(code, label, created_by, created_at) VALUES(?,?,?,?)",
            (code, label, created_by, time.time()),
        )
        self.conn.commit()
        return self.get_invite(code)  # type: ignore[return-value]

    def get_invite(self, code: str) -> dict | None:
        return _row(
            self.conn.execute("SELECT * FROM invites WHERE code=?", (code.upper(),)).fetchone()
        )

    def redeem_invite(self, code: str, user_id: int) -> bool:
        """يستخدم الكود مرة واحدة بس. بيرجع True لو نجح."""
        now = time.time()
        cur = self.conn.execute(
            "UPDATE invites SET used_by=?, used_at=? WHERE code=? AND used_by IS NULL AND revoked=0",
            (user_id, now, code.upper()),
        )
        self.conn.commit()
        return cur.rowcount == 1

    def revoke_invite(self, code: str) -> bool:
        cur = self.conn.execute(
            "UPDATE invites SET revoked=1 WHERE code=? AND used_by IS NULL", (code.upper(),)
        )
        self.conn.commit()
        return cur.rowcount == 1

    def list_invites(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT i.*, u.display_name AS used_by_name FROM invites i"
            " LEFT JOIN users u ON u.user_id=i.used_by"
            " ORDER BY i.created_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    def invite_code_exists(self, code: str) -> bool:
        return self.get_invite(code) is not None

    # ---------------- subjects & files ----------------
    def add_subject(self, name: str) -> dict:
        name = name.strip()
        try:
            self.conn.execute(
                "INSERT INTO subjects(name, created_at) VALUES(?,?)", (name, time.time())
            )
            self.conn.commit()
        except sqlite3.IntegrityError:
            pass
        found = self.find_subject_by_name(name)
        assert found is not None
        return found

    def find_subject_by_name(self, name: str) -> dict | None:
        return _row(
            self.conn.execute(
                "SELECT * FROM subjects WHERE name=? COLLATE NOCASE", (name.strip(),)
            ).fetchone()
        )

    def get_subject(self, subject_id: int) -> dict | None:
        return _row(
            self.conn.execute("SELECT * FROM subjects WHERE id=?", (subject_id,)).fetchone()
        )

    def list_subjects(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT s.*, COUNT(f.id) AS files_count FROM subjects s"
            " LEFT JOIN files f ON f.subject_id=s.id"
            " GROUP BY s.id ORDER BY s.name COLLATE NOCASE"
        ).fetchall()
        return [dict(r) for r in rows]

    def delete_subject(self, subject_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM subjects WHERE id=?", (subject_id,))
        self.conn.commit()
        return cur.rowcount == 1

    def add_file(
        self,
        subject_id: int,
        title: str,
        file_id: str,
        file_name: str = "",
        mime_type: str = "",
        size: int = 0,
        uploaded_by: int | None = None,
    ) -> dict:
        cur = self.conn.execute(
            "INSERT INTO files(subject_id, title, file_id, file_name, mime_type, size, uploaded_by, uploaded_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (subject_id, title, file_id, file_name, mime_type, size, uploaded_by, time.time()),
        )
        self.conn.commit()
        return self.get_file(int(cur.lastrowid))  # type: ignore[return-value]

    def get_file(self, file_id: int) -> dict | None:
        return _row(
            self.conn.execute(
                "SELECT f.*, s.name AS subject_name FROM files f"
                " JOIN subjects s ON s.id=f.subject_id WHERE f.id=?",
                (file_id,),
            ).fetchone()
        )

    def list_files(self, subject_id: int | None = None) -> list[dict]:
        if subject_id is None:
            rows = self.conn.execute(
                "SELECT f.*, s.name AS subject_name FROM files f"
                " JOIN subjects s ON s.id=f.subject_id ORDER BY f.uploaded_at DESC"
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT f.*, s.name AS subject_name FROM files f"
                " JOIN subjects s ON s.id=f.subject_id WHERE f.subject_id=?"
                " ORDER BY f.uploaded_at DESC",
                (subject_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_file(self, file_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM files WHERE id=?", (file_id,))
        self.conn.commit()
        return cur.rowcount > 0

    # ---------------- quizzes ----------------
    def create_quiz(
        self,
        title: str,
        questions: list,
        description: str = "",
        time_limit_minutes: int | None = None,
        created_by: int | None = None,
    ) -> int:
        now = time.time()
        cur = self.conn.execute(
            "INSERT INTO quizzes(title, description, time_limit_minutes, status, created_by, created_at)"
            " VALUES(?,?,?, 'draft', ?, ?)",
            (title, description, time_limit_minutes, created_by, now),
        )
        quiz_id = int(cur.lastrowid)
        self._insert_questions(quiz_id, questions)
        self.conn.commit()
        return quiz_id

    def _insert_questions(self, quiz_id: int, questions: list) -> None:
        for position, q in enumerate(questions):
            self.conn.execute(
                "INSERT INTO questions(quiz_id, position, text, options, correct, explanation, kind, points, model_answer)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    quiz_id,
                    position,
                    q.text,
                    json.dumps(list(q.options), ensure_ascii=False),
                    json.dumps(list(q.correct)),
                    q.explanation or "",
                    getattr(q, "kind", "mcq"),
                    float(getattr(q, "points", 1) or 1),
                    getattr(q, "model_answer", "") or "",
                ),
            )

    def replace_quiz_content(
        self,
        quiz_id: int,
        title: str,
        questions: list,
        description: str = "",
        time_limit_minutes: int | None = None,
    ) -> None:
        self.conn.execute("DELETE FROM questions WHERE quiz_id=?", (quiz_id,))
        self.conn.execute(
            "UPDATE quizzes SET title=?, description=?, time_limit_minutes=? WHERE id=?",
            (title, description, time_limit_minutes, quiz_id),
        )
        self._insert_questions(quiz_id, questions)
        self.conn.commit()

    def get_quiz(self, quiz_id: int) -> dict | None:
        quiz = _row(self.conn.execute("SELECT * FROM quizzes WHERE id=?", (quiz_id,)).fetchone())
        if quiz is None:
            return None
        rows = self.conn.execute(
            "SELECT * FROM questions WHERE quiz_id=? ORDER BY position", (quiz_id,)
        ).fetchall()
        quiz["questions"] = [
            {
                "id": r["id"],
                "position": r["position"],
                "text": r["text"],
                "options": json.loads(r["options"]),
                "correct": json.loads(r["correct"]),
                "explanation": r["explanation"],
                "kind": r["kind"],
                "points": r["points"],
                "model_answer": r["model_answer"],
            }
            for r in rows
        ]
        return quiz

    def list_quizzes(self, status: str | None = None) -> list[dict]:
        sql = (
            "SELECT q.*, (SELECT COUNT(*) FROM questions qq WHERE qq.quiz_id=q.id) AS questions_count,"
            " (SELECT COUNT(*) FROM attempts a WHERE a.quiz_id=q.id AND a.submitted_at IS NOT NULL) AS attempts_count"
            " FROM quizzes q"
        )
        params: tuple = ()
        if status:
            sql += " WHERE q.status=?"
            params = (status,)
        sql += " ORDER BY q.created_at DESC"
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def set_quiz_status(self, quiz_id: int, status: str) -> None:
        if status == "published":
            self.conn.execute(
                "UPDATE quizzes SET status=?, published_at=COALESCE(published_at, ?) WHERE id=?",
                (status, time.time(), quiz_id),
            )
        else:
            self.conn.execute("UPDATE quizzes SET status=? WHERE id=?", (status, quiz_id))
        self.conn.commit()

    def delete_quiz(self, quiz_id: int) -> bool:
        cur = self.conn.execute("DELETE FROM quizzes WHERE id=?", (quiz_id,))
        self.conn.commit()
        return cur.rowcount > 0

    # ---------------- attempts & answers ----------------
    def start_attempt(self, quiz_id: int, user_id: int, total: float, now: float | None = None) -> dict:
        cur = self.conn.execute(
            "INSERT INTO attempts(quiz_id, user_id, started_at, total) VALUES(?,?,?,?)",
            (quiz_id, user_id, time.time() if now is None else now, total),
        )
        self.conn.commit()
        return self.get_attempt_by_id(int(cur.lastrowid))  # type: ignore[return-value]

    def get_attempt_by_id(self, attempt_id: int) -> dict | None:
        return _row(
            self.conn.execute("SELECT * FROM attempts WHERE id=?", (attempt_id,)).fetchone()
        )

    def get_attempt(self, quiz_id: int, user_id: int) -> dict | None:
        """آخر محاولة للطالب في الاختبار ده."""
        return _row(
            self.conn.execute(
                "SELECT * FROM attempts WHERE quiz_id=? AND user_id=? ORDER BY id DESC LIMIT 1",
                (quiz_id, user_id),
            ).fetchone()
        )

    def save_answer(
        self,
        attempt_id: int,
        question_id: int,
        chosen: list[int],
        is_correct: bool,
        points_awarded: float | None = None,
        answer_text: str = "",
        submission_code: str = "",
    ) -> None:
        self.conn.execute(
            "DELETE FROM answers WHERE attempt_id=? AND question_id=?", (attempt_id, question_id)
        )
        self.conn.execute(
            "INSERT INTO answers(attempt_id, question_id, chosen, is_correct, answered_at,"
            " answer_text, points_awarded, submission_code)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (
                attempt_id,
                question_id,
                json.dumps(list(chosen)),
                1 if is_correct else 0,
                time.time(),
                answer_text or "",
                points_awarded,
                submission_code or "",
            ),
        )
        self.conn.commit()

    def get_answers(self, attempt_id: int) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM answers WHERE attempt_id=? ORDER BY id", (attempt_id,)
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["chosen"] = json.loads(d["chosen"])
            out.append(d)
        return out

    def submit_attempt(
        self,
        attempt_id: int,
        score: float,
        total: float,
        timed_out: bool = False,
        now: float | None = None,
    ) -> None:
        self.conn.execute(
            "UPDATE attempts SET submitted_at=?, score=?, total=?, timed_out=? WHERE id=?",
            (time.time() if now is None else now, score, total, 1 if timed_out else 0, attempt_id),
        )
        self.conn.commit()

    def set_attempt_score(self, attempt_id: int, score: float, finalized: bool = False) -> None:
        if finalized:
            self.conn.execute(
                "UPDATE attempts SET score=?, finalized_at=? WHERE id=?",
                (score, time.time(), attempt_id),
            )
        else:
            self.conn.execute("UPDATE attempts SET score=? WHERE id=?", (score, attempt_id))
        self.conn.commit()

    def list_attempts(self, quiz_id: int, submitted_only: bool = False) -> list[dict]:
        sql = (
            "SELECT a.*, u.display_name, u.username FROM attempts a"
            " LEFT JOIN users u ON u.user_id=a.user_id WHERE a.quiz_id=?"
        )
        if submitted_only:
            sql += " AND a.submitted_at IS NOT NULL"
        sql += " ORDER BY a.score DESC, a.submitted_at ASC"
        return [dict(r) for r in self.conn.execute(sql, (quiz_id,)).fetchall()]

    def delete_attempt(self, quiz_id: int, user_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM attempts WHERE quiz_id=? AND user_id=?", (quiz_id, user_id)
        )
        self.conn.commit()
        return cur.rowcount > 0

    def user_history(self, user_id: int) -> list[dict]:
        rows = self.conn.execute(
            "SELECT a.*, q.title FROM attempts a JOIN quizzes q ON q.id=a.quiz_id"
            " WHERE a.user_id=? AND a.submitted_at IS NOT NULL ORDER BY a.submitted_at DESC",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    # ---------------- essay grading ----------------
    def next_ungraded_essay(self, quiz_id: int | None = None) -> dict | None:
        sql = (
            "SELECT a.*, q.text AS question_text, q.points AS question_points,"
            " q.model_answer AS model_answer, q.position AS question_position,"
            " q.quiz_id AS quiz_id, qz.title AS quiz_title, at.user_id AS student_id,"
            " at.id AS attempt_id, u.display_name AS display_name, u.username AS username"
            " FROM answers a"
            " JOIN questions q ON q.id=a.question_id"
            " JOIN attempts at ON at.id=a.attempt_id"
            " JOIN quizzes qz ON qz.id=q.quiz_id"
            " LEFT JOIN users u ON u.user_id=at.user_id"
            " WHERE q.kind='essay' AND a.graded_at IS NULL"
        )
        params: tuple = ()
        if quiz_id:
            sql += " AND q.quiz_id=?"
            params = (quiz_id,)
        sql += " ORDER BY a.id LIMIT 1"
        return _row(self.conn.execute(sql, params).fetchone())

    def get_answer(self, answer_id: int) -> dict | None:
        return _row(
            self.conn.execute(
                "SELECT a.*, q.text AS question_text, q.points AS question_points,"
                " q.quiz_id AS quiz_id, q.position AS question_position,"
                " at.user_id AS student_id, at.id AS attempt_id"
                " FROM answers a JOIN questions q ON q.id=a.question_id"
                " JOIN attempts at ON at.id=a.attempt_id WHERE a.id=?",
                (answer_id,),
            ).fetchone()
        )

    def grade_essay(self, answer_id: int, points: float, graded_by: int) -> dict | None:
        row = self.get_answer(answer_id)
        if row is None:
            return None
        full = float(row["question_points"])
        self.conn.execute(
            "UPDATE answers SET points_awarded=?, graded_at=?, graded_by=?, is_correct=? WHERE id=?",
            (points, time.time(), graded_by, 1 if points >= full - 1e-9 else 0, answer_id),
        )
        self.conn.commit()
        return self.get_answer(answer_id)

    def ungraded_count(self, attempt_id: int) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS c FROM answers a JOIN questions q ON q.id=a.question_id"
            " WHERE a.attempt_id=? AND q.kind='essay' AND a.graded_at IS NULL",
            (attempt_id,),
        ).fetchone()
        return int(row["c"])

    # ---------------- backup / restore ----------------
    def snapshot(self, dest: str | Path) -> Path:
        """نسخة متسقة من قاعدة البيانات (بتشتغل حتى مع WAL)."""
        target_path = Path(dest)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        if target_path.exists():
            target_path.unlink()
        target = sqlite3.connect(str(target_path))
        try:
            self.conn.backup(target)
        finally:
            target.close()
        return target_path

    def replace_from(self, candidate: str | Path) -> None:
        """بيستبدل قاعدة البيانات الحالية بملف تاني (بعد ما يتفحص برّه)."""
        if self.path == ":memory:":
            raise ValueError("الاسترجاع مش متاح لما قاعدة البيانات في الذاكرة.")
        candidate_path = Path(candidate)
        self.conn.close()
        for suffix in ("-wal", "-shm"):
            side = Path(self.path + suffix)
            if side.exists():
                side.unlink()
        shutil.copyfile(candidate_path, self.path)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def counts(self) -> dict:
        return {
            "students": self.count_users("student"),
            "quizzes": int(self.conn.execute("SELECT COUNT(*) AS c FROM quizzes").fetchone()["c"]),
            "submissions": int(
                self.conn.execute(
                    "SELECT COUNT(*) AS c FROM attempts WHERE submitted_at IS NOT NULL"
                ).fetchone()["c"]
            ),
            "files": int(self.conn.execute("SELECT COUNT(*) AS c FROM files").fetchone()["c"]),
            "invites": int(self.conn.execute("SELECT COUNT(*) AS c FROM invites").fetchone()["c"]),
        }

    def answers_by_attempt(self, attempt_ids: list[int]) -> dict[int, list[dict]]:
        if not attempt_ids:
            return {}
        marks = ",".join("?" for _ in attempt_ids)
        rows = self.conn.execute(
            f"SELECT * FROM answers WHERE attempt_id IN ({marks}) ORDER BY id", tuple(attempt_ids)
        ).fetchall()
        out: dict[int, list[dict]] = {aid: [] for aid in attempt_ids}
        for row in rows:
            item = dict(row)
            item["chosen"] = json.loads(item["chosen"])
            out.setdefault(item["attempt_id"], []).append(item)
        return out
