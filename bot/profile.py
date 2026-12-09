"""كوبي بروفايل البوت (الاسم، الوصف، قائمة الأوامر).

كل النصوص هنا هي نفس اللي في docs/BOT_PROFILE.md، وأمر /setprofile بيطبّقها
على تيليجرام من جوه البوت نفسه (من غير ما حد يشوف التوكن).
صورة البروفايل مش بتتظبط من الـ API — دي من BotFather بـ /setuserpic.
"""
from __future__ import annotations

NAME = "امتحانات الدفعة — قانون"

SHORT_DESCRIPTION = "اختبارات وملفات الدفعة في مكان واحد. اختيار من متعدد ومقالي، ودرجتك على طول."

DESCRIPTION = (
    "بوت الدفعة: اختبر نفسك وذاكر من مكان واحد.\n"
    "\n"
    "• اختبارات اختيار من متعدد ومقالي، بوقت أو من غيره.\n"
    "• تصحيح فوري، وشرح لكل إجابة.\n"
    "• محاضرات وملازم مرتبة بالمادة.\n"
    "• درجاتك وتاريخك في كل اختبار.\n"
    "\n"
    "محتاج كود دعوة من المشرف عشان تدخل."
)

STUDENT_COMMANDS: list[tuple[str, str]] = [
    ("start", "القائمة الرئيسية"),
    ("help", "إزاي تستخدم البوت"),
    ("quizzes", "الاختبارات المتاحة"),
    ("files", "الملفات والمحاضرات"),
    ("scores", "درجاتي"),
    ("id", "رقمك على تيليجرام"),
    ("cancel", "إلغاء أي خطوة"),
]

ADMIN_EXTRA_COMMANDS: list[tuple[str, str]] = [
    ("newquiz", "اختبار جديد"),
    ("grade", "تصحيح المقالي"),
    ("results", "النتايج والإحصائيات"),
    ("invite", "أكواد الدعوة"),
    ("students", "الطلاب"),
    ("backup", "نسخة احتياطية"),
    ("setprofile", "ظبط بروفايل البوت"),
]

# حدود تيليجرام (بالوحدات اللي تيليجرام بيحسبها: UTF-16)
LIMITS = {"name": 64, "short_description": 120, "description": 512, "command": 32}


def tg_len(text: str) -> int:
    """طول النص بالطريقة اللي تيليجرام بيحسب بيها (UTF-16 code units)."""
    return len(text.encode("utf-16-le")) // 2


def check_limits() -> list[str]:
    """بيرجّع قائمة بالمشاكل، فاضية لو كل حاجة في الحدود."""
    problems = []
    for field, value in (
        ("name", NAME),
        ("short_description", SHORT_DESCRIPTION),
        ("description", DESCRIPTION),
    ):
        if tg_len(value) > LIMITS[field]:
            problems.append(f"{field}: {tg_len(value)} > {LIMITS[field]}")
    for command, _description in STUDENT_COMMANDS + ADMIN_EXTRA_COMMANDS:
        if tg_len(command) > LIMITS["command"]:
            problems.append(f"command {command!r} طويل")
    return problems
