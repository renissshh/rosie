"""Logging: console + a rotating file under <data_dir>/logs/rosie.log.

Secrets are masked before anything is written, so a pasted token or API key
never ends up on disk. Masking runs on the *formatted* record, so tracebacks
(`log.exception`) are masked too, not only the message.
"""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

_SECRET_PATTERNS = [
    # Telegram bot token; no \b at the start, so it is also caught inside URLs (".../bot123:ABC")
    re.compile(r"(?<!\d)\d{6,12}:[A-Za-z0-9_-]{30,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"),  # Google API key
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),  # OpenAI-style key (also OpenRouter sk-or-)
    re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b"),  # Groq (free-tier fallback)
    re.compile(r"\bhf_[A-Za-z0-9]{20,}\b"),  # Hugging Face
    re.compile(r"\b(?:ghp|gho|ghs)_[A-Za-z0-9]{30,}\b"),  # GitHub tokens
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}\b"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._-]{16,}"),
]


def mask_secrets(text: str) -> str:
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(lambda m: (m.group(1) if m.lastindex else "") + "***", text)
    return text


class MaskingFormatter(logging.Formatter):
    """Masks the whole formatted line: message, exception traceback and stack."""

    def format(self, record: logging.LogRecord) -> str:
        return mask_secrets(super().format(record))


def setup_logging(
    logs_dir: Path | None = None,
    level: int = logging.INFO,
    console_level: int | None = None,
) -> logging.Logger:
    """`console_level` lets the chat keep the terminal quiet while the file keeps INFO."""
    logger = logging.getLogger("rosie")
    logger.setLevel(level)
    logger.handlers.clear()
    logger.propagate = False
    fmt = MaskingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s")

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    console.setLevel(level if console_level is None else console_level)
    logger.addHandler(console)

    if logs_dir is not None:
        logs_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            logs_dir / "rosie.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"
        )
        file_handler.setFormatter(fmt)
        logger.addHandler(file_handler)
    return logger
