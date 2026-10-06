"""Logging configuration module"""

import logging
import logging.config
import os
import sys
from pathlib import Path
from typing import Optional

from src.config.settings import settings


def setup_logging(log_file: Optional[str] = None) -> logging.Logger:
    """Setup logging configuration

    Args:
        log_file: Optional path to log file

    Returns:
        Configured logger instance
    """
    # Get log level from settings
    log_level = settings.get_logging_level()

    # Configure logging
    handlers_cfg: dict = {
        "console": {
            "class": "logging.StreamHandler",
            "level": settings.log_level,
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
            "level": settings.log_level,
            "formatter": "detailed",
            "filename": log_file,
            "maxBytes": 10485760,  # 10MB
            "backupCount": 5,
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
            "level": settings.log_level,
            "handlers": active_handlers,
        },
        "loggers": {
            "neo4j": {"level": "WARNING", "propagate": False},
            "neo4j.notifications": {"level": "ERROR", "propagate": False},
            "httpx": {"level": "WARNING", "propagate": False},
            "httpcore": {"level": "WARNING", "propagate": False},
            "anthropic": {"level": "WARNING", "propagate": False},
            "urllib3": {"level": "WARNING", "propagate": False},
            "sentence_transformers": {"level": "WARNING", "propagate": False},
            "huggingface_hub": {"level": "WARNING", "propagate": False},
        },
    }

    # Configure logging
    logging.config.dictConfig(log_config)

    # Get root logger
    logger = logging.getLogger("RAGSystem")

    # Log settings validation
    validation_errors = settings.validate_settings()
    if validation_errors:
        logger.error("Configuration validation errors:")
        for error in validation_errors:
            logger.error(f"  - {error}")

    return logger


def get_logger(name: str) -> logging.Logger:
    """Get logger for a specific module

    Args:
        name: Logger name (typically __name__)

    Returns:
        Logger instance
    """
    return logging.getLogger(name)


# Default logger instance
logger = get_logger(__name__)