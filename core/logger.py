# -*- coding: utf-8 -*-
"""
오류 로그 기록 모듈.
오류가 없을 때는 빈 error.log 파일을 생성하지 않습니다(delay=True).
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Optional

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ERROR_LOG_PATH = os.path.join(_BASE_DIR, "error.log")

_logger: Optional[logging.Logger] = None


def get_error_logger() -> logging.Logger:
    global _logger
    if _logger is not None:
        return _logger

    logger = logging.getLogger("badingi.error")
    logger.setLevel(logging.ERROR)
    logger.propagate = False
    if not logger.handlers:
        handler = logging.FileHandler(ERROR_LOG_PATH, encoding="utf-8", delay=True)
        handler.setFormatter(
            logging.Formatter("[%(asctime)s] %(levelname)s: %(message)s", "%Y-%m-%d %H:%M:%S")
        )
        logger.addHandler(handler)

    _logger = logger
    return logger


def log_exception(message: str, exc: Optional[BaseException] = None) -> None:
    logger = get_error_logger()
    if exc is not None:
        logger.error(message, exc_info=(type(exc), exc, exc.__traceback__))
    else:
        logger.error(message, exc_info=True)


def install_excepthook() -> None:
    def _hook(exc_type, exc_value, exc_traceback):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
            return
        get_error_logger().error(
            "처리되지 않은 예외 발생",
            exc_info=(exc_type, exc_value, exc_traceback),
        )

    sys.excepthook = _hook
