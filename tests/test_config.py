import pytest

from bot.config import Config, _parse_admin_ids, load_dotenv


def test_admin_ids_accept_commas_spaces_and_semicolons():
    assert _parse_admin_ids("1, 2;3") == (1, 2, 3)
    assert _parse_admin_ids("") == ()


def test_admin_ids_reject_non_numbers():
    with pytest.raises(ValueError):
        _parse_admin_ids("123,abc")


def test_config_reads_port_and_timezone():
    config = Config.from_env({"BOT_TOKEN": " t ", "ADMIN_IDS": "7", "PORT": "8080", "BOT_TIMEZONE": ""})
    assert config.token == "t"
    assert config.admin_ids == (7,)
    assert config.health_port == 8080
    assert config.timezone == "Africa/Cairo"


def test_missing_token_exits_with_arabic_message():
    with pytest.raises(SystemExit) as exc:
        Config.from_env({}).require_token()
    assert "توكن" in str(exc.value)


def test_dotenv_is_loaded_without_overriding_real_env(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("# تعليق\nBOT_TOKEN=from-file\nADMIN_IDS=5\n", encoding="utf-8")
    monkeypatch.delenv("BOT_TOKEN", raising=False)
    monkeypatch.setenv("ADMIN_IDS", "9")
    load_dotenv(env_file)
    import os

    assert os.environ["BOT_TOKEN"] == "from-file"
    assert os.environ["ADMIN_IDS"] == "9"
