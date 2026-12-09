from bot.aiogram_app import ADMIN_EXTRA_COMMANDS, STUDENT_COMMANDS, admin_commands


def test_student_command_list_fits_telegram_limits():
    assert 1 <= len(STUDENT_COMMANDS) <= 100
    for command in STUDENT_COMMANDS:
        assert 1 <= len(command.command) <= 32
        assert 3 <= len(command.description) <= 256


def test_admin_list_is_a_superset():
    student = {c.command for c in STUDENT_COMMANDS}
    admin = {c.command for c in admin_commands()}
    assert student <= admin
    assert {c.command for c in ADMIN_EXTRA_COMMANDS} <= admin
    assert len(admin) == len(STUDENT_COMMANDS) + len(ADMIN_EXTRA_COMMANDS)


def test_admin_list_has_no_duplicate_commands():
    names = [c.command for c in admin_commands()]
    assert len(names) == len(set(names))
