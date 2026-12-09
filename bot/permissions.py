"""الصلاحيات: المشرف بيعمل كل حاجة، الطالب بيعمل حاجته بس."""
from __future__ import annotations

ADMIN_ONLY_MESSAGE = "الأمر ده للمشرفين بس."


class NotAllowed(Exception):
    """المستخدم مش مسموح له يعمل العملية دي."""


def is_admin(user: dict | None) -> bool:
    return bool(user) and user.get("role") == "admin"


def is_student(user: dict | None) -> bool:
    return bool(user) and user.get("role") != "admin"


def is_active(user: dict | None) -> bool:
    """الطالب لازم يكون متفعّل (كود دعوة) أو التسجيل المفتوح شغال."""
    if not user:
        return False
    return is_admin(user) or bool(user.get("approved"))


def require_admin(user: dict | None) -> None:
    if not is_admin(user):
        raise NotAllowed(ADMIN_ONLY_MESSAGE)
