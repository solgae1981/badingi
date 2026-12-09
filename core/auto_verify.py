# -*- coding: utf-8 -*-
"""
코딩 완료 후 자동 테스트 점검, 과거 오류 로그 수집, 오류 자동 수정 루프 지원 모듈.
UI와 분리된 순수 파이썬 표준 라이브러리 기반 코어 유틸리티입니다.
"""

from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .text_cleaner import decode_bytes_safe

MIN_AUTO_VERIFY_RETRIES = 1
MAX_AUTO_VERIFY_RETRIES = 5
DEFAULT_AUTO_VERIFY_RETRIES = 2

VERDICT_PASSED = "passed"
VERDICT_FIXED = "fixed"
VERDICT_RETRY = "retry"

VERDICT_MARKER_PASSED = "[자동점검:통과]"
VERDICT_MARKER_FIXED = "[자동점검:수정완료]"
VERDICT_MARKER_RETRY = "[자동점검:재수정필요]"

# 파일 생성·수정으로 간주하는 에이전트 도구 이름 패턴
_EDIT_TOOL_KEYWORDS = (
    "write_file",
    "edit_file",
    "replace_file_content",
    "multi_replace_file_content",
    "create_file",
    "patch_file",
    "apply_patch",
    "save_file",
)

# 작업 폴더 스냅샷/로그 탐색 시 건너뛸 디렉터리
_IGNORED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    "dist",
    "build",
    ".mypy_cache",
    ".pytest_cache",
    ".next",
    ".nuxt",
    "backup",
}

# 자동 복구 재시도를 해도 해결되기 어려운 외부 환경/인증 오류 패턴
_NON_RECOVERABLE_ERROR_IDS = {
    "agent_headless_permission_denied",
    "gemini_not_found",
    "api_auth_error",
    "api_quota_error",
    "network_error",
    "invalid_workdir",
}

# 권한 거부·시스템 보호 경계 등 자동 수정 대상이 아닌 도구 오류 패턴
_NON_RECOVERABLE_TOOL_ERROR_PATTERNS = (
    "permission check failed",
    "user denied permission",
    "permission denied for ",
    "hardcoded system protection boundary",
    "do not attempt to circumvent this denial",
    "so it was auto-denied",
    "headless mode cannot prompt for",
)

# 사용자가 명시적으로 오류 해결을 요청했는지 감지하는 키워드
_ERROR_INTENT_KEYWORDS = (
    "오류",
    "에러",
    "버그",
    "실패",
    "안 돼",
    "안돼",
    "안되",
    "고쳐",
    "수정",
    "해결",
    "예외",
    "크래시",
    "멈춤",
    "traceback",
    "error",
    "exception",
    "failed",
    "fix",
    "bug",
    "debug",
)


def normalize_auto_verify_retries(
    raw: Any,
    default: int = DEFAULT_AUTO_VERIFY_RETRIES,
) -> int:
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    return max(MIN_AUTO_VERIFY_RETRIES, min(MAX_AUTO_VERIFY_RETRIES, val))


def is_edit_tool_name(tool_name: str) -> bool:
    cleaned = (tool_name or "").strip().lower()
    if not cleaned:
        return False
    return any(keyword in cleaned for keyword in _EDIT_TOOL_KEYWORDS)


def extract_edited_file_path(
    tool_call: Dict[str, Any],
    workdir: str = "",
) -> Optional[str]:
    """파일 생성·수정 도구 호출 객체에서 대상 파일 경로(상대 경로 우선)를 추출합니다."""
    if not isinstance(tool_call, dict):
        return None
    raw_name = str(tool_call.get("name") or "")
    if not is_edit_tool_name(raw_name):
        return None

    args = tool_call.get("args") or tool_call.get("rawInput") or {}
    path_val = ""
    if isinstance(args, dict):
        for key in ("Path", "path", "TargetFile", "file_path", "filename", "FilePath"):
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                path_val = val.strip()
                break

    if not path_val:
        locs = tool_call.get("locations")
        if isinstance(locs, list) and locs:
            first = locs[0]
            if isinstance(first, dict) and first.get("path"):
                path_val = str(first["path"]).strip()

    if not path_val:
        return None

    return _to_display_relpath(path_val, workdir)


def _to_display_relpath(path_str: str, workdir: str) -> str:
    try:
        if workdir:
            real_w = os.path.realpath(workdir)
            real_p = os.path.realpath(path_str)
            if os.path.normcase(real_p).startswith(os.path.normcase(real_w) + os.sep):
                return os.path.relpath(real_p, real_w)
    except Exception:
        pass
    return path_str


def prompt_mentions_error_fix(prompt: str) -> bool:
    text = (prompt or "").strip().lower()
    if not text:
        return False
    return any(kw in text for kw in _ERROR_INTENT_KEYWORDS)


def is_recoverable_error_guide(guide: Optional[Dict[str, Any]]) -> bool:
    if not guide:
        return True
    return str(guide.get("id") or "") not in _NON_RECOVERABLE_ERROR_IDS


def is_non_recoverable_tool_error(error_text: str) -> bool:
    """권한 거부나 보안 경계 제한처럼 자동 수정으로 해결할 수 없는 도구 오류인지 판별합니다."""
    text = (error_text or "").strip().lower()
    if not text:
        return False
    return any(pattern in text for pattern in _NON_RECOVERABLE_TOOL_ERROR_PATTERNS)


def partition_tool_errors(
    errors: Sequence[str],
) -> Tuple[List[str], List[str]]:
    """도구 오류 목록을 (자동 수정 대상 오류, 권한 거부 등 비대상 오류)로 분리합니다."""
    recoverable: List[str] = []
    non_recoverable: List[str] = []
    for item in errors:
        text = str(item or "").strip()
        if not text:
            continue
        if is_non_recoverable_tool_error(text):
            non_recoverable.append(text)
        else:
            recoverable.append(text)
    return recoverable, non_recoverable


def snapshot_workdir_files(
    workdir: str,
    max_files: int = 2500,
    max_depth: int = 5,
) -> Dict[str, Tuple[int, int]]:
    """
    비대화형 실행 폴백 시 작업 폴더 내 파일 변경 여부를 감지하기 위한 경량 스냅샷을 만듭니다.
    반환값: {상대경로: (mtime_ns, size)}
    """
    result: Dict[str, Tuple[int, int]] = {}
    if not workdir or not os.path.isdir(workdir):
        return result

    base = os.path.realpath(workdir)
    base_depth = base.rstrip(os.sep).count(os.sep)

    try:
        for root, dirs, files in os.walk(base):
            cur_depth = root.rstrip(os.sep).count(os.sep) - base_depth
            dirs[:] = [
                d for d in dirs
                if d not in _IGNORED_DIRS and not d.startswith(".")
            ]
            if cur_depth >= max_depth:
                dirs[:] = []

            for fname in files:
                if fname.endswith((".pyc", ".pyo", ".log")):
                    continue
                full = os.path.join(root, fname)
                try:
                    st = os.stat(full)
                except OSError:
                    continue
                rel = os.path.relpath(full, base)
                result[rel] = (st.st_mtime_ns, st.st_size)
                if len(result) >= max_files:
                    return result
    except OSError:
        pass
    return result


def diff_workdir_snapshots(
    before: Dict[str, Tuple[int, int]],
    after: Dict[str, Tuple[int, int]],
) -> List[str]:
    changed: List[str] = []
    for rel, meta in after.items():
        if before.get(rel) != meta:
            changed.append(rel)
    changed.sort()
    return changed


def _read_log_tail(file_path: str, max_lines: int = 40, max_bytes: int = 16384) -> str:
    try:
        size = os.path.getsize(file_path)
        if size <= 0:
            return ""
        with open(file_path, "rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
            raw = fh.read()
        text = decode_bytes_safe(raw)
        lines = [line.rstrip() for line in text.splitlines() if line.strip()]
        if not lines:
            return ""
        return "\n".join(lines[-max_lines:])
    except OSError:
        return ""


def discover_log_files(workdir: str, max_files: int = 3) -> List[str]:
    """작업 폴더 루트와 logs/log 하위 폴더에서 최근 수정된 로그 파일을 찾습니다."""
    if not workdir or not os.path.isdir(workdir):
        return []

    candidates: List[Tuple[float, str]] = []
    search_dirs = [workdir]
    for sub in ("logs", "log"):
        sub_path = os.path.join(workdir, sub)
        if os.path.isdir(sub_path):
            search_dirs.append(sub_path)

    seen: set[str] = set()
    for folder in search_dirs:
        try:
            entries = os.listdir(folder)
        except OSError:
            continue
        for name in entries:
            low = name.lower()
            if not (low.endswith(".log") or low in ("error.txt", "errors.txt")):
                continue
            full = os.path.join(folder, name)
            norm = os.path.normcase(os.path.realpath(full))
            if norm in seen or not os.path.isfile(full):
                continue
            seen.add(norm)
            try:
                st = os.stat(full)
                if st.st_size <= 0:
                    continue
                candidates.append((st.st_mtime, full))
            except OSError:
                continue

    # error.log를 최우선으로 두고, 나머지는 최신 수정순 정렬
    candidates.sort(
        key=lambda item: (
            0 if os.path.basename(item[1]).lower() == "error.log" else 1,
            -item[0],
        )
    )
    return [path for _, path in candidates[:max_files]]


def collect_recent_error_logs(
    workdir: str,
    session_errors: Optional[Sequence[str]] = None,
    workdir_error_history: Optional[Sequence[str]] = None,
    max_total_chars: int = 3200,
) -> str:
    """
    작업 폴더 내 과거 로그 파일, 이전 세션 오류 기록, 현재 턴의 오류 내역을 모아
    에이전트가 참고할 수 있는 간결한 텍스트 블록으로 반환합니다.
    """
    sections: List[str] = []

    cur_errors = [str(e).strip() for e in (session_errors or []) if str(e).strip()]
    if cur_errors:
        joined = "\n".join(f"- {item[:400]}" for item in cur_errors[-6:])
        sections.append(f"[현재 작업 중 감지된 오류]\n{joined}")

    past_history = [str(e).strip() for e in (workdir_error_history or []) if str(e).strip()]
    if past_history:
        joined = "\n".join(f"- {item[:350]}" for item in past_history[-5:])
        sections.append(f"[이전 바딩이 실행에서 기록된 오류]\n{joined}")

    for log_path in discover_log_files(workdir):
        tail = _read_log_tail(log_path, max_lines=35)
        if tail:
            rel = _to_display_relpath(log_path, workdir)
            sections.append(f"[작업 폴더 로그 파일: {rel}]\n{tail}")

    if not sections:
        return ""

    combined = "\n\n".join(sections)
    if len(combined) > max_total_chars:
        combined = combined[:max_total_chars] + "\n... (이하 긴 로그 생략)"
    return combined


def attach_past_logs_to_prompt(prompt: str, past_logs: str) -> str:
    """오류 해결 요청 시 과거 로그 참고 정보를 프롬프트 뒤에 자연스럽게 덧붙입니다."""
    if not past_logs or not past_logs.strip():
        return prompt
    return (
        f"{prompt}\n\n"
        "[바딩이 자동 첨부: 작업 폴더 과거 오류 로그]\n"
        "오류 대응 시 아래 과거 로그 기록을 먼저 참고하여 원인을 파악하고 중복 오류를 방지해 주세요.\n"
        f"{past_logs}"
    )


def build_verify_prompt(
    edited_files: Sequence[str],
    past_logs: str = "",
    attempt: int = 1,
    max_attempts: int = DEFAULT_AUTO_VERIFY_RETRIES,
    recovery_only: bool = False,
) -> str:
    """
    코딩 완료 후 충돌·로직 오류 테스트 점검 및 자동 수정을 지시하는 프롬프트를 생성합니다.
    """
    files_list = [f for f in edited_files if f]
    if files_list:
        files_block = "\n".join(f"- {f}" for f in files_list[:25])
    else:
        files_block = "- (이번 작업에서 수정·영향받은 파일 전체)"

    header = (
        f"[바딩이 자동 오류 대응 및 재검증 요청 ({attempt}/{max_attempts}회)]"
        if recovery_only
        else f"[바딩이 자동 테스트 점검 및 오류 수정 요청 ({attempt}/{max_attempts}회)]"
    )

    lines = [
        header,
        "방금 진행한 작업 결과를 아래 절차대로 점검하고, 문제가 발견되면 직접 수정한 뒤 재검증해 주세요.",
        "",
        "대상 파일:",
        files_block,
        "",
        "점검 및 대응 절차:",
        "1. 변경한 코드와 기존 코드 사이에 함수·변수·경로·임포트·호출 규격 충돌이나 로직 오류가 없는지 교차 점검해 주세요.",
        "2. 프로젝트에 맞는 문법 검사(예: 파이썬 py_compile, 자바스크립트 구문 확인 등)와 기존 테스트 또는 핵심 동작 테스트를 직접 실행해 주세요.",
        "3. 오류가 발견되면 아래 과거 로그와 실행 오류를 함께 분석해 원인을 직접 수정하고, 수정 후 테스트를 다시 실행해 통과를 확인해 주세요.",
        "4. 모든 점검과 수정 결과를 사용자에게 쉬운 한국어로 간결하게 요약해 보고해 주세요.",
        "5. 답변의 맨 마지막 줄에는 반드시 아래 세 가지 판정 표시 중 하나만 단독 줄로 적어 주세요:",
        f"   - 충돌과 로직 오류가 없고 테스트를 통과한 경우: {VERDICT_MARKER_PASSED}",
        f"   - 오류를 발견해 수정한 뒤 재테스트까지 통과한 경우: {VERDICT_MARKER_FIXED}",
        f"   - 아직 해결되지 않은 오류가 남아 추가 수정이 필요한 경우: {VERDICT_MARKER_RETRY}",
    ]

    if past_logs and past_logs.strip():
        lines.extend([
            "",
            "[참고할 과거 오류 로그 및 직전 오류 내역]",
            past_logs.strip(),
        ])

    return "\n".join(lines)


def parse_verify_verdict(
    response_text: str,
    had_tool_errors: bool = False,
    exit_code: int = 0,
) -> str:
    """
    자동 검증 턴의 AI 응답과 도구 실패 여부를 분석해 최종 판정을 반환합니다.
    반환값: VERDICT_PASSED | VERDICT_FIXED | VERDICT_RETRY
    """
    text = response_text or ""

    # 마지막에 등장한 판정 마커를 우선 채택
    matches = list(
        re.finditer(
            r"\[자동점검:(통과|수정완료|재수정필요)\]",
            text,
        )
    )
    if matches:
        last_tag = matches[-1].group(1)
        if last_tag == "재수정필요":
            return VERDICT_RETRY
        if last_tag == "수정완료":
            return VERDICT_FIXED
        return VERDICT_PASSED

    # 마커가 누락된 경우 종료 코드나 도구 실패 여부로 안전 판단
    if exit_code != 0 or had_tool_errors:
        return VERDICT_RETRY
    return VERDICT_PASSED
