# -*- coding: utf-8 -*-
"""
바딩이 코어 패키지 (화면(UI)과 완전히 분리된 실행·스트리밍·오류 완충 엔진)
"""

from .acp_client import AcpError, AcpSessionManager
from .config import SettingsStore
from .error_buffer import (
    analyze_error_output,
    check_environment,
    detect_agent_cli,
    normalize_workdir,
)
from .logger import get_error_logger, log_exception
from .runner import CommandRunner
from .text_cleaner import clean_line_for_reader, decode_bytes_safe

__all__ = [
    "AcpError",
    "AcpSessionManager",
    "CommandRunner",
    "SettingsStore",
    "analyze_error_output",
    "check_environment",
    "clean_line_for_reader",
    "decode_bytes_safe",
    "detect_agent_cli",
    "get_error_logger",
    "log_exception",
    "normalize_workdir",
]
