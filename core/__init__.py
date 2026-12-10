# -*- coding: utf-8 -*-
"""
바딩이 코어 패키지 (화면(UI)과 완전히 분리된 실행·스트리밍·오류 완충 엔진)
"""

from .acp_client import AcpError, AcpSessionManager
from .auto_verify import (
    DEFAULT_AUTO_VERIFY_RETRIES,
    build_verify_prompt,
    collect_recent_error_logs,
    normalize_auto_verify_retries,
    parse_verify_verdict,
)
from .browser import (
    SEPARATE_BROWSER_PROMPT_RULE,
    apply_separate_browser_env,
    detect_default_browser,
    get_browser_wrapper_path,
    is_valid_http_url,
    open_badingi_window,
    open_external_window,
)
from .config import SettingsStore
from .error_buffer import (
    analyze_error_output,
    check_environment,
    detect_agent_auth_status,
    detect_agent_cli,
    detect_agy_cli,
    detect_gemini_cli,
    detect_git,
    detect_node_npm,
    detect_powershell_execution_policy,
    detect_system_python,
    detect_winget,
    get_embedded_python_path,
    is_running_embedded_python,
    normalize_workdir,
    refresh_windows_path,
)
from .logger import get_error_logger, log_exception
from .runner import CommandRunner
from .setup_manager import ALLOWED_SETUP_ACTIONS, SETUP_ACTION_SPECS, SetupManager
from .sounds import get_sound_catalog, resolve_allowed_sound_path
from .text_cleaner import clean_line_for_reader, decode_bytes_safe
from .updater import UpdateManager, apply_update_from_zip, check_for_updates, get_local_version_info

__all__ = [
    "AcpError",
    "AcpSessionManager",
    "ALLOWED_SETUP_ACTIONS",
    "CommandRunner",
    "DEFAULT_AUTO_VERIFY_RETRIES",
    "SEPARATE_BROWSER_PROMPT_RULE",
    "SETUP_ACTION_SPECS",
    "SettingsStore",
    "SetupManager",
    "UpdateManager",
    "analyze_error_output",
    "apply_separate_browser_env",
    "apply_update_from_zip",
    "build_verify_prompt",
    "check_environment",
    "check_for_updates",
    "clean_line_for_reader",
    "collect_recent_error_logs",
    "decode_bytes_safe",
    "detect_agent_auth_status",
    "detect_agent_cli",
    "detect_agy_cli",
    "detect_default_browser",
    "detect_gemini_cli",
    "detect_git",
    "detect_node_npm",
    "detect_powershell_execution_policy",
    "detect_system_python",
    "detect_winget",
    "get_browser_wrapper_path",
    "get_embedded_python_path",
    "get_error_logger",
    "get_local_version_info",
    "get_sound_catalog",
    "is_running_embedded_python",
    "is_valid_http_url",
    "log_exception",
    "normalize_auto_verify_retries",
    "normalize_workdir",
    "open_badingi_window",
    "open_external_window",
    "parse_verify_verdict",
    "refresh_windows_path",
    "resolve_allowed_sound_path",
]
