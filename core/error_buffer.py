# -*- coding: utf-8 -*-
"""
윈도우 특유 오류 완충 계층 및 환경 빠른 점검 모듈.
실행 전 경로·인코딩 보정과 실행 중·후 오류 패턴 해석(원인 + 쉬운 해결 안내)을 담당합니다.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import sys
from typing import Any, Dict, List, Optional, Tuple


def normalize_workdir(raw_path: str) -> Tuple[Optional[str], Optional[str]]:
    """
    사용자가 입력한 작업 폴더 경로를 정규화하고 존재 여부를 검증합니다.
    윈도우 탐색기 '경로로 복사' 시 붙는 양끝 따옴표나 공백을 자동 정리합니다.
    반환값: (정규화된 경로 또는 None, 오류 메시지 또는 None)
    """
    if not raw_path or not raw_path.strip():
        return None, "작업 폴더 경로가 비어 있습니다. 폴더를 선택하거나 경로를 입력해 주세요."

    cleaned = raw_path.strip()
    if (cleaned.startswith('"') and cleaned.endswith('"')) or (
        cleaned.startswith("'") and cleaned.endswith("'")
    ):
        cleaned = cleaned[1:-1].strip()

    if not cleaned:
        return None, "작업 폴더 경로가 비어 있습니다. 폴더를 선택하거나 경로를 입력해 주세요."

    expanded = os.path.expanduser(cleaned)
    normalized = os.path.abspath(expanded)

    if not os.path.exists(normalized):
        return (
            None,
            f"지정한 작업 폴더를 찾을 수 없습니다: {normalized}. 폴더 이름이 정확한지 확인해 주세요.",
        )
    if not os.path.isdir(normalized):
        return (
            None,
            f"지정한 경로가 폴더가 아니라 파일입니다: {normalized}. 파일이 들어 있는 폴더를 지정해 주세요.",
        )
    return normalized, None


def build_powershell_utf8_script(command: str) -> str:
    """
    윈도우 파워쉘 실행 시 한글 인코딩 깨짐과 출력 버퍼링을 줄이기 위한
    사전 보정 스크립트를 앞에 붙여 반환합니다.
    """
    preamble = (
        "$ErrorActionPreference = 'Continue'\n"
        "try { [Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false) } catch {}\n"
        "try { [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false) } catch {}\n"
        "$OutputEncoding = [System.Text.UTF8Encoding]::new($false)\n"
        "$env:PYTHONUNBUFFERED = '1'\n"
        "$env:PYTHONIOENCODING = 'utf-8'\n"
        "$env:NO_COLOR = '1'\n"
    )
    return preamble + command + "\n"


def _detect_shell_info() -> Tuple[str, Optional[str]]:
    if platform.system() == "Windows":
        for candidate in ("pwsh", "powershell"):
            found = shutil.which(candidate)
            if found:
                return candidate, found
        return "powershell", None
    for candidate in ("zsh", "bash", "sh"):
        found = shutil.which(candidate)
        if found:
            return candidate, found
    return "shell", None


def detect_agent_cli() -> Tuple[Optional[str], Optional[str]]:
    """
    설치된 AI 에이전트 CLI를 자동 탐색합니다.
    안티그래비티 CLI(agy)를 최우선으로 찾고, 없으면 공식 제미나이 CLI(gemini)를 찾습니다.
    반환값: (종류 'agy' 또는 'gemini' 또는 None, 실행 경로 또는 None)
    """
    home = os.path.expanduser("~")
    is_win = platform.system() == "Windows"

    # 1순위: agy (Antigravity CLI)
    agy_path = shutil.which("agy")
    if not agy_path:
        candidates = (
            [
                os.path.join(home, ".local", "bin", "agy.exe"),
                os.path.join(home, ".local", "bin", "agy.cmd"),
                os.path.join(home, "AppData", "Local", "Programs", "antigravity", "agy.exe"),
            ]
            if is_win
            else [
                os.path.join(home, ".local", "bin", "agy"),
                "/opt/homebrew/bin/agy",
                "/usr/local/bin/agy",
            ]
        )
        for cand in candidates:
            if os.path.isfile(cand):
                agy_path = cand
                break
    if agy_path:
        return "agy", agy_path

    # 2순위: gemini (Google Gemini CLI)
    gemini_path = shutil.which("gemini")
    if gemini_path:
        return "gemini", gemini_path

    return None, None


def check_environment(workdir: str = "") -> Dict[str, Any]:
    """
    현재 PC의 실행 환경을 읽기 전용으로 빠르게 점검합니다.
    (OS, 작업 폴더, 파이썬, 쉘/파워쉘, 제미나이 CLI, API 키 설정 여부)
    """
    system_name = platform.system()
    os_label = {
        "Windows": f"Windows {platform.release()}",
        "Darwin": f"macOS {platform.mac_ver()[0]}",
        "Linux": "Linux",
    }.get(system_name, system_name)

    items: List[Dict[str, str]] = []

    # 1. 운영체제
    items.append({
        "name": "운영체제",
        "status": "정상",
        "detail": os_label,
    })

    # 2. 작업 폴더
    norm_dir, dir_err = normalize_workdir(workdir)
    if norm_dir:
        items.append({
            "name": "작업 폴더",
            "status": "정상",
            "detail": norm_dir,
        })
    else:
        items.append({
            "name": "작업 폴더",
            "status": "확인 필요",
            "detail": dir_err or "작업 폴더를 지정해 주세요.",
        })

    # 3. 파이썬
    py_version = f"Python {platform.python_version()}"
    items.append({
        "name": "파이썬",
        "status": "정상",
        "detail": f"{py_version} ({sys.executable})",
    })

    # 4. 쉘 / 파워쉘
    shell_name, shell_path = _detect_shell_info()
    if shell_path:
        items.append({
            "name": "파워쉘" if system_name == "Windows" else "터미널 쉘",
            "status": "정상",
            "detail": f"{shell_name} ({shell_path})",
        })
    else:
        items.append({
            "name": "파워쉘" if system_name == "Windows" else "터미널 쉘",
            "status": "오류",
            "detail": "실행 가능한 쉘을 찾지 못했습니다.",
        })

    # 5. AI 에이전트 CLI (agy 우선, gemini 병행 지원)
    agent_kind, agent_path = detect_agent_cli()
    if agent_kind == "agy" and agent_path:
        items.append({
            "name": "AI 에이전트 CLI",
            "status": "정상",
            "detail": f"안티그래비티 CLI (agy) 감지됨 ({agent_path})",
        })
    elif agent_kind == "gemini" and agent_path:
        items.append({
            "name": "AI 에이전트 CLI",
            "status": "정상",
            "detail": f"제미나이 CLI (gemini) 감지됨 ({agent_path})",
        })
    else:
        items.append({
            "name": "AI 에이전트 CLI",
            "status": "미설치",
            "detail": "agy 또는 gemini 명령어를 찾지 못했습니다. 테스트 모드와 명령어 실행 모드는 바로 사용할 수 있습니다.",
        })

    # 6. API 키 / 로그인 참고 안내 (값 자체는 노출하지 않음)
    has_api_key = bool(
        os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    )
    if has_api_key:
        items.append({
            "name": "인증 및 API 키",
            "status": "정상",
            "detail": "API 키 환경변수가 설정되어 있습니다.",
        })
    elif agent_kind == "agy":
        items.append({
            "name": "인증 및 API 키",
            "status": "참고",
            "detail": "안티그래비티 CLI(agy)는 구글 계정 로그인 상태를 자체 보관하므로 별도 환경변수가 없어도 정상 동작합니다.",
        })
    else:
        items.append({
            "name": "인증 및 API 키",
            "status": "참고",
            "detail": "환경변수에서는 보이지 않습니다. CLI에 구글 계정으로 이미 로그인되어 있다면 그대로 동작합니다.",
        })

    return {
        "os": system_name,
        "os_label": os_label,
        "is_windows": system_name == "Windows",
        "agent_available": bool(agent_path),
        "agent_kind": agent_kind or "",
        "agent_path": agent_path or "",
        "gemini_available": bool(agent_path),
        "gemini_path": agent_path or "",
        "items": items,
    }


# 오류 패턴 규칙 목록: (규칙 ID, 정규식 목록, 제목, 쉬운 원인 설명, 해결 방법 목록)
_ERROR_RULES: List[Tuple[str, List[str], str, str, List[str]]] = [
    (
        "agent_headless_permission_denied",
        [
            r"headless mode cannot prompt for",
            r"so it was auto-denied",
            r"jetski: no output produced",
            r"--dangerously-skip-permissions",
            r"permissions\.allow in settings\.json",
        ],
        "에이전트 도구 권한 자동 거부 (비대화형 모드)",
        "현재 비대화형 실행 모드에서는 높은 수준의 파일 생성이나 명령 실행 권한을 화면에서 직접 물어볼 수 없어 자동으로 거부되었습니다.",
        [
            "화면의 '권한 수준'을 '전면개방'으로 선택한 뒤 다시 실행하면 파일 생성과 명령 실행까지 막힘없이 진행됩니다.",
            "'부분개방'이나 '기본' 단계에서 특정 도구만 선택 허용하려면 사용자 폴더의 .gemini/antigravity-cli/settings.json 파일에 permissions.allow 규칙을 추가할 수 있습니다.",
        ],
    ),
    (
        "execution_policy",
        [
            r"PSSecurityException",
            r"running scripts is disabled on this system",
            r"이 시스템에서 스크립트를 실행할 수 없으므로",
            r"UnauthorizedAccess.*ExecutionPolicy",
            r"Execution_Policies",
        ],
        "윈도우 파워쉘 실행 정책 차단",
        "윈도우 보안 기본값 때문에 파워쉘 스크립트 실행이 막혔습니다.",
        [
            "바딩이의 명령어 실행 모드는 실행 정책 우회 옵션을 자동 적용하지만, 내부에서 다른 스크립트를 호출할 때 차단될 수 있습니다.",
            "파워쉘에서 'Set-ExecutionPolicy -Scope CurrentUser RemoteSigned'를 한 번 실행해 두면 현재 사용자 계정에서 스크립트 실행이 허용됩니다.",
        ],
    ),
    (
        "gemini_resume_option",
        [
            r"Unknown argument.*resume",
            r"unknown option.*resume",
            r"error: unknown option",
        ],
        "제미나이 CLI 이어가기 옵션 미지원",
        "설치된 제미나이 CLI 버전에서 이전 대화 이어가기 옵션을 인식하지 못했습니다.",
        [
            "화면에서 '이전 대화 이어가기' 체크를 해제하고 다시 실행해 주세요.",
            "계속 이어가기 기능이 필요하다면 제미나이 CLI를 최신 버전으로 업데이트해 주세요.",
        ],
    ),
    (
        "gemini_not_found",
        [
            r"'agy'은\(는\) 내부 또는 외부 명령",
            r"'agy' is not recognized",
            r"The term 'agy' is not recognized",
            r"agy: command not found",
            r"'gemini'은\(는\) 내부 또는 외부 명령",
            r"'gemini' is not recognized",
            r"The term 'gemini' is not recognized",
            r"gemini: command not found",
            r"AI 에이전트 CLI\(agy 또는 gemini\)를 찾지 못했습니다",
            r"제미나이 CLI\(gemini\)를 찾지 못했습니다",
        ],
        "AI 에이전트 CLI(agy 또는 gemini)를 찾을 수 없음",
        "현재 컴퓨터에 안티그래비티 CLI(agy) 또는 제미나이 CLI(gemini)가 설치되어 있지 않거나 실행 경로(PATH)에 등록되지 않았습니다.",
        [
            "파워쉘에서 'where.exe agy' 또는 'where.exe gemini'를 실행해 실제 설치 경로를 확인해 주세요.",
            "테스트 모드와 명령어 실행 모드는 에이전트 CLI 없이도 바로 사용할 수 있습니다.",
        ],
    ),
    (
        "python_not_found",
        [
            r"Python was not found",
            r"'python'은\(는\) 내부 또는 외부 명령",
            r"'python' is not recognized",
            r"The term 'python' is not recognized",
            r"'py' is not recognized",
        ],
        "파이썬 실행 명령 인식 실패",
        "윈도우가 python 명령의 위치를 찾지 못했거나 Microsoft Store 별칭과 충돌하고 있습니다.",
        [
            "명령어에서 python 대신 py를 입력해 실행되는지 확인해 주세요.",
            "윈도우 설정의 '앱 실행 별칭'에서 python.exe 및 python3.exe 항목을 끄고, 파이썬 설치 시 PATH 추가가 되어 있는지 확인해 주세요.",
        ],
    ),
    (
        "encoding_error",
        [
            r"UnicodeDecodeError",
            r"UnicodeEncodeError",
            r"'cp949' codec can't",
            r"'euc-kr' codec can't",
            r"charmap' codec can't",
        ],
        "윈도우 한글 인코딩 충돌",
        "윈도우 기본 문자 코드(CP949)와 UTF-8 한글 문서가 충돌해 글자를 읽거나 출력하지 못했습니다.",
        [
            "파이썬 코드에서 파일을 열 때 open(..., encoding='utf-8') 옵션을 명시해 주세요.",
            "바딩이는 실행 시 PYTHONIOENCODING=utf-8을 자동 적용하므로, 스크립트 내부의 파일 입출력 인코딩만 UTF-8로 맞추면 대부분 해결됩니다.",
        ],
    ),
    (
        "api_auth_error",
        [
            r"GEMINI_API_KEY",
            r"API_KEY_INVALID",
            r"API key not valid",
            r"UNAUTHENTICATED",
            r"Invalid API key",
            r"Please set an Auth method",
            r"401 Unauthorized",
            r"403 Forbidden",
        ],
        "제미나이 API 키 또는 계정 인증 오류",
        "제미나이 API 키가 설정되지 않았거나 만료·권한 오류가 발생했습니다.",
        [
            "윈도우 환경변수에 GEMINI_API_KEY가 올바르게 저장되어 있는지 확인해 주세요.",
            "API 키 복사 과정에서 앞뒤 공백이나 줄바꿈이 섞이지 않았는지 점검하고, 필요 시 새 키를 발급받아 다시 설정해 주세요.",
        ],
    ),
    (
        "api_quota_error",
        [
            r"RESOURCE_EXHAUSTED",
            r"429 Too Many Requests",
            r"Quota exceeded",
            r"rate limit",
        ],
        "제미나이 요청 한도 초과",
        "짧은 시간에 요청이 많았거나 무료·유료 API 사용 한도에 도달했습니다.",
        [
            "잠시 기다린 뒤 다시 요청해 주세요.",
            "반복 발생한다면 Google AI Studio에서 API 키의 사용량과 한도를 확인해 주세요.",
        ],
    ),
    (
        "path_not_found",
        [
            r"Cannot find path",
            r"지정된 경로를 찾을 수 없습니다",
            r"지정된 파일을 찾을 수 없습니다",
            r"No such file or directory",
            r"cannot find the path specified",
            r"FileNotFoundError",
        ],
        "파일 또는 폴더 경로 인식 실패",
        "명령어에 적은 파일이나 폴더가 현재 작업 폴더 안에 없거나, 공백이 들어간 경로에 따옴표가 빠져 있습니다.",
        [
            "상단의 '작업 폴더 경로'가 실행하려는 파일이 있는 폴더와 일치하는지 확인해 주세요.",
            "폴더나 파일 이름에 띄어쓰기가 있다면 경로 전체를 큰따옴표로 감싸서 입력해 주세요.",
        ],
    ),
    (
        "powershell_syntax",
        [
            r"ParserError",
            r"UnexpectedToken",
            r"MissingEndCurlyBrace",
            r"문자열에 종결자가 없습니다",
            r"예기치 않은 토큰",
        ],
        "파워쉘 명령 문법 오류",
        "입력한 명령어의 따옴표, 괄호, 또는 파워쉘 구문이 닫히지 않았거나 잘못 표기되었습니다.",
        [
            "자연어로 인공지능에게 부탁할 때는 실행 방식을 '제미나이 요청'으로 선택해 주세요.",
            "직접 명령어를 실행할 때는 큰따옴표와 괄호가 짝이 맞는지 확인해 주세요.",
        ],
    ),
    (
        "network_error",
        [
            r"ENOTFOUND",
            r"ECONNREFUSED",
            r"ETIMEDOUT",
            r"fetch failed",
            r"getaddrinfo",
            r"ConnectionError",
            r"Network is unreachable",
        ],
        "네트워크 연결 오류",
        "인터넷 연결이 끊겼거나 방화벽·프록시가 제미나이 서버 접속을 막고 있습니다.",
        [
            "와이파이 또는 인터넷 연결 상태를 확인해 주세요.",
            "회사나 학교 네트워크라면 프록시 설정이나 보안 프로그램 차단이 있는지 확인해 주세요.",
        ],
    ),
    (
        "permission_denied",
        [
            r"Access is denied",
            r"액세스가 거부되었습니다",
            r"PermissionError",
            r"Permission denied",
            r"UnauthorizedAccessException",
        ],
        "파일 또는 폴더 접근 권한 부족",
        "현재 계정으로 수정할 수 없는 시스템 폴더이거나, 다른 프로그램이 해당 파일을 사용 중입니다.",
        [
            "바탕화면, 문서 폴더 등 사용자 권한으로 자유롭게 쓸 수 있는 작업 폴더를 선택해 주세요.",
            "수정하려는 파일이 메모장이나 엑셀 등 다른 프로그램에 열려 있다면 먼저 닫고 다시 시도해 주세요.",
        ],
    ),
]


def analyze_error_output(
    combined_output: str,
    exit_code: int,
    mode: str = "shell",
) -> Optional[Dict[str, Any]]:
    """
    실행 결과 출력과 종료 코드를 분석해 윈도우 특유 오류 완충 안내를 생성합니다.
    정상 종료(exit_code == 0)이고 명백한 오류 패턴이 없으면 None을 반환합니다.
    """
    text = combined_output or ""
    matched_guides: List[Dict[str, Any]] = []

    for rule_id, patterns, title, cause, solutions in _ERROR_RULES:
        for pat in patterns:
            if re.search(pat, text, re.IGNORECASE):
                matched_guides.append({
                    "id": rule_id,
                    "title": title,
                    "cause": cause,
                    "solutions": solutions,
                })
                break

    if matched_guides:
        primary = matched_guides[0]
        return {
            "id": primary["id"],
            "title": primary["title"],
            "cause": primary["cause"],
            "solutions": primary["solutions"],
            "exit_code": exit_code,
        }

    if exit_code != 0:
        if mode == "gemini":
            return {
                "id": "generic_gemini_error",
                "title": f"제미나이 실행이 오류(코드 {exit_code})로 종료됨",
                "cause": "제미나이 CLI 실행 중 예상하지 못한 문제가 발생했습니다.",
                "solutions": [
                    "아래 응답 로그의 마지막 몇 줄에서 구체적인 오류 문구를 확인해 주세요.",
                    "잠시 후 다시 시도하거나, '환경 점검' 버튼으로 제미나이 CLI와 작업 폴더 상태를 확인해 주세요.",
                ],
                "exit_code": exit_code,
            }
        return {
            "id": "generic_shell_error",
            "title": f"명령 실행이 오류(코드 {exit_code})로 종료됨",
            "cause": "명령어 또는 프로그램 실행 도중 오류가 발생했습니다.",
            "solutions": [
                "아래 응답 로그의 오류 메시지를 확인해 주세요.",
                "오류 메시지를 복사해 '제미나이 요청' 모드에 붙여넣고 해결 방법을 물어보실 수 있습니다.",
            ],
            "exit_code": exit_code,
        }

    return None
