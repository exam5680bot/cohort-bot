#!/usr/bin/env python3
"""تشغيل البوت من غير تيليجرام ولا توكن.

بيستخدم نفس المحرك اللي البوت بيستخدمه، فتقدر تجرّب كل حاجة من التيرمنال:

    python scripts/dry_run.py

أوامر خاصة داخل التجربة:
    :as 2000          غيّر المستخدم الحالي (1000 = مشرف افتراضي)
    :click q:start:1  اضغط زرار
    :doc path.txt     ابعت ملف (نصه بيتقرا لو .txt/.json)
    :grade 2.5        صحّح أول إجابة مقالية مستنية بدرجة 2.5
    :users            اعرض المستخدمين
    :quit

أو نفّذ سيناريو من ملف:

    python scripts/dry_run.py --script examples/dry_run_demo.txt
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bot.db import Database  # noqa: E402
from bot.engine import BotEngine, Doc, Incoming  # noqa: E402

DEMO_QUIZ = """#title: القانون الإداري - محاضرة 3
#timer: 10

1) إيه تعريف العقد الإداري؟
- عقد مدني عادي
* عقد إداري بيساهم في مرفق عام
> الشرط هو المشاركة في المرفق العام

2) من شروط العقد الإداري؟
- الإرادة
* المشاركة في المرفق العام
* الشروط الاستثنائية

3) [مقالي] [2] اشرح نظرية الظروف الطارئة
> الظروف الطارئة بتقوم على ثلاثة شروط
"""


def show(outs) -> None:
    for out in outs:
        print(f"\n🤖 [{out.chat_id}]")
        if out.text:
            print(out.text)
        for row in out.rows:
            print("   " + " | ".join(button.text for button in row))
        if out.document is not None:
            print(f"   📎 {out.document.kind}: {out.document.value}")


def main() -> None:
    parser = argparse.ArgumentParser(description="تشغيل بوت الدفعة محلياً من غير تيليجرام")
    parser.add_argument("--db", default=":memory:", help="مسار قاعدة البيانات (افتراضي: في الذاكرة)")
    parser.add_argument("--admin", type=int, default=1000, help="رقم المشرف")
    parser.add_argument("--script", help="ملف أوامر يتنفذ بالترتيب")
    parser.add_argument("--demo", action="store_true", help="يحضّر اختبار تجريبي منشور قبل ما تبدأ")
    args = parser.parse_args()

    db = Database(args.db)
    engine = BotEngine(db, admin_ids=(args.admin,), storage_dir=ROOT / "data" / "tmp")
    current = args.admin

    if args.demo:
        engine.handle(Incoming(kind="message", user_id=args.admin, chat_id=args.admin, text="/start"))
        engine.handle(Incoming(kind="message", user_id=args.admin, chat_id=args.admin, text="/newquiz"))
        show(engine.handle(Incoming(kind="message", user_id=args.admin, chat_id=args.admin, text=DEMO_QUIZ)))
        engine.handle(
            Incoming(kind="callback", user_id=args.admin, chat_id=args.admin, callback_data="quiz:pub:1", message_id=1)
        )
        print("\n— اختبار تجريبي جاهز (منشور) —")

    lines = None
    if args.script:
        lines = Path(args.script).read_text(encoding="utf-8").splitlines()

    while True:
        try:
            if lines is not None:
                if not lines:
                    break
                line = lines.pop(0)
            else:
                line = input(f"\n({current}) > ")
        except (EOFError, KeyboardInterrupt):
            print()
            break
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line in (":quit", ":q", "quit", "exit"):
            break
        if line.startswith(":as "):
            current = int(line.split()[1])
            print(f"— المستخدم الحالي: {current}")
            continue
        if line == ":users":
            for user in db.list_users():
                print(f"  {user['user_id']} — {user['display_name']} — {user['role']} — متفعّل={user['approved']}")
            continue
        if line.startswith(":click "):
            outs = engine.handle(
                Incoming(kind="callback", user_id=current, chat_id=current, callback_data=line[7:].strip(), message_id=1)
            )
            show(outs)
            continue
        if line.startswith(":grade "):
            item = db.next_ungraded_essay()
            if item is None:
                print("— مفيش إجابات مقالية مستنية التصحيح")
                continue
            points = line.split(maxsplit=1)[1].strip()
            show(
                engine.handle(
                    Incoming(
                        kind="callback",
                        user_id=current,
                        chat_id=current,
                        callback_data=f"g:mark:{item['id']}:{points}",
                        message_id=1,
                    )
                )
            )
            continue
        if line.startswith(":doc "):
            path = Path(line[5:].strip())
            text = path.read_text(encoding="utf-8") if path.suffix in (".txt", ".json") else None
            outs = engine.handle(
                Incoming(
                    kind="message",
                    user_id=current,
                    chat_id=current,
                    document=Doc(file_id=f"local:{path.name}", file_name=path.name, text=text),
                )
            )
            show(outs)
            continue
        show(engine.handle(Incoming(kind="message", user_id=current, chat_id=current, text=line)))

    db.close()


if __name__ == "__main__":
    main()
