import logging

import pytest

from rosie.logging_setup import mask_secrets, setup_logging

TELEGRAM = "123456789:" + "A" * 35
GOOGLE = "AIza" + "B" * 35


def test_masks_telegram_token():
    assert TELEGRAM not in mask_secrets(f"token={TELEGRAM}")


def test_masks_google_key():
    assert mask_secrets(f"key {GOOGLE} end") == "key *** end"


def test_masks_bearer_keeps_prefix():
    assert mask_secrets("Authorization: Bearer abcdefghijklmnop1234") == (
        "Authorization: Bearer ***"
    )


def test_plain_text_untouched():
    assert mask_secrets("study DBMS at 6") == "study DBMS at 6"


def test_file_log_is_masked(tmp_path):
    logger = setup_logging(tmp_path / "logs", level=logging.DEBUG)
    logger.info("got %s", TELEGRAM)
    for h in logger.handlers:
        h.flush()
    content = (tmp_path / "logs" / "rosie.log").read_text(encoding="utf-8")
    assert "got ***" in content
    assert TELEGRAM not in content


def test_console_can_be_quieter_than_file(tmp_path):
    logger = setup_logging(tmp_path, console_level=logging.WARNING)
    console, file_handler = logger.handlers
    assert console.level == logging.WARNING
    assert file_handler.level == logging.NOTSET  # file keeps everything at INFO and up
    logger.handlers.clear()


def test_masks_telegram_token_inside_api_url():
    url = f"https://api.telegram.org/bot{TELEGRAM}/getUpdates"
    assert mask_secrets(url) == "https://api.telegram.org/bot***/getUpdates"


def test_traceback_is_masked_in_the_file(tmp_path):
    logger = setup_logging(tmp_path / "logs", level=logging.DEBUG)
    try:
        raise ConnectionError(f"https://api.telegram.org/bot{TELEGRAM}/getUpdates failed")
    except ConnectionError:
        logger.exception("poll failed")
    for h in logger.handlers:
        h.flush()
    content = (tmp_path / "logs" / "rosie.log").read_text(encoding="utf-8")
    assert "Traceback" in content and "bot***/getUpdates" in content
    assert TELEGRAM not in content
    logger.handlers.clear()


@pytest.mark.parametrize(
    "key",
    [
        "gsk_" + "a1B2" * 12,  # Groq
        "hf_" + "Zx9" * 12,  # Hugging Face
        "ghp_" + "Q7" * 18,  # GitHub classic
        "github_pat_" + "11AB_" * 10,
        "sk-or-v1-" + "f0" * 32,  # OpenRouter
    ],
)
def test_masks_free_tier_and_github_keys(key):
    assert mask_secrets(f"key={key} end") == "key=*** end"
