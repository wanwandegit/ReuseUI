"""Unified logging configuration for the Agent

setup_logging(log_file) initializes the logging system:
- console handler (always enabled)
- file handler (optional, RotatingFileHandler 10MB/3 backups)
- level=DEBUG in debug mode, otherwise INFO
- silences third-party libraries: httpx, urllib3, openai, PIL

Usage:
    from Agent.utils.logger import setup_logging, get_logger
    setup_logging(log_file="output/agent.log")
    log = get_logger(__name__)
"""

from __future__ import annotations

import io
import logging
import logging.config
import sys
from pathlib import Path
from typing import Optional


def _ensure_console_utf8() -> None:
    """The Windows console defaults to GBK, so characters such as '⋯'/'▶' in
    tool-call logs raise UnicodeEncodeError (the StreamHandler fails to write
    stdout and stderr floods with tracebacks).
    Rebind stdout/stderr to UTF-8 (errors=replace), as kg_query.py does."""
    if sys.platform != "win32":
        return
    for _attr in ("stdout", "stderr"):
        _stream = getattr(sys, _attr)
        if _stream and hasattr(_stream, "buffer"):
            try:
                setattr(sys, _attr, io.TextIOWrapper(
                    _stream.buffer, encoding="utf-8", errors="replace",
                    line_buffering=True,
                ))
            except Exception:
                pass


def setup_logging(
    log_file: Optional[str] = None,
    debug: bool = False,
) -> logging.Logger:
    """Initialize the logging system

    Args:
        log_file: log file path (when omitted, console output only)
        debug: debug mode, level=DEBUG with line numbers in the file handler

    Returns:
        the configured Agent root logger
    """
    # The console encoding must be rebound before dictConfig takes a reference to sys.stdout
    _ensure_console_utf8()

    log_level = logging.DEBUG if debug else logging.INFO

    handlers_cfg: dict = {
        "console": {
            "class": "logging.StreamHandler",
            "level": log_level,
            "formatter": "standard",
            "stream": sys.stdout,
        }
    }
    active_handlers = ["console"]

    if log_file:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handlers_cfg["file"] = {
            "class": "logging.handlers.RotatingFileHandler",
            "level": log_level,
            "formatter": "detailed",
            "filename": str(log_path),
            "maxBytes": 10_485_760,  # 10MB
            "backupCount": 3,
            "encoding": "utf8",
        }
        active_handlers.append("file")

    log_config = {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "standard": {
                "format": "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
                "datefmt": "%Y-%m-%d %H:%M:%S",
            },
            "detailed": {
                "format": "%(asctime)s [%(levelname)s] %(name)s:%(lineno)d: %(message)s",
                "datefmt": "%Y-%m-%d %H:%M:%S",
            },
        },
        "handlers": handlers_cfg,
        "root": {
            "level": log_level,
            "handlers": active_handlers,
        },
        "loggers": {
            "httpx": {"level": "WARNING", "propagate": False},
            "httpcore": {"level": "WARNING", "propagate": False},
            "urllib3": {"level": "WARNING", "propagate": False},
            "openai": {"level": "WARNING", "propagate": False},
            "PIL": {"level": "WARNING", "propagate": False},
            # Startup-only "Using proactor" noise from the event loop
            "asyncio": {"level": "WARNING", "propagate": False},
            # DEBUG on the neo4j driver prints BOLT protocol frames, connection
            # pool open/close, bookmarks and other heavy noise; raise it to
            # WARNING to keep the log readable. Query logs from the matching
            # stage go through Agent.* and are unaffected.
            "neo4j": {"level": "WARNING", "propagate": False},
            # DEBUG logging in the anthropic SDK prints full request bodies
            # (prompt text and tokens); raise it to WARNING to keep the log
            # readable. client.py's own logs go through Agent.* and are unaffected.
            "anthropic": {"level": "WARNING", "propagate": False},
        },
    }

    logging.config.dictConfig(log_config)
    return logging.getLogger("Agent")


def get_logger(name: str) -> logging.Logger:
    """Get a module logger

    Args:
        name: usually __name__

    Returns:
        a Logger instance
    """
    return logging.getLogger(name)
