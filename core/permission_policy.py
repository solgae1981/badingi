# -*- coding: utf-8 -*-
"""
바딩이 부분개방(auto) 모드용 안전 권한 분류기.
- 윈도우 등 agy acp의 네이티브 auto 모드가 미지원인 환경에서도
  맥 터미널 auto 수준에 가깝게 동작하도록 '낮은 위험 작업'만 선별해 자동 허용합니다.
- 보안 원칙(Fail-Closed): 확실히 안전한 작업 폴더 내 읽기/수정 및 단순 조회·테스트 명령만
  자동 허용하며, 삭제·설치·시스템 변경·외부 푸시·작업 폴더 바깥 수정·애매한 명령은
  모두 사용자 승인 요청으로 넘깁니다.
"""

from __future__ import annotations

import os
import re
import shlex
from typing import Any, Dict, List, Optional, Tuple

_READ_ONLY_FS_TOOLS = {
    "read_file",
    "view_file",
    "view_file_outline",
    "view_code_item",
    "list_dir",
    "find_by_name",
    "grep_search",
}

_READ_ONLY_WEB_TOOLS = {
    "search_web",
    "read_url_content",
}

_WORKSPACE_EDIT_TOOLS = {
    "write_file",
    "edit_file",
    "replace_file_content",
    "multi_replace_file_content",
    "create_file",
}

_COMMAND_TOOLS = {
    "run_command",
    "command",
    "execute_command",
    "bash",
    "powershell",
    "terminal",
}

_SAFE_PIPE_FILTERS = {
    "select-object",
    "select",
    "select-string",
    "sls",
    "measure-object",
    "measure",
    "sort-object",
    "sort",
    "format-table",
    "ft",
    "format-list",
    "fl",
    "findstr",
    "head",
    "tail",
    "wc",
    "grep",
}

_SAFE_GIT_READ_SUBCMDS = {
    "status",
    "diff",
    "log",
    "show",
    "rev-parse",
    "ls-files",
    "ls-remote",
    "describe",
    "shortlog",
}

_SAFE_GIT_BRANCH_FLAGS = {
    "-a",
    "--all",
    "-r",
    "--remotes",
    "-v",
    "-vv",
    "--verbose",
    "-l",
    "--list",
    "--show-current",
    "--no-color",
    "--color=never",
}

_SAFE_GIT_CONFIG_READ_FLAGS = {
    "--list",
    "-l",
    "--get",
    "--get-all",
    "--show-origin",
    "--show-scope",
    "--local",
    "--global",
    "--system",
}

_SAFE_PYTHON_MODULES = {
    "py_compile",
    "compileall",
    "unittest",
    "pytest",
    "doctest",
}

_SAFE_NPM_RUN_SCRIPTS = {
    "test",
    "lint",
    "typecheck",
    "check",
}

_SAFE_FS_INSPECT_CMDS = {
    "dir",
    "ls",
    "get-childitem",
    "gci",
    "type",
    "cat",
    "get-content",
    "gc",
    "select-string",
    "sls",
    "findstr",
    "test-path",
}

_VERSION_ONLY_TOOLS = {
    "agy",
    "agy.exe",
    "gemini",
    "gemini.cmd",
    "winget",
    "winget.exe",
    "pwsh",
    "pwsh.exe",
    "powershell",
    "powershell.exe",
}

_SAFE_VERSION_FLAGS = {"--version", "-v", "-V", "--help", "-h", "help"}

_PATH_ARG_KEYS = (
    "Path",
    "path",
    "TargetFile",
    "file_path",
    "filename",
    "DirectoryPath",
    "SearchPath",
)

_CMD_ARG_KEYS = ("CommandLine", "command", "cmd", "Command")

# PowerShell 2>&1 (오류 스트림 합치기)는 파일 쓰기가 아니므로 검사 전 제거 가능
_STDERR_MERGE_RE = re.compile(r"(?:^|\s)2>&1(?=\s|$)")


def pick_allow_option_id(
    options: List[Dict[str, str]],
    prefer_once: bool = True,
) -> str:
    """
    권한 선택지 목록에서 허용 option_id를 고릅니다.
    부분개방에서는 다음 위험 명령까지 영구 허용되지 않도록 allow_once를 우선 선택합니다.
    """
    if not options:
        return ""
    if prefer_once:
        for opt in options:
            kind = str(opt.get("kind") or "").lower()
            oid = str(opt.get("option_id") or "").lower()
            if kind == "allow_once" or oid == "allow_once":
                return str(opt.get("option_id") or "")
    for opt in options:
        kind = str(opt.get("kind") or "").lower()
        oid = str(opt.get("option_id") or "").lower()
        if "allow" in kind or "allow" in oid:
            return str(opt.get("option_id") or "")
    return ""


def _strip_quotes(token: str) -> str:
    if len(token) >= 2 and (
        (token[0] == '"' and token[-1] == '"')
        or (token[0] == "'" and token[-1] == "'")
    ):
        return token[1:-1]
    return token


def is_path_within_workdir(
    path_str: str,
    workdir: str,
    allow_git_dir: bool = True,
) -> bool:
    """주어진 경로가 작업 폴더 내부에 안전하게 포함되는지 확인합니다."""
    if not path_str or not workdir:
        return False
    raw = _strip_quotes(path_str.strip())
    if not raw:
        return False
    try:
        real_work = os.path.realpath(workdir)
        candidate = raw if os.path.isabs(raw) else os.path.join(real_work, raw)
        real_target = os.path.realpath(candidate)
        norm_work = os.path.normcase(real_work)
        norm_target = os.path.normcase(real_target)
        if os.path.commonpath([norm_work, norm_target]) != norm_work:
            return False
        if not allow_git_dir:
            rel = os.path.relpath(real_target, real_work)
            first_part = rel.split(os.sep, 1)[0].lower()
            if first_part == ".git":
                return False
        return True
    except (ValueError, OSError):
        return False


def _extract_tool_paths(tool_call: Dict[str, Any]) -> List[str]:
    paths: List[str] = []
    args = tool_call.get("args") or tool_call.get("rawInput") or {}
    if isinstance(args, dict):
        for key in _PATH_ARG_KEYS:
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                paths.append(val.strip())
    locs = tool_call.get("locations")
    if isinstance(locs, list):
        for item in locs:
            if isinstance(item, dict):
                p = item.get("path")
                if isinstance(p, str) and p.strip():
                    paths.append(p.strip())
    return paths


def _extract_tool_command(tool_call: Dict[str, Any]) -> str:
    args = tool_call.get("args") or tool_call.get("rawInput") or {}
    if isinstance(args, dict):
        for key in _CMD_ARG_KEYS:
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def _split_outside_quotes(text: str, separators: Tuple[str, ...]) -> Optional[List[str]]:
    """따옴표 바깥의 구분자로만 명령 문자열을 나눕니다. 따옴표 짝이 맞지 않으면 None."""
    parts: List[str] = []
    buf: List[str] = []
    in_quote: Optional[str] = None
    i = 0
    n = len(text)
    sorted_seps = sorted(separators, key=len, reverse=True)
    while i < n:
        ch = text[i]
        if in_quote:
            buf.append(ch)
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            buf.append(ch)
            i += 1
            continue
        matched_sep = ""
        for sep in sorted_seps:
            if text.startswith(sep, i):
                matched_sep = sep
                break
        if matched_sep:
            parts.append("".join(buf).strip())
            buf = []
            i += len(matched_sep)
        else:
            buf.append(ch)
            i += 1
    if in_quote is not None:
        return None
    parts.append("".join(buf).strip())
    return [p for p in parts if p]


def _tokenize_command(segment: str) -> Optional[List[str]]:
    try:
        raw_tokens = shlex.split(segment, posix=False)
    except ValueError:
        return None
    return [_strip_quotes(t) for t in raw_tokens if t.strip()]


def _cmd_basename(token: str) -> str:
    cleaned = _strip_quotes(token.strip()).replace("\\", "/")
    return os.path.basename(cleaned).lower()


def _is_python_exe(token: str) -> bool:
    base = _cmd_basename(token)
    return base in ("python", "python3", "python.exe", "python3.exe", "py", "py.exe")


def _looks_like_outside_path(token: str, workdir: str) -> bool:
    """명령 인자가 작업 폴더 바깥을 가리키는 경로인지 보수적으로 검사합니다."""
    if not token or token.startswith("-"):
        return False
    if ".." in token.replace("\\", "/").split("/"):
        return not is_path_within_workdir(token, workdir)
    if os.path.isabs(token) or token.startswith("~") or (len(token) >= 2 and token[1] == ":"):
        return not is_path_within_workdir(token, workdir)
    return False


def _is_safe_git_command(args: List[str], workdir: str) -> bool:
    if not args:
        return False
    idx = 0
    # 선택적 선행 옵션: git -C <workdir 내부 경로> ...
    while idx < len(args) and args[idx] in ("-C", "--no-pager"):
        if args[idx] == "-C":
            if idx + 1 >= len(args):
                return False
            if not is_path_within_workdir(args[idx + 1], workdir):
                return False
            idx += 2
        else:
            idx += 1
    if idx >= len(args):
        return False

    sub = args[idx].lower()
    rest = args[idx + 1 :]

    if sub in ("--version", "-v", "--help", "-h"):
        return True
    if sub in _SAFE_GIT_READ_SUBCMDS:
        for t in rest:
            low = t.lower()
            if (
                low == "--output"
                or low.startswith("--output=")
                or low in ("--ext-diff", "--textconv", "--no-index")
                or _looks_like_outside_path(t, workdir)
            ):
                return False
        return True
    if sub == "branch":
        return all(t.lower() in _SAFE_GIT_BRANCH_FLAGS for t in rest)
    if sub == "remote":
        if not rest:
            return True
        first = rest[0].lower()
        return first in ("-v", "--verbose", "show", "get-url")
    if sub == "tag":
        return all(t.lower() in ("-l", "--list", "-n") for t in rest)
    if sub == "config":
        has_read_flag = any(t.lower() in ("--list", "-l", "--get", "--get-all") for t in rest)
        if not has_read_flag:
            return False
        for t in rest:
            low = t.lower()
            if low.startswith("-") and low not in _SAFE_GIT_CONFIG_READ_FLAGS:
                return False
        return True
    return False


def _is_safe_python_command(args: List[str], workdir: str) -> bool:
    if not args:
        return False
    first = args[0]
    if first in ("--version", "-V") and len(args) == 1:
        return True
    if first == "-m" and len(args) >= 2:
        mod = args[1].lower()
        if mod in _SAFE_PYTHON_MODULES:
            return all(not _looks_like_outside_path(t, workdir) for t in args[2:])
    return False


def _is_safe_pipe_filter(tokens: List[str]) -> bool:
    if not tokens:
        return False
    cmd = _cmd_basename(tokens[0])
    if cmd not in _SAFE_PIPE_FILTERS:
        return False
    # grep 등에 위험 옵션 차단
    for tok in tokens[1:]:
        if tok.lower() in ("-exec", "--exec"):
            return False
    return True


def _is_safe_single_command(tokens: List[str], workdir: str) -> bool:
    if not tokens:
        return False
    cmd_raw = tokens[0]
    cmd = _cmd_basename(cmd_raw)
    args = tokens[1:]

    # 작업 폴더 안으로의 디렉터리 이동
    if cmd in ("cd", "set-location", "sl"):
        if not args:
            return True
        target = args[-1]
        if target in (".", "./", ".\\"):
            return True
        return is_path_within_workdir(target, workdir)

    if cmd in ("pwd", "get-location", "gl"):
        return len(args) == 0

    if cmd in ("git", "git.exe"):
        return _is_safe_git_command(args, workdir)

    if _is_python_exe(cmd_raw):
        return _is_safe_python_command(args, workdir)

    if cmd in ("pytest", "pytest.exe"):
        return all(not _looks_like_outside_path(t, workdir) for t in args)

    if cmd in ("node", "node.exe"):
        if len(args) == 1 and args[0] in ("--version", "-v"):
            return True
        if len(args) == 2 and args[0] in ("--check", "-c"):
            return is_path_within_workdir(args[1], workdir)
        return False

    if cmd in ("npm", "npm.cmd"):
        if len(args) == 1 and args[0] in ("--version", "-v", "test"):
            return True
        if len(args) == 2 and args[0] == "run" and args[1].lower() in _SAFE_NPM_RUN_SCRIPTS:
            return True
        return False

    if cmd in _VERSION_ONLY_TOOLS:
        return len(args) == 1 and args[0] in _SAFE_VERSION_FLAGS

    if cmd in ("where", "where.exe", "which"):
        return 1 <= len(args) <= 3 and all(not t.startswith("/") for t in args)

    if cmd in _SAFE_FS_INSPECT_CMDS:
        return all(not _looks_like_outside_path(t, workdir) for t in args)

    return False


def is_safe_readonly_or_test_command(command: str, workdir: str) -> bool:
    """
    단순하고 부작용이 없는 조회·문법 점검·단위 테스트 명령인지 엄격하게(화이트리스트 기반) 판별합니다.
    """
    if not command or not command.strip():
        return False
    # 줄바꿈·서브쉘·스크립트블록은 모두 승인 요청으로 넘김
    if any(ch in command for ch in ("\n", "\r", "`", "{", "}")):
        return False
    if "$(" in command or "||" in command:
        return False

    # 무해한 2>&1만 제거한 뒤 리다이렉션(>, <)과 단독 & 차단
    cleaned = _STDERR_MERGE_RE.sub(" ", command).strip()
    if ">" in cleaned or "<" in cleaned:
        return False
    # &&는 허용하지만 단독 & (백그라운드/PowerShell 호출 연산자)는 차단
    if re.search(r"(?<!&)&(?!&)", cleaned):
        return False

    segments = _split_outside_quotes(cleaned, ("&&", ";"))
    if not segments or len(segments) > 4:
        return False

    for seg in segments:
        pipe_stages = _split_outside_quotes(seg, ("|",))
        if not pipe_stages or len(pipe_stages) > 3:
            return False
        first_tokens = _tokenize_command(pipe_stages[0])
        if not first_tokens or not _is_safe_single_command(first_tokens, workdir):
            return False
        for stage in pipe_stages[1:]:
            stage_tokens = _tokenize_command(stage)
            if not stage_tokens or not _is_safe_pipe_filter(stage_tokens):
                return False

    return True


def evaluate_partial_auto_permission(
    tool_call: Dict[str, Any],
    workdir: str,
    is_question_choice: bool = False,
) -> Tuple[bool, str]:
    """
    부분개방(auto) 모드에서 도구 권한 요청을 자동 허용할지 판단합니다.
    반환값: (자동 허용 여부, 사유)
    """
    if is_question_choice:
        return False, "사용자 선택 질문"

    if not isinstance(tool_call, dict):
        return False, "도구 정보 부족"

    raw_name = str(tool_call.get("name") or "").strip().lower()
    if not raw_name:
        return False, "도구 이름 미확인"

    if raw_name in _READ_ONLY_WEB_TOOLS:
        return True, "읽기 전용 웹 조회"

    if raw_name in _READ_ONLY_FS_TOOLS:
        paths = _extract_tool_paths(tool_call)
        if not paths:
            return True, "작업 폴더 내 읽기·검색"
        if all(is_path_within_workdir(p, workdir, allow_git_dir=True) for p in paths):
            return True, "작업 폴더 내 읽기·검색"
        return False, "작업 폴더 바깥 경로 읽기"

    if raw_name in _WORKSPACE_EDIT_TOOLS:
        paths = _extract_tool_paths(tool_call)
        if paths and all(is_path_within_workdir(p, workdir, allow_git_dir=False) for p in paths):
            return True, "작업 폴더 내 파일 수정"
        return False, "작업 폴더 바깥 또는 보호 경로 수정"

    if raw_name in _COMMAND_TOOLS or "command" in raw_name:
        cmd = _extract_tool_command(tool_call)
        if is_safe_readonly_or_test_command(cmd, workdir):
            return True, "안전한 조회·테스트 명령"
        return False, "직접 승인이 필요한 명령 실행"

    return False, "직접 승인이 필요한 도구 작업"
