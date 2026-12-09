"""قلب البوت: كل المنطق هنا، من غير أي مكتبة تيليجرام.

المحرك بياخد رسالة أو ضغطة زرار (Incoming) ويرجّع ردود (Outgoing).
عشان كده الاختبارات والـ dry-run بيشتغلوا من غير توكن ولا شبكة.
"""
from __future__ import annotations

import hashlib
import html
import json
import random
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import backup as backup_mod
from . import grading
from .db import STATUS_LABELS, Database
from .export import choice_label, fmt_ts, results_csv
from .invites import generate_code, normalize_code
from .permissions import ADMIN_ONLY_MESSAGE, is_admin, is_active
from .quiz_parser import ParsedQuiz, QuizParseError, format_quiz_preview, parse_quiz

AR_LETTERS = "أبجدهوزحطيكلمنسعفصقرشتثخذضظغ"
MAX_TEXT = 3900


def _encode_session_data(data: dict | str) -> str:
    """بيحوّل بيانات الجلسة لنص JSON (فيه Doc كمان)."""
    if isinstance(data, str):
        try:
            data = json.loads(data or "{}")
        except ValueError:
            data = {}
    safe = {}
    for key, value in (data or {}).items():
        if isinstance(value, Doc):
            safe[key] = {"__doc__": asdict(value)}
        elif isinstance(value, dict):
            safe[key] = {
                k: ({"__doc__": asdict(v)} if isinstance(v, Doc) else v) for k, v in value.items()
            }
        else:
            safe[key] = value
    return json.dumps(safe, ensure_ascii=False, default=str)


def _decode_session_data(payload: object) -> dict:
    """بيرجّع بيانات الجلسة زي ما كانت (Doc بدل القاموس)."""
    if isinstance(payload, str):
        try:
            payload = json.loads(payload or "{}")
        except ValueError:
            payload = {}
    if not isinstance(payload, dict):
        return {}
    out = {}
    for key, value in payload.items():
        if isinstance(value, dict) and "__doc__" in value:
            raw = value.get("__doc__") or {}
            out[key] = Doc(**{k: raw.get(k) for k in Doc.__dataclass_fields__ if k in raw})
        else:
            out[key] = value
    return out


def esc(text: object) -> str:
    return html.escape(str(text), quote=False)


def spoiler(text: object) -> str:
    """نص مخفي بـ تشويش تيليجرام (سبويلر) - المستخدم بيدوس عليه يظهر."""
    return f'<tg-spoiler>{esc(text)}</tg-spoiler>'


def bold(text: object) -> str:
    return f"<b>{esc(text)}</b>"


def code(text: object) -> str:
    return f"<code>{esc(text)}</code>"


def letter(index: int) -> str:
    return AR_LETTERS[index] if 0 <= index < len(AR_LETTERS) else str(index + 1)


def fmt_points(value: float | None) -> str:
    if value is None:
        return "-"
    if abs(value - round(value)) < 1e-9:
        return str(int(round(value)))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def clip(text: str, limit: int = MAX_TEXT) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 40] + "\n… (الباقي طويل جداً، شوفه في التصدير)"


@dataclass
class Button:
    text: str
    data: str | None = None
    url: str | None = None


@dataclass
class Attachment:
    kind: str  # "path" | "file_id"
    value: str
    filename: str = ""
    caption: str = ""


@dataclass
class Outgoing:
    chat_id: int
    text: str = ""
    rows: list[list[Button]] = field(default_factory=list)
    document: Attachment | None = None
    edit_message_id: int | None = None
    parse_mode: str = "HTML"
    # عمل بيحصل في طبقة تيليجرام نفسها (زي ظبط البروفايل من الـ API)
    effect: str = ""


@dataclass
class Doc:
    file_id: str
    file_name: str = ""
    mime_type: str = ""
    size: int = 0
    text: str | None = None  # محتوى الملف لو نص/JSON صغير (الطبقة اللي فوق بتقراه)
    local_path: str | None = None  # مسار الملف بعد تنزيله (للنسخ الاحتياطية)


@dataclass
class Incoming:
    kind: str  # "message" | "callback"
    user_id: int
    chat_id: int
    text: str = ""
    username: str = ""
    full_name: str = ""
    callback_data: str = ""
    message_id: int | None = None
    document: Doc | None = None


@dataclass
class Session:
    name: str
    data: dict = field(default_factory=dict)


class BotEngine:
    def __init__(
        self,
        db: Database,
        admin_ids: tuple[int, ...] = (),
        clock=time.time,
        storage_dir: str | Path = "data/tmp",
        timezone: str = "Africa/Cairo",
        rng: random.Random | None = None,
        backup_keep: int = 5,
    ):
        self.db = db
        self.admin_ids = set(admin_ids)
        self.clock = clock
        self.storage_dir = Path(storage_dir)
        self.timezone = timezone
        self.sessions: dict[int, Session] = {}
        self._loaded_session: tuple[str, str] | None = None
        self.rng = rng or random.Random()
        self.backup_keep = max(1, int(backup_keep))
        # المشرف اللي اتعمل تلقائياً (أول واحد يكلّم البوت لما ADMIN_IDS فاضية)
        self.bootstrap_admin: int | None = None
        self.admin_list_dirty = False

    # ------------------------------------------------------------------ utils
    def _should_bootstrap_admin(self) -> bool:
        """مفيش مشرفين متظبطين ولا مشرف محفوظ؟ يبقى أول واحد يكلّم البوت يبقى مشرف."""
        if self.admin_ids:
            return False
        if self.db.get_setting("bootstrap_admin_id"):
            return False
        return self.db.count_users("admin") == 0

    def all_admin_ids(self) -> tuple[int, ...]:
        return tuple(sorted(self.admin_ids | ({self.bootstrap_admin} if self.bootstrap_admin else set())))

    def _register(self, inc: Incoming) -> dict:
        user = self.db.upsert_user(inc.user_id, inc.username, inc.full_name)
        if self._should_bootstrap_admin():
            self.db.set_role(inc.user_id, "admin")
            self.db.set_approved(inc.user_id, True)
            self.db.set_setting("bootstrap_admin_id", str(inc.user_id))
            self.bootstrap_admin = inc.user_id
            self.admin_list_dirty = True
            self._bootstrapped_now = inc.user_id
            user = self.db.get_user(inc.user_id)  # type: ignore[assignment]
            return user  # type: ignore[return-value]
        if inc.user_id in self.admin_ids:
            if user["role"] != "admin" or not user["approved"]:
                self.db.set_role(inc.user_id, "admin")
                self.db.set_approved(inc.user_id, True)
            user = self.db.get_user(inc.user_id)  # type: ignore[assignment]
        elif not user["approved"] and self.db.get_flag("open_join", False):
            self.db.set_approved(inc.user_id, True)
            user = self.db.get_user(inc.user_id)  # type: ignore[assignment]
        return user  # type: ignore[return-value]

    def _out(
        self,
        inc: Incoming,
        text: str,
        rows: list[list[Button]] | None = None,
        document: Attachment | None = None,
        edit: bool = False,
    ) -> Outgoing:
        return Outgoing(
            chat_id=inc.chat_id,
            text=clip(text),
            rows=rows or [],
            document=document,
            edit_message_id=inc.message_id if (edit and inc.kind == "callback") else None,
        )

    def _to_user(
        self,
        chat_id: int,
        text: str,
        rows: list[list[Button]] | None = None,
        document: Attachment | None = None,
    ) -> Outgoing:
        return Outgoing(chat_id=chat_id, text=clip(text), rows=rows or [], document=document)

    def _next_code(self, length: int = 6) -> str:
        return generate_code(length, exists=self.db.invite_code_exists)

    # ------------------------------------------------------------------ entry
    def handle(self, inc: Incoming) -> list[Outgoing]:
        self._bootstrapped_now: int | None = None
        # الجلسة بتتحمّل من قاعدة البيانات كل مرة: على السيرفرات بدون قرص
        # كل تحديث ممكن يبقى عملية جديدة، فما ينفعش نعتمد على الذاكرة.
        self._load_session(inc.user_id)
        try:
            return self._handle(inc)
        finally:
            self._persist_session(inc.user_id)

    def _load_session(self, user_id: int) -> None:
        self.sessions.clear()
        self._loaded_session: tuple[str, str] | None = None
        try:
            row = self.db.get_session(user_id)
        except Exception:  # noqa: BLE001 - لو الجلسات وقعت ما نوقفش البوت
            row = None
        if not row:
            return
        self.sessions[user_id] = Session(row["name"], _decode_session_data(row["data"]))
        self._loaded_session = (row["name"], _encode_session_data(row["data"]))

    def _persist_session(self, user_id: int) -> None:
        session = self.sessions.get(user_id)
        try:
            if session is None:
                if self._loaded_session is not None:
                    self.db.delete_session(user_id)
                self._loaded_session = None
                return
            payload = _encode_session_data(session.data)
            current = (session.name, payload)
            if current == self._loaded_session:
                return
            self.db.set_session(user_id, session.name, json.loads(payload))
            self._loaded_session = current
        except Exception:  # noqa: BLE001 - حفظ الجلسة ما ينفعش يمنع الرد
            import logging

            logging.getLogger(__name__).warning("مش قادر أحفظ الجلسة", exc_info=True)

    def _handle(self, inc: Incoming) -> list[Outgoing]:
        user = self._register(inc)
        if inc.kind == "callback":
            outs = self._handle_callback(inc, user)
        else:
            outs = self._handle_message(inc, user)
        if self._bootstrapped_now == inc.user_id:
            notice = (
                "👑 <b>انت أول واحد كلّم البوت، فبقيت مشرف تلقائياً</b>\n"
                "من هنا تقدر تعمل اختبارات، تدعو الطلاب، وترفع الملفات.\n"
                "افتح /help عشان تشوف الخطوات."
            )
            if outs:
                outs[0].text = notice + "\n\n" + outs[0].text
            else:
                outs = [self._to_user(inc.chat_id, notice)]
        return outs

    # ------------------------------------------------------------- main menus
    def _main_menu(self, inc: Incoming, user: dict, note: str = "") -> Outgoing:
        head = f"👋 أهلاً {bold(user['display_name'])}"
        if note:
            head += "\n" + note
        if is_admin(user):
            pending = self._pending_essays_count()
            open_join = self.db.get_flag("open_join", False)
            text = (
                f"{head}\n\n"
                f"👥 الطلاب: <b>{self.db.count_users('student')}</b>\n"
                f"🗂 الاختبارات المنشورة: <b>{len(self.db.list_quizzes('published'))}</b>\n"
                f"📝 إجابات مقالية مستنية التصحيح: <b>{pending}</b>\n"
                f"🚪 التسجيل المفتوح: <b>{'شغال' if open_join else 'مقفول (كود دعوة)'}</b>"
            )
            rows = [
                [Button("📝 اختبار جديد", "quiz:new"), Button("🗂 اختباراتي", "quiz:list")],
                [Button("📊 النتائج", "res:menu"), Button(f"📝 تصحيح المقالي ({pending})", "g:next")],
                [Button("📁 الملفات", "files:menu"), Button("🎟 أكواد الدعوة", "inv:menu")],
                [Button("👥 الطلاب", "adm:students"), Button("⚙️ الإعدادات", "set:menu")],
                [Button("❓ مساعدة", "menu:help")],
            ]
            return self._out(inc, text, rows, edit=True)
        text = (
            f"{head}\n\n"
            "من هنا تقدر تدخل الاختبارات، تشوف الملفات، وتتابع درجاتك."
        )
        rows = [
            [Button("📝 الاختبارات", "menu:quizzes"), Button("📁 الملفات", "files:menu")],
            [Button("📊 درجاتي", "menu:scores"), Button("❓ مساعدة", "menu:help")],
        ]
        return self._out(inc, text, rows, edit=True)

    def _help_text(self, user: dict) -> str:
        if is_admin(user):
            return (
                bold("إزاي تشغّل البوت") + "\n\n"
                "1️⃣ <b>اختبار جديد</b>: ابعت الاختبار نص أو ملف JSON. الشكل في زر «صيغة الاختبار».\n"
                "2️⃣ راجعه من «اختباراتي» وعدّل لو محتاج، وبعدين <b>انشره</b>.\n"
                "3️⃣ الطلاب هيشوفوه في قايمتهم ويدخلوا يحلوا.\n"
                "4️⃣ المقالي بيستنى في «تصحيح المقالي»، بتديله درجة والطالب بيوصله إشعار.\n"
                "5️⃣ الملفات: ابعت أي ملف للبوت، اختار المادة، وسمّيه.\n\n"
                "أوامر سريعة: /newquiz /quizzes /grade /results /invite /backup /setprofile /cancel /id"
            )
        return (
            bold("إزاي تستخدم البوت") + "\n\n"
            "📝 <b>الاختبارات</b>: اضغط على الاختبار، جاوب سؤال سؤال. لو الاختبار فيه وقت، العدّاد بيمشي.\n"
            "📁 <b>الملفات</b>: محاضرات وملازم مرتبة بالمادة.\n"
            "📊 <b>درجاتي</b>: كل درجاتك وترتيبك.\n\n"
            "بعد التسليم، الإجابات الصحيحة بتيجي <b>مشوّشة</b> — دوس عليها تشوفها. جرّب تحل تاني قبل ما تكشف."
        )

    def _pending_essays_count(self) -> int:
        row = self.db.conn.execute(
            "SELECT COUNT(*) AS c FROM answers a JOIN questions q ON q.id=a.question_id"
            " WHERE q.kind='essay' AND a.graded_at IS NULL"
        ).fetchone()
        return int(row["c"])

    # ------------------------------------------------------------- messages
    def _handle_message(self, inc: Incoming, user: dict) -> list[Outgoing]:
        text = (inc.text or "").strip()
        if text.startswith("/"):
            return self._handle_command(inc, user, text)
        if not is_active(user):
            return self._ask_code(inc, user, text)
        if inc.document is not None:
            return self._handle_document(inc, user)
        if inc.user_id in self.sessions:
            return self._handle_session_text(inc, user, text)
        return [self._main_menu(inc, user, note="مش فاهم الرسالة دي. اختار من القائمة:")]

    def _back_rows(self, user: dict) -> list[list[Button]]:
        return [[Button("🏠 القائمة", "menu:main")]]

    def _ask_code(self, inc: Incoming, user: dict, text: str) -> list[Outgoing]:
        if text:
            return self._redeem_code(inc, user, text)
        return [
            self._out(
                inc,
                "🔒 <b>البوت ده للدفعة بس</b>\n\n"
                "ابعت كود الدعوة اللي واخده من المشرف، ولو مش معاك كلّمه.",
            )
        ]

    def _redeem_code(self, inc: Incoming, user: dict, raw: str) -> list[Outgoing]:
        cleaned = normalize_code(raw or "")
        if not cleaned:
            return [self._out(inc, "ابعت الكود زي ما هو، مثلاً: <code>A7K2QP</code>")]
        if is_active(user):
            return [self._main_menu(inc, user, note="انت متفعّل بالفعل ✅")]
        inv = self.db.get_invite(cleaned)
        if inv is None:
            return [self._out(inc, "❌ الكود مش موجود. اتأكد منه أو كلّم المشرف.")]
        if inv["used_by"]:
            return [self._out(inc, "❌ الكود ده مستخدم قبل كده. كلّم المشرف يجبلك واحد جديد.")]
        if inv["revoked"]:
            return [self._out(inc, "❌ الكود ده ملغي. كلّم المشرف.")]
        if not self.db.redeem_invite(cleaned, inc.user_id):
            return [self._out(inc, "❌ الكود ده مستخدم قبل كده.")]
        self.db.set_approved(inc.user_id, True)
        user = self.db.get_user(inc.user_id) or user
        return [self._main_menu(inc, user, note="تم تفعيل حسابك ✅ اتفضل.")]

    # ------------------------------------------------------------- commands
    ADMIN_COMMANDS = {
        "newquiz",
        "quizzes",
        "quiz",
        "publish",
        "close",
        "delete",
        "del",
        "edit",
        "results",
        "grade",
        "invites",
        "invite",
        "revoke",
        "openjoin",
        "students",
        "rename",
        "reset",
        "addsubject",
        "subjects",
        "delsubject",
        "backup",
        "settings",
        "setprofile",
    }

    def _handle_command(self, inc: Incoming, user: dict, text: str) -> list[Outgoing]:
        parts = text.split()
        cmd = parts[0].split("@")[0].lower().lstrip("/")
        args = parts[1:]

        if cmd in ("start", "menu"):
            if not is_active(user):
                return self._ask_code(inc, user, "")
            return [self._main_menu(inc, user)]
        if cmd == "help":
            return [self._out(inc, self._help_text(user), self._back_rows(user))]
        if cmd == "id":
            return [
                self._out(
                    inc,
                    f"🆔 رقمك على تيليجرام: {code(inc.user_id)}\n"
                    "لو انت مشرف، حط الرقم ده في متغير <code>ADMIN_IDS</code>.",
                )
            ]
        if cmd == "cancel":
            self.sessions.pop(inc.user_id, None)
            return [self._main_menu(inc, user, note="تم الإلغاء.")]
        if cmd == "code":
            return self._redeem_code(inc, user, " ".join(args))
        if cmd in ("scores", "my"):
            return [self._my_scores(inc, user)]

        if cmd in self.ADMIN_COMMANDS and not is_admin(user):
            return [self._out(inc, ADMIN_ONLY_MESSAGE)]

        if cmd == "newquiz":
            return self._start_new_quiz(inc, user)
        if cmd == "quizzes":
            return [self._quiz_list(inc, user)]
        if cmd == "quiz" and args:
            return [self._quiz_card(inc, user, args[0])]
        if cmd in ("publish", "close", "delete", "del", "edit") and args:
            return self._quiz_action(inc, user, cmd, args[0])
        if cmd == "results":
            if args:
                return self._results_overview(inc, user, args[0])
            return [self._results_menu(inc, user)]
        if cmd == "grade":
            return self._next_essay(inc, user)
        if cmd == "invites":
            return [self._invite_menu(inc, user)]
        if cmd == "invite":
            count = 1
            label = ""
            if args:
                if args[0].isdigit():
                    count = max(1, min(int(args[0]), 50))
                    label = " ".join(args[1:])
                else:
                    label = " ".join(args)
            return self._generate_invites(inc, user, count, label)
        if cmd == "revoke" and args:
            ok = self.db.revoke_invite(normalize_code(args[0]))
            return [self._out(inc, "تم إلغاء الكود." if ok else "مش لاقي الكود ده أو مستخدم بالفعل.")]
        if cmd == "openjoin":
            value = (args[0].lower() if args else "")
            if value in ("on", "1", "true", "شغال"):
                self.db.set_flag("open_join", True)
            elif value in ("off", "0", "false", "مقفول"):
                self.db.set_flag("open_join", False)
            else:
                self.db.set_flag("open_join", not self.db.get_flag("open_join", False))
            state = "شغال" if self.db.get_flag("open_join", False) else "مقفول"
            return [self._out(inc, f"🚪 التسجيل المفتوح: <b>{state}</b>")]
        if cmd == "students":
            return [self._students_list(inc, user)]
        if cmd == "rename" and len(args) >= 2:
            target = args[0]
            if not target.lstrip("-").isdigit():
                return [self._out(inc, "اكتب رقم الطالب الأول: /rename 123456 اسم الطالب")]
            if self.db.get_user(int(target)) is None:
                return [self._out(inc, "مفيش طالب بالرقم ده.")]
            self.db.set_display_name(int(target), " ".join(args[1:]).strip())
            return [self._out(inc, "تم تغيير الاسم ✅")]
        if cmd == "reset" and len(args) >= 2:
            quiz_id = self._as_int(args[0])
            user_id = self._as_int(args[1])
            if quiz_id is None or user_id is None:
                return [self._out(inc, "الشكل: /reset رقم_الاختبار رقم_الطالب")]
            ok = self.db.delete_attempt(quiz_id, user_id)
            return [self._out(inc, "تمسحت المحاولة، الطالب يقدر يعيد." if ok else "مفيش محاولة بالشكل ده.")]
        if cmd == "addsubject" and args:
            subject = self.db.add_subject(" ".join(args))
            return [self._out(inc, f"تمت إضافة المادة: <b>{esc(subject['name'])}</b>")]
        if cmd == "subjects":
            return [self._subjects_admin(inc, user)]
        if cmd == "delsubject" and args:
            subject_id = self._as_int(args[0])
            if subject_id is None:
                return [self._out(inc, "الشكل: /delsubject رقم_المادة")]
            ok = self.db.delete_subject(subject_id)
            return [self._out(inc, "تمسحت المادة وملفاتها." if ok else "مفيش مادة بالرقم ده.")]
        if cmd == "backup":
            return self._backup(inc, user)
        if cmd == "settings":
            return [self._settings_menu(inc, user)]
        if cmd == "setprofile":
            from . import profile as profile_mod

            problems = profile_mod.check_limits()
            if problems:
                return [self._out(inc, "⚠️ في نصوص في البروفايل أطول من حدود تيليجرام:\n" + "\n".join(problems))]
            out = self._out(
                inc,
                "⏳ بظبط بروفايل البوت على تيليجرام (الاسم والوصف وقائمة الأوامر)…",
                self._back_rows(user),
            )
            out.effect = "set_profile"
            return [out]
        if cmd == "files":
            return self._files_menu(inc, user)
        return [self._main_menu(inc, user, note="الأمر ده مش معروف. /help فيه الأوامر.")]

    @staticmethod
    def _as_int(raw: str) -> int | None:
        raw = raw.strip().lstrip("#")
        return int(raw) if raw.isdigit() else None

    # ------------------------------------------------------- quiz authoring
    def _start_new_quiz(self, inc: Incoming, user: dict) -> list[Outgoing]:
        self.sessions[inc.user_id] = Session("quiz_new", {})
        text = (
            bold("📝 اختبار جديد") + "\n\n"
            "ابعت الاختبار دلوقتي: نص بسيط أو ملف <code>.txt</code> / <code>.json</code>.\n\n"
            "أبسط شكل:\n"
            "<pre>#title: القانون الإداري - محاضرة 3\n#timer: 10\n\n"
            "1) إيه تعريف العقد الإداري؟\n- عقد مدني عادي\n* عقد بيشارك فيه شخص عام\n"
            "> الشرط هو المشاركة في المرفق العام\n\n"
            "2) [مقالي] [3] اشرح نظرية الظروف الطارئة</pre>\n\n"
            "• <b>*</b> قبل الاختيار = الإجابة الصحيحة (حطها على أكتر من اختيار لو السؤال متعدد).\n"
            "• <b>&gt;</b> = شرح يظهر بعد التصحيح (مشوّش).\n"
            "• السؤال اللي مالوش اختيارات = سؤال مقالي.\n"
            "• <b>[3]</b> = درجة السؤال (الافتراضي 1).\n\n"
            "/cancel لو غيّرت رأيك."
        )
        rows = [[Button("📄 الصيغة كاملة", "quiz:format"), Button("❌ إلغاء", "menu:main")]]
        return [self._out(inc, text, rows)]

    def _create_quiz_from_text(self, inc: Incoming, user: dict, raw: str) -> list[Outgoing]:
        try:
            parsed = parse_quiz(raw)
        except QuizParseError as exc:
            return [
                self._out(
                    inc,
                    f"❌ فيه مشكلة في الصيغة:\n{esc(exc)}\n\nعدّل وابعت تاني، أو /cancel.",
                    [[Button("❌ إلغاء", "menu:main")]],
                )
            ]
        quiz_id = self.db.create_quiz(
            parsed.title,
            parsed.questions,
            parsed.description,
            parsed.time_limit_minutes,
            inc.user_id,
        )
        self.sessions.pop(inc.user_id, None)
        return [self._quiz_card(inc, user, str(quiz_id), note="تم الحفظ كمسودة ✅")]

    def _quiz_card(self, inc: Incoming, user: dict, quiz_id_raw: str, note: str = "") -> Outgoing:
        quiz_id = self._as_int(quiz_id_raw)
        quiz = self.db.get_quiz(quiz_id) if quiz_id else None
        if quiz is None:
            return self._out(inc, "مفيش اختبار بالرقم ده.", self._back_rows(user))
        preview = format_quiz_preview(self._parsed_view(quiz), max_questions=3)
        status = STATUS_LABELS.get(quiz["status"], quiz["status"])
        head = f"🗂 <b>اختبار #{quiz['id']}</b> — {status}"
        if note:
            head = note + "\n" + head
        text = f"{head}\n\n<pre>{esc(preview)}</pre>"
        rows = []
        if quiz["status"] == "draft":
            rows.append([Button("🚀 نشر للدفعة", f"quiz:pub:{quiz['id']}"), Button("✏️ تعديل", f"quiz:edit:{quiz['id']}")])
        elif quiz["status"] == "published":
            rows.append([Button("🔒 قفل الاختبار", f"quiz:close:{quiz['id']}"), Button("✏️ تعديل", f"quiz:edit:{quiz['id']}")])
        else:
            rows.append([Button("🚀 نشر تاني", f"quiz:pub:{quiz['id']}")])
        rows.append([Button("📊 النتائج", f"res:overview:{quiz['id']}"), Button("🗑 حذف", f"quiz:del:{quiz['id']}")])
        rows.append([Button("🗂 كل الاختبارات", "quiz:list"), Button("🏠 القائمة", "menu:main")])
        return self._out(inc, text, rows, edit=True)

    @staticmethod
    def _parsed_view(quiz: dict) -> ParsedQuiz:
        from .quiz_parser import ParsedQuestion

        return ParsedQuiz(
            title=quiz["title"],
            description=quiz.get("description", ""),
            time_limit_minutes=quiz.get("time_limit_minutes"),
            questions=[
                ParsedQuestion(
                    text=q["text"],
                    options=q["options"],
                    correct=q["correct"],
                    explanation=q["explanation"],
                )
                for q in quiz["questions"]
            ],
        )

    def _quiz_list(self, inc: Incoming, user: dict) -> Outgoing:
        quizzes = self.db.list_quizzes()
        if not quizzes:
            return self._out(
                inc,
                "مفيش اختبارات لسه. اعمل واحد من «اختبار جديد».",
                [[Button("📝 اختبار جديد", "quiz:new"), Button("🏠 القائمة", "menu:main")]],
                edit=True,
            )
        lines = [bold("🗂 اختباراتي")]
        rows: list[list[Button]] = []
        for quiz in quizzes[:20]:
            status = STATUS_LABELS.get(quiz["status"], quiz["status"])
            lines.append(
                f"\n#{quiz['id']} — {esc(quiz['title'])}\n"
                f"   {status} · {quiz['questions_count']} سؤال · {quiz['attempts_count']} تسليم"
            )
            rows.append([Button(f"#{quiz['id']} {quiz['title'][:28]}", f"quiz:view:{quiz['id']}")])
        rows.append([Button("📝 اختبار جديد", "quiz:new"), Button("🏠 القائمة", "menu:main")])
        return self._out(inc, "\n".join(lines), rows, edit=True)

    def _quiz_action(self, inc: Incoming, user: dict, cmd: str, quiz_id_raw: str) -> list[Outgoing]:
        quiz_id = self._as_int(quiz_id_raw)
        quiz = self.db.get_quiz(quiz_id) if quiz_id else None
        if quiz is None:
            return [self._out(inc, "مفيش اختبار بالرقم ده.", self._back_rows(user))]
        if cmd == "publish":
            if not quiz["questions"]:
                return [self._out(inc, "الاختبار مفيهوش أسئلة، مش هينفع ينشر.")]
            self.db.set_quiz_status(quiz["id"], "published")
            note = f"تم نشر «{quiz['title']}» للدفعة 🚀"
            outs = [self._quiz_card(inc, user, str(quiz["id"]), note=note)]
            outs.extend(self._notify_students(quiz, "published"))
            return outs
        if cmd == "close":
            self.db.set_quiz_status(quiz["id"], "closed")
            outs = [self._quiz_card(inc, user, str(quiz["id"]), note="تم قفل الاختبار 🔒")]
            outs.extend(self._backup_outs("close", recipients=[inc.chat_id], force=True))
            return outs
        if cmd in ("delete", "del"):
            rows = [
                [Button("✅ أيوه امسح", f"quiz:delok:{quiz['id']}"), Button("↩️ رجوع", f"quiz:view:{quiz['id']}")],
            ]
            return [
                self._out(
                    inc,
                    f"متأكد إنك عايز تمسح «{esc(quiz['title'])}» وكل نتايجه؟ مفيش رجوع بعد كده.",
                    rows,
                    edit=True,
                )
            ]
        if cmd == "edit":
            self.sessions[inc.user_id] = Session("quiz_edit", {"quiz_id": quiz["id"]})
            return [
                self._out(
                    inc,
                    f"✏️ ابعت الاختبار كله من أول وجديد (نص أو JSON) وهيحل محل «{esc(quiz['title'])}».\n"
                    "النتايج القديمة تفضل زي ما هي. /cancel للإلغاء.",
                    [[Button("❌ إلغاء", "menu:main")]],
                )
            ]
        return [self._quiz_card(inc, user, str(quiz["id"]))]

    def _notify_students(self, quiz: dict, kind: str) -> list[Outgoing]:
        outs = []
        rows = [[Button("📝 ادخل الاختبار", f"q:start:{quiz['id']}")]]
        for student in self.db.list_users("student"):
            if not student["approved"]:
                continue
            text = (
                f"🔔 <b>اختبار جديد:</b> {esc(quiz['title'])}\n"
                f"عدد الأسئلة: {len(quiz['questions'])}"
            )
            if quiz["time_limit_minutes"]:
                text += f"\n⏱ الوقت: {quiz['time_limit_minutes']} دقيقة"
            if quiz.get("description"):
                text += f"\n{esc(quiz['description'])}"
            outs.append(self._to_user(student["user_id"], text, rows))
        return outs

    # ---------------------------------------------------------- invites & co
    def _invite_menu(self, inc: Incoming, user: dict) -> Outgoing:
        invites = self.db.list_invites()
        unused = [i for i in invites if not i["used_by"] and not i["revoked"]]
        used = [i for i in invites if i["used_by"]]
        open_join = self.db.get_flag("open_join", False)
        text = (
            bold("🎟 أكواد الدعوة") + "\n\n"
            f"أكواد مستنية: <b>{len(unused)}</b>\n"
            f"أكواد اتستخدمت: <b>{len(used)}</b>\n"
            f"التسجيل المفتوح: <b>{'شغال' if open_join else 'مقفول'}</b>\n\n"
            "كل كود بيتستخدم مرة واحدة، وبيتفعّل لطالب واحد بس."
        )
        rows = [
            [Button("➕ كود واحد", "inv:new:1"), Button("➕ ٥ أكواد", "inv:new:5")],
            [Button("📋 الأكواد", "inv:list"), Button(f"🚪 التسجيل المفتوح: {'شغال' if open_join else 'مقفول'}", "set:toggle:open_join")],
            [Button("🏠 القائمة", "menu:main")],
        ]
        return self._out(inc, text, rows, edit=True)

    def _generate_invites(self, inc: Incoming, user: dict, count: int, label: str = "") -> list[Outgoing]:
        codes = []
        for _ in range(count):
            code_value = self._next_code()
            self.db.create_invite(code_value, inc.user_id, label)
            codes.append(code_value)
        text = bold(f"اتولدت {count} كود:") + "\n\n" + "\n".join(f"<code>{c}</code>" for c in codes)
        text += "\n\nابعت الكود لكل طالب، وهو يبعته للبوت ويتفعّل."
        return [self._out(inc, text, [[Button("🎟 الأكواد", "inv:menu"), Button("🏠 القائمة", "menu:main")]])]

    def _students_list(self, inc: Incoming, user: dict) -> Outgoing:
        students = self.db.list_users("student")
        active = [s for s in students if s["approved"]]
        lines = [bold("👥 الطلاب"), f"متفعّل: {len(active)} · مش متفعل: {len(students) - len(active)}"]
        for s in active[:40]:
            lines.append(f"• {esc(s['display_name'])} — <code>{s['user_id']}</code>")
        if len(active) > 40:
            lines.append(f"… و{len(active) - 40} كمان")
        if not students:
            lines.append("لسه مفيش حد دخل. ولّد كود وابعته.")
        lines.append("\nلتغيير اسم: /rename رقم_الطالب الاسم الجديد")
        return self._out(inc, "\n".join(lines), [[Button("🏠 القائمة", "menu:main")]], edit=True)

    def _settings_menu(self, inc: Incoming, user: dict) -> Outgoing:
        flags = [
            ("open_join", "🚪 التسجيل المفتوح", "أي حد يدخل من غير كود"),
            ("blind_marking", "🕶 تصحيح أعمى", "اسم الطالب مخفي وانت بتصحح المقالي"),
            ("allow_retakes", "🔁 إعادة المحاولة", "الطالب يقدر يحل الاختبار أكتر من مرة"),
            ("shuffle_options", "🔀 ترتيب عشوائي", "ترتيب الاختيارات بيتغير لكل طالب"),
        ]
        lines = [bold("⚙️ الإعدادات")]
        rows = []
        for key, title, desc in flags:
            on = self.db.get_flag(key, False)
            lines.append(f"{title}: <b>{'شغال' if on else 'مقفول'}</b> — {desc}")
            rows.append([Button(f"{title}: {'شغال ✅' if on else 'مقفول ⛔'}", f"set:toggle:{key}")])
        rows.append([Button("🏠 القائمة", "menu:main")])
        return self._out(inc, "\n".join(lines), rows, edit=True)

    def _backup(self, inc: Incoming, user: dict) -> list[Outgoing]:
        outs = self._backup_outs("manual", recipients=[inc.chat_id], force=True)
        if not outs:
            return [self._out(inc, "مفيش ملف قاعدة بيانات على القرص (وضع الذاكرة).")]
        return outs

    # ------------------------------------------------------ backups & restore
    def _backup_label(self, reason: str) -> str:
        return {
            "auto": "نسخة تلقائية (كل ساعة)",
            "close": "نسخة بعد قفل الاختبار",
            "manual": "نسخة يدوية",
            "pre-restore": "نسخة أمان قبل الاسترجاع",
        }.get(reason, reason)

    def _make_backup(self, reason: str) -> Path | None:
        if self.db.path == ":memory:":
            return None
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(self.clock()))
        if self.db.is_file_backed:
            path = self.storage_dir / f"backup-{stamp}-{reason}.sqlite3"
            self.db.snapshot(path)
        else:
            # قاعدة بيانات بعيدة (Turso): نسخة محمولة JSON.
            path = self.storage_dir / f"backup-{stamp}-{reason}.json"
            backup_mod.write_dump(self.db, path)
        self._rotate_backups()
        return path

    def _rotate_backups(self) -> None:
        files = sorted(
            list(self.storage_dir.glob("backup-*.sqlite3"))
            + list(self.storage_dir.glob("backup-*.json")),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        for old in files[self.backup_keep :]:
            try:
                old.unlink()
            except OSError:
                pass

    def _backup_outs(
        self, reason: str, recipients: list[int] | None = None, force: bool = False
    ) -> list[Outgoing]:
        path = self._make_backup(reason)
        if path is None:
            return []
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        marker = self.storage_dir / "last-backup.sha256"
        if not force and reason == "auto":
            try:
                previous = marker.read_text(encoding="utf-8").strip()
            except OSError:
                previous = ""
            if previous == digest:
                try:
                    path.unlink()
                except OSError:
                    pass
                return []
        try:
            marker.write_text(digest, encoding="utf-8")
        except OSError:
            pass
        info = self._inspect_backup_file(path)
        caption = (
            f"💾 <b>نسخة احتياطية</b> — {esc(self._backup_label(reason))}\n"
            f"{info.summary_ar()}\n\n"
            "احتفظ بالملف ده. لو السيرفر مسح البيانات، ابعته للبوت تاني وهو بيرجّع كل حاجة."
        )
        targets = recipients if recipients is not None else sorted(self.admin_ids)
        return [
            self._to_user(
                chat_id,
                caption,
                [[Button("♻️ إزاي أرجّعها؟", "restore:help")]],
                document=Attachment("path", str(path), path.name, self._backup_label(reason)),
            )
            for chat_id in targets
        ]

    def auto_backup(self) -> list[Outgoing]:
        """بتتنادى من مؤقت في البوت (كل ساعة). مش بتبعت نسخة مكررة من غير تغيير."""
        return self._backup_outs("auto")

    def _inspect_backup_file(self, path: Path) -> backup_mod.BackupInfo:
        if path.suffix == ".json":
            return backup_mod.inspect_dump(path.read_text(encoding="utf-8"))
        return backup_mod.inspect_backup(path)

    def _start_restore(self, inc: Incoming, user: dict, doc: Doc) -> list[Outgoing]:
        if not is_admin(user):
            return [self._out(inc, "استرجاع النسخ الاحتياطية للمشرفين بس.")]
        payload = None
        legacy_path = None
        if doc.local_path and self.db.is_file_backed and not (doc.text and backup_mod.looks_like_dump(doc.text)):
            # الوضع المحلي/الدوكر زي الأول: استبدال ملف قاعدة البيانات.
            try:
                info = backup_mod.inspect_backup(doc.local_path)
            except backup_mod.BackupError as exc:
                return [self._out(inc, f"❌ مش هسترجع الملف ده:\n{esc(exc)}")]
            legacy_path = doc.local_path
        elif doc.text and backup_mod.looks_like_dump(doc.text):
            payload = doc.text
        elif doc.local_path:
            try:
                payload = backup_mod.dump_from_sqlite_file(doc.local_path)
            except backup_mod.BackupError as exc:
                return [self._out(inc, f"❌ مش هسترجع الملف ده:\n{esc(exc)}")]
        if payload:
            try:
                info = backup_mod.inspect_dump(payload)
            except backup_mod.BackupError as exc:
                return [self._out(inc, f"❌ مش هسترجع الملف ده:\n{esc(exc)}")]
        if not payload and not legacy_path:
            return [
                self._out(
                    inc,
                    "مش قادر أنزّل الملف من تيليجرام أو أقراه كنسخة احتياطية. جرّب تبعته تاني "
                    "زي ما وصلك من البوت (ملف <code>.json</code> أو <code>.sqlite3</code>) "
                    "من غير ما تفتحه أو تعدّله، واتأكد إن حجمه أقل من ٢٠ ميجا.",
                )
            ]
        if payload:
            # الملف بيتحفظ في قاعدة البيانات نفسها، عشان يفضل موجود لو التأكيد جه في طلب تاني.
            self.db.save_pending_restore(inc.user_id, payload)
            self.sessions[inc.user_id] = Session("restore_confirm", {})
        else:
            self.sessions[inc.user_id] = Session(
                "restore_confirm", {"path": legacy_path, "info": info}
            )
        current = self.db.counts()
        text = (
            bold("♻️ استرجاع نسخة احتياطية") + "\n\n"
            + bold("الملف اللي بعته:") + "\n" + info.summary_ar() + "\n\n"
            + bold("البيانات الحالية:") + "\n"
            + f"الطلاب: {current['students']} · الاختبارات: {current['quizzes']} · "
            f"التسليمات: {current['submissions']}\n\n"
            + "لو أكدت، كل البيانات الحالية هتتبدل باللي في الملف. "
            "هاخد نسخة أمان من الحالية الأول، فمفيش حاجة بتضيع."
        )
        rows = [
            [Button("✅ أيوه، استرجع", "restore:yes"), Button("❌ إلغاء", "restore:no")],
        ]
        return [self._out(inc, text, rows)]

    def _apply_restore(self, inc: Incoming, user: dict) -> list[Outgoing]:
        session = self.sessions.pop(inc.user_id, None)
        if session is None or session.name != "restore_confirm":
            return [
                self._out(
                    inc,
                    "مفيش استرجاع مستني التأكيد. ابعته ملف النسخة تاني.",
                    [[Button("🏠 القائمة", "menu:main")]],
                )
            ]
        payload = self.db.load_pending_restore(inc.user_id)
        legacy_path = session.data.get("path") if isinstance(session.data, dict) else None
        if not payload and not legacy_path:
            return [
                self._out(
                    inc,
                    "مفيش استرجاع مستني التأكيد. ابعته ملف النسخة تاني.",
                    [[Button("🏠 القائمة", "menu:main")]],
                )
            ]
        try:
            if legacy_path:
                safety, info = backup_mod.apply_backup(
                    self.db, legacy_path, self.storage_dir, self.clock()
                )
            else:
                safety, info = backup_mod.apply_dump(
                    self.db, payload, self.storage_dir, self.clock()
                )
        except backup_mod.BackupError as exc:
            return [self._out(inc, f"❌ مش هسترجع الملف ده:\n{esc(exc)}")]
        except Exception as exc:  # noqa: BLE001 - الاسترجاع ما ينفعش يسقط البوت
            return [self._out(inc, f"❌ حصلت مشكلة وأنا برجّع النسخة: {esc(exc)}")]
        self.db.clear_pending_restore(inc.user_id)
        self.sessions.clear()
        counts = self.db.counts()
        text = (
            bold("✅ تم الاسترجاع") + "\n\n"
            + bold("البيانات دلوقتي:") + "\n"
            + f"👥 الطلاب: <b>{counts['students']}</b>\n"
            + f"🗂 الاختبارات: <b>{counts['quizzes']}</b>\n"
            + f"📥 التسليمات: <b>{counts['submissions']}</b>\n"
            + f"📁 الملفات: <b>{counts['files']}</b>\n"
            + f"🎟 أكواد الدعوة: <b>{counts['invites']}</b>\n\n"
            + f"نسخة الأمان من اللي كان قبل كده: <code>{esc(safety.name)}</code>\n"
            + "لو حبيت ترجّع الحالة القديمة، ابعت الملف ده للبوت."
        )
        return [
            self._out(
                inc,
                text,
                [[Button("📊 النتايج", "res:menu"), Button("🏠 القائمة", "menu:main")]],
            )
        ]

    def _my_scores(self, inc: Incoming, user: dict) -> Outgoing:
        history = self.db.user_history(inc.user_id)
        if not history:
            return self._out(
                inc,
                "لسه مدخلتش أي اختبار. اختار من «الاختبارات».",
                [[Button("📝 الاختبارات", "menu:quizzes"), Button("🏠 القائمة", "menu:main")]],
                edit=True,
            )
        lines = [bold("📊 درجاتي")]
        total_percent = 0
        for item in history[:15]:
            total = item["total"] or 1
            percent = round(100 * (item["score"] or 0) / total)
            total_percent += percent
            flag = " ⏳ مستني تصحيح" if item["finalized_at"] is None else ""
            lines.append(
                f"\n• {esc(item['title'])}\n  {fmt_points(item['score'])}/{fmt_points(item['total'])} ({percent}%){flag}"
            )
        lines.append(f"\nالمتوسط: <b>{round(total_percent / min(len(history), 15))}%</b>")
        return self._out(inc, "\n".join(lines), [[Button("🏠 القائمة", "menu:main")]], edit=True)

    # -------------------------------------------------------- session input
    def _handle_session_text(self, inc: Incoming, user: dict, text: str) -> list[Outgoing]:
        session = self.sessions.get(inc.user_id)
        if session is None:
            return [self._main_menu(inc, user)]
        if session.name == "quiz_new":
            return self._create_quiz_from_text(inc, user, text)
        if session.name == "quiz_edit":
            quiz_id = session.data["quiz_id"]
            try:
                parsed = parse_quiz(text)
            except QuizParseError as exc:
                return [self._out(inc, f"❌ مشكلة في الصيغة:\n{esc(exc)}\n\nابعت تاني أو /cancel.")]
            self.db.replace_quiz_content(
                quiz_id, parsed.title, parsed.questions, parsed.description, parsed.time_limit_minutes
            )
            self.sessions.pop(inc.user_id, None)
            return [self._quiz_card(inc, user, str(quiz_id), note="تم التعديل ✅")]
        if session.name == "taking":
            return self._take_essay_answer(inc, user, text)
        if session.name == "subject_name":
            subject = self.db.add_subject(text)
            doc = session.data.get("doc")
            if doc is not None:
                self.sessions[inc.user_id] = Session(
                    "file_title", {"doc": doc, "subject_id": subject["id"]}
                )
                return [self._ask_file_title(inc, subject["name"])]
            self.sessions.pop(inc.user_id, None)
            return [self._subjects_admin(inc, user, note=f"اتضافت مادة «{esc(subject['name'])}» ✅")]
        if session.name == "file_title":
            doc: Doc = session.data["doc"]
            subject_id = session.data["subject_id"]
            title = text.strip() or doc.file_name or "ملف"
            self.db.add_file(
                subject_id, title, doc.file_id, doc.file_name, doc.mime_type, doc.size, inc.user_id
            )
            self.sessions.pop(inc.user_id, None)
            subject = self.db.get_subject(subject_id)
            return [
                self._out(
                    inc,
                    f"✅ اتحفظ: <b>{esc(title)}</b>\n📁 المادة: {esc(subject['name'] if subject else '')}",
                    [[Button("📁 ملفات المادة", f"files:list:{subject_id}"), Button("🏠 القائمة", "menu:main")]],
                )
            ]
        if session.name == "grade_points":
            return self._manual_grade(inc, user, session.data["answer_id"], text)
        self.sessions.pop(inc.user_id, None)
        return [self._main_menu(inc, user)]

    def _handle_document(self, inc: Incoming, user: dict) -> list[Outgoing]:
        doc = inc.document
        assert doc is not None
        name = (doc.file_name or "").lower()
        if name.endswith((".sqlite3", ".sqlite", ".db")):
            return self._start_restore(inc, user, doc)
        if doc.text and backup_mod.looks_like_dump(doc.text):
            # ملف نسخة احتياطية بصيغة JSON (نسخ السيرفر بدون قرص).
            return self._start_restore(inc, user, doc)
        session = self.sessions.get(inc.user_id)
        if is_admin(user) and session is not None and session.name in ("quiz_new", "quiz_edit"):
            if not doc.text:
                return [self._out(inc, "مش قادر أقرا الملف ده. ابعته <code>.txt</code> أو <code>.json</code>.")]
            if session.name == "quiz_new":
                return self._create_quiz_from_text(inc, user, doc.text)
            quiz_id = session.data["quiz_id"]
            try:
                parsed = parse_quiz(doc.text)
            except QuizParseError as exc:
                return [self._out(inc, f"❌ مشكلة في الصيغة:\n{esc(exc)}")]
            self.db.replace_quiz_content(
                quiz_id, parsed.title, parsed.questions, parsed.description, parsed.time_limit_minutes
            )
            self.sessions.pop(inc.user_id, None)
            return [self._quiz_card(inc, user, str(quiz_id), note="تم التعديل ✅")]
        if not is_admin(user):
            return [self._out(inc, "رفع الملفات للمشرفين بس 🙂")]
        self.sessions[inc.user_id] = Session("file_subject", {"doc": doc})
        subjects = self.db.list_subjects()
        rows = [[Button(s["name"][:30], f"files:pick:{s['id']}")] for s in subjects[:12]]
        rows.append([Button("➕ مادة جديدة", "files:newsubj"), Button("❌ إلغاء", "menu:main")])
        text = bold("📎 استلمت الملف") + f"\n{esc(doc.file_name or 'ملف')}\n\nهيتحفظ في أي مادة؟"
        if not subjects:
            text += "\n\nمفيش مواد لسه — اضغط «مادة جديدة»."
        return [self._out(inc, text, rows)]

    def _ask_file_title(self, inc: Incoming, subject_name: str) -> Outgoing:
        return self._out(
            inc,
            f"📁 المادة: <b>{esc(subject_name)}</b>\n\nاكتب عنوان الملف زي ما تحب يظهر للطلاب "
            "(مثلاً: محاضرة 3 - العقد الإداري).\nأو /cancel للإلغاء.",
            [[Button("❌ إلغاء", "menu:main")]],
        )

    # ---------------------------------------------------------- quiz taking
    def _start_quiz(self, inc: Incoming, user: dict, quiz_id: int) -> list[Outgoing]:
        quiz = self.db.get_quiz(quiz_id)
        if quiz is None:
            return [self._out(inc, "مفيش اختبار بالرقم ده.", self._back_rows(user))]
        if quiz["status"] != "published":
            return [
                self._out(inc, "⏳ الاختبار ده مش منشور دلوقتي.", [[Button("🏠 القائمة", "menu:main")]], edit=True)
            ]
        attempt = self.db.get_attempt(quiz["id"], user["user_id"])
        retakes = self.db.get_flag("allow_retakes", False)
        if attempt and attempt["submitted_at"] and not retakes:
            return [self._attempt_card(inc, quiz, attempt)]
        if attempt and attempt["submitted_at"] is not None and retakes:
            self.db.delete_attempt(quiz["id"], user["user_id"])
            attempt = None
        if attempt is None:
            attempt = self.db.start_attempt(
                quiz["id"], user["user_id"], self._total_points(quiz), now=self.clock()
            )
        answered = {a["question_id"] for a in self.db.get_answers(attempt["id"])}
        pos = None
        for index, question in enumerate(quiz["questions"]):
            if question["id"] not in answered:
                pos = index
                break
        if pos is None:
            return self._submit_attempt(inc, user, quiz, attempt)
        self.sessions[user["user_id"]] = Session(
            "taking", {"quiz_id": quiz["id"], "attempt_id": attempt["id"], "pos": pos, "chosen": []}
        )
        return [self._question_card(inc, user, quiz, attempt, pos)]

    @staticmethod
    def _total_points(quiz: dict) -> float:
        return float(sum(float(q["points"]) for q in quiz["questions"]))

    def _remaining(self, quiz: dict, attempt: dict) -> float | None:
        limit = quiz.get("time_limit_minutes")
        if not limit:
            return None
        return attempt["started_at"] + limit * 60 - self.clock()

    def _option_order(self, attempt: dict, quiz: dict) -> dict:
        import json as _json

        if not self.db.get_flag("shuffle_options", False):
            return {}
        order = _json.loads(attempt.get("option_order") or "{}")
        changed = False
        for question in quiz["questions"]:
            if question["kind"] != "mcq":
                continue
            key = str(question["id"])
            if key not in order:
                indexes = list(range(len(question["options"])))
                self.rng.shuffle(indexes)
                order[key] = indexes
                changed = True
        if changed:
            self.db.conn.execute(
                "UPDATE attempts SET option_order=? WHERE id=?", (_json.dumps(order), attempt["id"])
            )
            self.db.conn.commit()
        return order

    def _question_card(self, inc: Incoming, user: dict, quiz: dict, attempt: dict, pos: int) -> Outgoing:
        session = self.sessions.get(user["user_id"])
        if session is None or session.name != "taking":
            self.sessions[user["user_id"]] = Session(
                "taking", {"quiz_id": quiz["id"], "attempt_id": attempt["id"], "pos": pos, "chosen": []}
            )
            session = self.sessions[user["user_id"]]
        question = quiz["questions"][pos]
        total = len(quiz["questions"])
        head = f"<b>{esc(quiz['title'])}</b>\nسؤال {pos + 1} من {total}"
        remaining = self._remaining(quiz, attempt)
        if remaining is not None:
            if remaining <= 0:
                return self._submit_attempt(inc, user, quiz, attempt, timed_out=True)
            head += f" · ⏱ باقي {grading.format_seconds(remaining)}"
        if question["kind"] == "essay":
            body = (
                f"{head}\n\n✍️ <b>سؤال مقالي</b> — من {fmt_points(question['points'])} "
                f"{'درجة' if float(question['points']) == 1 else 'درجات'}\n\n"
                f"{esc(question['text'])}\n\n"
                "اكتب إجابتك في رسالة واحدة. لو مش عارف، اضغط «تخطي»."
            )
            rows = [[Button("⏭ تخطي السؤال", f"q:skip:{quiz['id']}:{pos}")]]
            return self._out(inc, body, rows, edit=True)
        order = self._option_order(attempt, quiz).get(str(question["id"])) or list(
            range(len(question["options"]))
        )
        multi = len(question["correct"]) > 1
        chosen = session.data.get("chosen", []) if multi else []
        body = f"{head}\n\n{esc(question['text'])}\n\n"
        body += "اختار كل الإجابات الصحيحة وبعدين «تأكيد»." if multi else "اختار إجابة واحدة."
        rows = []
        for display_index, original_index in enumerate(order):
            mark = "✅ " if original_index in chosen else ""
            label = f"{mark}{letter(display_index)}) {question['options'][original_index]}"
            rows.append([Button(label[:60], f"q:opt:{quiz['id']}:{pos}:{display_index}")])
        if multi:
            rows.append([Button("✅ تأكيد الإجابة", f"q:ok:{quiz['id']}:{pos}")])
        rows.append([Button("⏭ تخطي السؤال", f"q:skip:{quiz['id']}:{pos}")])
        return self._out(inc, body, rows, edit=True)

    def _take_essay_answer(self, inc: Incoming, user: dict, text: str) -> list[Outgoing]:
        session = self.sessions.get(user["user_id"])
        if session is None:
            return [self._main_menu(inc, user)]
        quiz = self.db.get_quiz(session.data["quiz_id"])
        attempt = self.db.get_attempt_by_id(session.data["attempt_id"])
        if quiz is None or attempt is None:
            self.sessions.pop(user["user_id"], None)
            return [self._main_menu(inc, user, note="الاختبار اتغير، ابدأ تاني.")]
        remaining = self._remaining(quiz, attempt)
        if remaining is not None and remaining <= 0:
            return self._submit_attempt(inc, user, quiz, attempt, timed_out=True)
        pos = session.data["pos"]
        question = quiz["questions"][pos]
        if question["kind"] != "essay":
            return [self._question_card(inc, user, quiz, attempt, pos)]
        answer_text = text.strip()
        if len(answer_text) < 2:
            return [self._out(inc, "الإجابة قصيرة أوي. اكتب إجابتك، أو اضغط «تخطي».")]
        self.db.save_answer(
            attempt["id"],
            question["id"],
            [],
            False,
            points_awarded=None,
            answer_text=answer_text[:4000],
            submission_code=self._new_submission_code(),
        )
        session.data["pos"] = pos + 1
        session.data["chosen"] = []
        if session.data["pos"] >= len(quiz["questions"]):
            return self._submit_attempt(inc, user, quiz, attempt)
        return [self._question_card(inc, user, quiz, attempt, session.data["pos"])]

    def _new_submission_code(self) -> str:
        alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
        return "E-" + "".join(self.rng.choice(alphabet) for _ in range(5))

    def _record_mcq(self, attempt: dict, question: dict, original_choices: list[int]) -> None:
        ok = grading.is_correct(question, original_choices)
        points = float(question["points"]) if ok else 0.0
        self.db.save_answer(
            attempt["id"], question["id"], original_choices, ok, points_awarded=points
        )

    def _submit_attempt(
        self, inc: Incoming, user: dict, quiz: dict, attempt: dict, timed_out: bool = False
    ) -> list[Outgoing]:
        answers = self.db.get_answers(attempt["id"])
        score = sum(float(a["points_awarded"] or 0) for a in answers)
        total = self._total_points(quiz)
        pending = [a for a in answers if self._answer_pending(a, quiz)]
        self.db.submit_attempt(attempt["id"], score, total, timed_out, now=self.clock())
        if not pending:
            self.db.set_attempt_score(attempt["id"], score, finalized=True)
        self.sessions.pop(user["user_id"], None)
        lines = [bold("✅ تم تسليم الاختبار")]
        if timed_out:
            lines.append("⏱ الوقت خلص، اتسلم اللي جاوبته.")
        lines.append(f"درجتك: <b>{fmt_points(score)}</b> من <b>{fmt_points(total)}</b>")
        if pending:
            lines.append(
                f"\n📝 فيه <b>{len(pending)}</b> سؤال مقالي مستني تصحيح. "
                "هيوصلك إشعار بالدرجة النهائية أول ما يتصحح."
            )
        lines.append("\n" + bold("راجع إجاباتك:"))
        lines.append(self._review_block(quiz, answers))
        rows = [[Button("📊 درجاتي", "menu:scores"), Button("🏠 القائمة", "menu:main")]]
        outs = [self._out(inc, "\n".join(lines), rows)]
        outs.extend(self._notify_admins_pending(quiz, len(pending)))
        return outs

    @staticmethod
    def _answer_pending(answer: dict, quiz: dict) -> bool:
        for question in quiz["questions"]:
            if question["id"] == answer["question_id"]:
                return question["kind"] == "essay" and answer["points_awarded"] is None
        return False

    def _review_block(self, quiz: dict, answers: list[dict]) -> str:
        """الاختيار من متعدد بيظهر عادي، والمقالي بيتشوّش (سبويلر)."""
        by_question = {a["question_id"]: a for a in answers}
        lines = []
        for index, question in enumerate(quiz["questions"], start=1):
            answer = by_question.get(question["id"])
            lines.append(f"\n<b>{index})</b> {esc(question['text'])}")
            if question["kind"] == "essay":
                if answer and answer["answer_text"]:
                    if answer["points_awarded"] is not None:
                        status = f"✅ {fmt_points(answer['points_awarded'])}/{fmt_points(question['points'])}"
                    else:
                        status = "⏳ مستني تصحيح"
                    lines.append(f"   إجابتك (مشوّشة): {spoiler(answer['answer_text'][:600])} — {status}")
                else:
                    lines.append("   مفيش إجابة ❌")
                if question["model_answer"]:
                    lines.append(f"   الإجابة النموذجية: {spoiler(question['model_answer'])}")
                continue
            chosen = answer["chosen"] if answer else []
            if chosen:
                picked = "، ".join(letter(c) for c in chosen)
                lines.append(f"   إجابتك: {picked} {'✅' if answer and answer['is_correct'] else '❌'}")
            else:
                lines.append("   مفيش إجابة ❌")
            correct = "، ".join(
                f"{letter(c)}) {question['options'][c]}"
                for c in question["correct"]
                if c < len(question["options"])
            )
            lines.append(f"   الصح: {esc(correct)}")
            if question["explanation"]:
                lines.append(f"   💡 {esc(question['explanation'])}")
        return "\n".join(lines)

    def _notify_admins_pending(self, quiz: dict, count: int) -> list[Outgoing]:
        if count <= 0:
            return []
        return [
            self._to_user(
                admin_id,
                f"📥 فيه <b>{count}</b> إجابة مقالية مستنية التصحيح في «{esc(quiz['title'])}».",
                [[Button("📝 ابدأ التصحيح", "g:next")]],
            )
            for admin_id in sorted(self.admin_ids)
        ]

    def _attempt_card(self, inc: Incoming, quiz: dict, attempt: dict) -> Outgoing:
        total = attempt["total"] or self._total_points(quiz)
        score = attempt["score"] or 0
        percent = round(100 * score / total) if total else 0
        when = fmt_ts(attempt["submitted_at"], self.timezone)
        text = (
            f"<b>{esc(quiz['title'])}</b>\n\n"
            f"درجتك: <b>{fmt_points(score)}</b> من <b>{fmt_points(total)}</b> ({percent}%)\n"
            f"سلّمت: {when}"
        )
        if attempt["finalized_at"] is None:
            text += "\n⏳ فيه مقالي مستني تصحيح — الدرجة النهائية هتوصلك."
        return self._out(
            inc, text, [[Button("📊 درجاتي", "menu:scores"), Button("🏠 القائمة", "menu:main")]], edit=True
        )

    # ------------------------------------------------------------- results
    def _results_menu(self, inc: Incoming, user: dict) -> Outgoing:
        quizzes = [q for q in self.db.list_quizzes() if q["attempts_count"]]
        if not quizzes:
            return self._out(
                inc,
                "مفيش نتايج لسه. أول ما الطلاب يسلّموا هتلاقيها هنا.",
                [[Button("🏠 القائمة", "menu:main")]],
                edit=True,
            )
        rows = [
            [Button(f"#{q['id']} {q['title'][:26]} ({q['attempts_count']})", f"res:overview:{q['id']}")]
            for q in quizzes[:15]
        ]
        rows.append([Button("🏠 القائمة", "menu:main")])
        return self._out(inc, bold("📊 نتايج أنهي اختبار؟"), rows, edit=True)

    def _quiz_and_attempts(self, quiz_id_raw: str) -> tuple[dict | None, list[dict]]:
        quiz_id = self._as_int(quiz_id_raw)
        quiz = self.db.get_quiz(quiz_id) if quiz_id else None
        if quiz is None:
            return None, []
        return quiz, self.db.list_attempts(quiz["id"])

    def _results_overview(self, inc: Incoming, user: dict, quiz_id_raw: str) -> list[Outgoing]:
        quiz, attempts = self._quiz_and_attempts(quiz_id_raw)
        if quiz is None:
            return [self._out(inc, "مفيش اختبار بالرقم ده.")]
        submitted = [a for a in attempts if a["submitted_at"]]
        students = [s for s in self.db.list_users("student") if s["approved"]]
        total_points = self._total_points(quiz)
        percents = [
            round(100 * (a["score"] or 0) / (a["total"] or total_points or 1)) for a in submitted
        ]
        lines = [bold(f"📊 {quiz['title']}"), f"الدرجة الكلية: {fmt_points(total_points)}"]
        lines.append(f"سلّموا: <b>{len(submitted)}</b> من <b>{len(students)}</b> طالب")
        if submitted:
            average = round(sum(percents) / len(percents))
            best = max(submitted, key=lambda a: a["score"] or 0)
            worst = min(submitted, key=lambda a: a["score"] or 0)
            lines.append(f"المتوسط: <b>{average}%</b>")
            lines.append(
                f"أعلى درجة: {fmt_points(best['score'])} — {esc(best.get('display_name') or best['user_id'])}"
            )
            lines.append(
                f"أقل درجة: {fmt_points(worst['score'])} — {esc(worst.get('display_name') or worst['user_id'])}"
            )
            answers_map = self.db.answers_by_attempt([a["id"] for a in submitted])
            stats = grading.question_stats(quiz, submitted, answers_map)
            killer = grading.killer_question(stats)
            if killer and killer["correct_rate"] < 100:
                lines.append(
                    f"🎯 أصعب سؤال: س{killer['position'] + 1} ({killer['correct_rate']}% صح) — "
                    f"{esc(killer['text'][:60])}"
                )
            pending = sum(self.db.ungraded_count(a["id"]) for a in submitted)
            if pending:
                lines.append(f"⏳ مقالاتي مستنية التصحيح: <b>{pending}</b>")
        rows = [
            [Button("👥 درجات الطلاب", f"res:students:{quiz['id']}"), Button("📈 إحصائية الأسئلة", f"res:questions:{quiz['id']}")],
            [Button("📤 تصدير CSV", f"res:csv:{quiz['id']}"), Button("🔙 النتايج", "res:menu")],
            [Button("🏠 القائمة", "menu:main")],
        ]
        return [self._out(inc, "\n".join(lines), rows, edit=True)]

    def _results_students(self, inc: Incoming, user: dict, quiz_id_raw: str) -> list[Outgoing]:
        quiz, attempts = self._quiz_and_attempts(quiz_id_raw)
        if quiz is None:
            return [self._out(inc, "مفيش اختبار بالرقم ده.")]
        submitted = [a for a in attempts if a["submitted_at"]]
        lines = [bold(f"👥 درجات: {quiz['title']}")]
        if not submitted:
            lines.append("مفيش حد سلّم لسه.")
        for index, attempt in enumerate(submitted, start=1):
            total = attempt["total"] or 1
            percent = round(100 * (attempt["score"] or 0) / total)
            flag = " ⏳" if attempt["finalized_at"] is None else ""
            name = attempt.get("display_name") or str(attempt["user_id"])
            lines.append(
                f"{index}. {esc(name)} — <b>{fmt_points(attempt['score'])}</b>/{fmt_points(attempt['total'])} ({percent}%){flag}"
            )
        rows = [
            [Button("📈 إحصائية الأسئلة", f"res:questions:{quiz['id']}"), Button("📤 CSV", f"res:csv:{quiz['id']}")],
            [Button("🔙 رجوع", f"res:overview:{quiz['id']}")],
        ]
        return [self._out(inc, "\n".join(lines), rows, edit=True)]

    def _results_questions(self, inc: Incoming, user: dict, quiz_id_raw: str) -> list[Outgoing]:
        quiz, attempts = self._quiz_and_attempts(quiz_id_raw)
        if quiz is None:
            return [self._out(inc, "مفيش اختبار بالرقم ده.")]
        submitted = [a for a in attempts if a["submitted_at"]]
        if not submitted:
            return [self._out(inc, "مفيش تسليمات لسه.", [[Button("🔙 رجوع", f"res:overview:{quiz['id']}")]], edit=True)]
        answers_map = self.db.answers_by_attempt([a["id"] for a in submitted])
        stats = grading.question_stats(quiz, submitted, answers_map)
        killer = grading.killer_question(stats)
        lines = [bold(f"📈 إحصائية كل سؤال — {quiz['title']}"), f"على {len(submitted)} تسليم"]
        for item in stats:
            question = quiz["questions"][item["position"]]
            if question["kind"] == "essay":
                graded = [
                    x
                    for answers in answers_map.values()
                    for x in answers
                    if x["question_id"] == question["id"] and x["points_awarded"] is not None
                ]
                avg = sum(float(a["points_awarded"]) for a in graded) / len(graded) if graded else 0
                lines.append(
                    f"\n<b>س{item['position'] + 1})</b> مقالي — اتجاوب {item['answered']}/{item['attempts']}، "
                    f"متوسط {fmt_points(round(avg, 2))}/{fmt_points(question['points'])}"
                )
                continue
            tag = (
                " 🎯 أصعب سؤال"
                if killer and killer["question_id"] == item["question_id"] and killer["correct_rate"] < 100
                else ""
            )
            lines.append(f"\n<b>س{item['position'] + 1})</b> {esc(item['text'][:80])}{tag}")
            lines.append(f"   صح: <b>{item['correct_rate']}%</b> ({item['correct_count']}/{item['attempts']})")
            counts = []
            for index, option in enumerate(item["options"]):
                mark = " ✅" if index in item["correct"] else ""
                counts.append(f"{letter(index)}) {item['option_counts'][index]} شخص{mark}")
            lines.append("   " + " · ".join(counts))
        rows = [
            [Button("👥 درجات الطلاب", f"res:students:{quiz['id']}"), Button("📤 CSV", f"res:csv:{quiz['id']}")],
            [Button("🔙 رجوع", f"res:overview:{quiz['id']}")],
        ]
        return [self._out(inc, "\n".join(lines), rows, edit=True)]

    def _results_csv(self, inc: Incoming, user: dict, quiz_id_raw: str) -> list[Outgoing]:
        quiz, attempts = self._quiz_and_attempts(quiz_id_raw)
        if quiz is None:
            return [self._out(inc, "مفيش اختبار بالرقم ده.")]
        submitted = [a for a in attempts if a["submitted_at"]]
        if not submitted:
            return [self._out(inc, "مفيش تسليمات لتصديرها.", [[Button("🔙 رجوع", f"res:overview:{quiz['id']}")]], edit=True)]
        answers_map = self.db.answers_by_attempt([a["id"] for a in submitted])
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        path = self.storage_dir / f"results-quiz{quiz['id']}-{int(self.clock())}.csv"
        results_csv(quiz, submitted, answers_map, path, self.timezone)
        return [
            self._out(
                inc,
                f"📤 ملف نتايج «{esc(quiz['title'])}» — {len(submitted)} طالب. بيفتح في إكسل عادي.",
                [[Button("🔙 رجوع", f"res:overview:{quiz['id']}")]],
                document=Attachment("path", str(path), path.name, "نتايج الاختبار"),
            )
        ]

    # ------------------------------------------------------- essay grading
    def _next_essay(self, inc: Incoming, user: dict) -> list[Outgoing]:
        item = self.db.next_ungraded_essay()
        if item is None:
            return [
                self._out(
                    inc,
                    "✅ مفيش إجابات مقالية مستنية التصحيح دلوقتي.",
                    [[Button("🏠 القائمة", "menu:main")]],
                    edit=True,
                )
            ]
        blind = self.db.get_flag("blind_marking", False)
        full = float(item["question_points"])
        head = (
            f"📝 <b>تصحيح مقالي</b> — {esc(item['quiz_title'])}\n"
            f"السؤال {item['question_position'] + 1}: {esc(item['question_text'])}\n"
            f"الدرجة من: <b>{fmt_points(full)}</b>\n"
        )
        if blind:
            head += f"🕶 تصحيح أعمى — كود الإجابة: <code>{esc(item['submission_code'] or '—')}</code>"
        else:
            head += f"الطالب: <b>{esc(item['display_name'] or item['student_id'])}</b> — <code>{item['student_id']}</code>"
        text = (
            head
            + "\n\n"
            + bold("إجابة الطالب (مشوّشة — دوس عليها تظهر):")
            + f"\n{spoiler(item['answer_text'] or 'مفيش إجابة')}"
        )
        if item["model_answer"]:
            text += f"\n\n<b>الإجابة النموذجية:</b>\n{spoiler(item['model_answer'])}"
        marks = sorted({0.0, round(full / 2, 2), full})
        rows = [
            [Button(f"{fmt_points(m)}", f"g:mark:{item['id']}:{fmt_points(m)}") for m in marks],
            [
                Button("✍️ درجة يدوية", f"g:type:{item['id']}"),
                Button("⏭ بعدين", "g:next"),
            ],
        ]
        return [self._out(inc, text, rows, edit=True)]

    def _apply_grade(self, inc: Incoming, user: dict, answer_id: int, points: float) -> list[Outgoing]:
        item = self.db.get_answer(answer_id)
        if item is None:
            return [self._out(inc, "الإجابة دي مش موجودة.")]
        full = float(item["question_points"])
        if points < 0 or points > full + 1e-9:
            return [self._out(inc, f"الدرجة لازم تكون من 0 لـ {fmt_points(full)}.")]
        graded = self.db.grade_essay(answer_id, points, inc.user_id)
        attempt = self.db.get_attempt_by_id(item["attempt_id"])
        quiz = self.db.get_quiz(item["quiz_id"])
        outs: list[Outgoing] = []
        if attempt is not None and quiz is not None:
            score, finalized = self._refresh_attempt_score(attempt, quiz)
            student_id = attempt["user_id"]
            lines = [
                f"✅ اتصحح: <b>{fmt_points(points)}</b> من <b>{fmt_points(full)}</b>",
                f"الطالب: {esc(item.get('display_name') or student_id)}",
            ]
            if finalized:
                lines.append(f"الدرجة النهائية للاختبار: {fmt_points(score)}")
            outs.append(self._out(inc, "\n".join(lines), [[Button("📝 التالي", "g:next"), Button("🏠 القائمة", "menu:main")]]))
            student_text = (
                f"📝 اتصحح سؤالك المقالي في «{esc(quiz['title'])}»\n"
                f"درجتك: <b>{fmt_points(points)}</b> من <b>{fmt_points(full)}</b>"
            )
            if finalized:
                total = attempt["total"] or self._total_points(quiz)
                percent = round(100 * score / total) if total else 0
                student_text += (
                    f"\n\n🎓 درجتك النهائية: <b>{fmt_points(score)}</b> من <b>{fmt_points(total)}</b> ({percent}%)"
                )
            outs.append(self._to_user(student_id, student_text, [[Button("📊 درجاتي", "menu:scores")]]))
        else:
            outs.append(self._out(inc, "اتحفظت الدرجة."))
        return outs

    def _refresh_attempt_score(self, attempt: dict, quiz: dict) -> tuple[float, bool]:
        answers = self.db.get_answers(attempt["id"])
        score = sum(float(a["points_awarded"] or 0) for a in answers)
        pending = any(self._answer_pending(a, quiz) for a in answers)
        self.db.set_attempt_score(attempt["id"], score, finalized=not pending)
        return score, not pending

    def _manual_grade(self, inc: Incoming, user: dict, answer_id: int, raw: str) -> list[Outgoing]:
        self.sessions.pop(inc.user_id, None)
        raw = raw.strip().replace("٫", ".")
        try:
            points = float(raw)
        except ValueError:
            return [self._out(inc, "اكتب الدرجة رقم، مثلاً: 2.5", [[Button("📝 التالي", "g:next")]])]
        return self._apply_grade(inc, user, answer_id, points)

    # --------------------------------------------------------------- files
    def _files_menu(self, inc: Incoming, user: dict) -> list[Outgoing]:
        subjects = self.db.list_subjects()
        if not subjects:
            note = "مفيش مواد لسه." if not is_admin(user) else "مفيش مواد لسه. ابعت ملف للبوت وهنسألك على المادة."
            return [self._out(inc, note, [[Button("🏠 القائمة", "menu:main")]], edit=True)]
        lines = [bold("📁 الملفات"), "اختار المادة:"]
        rows = [[Button(f"{s['name'][:30]} ({s['files_count']})", f"files:list:{s['id']}")] for s in subjects[:20]]
        rows.append([Button("🏠 القائمة", "menu:main")])
        return [self._out(inc, "\n".join(lines), rows, edit=True)]

    def _files_list(self, inc: Incoming, user: dict, subject_id: int) -> list[Outgoing]:
        subject = self.db.get_subject(subject_id)
        if subject is None:
            return [self._out(inc, "المادة دي مش موجودة.")]
        files = self.db.list_files(subject_id)
        lines = [bold(f"📁 {subject['name']}")]
        if not files:
            lines.append("مفيش ملفات في المادة دي لسه.")
        rows = []
        for item in files[:20]:
            lines.append(f"• {esc(item['title'])}")
            rows.append([Button(item["title"][:40], f"files:send:{item['id']}")])
            if is_admin(user):
                rows[-1].append(Button("🗑", f"files:del:{item['id']}"))
        rows.append([Button("🔙 المواد", "files:menu"), Button("🏠 القائمة", "menu:main")])
        return [self._out(inc, "\n".join(lines), rows, edit=True)]

    def _send_file(self, inc: Incoming, file_row_id: int) -> list[Outgoing]:
        item = self.db.get_file(file_row_id)
        if item is None:
            return [self._out(inc, "الملف ده مش موجود.")]
        return [
            self._out(
                inc,
                f"📄 <b>{esc(item['title'])}</b>\n📁 {esc(item['subject_name'])}",
                document=Attachment("file_id", item["file_id"], item["file_name"] or item["title"], item["title"]),
            )
        ]

    def _subjects_admin(self, inc: Incoming, user: dict, note: str = "") -> Outgoing:
        subjects = self.db.list_subjects()
        lines = [bold("🗂 المواد")]
        if note:
            lines.insert(0, note)
        if not subjects:
            lines.append("مفيش مواد. ابعت ملف وهنسألك، أو /addsubject اسم المادة")
        for subject in subjects:
            lines.append(f"#{subject['id']} {esc(subject['name'])} — {subject['files_count']} ملف")
        rows = [[Button(f"📁 {s['name'][:26]}", f"files:list:{s['id']}")] for s in subjects[:10]]
        rows.append([Button("🏠 القائمة", "menu:main")])
        return self._out(inc, "\n".join(lines), rows, edit=True)

    # ------------------------------------------------------------ callbacks
    ADMIN_CALLBACK_PREFIXES = (
        "quiz:",
        "res:",
        "inv:",
        "set:",
        "adm:",
        "g:",
        "files:pick:",
        "files:newsubj",
        "files:del:",
        "restore:",
    )

    def _handle_callback(self, inc: Incoming, user: dict) -> list[Outgoing]:
        data = inc.callback_data or ""
        if not data:
            return [self._main_menu(inc, user)]
        if not is_active(user):
            return self._ask_code(inc, user, "")
        if not is_admin(user) and data.startswith(self.ADMIN_CALLBACK_PREFIXES):
            return [self._out(inc, ADMIN_ONLY_MESSAGE)]
        parts = data.split(":")
        head = parts[0]

        if data == "menu:main":
            return [self._main_menu(inc, user)]
        if data == "menu:help":
            return [self._out(inc, self._help_text(user), self._back_rows(user), edit=True)]
        if data == "menu:quizzes":
            return [self._student_quizzes(inc, user)]
        if data == "menu:scores":
            return [self._my_scores(inc, user)]

        if head == "quiz":
            if len(parts) == 2:
                if parts[1] == "new":
                    return self._start_new_quiz(inc, user)
                if parts[1] == "list":
                    return [self._quiz_list(inc, user)]
                if parts[1] == "format":
                    return [self._quiz_format_help(inc)]
            if len(parts) == 3:
                action, target = parts[1], parts[2]
                if action == "view":
                    return [self._quiz_card(inc, user, target)]
                if action == "pub":
                    return self._quiz_action(inc, user, "publish", target)
                if action == "close":
                    return self._quiz_action(inc, user, "close", target)
                if action == "del":
                    return self._quiz_action(inc, user, "delete", target)
                if action == "edit":
                    return self._quiz_action(inc, user, "edit", target)
                if action == "delok":
                    quiz_id = self._as_int(target)
                    ok = self.db.delete_quiz(quiz_id) if quiz_id else False
                    return [
                        self._out(
                            inc,
                            "اتمسح خالص." if ok else "مش لاقي الاختبار.",
                            [[Button("🗂 اختباراتي", "quiz:list")]],
                            edit=True,
                        )
                    ]

        if head == "q":
            if len(parts) == 3 and parts[1] == "start":
                return self._start_quiz(inc, user, self._as_int(parts[2]) or 0)
            if len(parts) == 5 and parts[1] == "opt":
                return self._answer_option(
                    inc,
                    user,
                    self._as_int(parts[2]) or 0,
                    self._as_int(parts[3]) or 0,
                    self._as_int(parts[4]) or 0,
                )
            if len(parts) == 4 and parts[1] == "ok":
                return self._confirm_multi(inc, user, self._as_int(parts[2]) or 0, self._as_int(parts[3]) or 0)
            if len(parts) == 4 and parts[1] == "skip":
                return self._skip_question(inc, user, self._as_int(parts[2]) or 0, self._as_int(parts[3]) or 0)

        if head == "res":
            if len(parts) == 2 and parts[1] == "menu":
                return [self._results_menu(inc, user)]
            if len(parts) == 3:
                if parts[1] == "overview":
                    return self._results_overview(inc, user, parts[2])
                if parts[1] == "students":
                    return self._results_students(inc, user, parts[2])
                if parts[1] == "questions":
                    return self._results_questions(inc, user, parts[2])
                if parts[1] == "csv":
                    return self._results_csv(inc, user, parts[2])

        if head == "inv":
            if len(parts) == 2 and parts[1] == "menu":
                return [self._invite_menu(inc, user)]
            if len(parts) == 2 and parts[1] == "list":
                return [self._invite_list(inc, user)]
            if len(parts) == 3 and parts[1] == "new":
                return self._generate_invites(inc, user, max(1, min(self._as_int(parts[2]) or 1, 50)))
            if len(parts) == 3 and parts[1] == "revoke":
                ok = self.db.revoke_invite(parts[2])
                return [self._invite_list(inc, user, note="تم إلغاء الكود." if ok else "مش لاقي الكود.")]

        if head == "set":
            if len(parts) == 2 and parts[1] == "menu":
                return [self._settings_menu(inc, user)]
            if len(parts) == 3 and parts[1] == "toggle":
                key = parts[2]
                if key in ("open_join", "blind_marking", "allow_retakes", "shuffle_options"):
                    self.db.set_flag(key, not self.db.get_flag(key, False))
                return [self._settings_menu(inc, user)]

        if data == "adm:students":
            return [self._students_list(inc, user)]

        if data == "restore:yes":
            return self._apply_restore(inc, user)
        if data == "restore:no":
            self.sessions.pop(inc.user_id, None)
            return [
                self._out(
                    inc,
                    "تم إلغاء الاسترجاع. مفيش حاجة اتغيرت.",
                    [[Button("🏠 القائمة", "menu:main")]],
                    edit=True,
                )
            ]
        if data == "restore:help":
            return [
                self._out(
                    inc,
                    bold("♻️ الاسترجاع في ٣ خطوات")
                    + "\n\n"
                    "1️⃣ ابعت ملف <code>.sqlite3</code> اللي وصلك من «نسخة احتياطية» للبوت (Forward عادي).\n"
                    "2️⃣ البوت هيفحصه ويعرضلك الأرقام اللي جواه.\n"
                    "3️⃣ اضغط «أيوه، استرجع» — وهيرجع كل حاجة زي ما كانت.\n\n"
                    "مش بيقبل أي ملف مش نسخة من البوت، وبياخد نسخة أمان من الحالة الحالية قبل الاستبدال.",
                    [[Button("🏠 القائمة", "menu:main")]],
                    edit=True,
                )
            ]

        if head == "g":
            if len(parts) == 2 and parts[1] == "next":
                return self._next_essay(inc, user)
            if len(parts) == 4 and parts[1] == "mark":
                answer_id = self._as_int(parts[2]) or 0
                try:
                    points = float(parts[3])
                except ValueError:
                    return [self._out(inc, "الدرجة غلط.")]
                return self._apply_grade(inc, user, answer_id, points)
            if len(parts) == 3 and parts[1] == "type":
                answer_id = self._as_int(parts[2]) or 0
                item = self.db.get_answer(answer_id)
                if item is None:
                    return [self._out(inc, "الإجابة دي مش موجودة.")]
                self.sessions[inc.user_id] = Session("grade_points", {"answer_id": answer_id})
                return [
                    self._out(
                        inc,
                        f"اكتب درجة من 0 لـ {fmt_points(float(item['question_points']))}، مثلاً: 2.5",
                        [[Button("⏭ بعدين", "g:next")]],
                    )
                ]

        if head == "files":
            if len(parts) == 2 and parts[1] == "menu":
                return self._files_menu(inc, user)
            if len(parts) == 2 and parts[1] == "newsubj":
                session = self.sessions.get(inc.user_id)
                doc = session.data.get("doc") if session else None
                self.sessions[inc.user_id] = Session("subject_name", {"doc": doc})
                return [self._out(inc, "اكتب اسم المادة الجديدة:", [[Button("❌ إلغاء", "menu:main")]])]
            if len(parts) == 3 and parts[1] == "list":
                return self._files_list(inc, user, self._as_int(parts[2]) or 0)
            if len(parts) == 3 and parts[1] == "send":
                return self._send_file(inc, self._as_int(parts[2]) or 0)
            if len(parts) == 3 and parts[1] == "pick":
                subject_id = self._as_int(parts[2]) or 0
                session = self.sessions.get(inc.user_id)
                doc = session.data.get("doc") if session else None
                subject = self.db.get_subject(subject_id)
                if doc is None or subject is None:
                    return [self._out(inc, "ابعت الملف تاني من فضلك.")]
                self.sessions[inc.user_id] = Session("file_title", {"doc": doc, "subject_id": subject_id})
                return [self._ask_file_title(inc, subject["name"])]
            if len(parts) == 3 and parts[1] == "del":
                file_id = self._as_int(parts[2]) or 0
                item = self.db.get_file(file_id)
                ok = self.db.delete_file(file_id)
                if ok and item:
                    return self._files_list(inc, user, item["subject_id"])
                return [self._out(inc, "مش لاقي الملف.")]

        return [self._main_menu(inc, user)]

    # ------------------------------------------------------ taking callbacks
    def _answer_option(
        self, inc: Incoming, user: dict, quiz_id: int, pos: int, display_index: int
    ) -> list[Outgoing]:
        quiz = self.db.get_quiz(quiz_id)
        attempt = self.db.get_attempt(quiz_id, user["user_id"]) if quiz else None
        session = self.sessions.get(user["user_id"])
        if quiz is None or attempt is None or session is None or session.name != "taking":
            return [
                self._out(
                    inc,
                    "الجلسة خلصت. ادخل الاختبار تاني من القائمة.",
                    [[Button("📝 الاختبارات", "menu:quizzes")]],
                    edit=True,
                )
            ]
        if pos != session.data.get("pos"):
            return [self._question_card(inc, user, quiz, attempt, session.data.get("pos", 0))]
        remaining = self._remaining(quiz, attempt)
        if remaining is not None and remaining <= 0:
            return self._submit_attempt(inc, user, quiz, attempt, timed_out=True)
        question = quiz["questions"][pos]
        order = self._option_order(attempt, quiz).get(str(question["id"])) or list(
            range(len(question["options"]))
        )
        if display_index < 0 or display_index >= len(order):
            return [self._question_card(inc, user, quiz, attempt, pos)]
        original = order[display_index]
        if len(question["correct"]) > 1:
            chosen = session.data.setdefault("chosen", [])
            if original in chosen:
                chosen.remove(original)
            else:
                chosen.append(original)
            return [self._question_card(inc, user, quiz, attempt, pos)]
        self._record_mcq(attempt, question, [original])
        return self._advance(inc, user, quiz, attempt, pos)

    def _confirm_multi(self, inc: Incoming, user: dict, quiz_id: int, pos: int) -> list[Outgoing]:
        quiz = self.db.get_quiz(quiz_id)
        attempt = self.db.get_attempt(quiz_id, user["user_id"]) if quiz else None
        session = self.sessions.get(user["user_id"])
        if quiz is None or attempt is None or session is None:
            return [
                self._out(
                    inc,
                    "الجلسة خلصت. ادخل الاختبار تاني.",
                    [[Button("📝 الاختبارات", "menu:quizzes")]],
                    edit=True,
                )
            ]
        if pos != session.data.get("pos"):
            return [self._question_card(inc, user, quiz, attempt, session.data.get("pos", 0))]
        chosen = sorted(session.data.get("chosen", []))
        if not chosen:
            return [self._out(inc, "اختار إجابة واحدة على الأقل الأول.", edit=True)]
        self._record_mcq(attempt, quiz["questions"][pos], chosen)
        return self._advance(inc, user, quiz, attempt, pos)

    def _skip_question(self, inc: Incoming, user: dict, quiz_id: int, pos: int) -> list[Outgoing]:
        quiz = self.db.get_quiz(quiz_id)
        attempt = self.db.get_attempt(quiz_id, user["user_id"]) if quiz else None
        session = self.sessions.get(user["user_id"])
        if quiz is None or attempt is None or session is None:
            return [
                self._out(
                    inc,
                    "الجلسة خلصت. ادخل الاختبار تاني.",
                    [[Button("📝 الاختبارات", "menu:quizzes")]],
                    edit=True,
                )
            ]
        if pos != session.data.get("pos"):
            return [self._question_card(inc, user, quiz, attempt, session.data.get("pos", 0))]
        question = quiz["questions"][pos]
        self.db.save_answer(attempt["id"], question["id"], [], False, points_awarded=0.0, answer_text="")
        return self._advance(inc, user, quiz, attempt, pos)

    def _advance(self, inc: Incoming, user: dict, quiz: dict, attempt: dict, pos: int) -> list[Outgoing]:
        session = self.sessions.get(user["user_id"])
        nxt = pos + 1
        if session is not None:
            session.data["pos"] = nxt
            session.data["chosen"] = []
        if nxt >= len(quiz["questions"]):
            return self._submit_attempt(inc, user, quiz, attempt)
        return [self._question_card(inc, user, quiz, attempt, nxt)]

    # --------------------------------------------------------- student views
    def _student_quizzes(self, inc: Incoming, user: dict) -> Outgoing:
        quizzes = self.db.list_quizzes("published")
        if not quizzes:
            return self._out(
                inc,
                "مفيش اختبارات متاحة دلوقتي. ارجع بعدين.",
                [[Button("🏠 القائمة", "menu:main")]],
                edit=True,
            )
        lines = [bold("📝 الاختبارات المتاحة")]
        rows = []
        for quiz in quizzes[:15]:
            attempt = self.db.get_attempt(quiz["id"], user["user_id"])
            note = ""
            if attempt and attempt["submitted_at"]:
                total = attempt["total"] or 1
                note = f" — سلّمت: {round(100 * (attempt['score'] or 0) / total)}%"
            lines.append(
                f"\n• {esc(quiz['title'])}{note}\n  {quiz['questions_count']} سؤال"
                + (f" · ⏱ {quiz['time_limit_minutes']} دقيقة" if quiz["time_limit_minutes"] else "")
            )
            rows.append([Button(f"{quiz['title'][:34]}", f"q:start:{quiz['id']}")])
        rows.append([Button("🏠 القائمة", "menu:main")])
        return self._out(inc, "\n".join(lines), rows, edit=True)

    def _quiz_format_help(self, inc: Incoming) -> Outgoing:
        text = (
            bold("📄 صيغة الاختبار") + "\n\n"
            "<pre>#title: القانون الإداري - محاضرة 3\n"
            "#timer: 10\n"
            "#desc: اختياري - محاضرة الأسبوع\n\n"
            "1) إيه تعريف العقد الإداري؟\n"
            "- عقد مدني عادي\n"
            "* عقد إداري بيساهم في مرفق عام\n"
            "> الشرط الأساسي هو المشاركة في المرفق العام\n\n"
            "2) من شروط العقد الإداري؟\n"
            "- الإرادة\n"
            "* المشاركة في المرفق العام\n"
            "* الشروط الاستثنائية\n\n"
            "3) [مقالي] [3] اشرح نظرية الظروف الطارئة</pre>\n\n"
            "• <b>*</b> قبل الاختيار = صح (تقدر تحطها على أكتر من اختيار).\n"
            "• <b>&gt;</b> = شرح يظهر بعد التصحيح.\n"
            "• سؤال من غير اختيارات = <b>مقالي</b>، وبيتصحح يدوي.\n"
            "• <b>[3]</b> = درجة السؤال (الافتراضي 1).\n"
            "• <b>#timer</b> = وقت الاختبار بالدقايق (اختياري).\n\n"
            "أو ابعت ملف JSON:\n"
            '<pre>{"title": "اختبار 1", "time_limit_minutes": 10,\n'
            ' "questions": [{"text": "السؤال؟",\n'
            '   "options": ["أ", "ب", "ج"], "correct": [2],\n'
            '   "explanation": "ليه ج"}]}</pre>'
        )
        return self._out(inc, text, [[Button("📝 اختبار جديد", "quiz:new"), Button("🏠 القائمة", "menu:main")]])

    def _invite_list(self, inc: Incoming, user: dict, note: str = "") -> Outgoing:
        invites = self.db.list_invites()
        lines = [bold("📋 أكواد الدعوة")]
        if note:
            lines.insert(0, note)
        if not invites:
            lines.append("مفيش أكواد لسه.")
        for invite in invites[:40]:
            if invite["used_by"]:
                state = f"مستخدم — {esc(invite.get('used_by_name') or invite['used_by'])}"
            elif invite["revoked"]:
                state = "ملغي"
            else:
                state = "متاح"
            lines.append(f"<code>{invite['code']}</code> — {state}")
        rows = [
            [Button("➕ كود جديد", "inv:new:1"), Button("➕ ٥ أكواد", "inv:new:5")],
            [Button("🔙 رجوع", "inv:menu")],
        ]
        return self._out(inc, "\n".join(lines), rows, edit=True)
