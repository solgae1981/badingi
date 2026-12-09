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

_PROJECT_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_embedded_python_path(base_dir: str = "") -> Optional[str]:
    """바딩이 폴더에 동봉된 포터블 파이썬(runtime/python) 실행 경로를 반환합니다."""
    root = os.path.abspath(base_dir) if base_dir else _PROJECT_BASE_DIR
    runtime_dir = os.path.join(root, "runtime", "python")
    candidates = (
        [
            os.path.join(runtime_dir, "pythonw.exe"),
            os.path.join(runtime_dir, "python.exe"),
        ]
        if platform.system() == "Windows"
        else [
            os.path.join(runtime_dir, "bin", "python3"),
            os.path.join(runtime_dir, "bin", "python"),
        ]
    )
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None


def is_running_embedded_python(base_dir: str = "") -> bool:
    """현재 바딩이 서버가 동봉 포터블 파이썬(runtime/python)으로 실행 중인지 확인합니다."""
    root = os.path.abspath(base_dir) if base_dir else _PROJECT_BASE_DIR
    runtime_dir = os.path.realpath(os.path.join(root, "runtime", "python"))
    try:
        exe_path = os.path.realpath(sys.executable)
    except OSError:
        exe_path = os.path.abspath(sys.executable)
    return os.path.normcase(exe_path).startswith(
        os.path.normcase(runtime_dir) + os.sep
    )


def _is_windows_store_python_stub(path_str: str) -> bool:
    """윈도우 Microsoft Store 미설치 안내용 0바이트 python 별칭인지 판별합니다."""
    if platform.system() != "Windows":
        return False
    norm = os.path.normcase(os.path.abspath(path_str))
    if f"{os.sep}microsoft{os.sep}windowsapps{os.sep}" not in norm:
        return False
    try:
        return os.path.getsize(path_str) == 0
    except OSError:
        return False


def detect_system_python(base_dir: str = "") -> Optional[str]:
    """
    동봉 포터블 파이썬(runtime/python)을 제외하고,
    사용자 코딩용으로 PC에 정식 설치된 시스템 파이썬 경로를 탐색합니다.
    """
    root = os.path.abspath(base_dir) if base_dir else _PROJECT_BASE_DIR
    runtime_dir = os.path.normcase(os.path.realpath(os.path.join(root, "runtime", "python")))

    names = ("py", "python", "python3") if platform.system() == "Windows" else ("python3", "python")
    for name in names:
        found = shutil.which(name)
        if not found:
            continue
        try:
            real_found = os.path.realpath(found)
        except OSError:
            real_found = os.path.abspath(found)
        if os.path.normcase(real_found).startswith(runtime_dir + os.sep):
            continue
        if _is_windows_store_python_stub(found):
            continue
        return found

    if not is_running_embedded_python(root) and os.path.isfile(sys.executable):
        return sys.executable
    return None


def refresh_windows_path() -> bool:
    """
    윈도우 레지스트리(시스템·사용자 환경변수)에서 최신 PATH를 다시 읽어
    현재 프로세스의 os.environ['PATH']에 반영합니다.
    도구 설치 직후 PC 재부팅 없이 새 실행 파일을 인식하기 위해 사용합니다.
    반환값: 새 경로 항목이 추가되었으면 True, 변경이 없거나 비윈도우면 False.
    """
    if platform.system() != "Windows":
        return False

    try:
        import winreg  # type: ignore
    except ImportError:
        return False

    registry_sources = (
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
        (winreg.HKEY_CURRENT_USER, r"Environment"),
    )

    reg_entries: List[str] = []
    for root_key, sub_key in registry_sources:
        try:
            with winreg.OpenKey(root_key, sub_key) as key:
                raw_val, _ = winreg.QueryValueEx(key, "Path")
                if isinstance(raw_val, str) and raw_val.strip():
                    expanded = os.path.expandvars(raw_val)
                    for part in expanded.split(os.pathsep):
                        cleaned = part.strip().strip('"')
                        if cleaned:
                            reg_entries.append(cleaned)
        except OSError:
            continue

    if not reg_entries:
        return False

    current_raw = os.environ.get("PATH", "")
    current_entries = [p.strip() for p in current_raw.split(os.pathsep) if p.strip()]
    seen: set[str] = {
        os.path.normcase(os.path.normpath(p)) for p in current_entries
    }

    added = False
    merged = list(current_entries)
    for entry in reg_entries:
        norm_key = os.path.normcase(os.path.normpath(entry))
        if norm_key not in seen:
            seen.add(norm_key)
            merged.append(entry)
            added = True

    if added:
        os.environ["PATH"] = os.pathsep.join(merged)
    return added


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


def detect_agy_cli() -> Optional[str]:
    """안티그래비티 CLI(agy) 실행 경로를 탐색합니다."""
    home = os.path.expanduser("~")
    is_win = platform.system() == "Windows"

    agy_path = shutil.which("agy")
    if agy_path:
        return agy_path

    candidates = (
        [
            os.path.join(home, "AppData", "Local", "agy", "bin", "agy.exe"),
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
            return cand
    return None


def detect_gemini_cli() -> Optional[str]:
    """공식 제미나이 CLI(gemini) 실행 경로를 탐색합니다."""
    gemini_path = shutil.which("gemini")
    if gemini_path:
        return gemini_path

    home = os.path.expanduser("~")
    if platform.system() == "Windows":
        appdata = os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
        candidates = [
            os.path.join(appdata, "npm", "gemini.cmd"),
            os.path.join(appdata, "npm", "gemini.exe"),
            os.path.join(appdata, "npm", "gemini"),
        ]
    else:
        candidates = [
            os.path.join(home, ".npm-global", "bin", "gemini"),
            "/opt/homebrew/bin/gemini",
            "/usr/local/bin/gemini",
        ]
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None


def detect_agent_cli() -> Tuple[Optional[str], Optional[str]]:
    """
    설치된 AI 에이전트 CLI를 자동 탐색합니다.
    안티그래비티 CLI(agy)를 최우선으로 찾고, 없으면 공식 제미나이 CLI(gemini)를 찾습니다.
    반환값: (종류 'agy' 또는 'gemini' 또는 None, 실행 경로 또는 None)
    """
    agy_path = detect_agy_cli()
    if agy_path:
        return "agy", agy_path

    gemini_path = detect_gemini_cli()
    if gemini_path:
        return "gemini", gemini_path

    return None, None


def detect_winget() -> Optional[str]:
    """윈도우 기본 패키지 설치 도구(winget) 경로를 탐색합니다."""
    if platform.system() != "Windows":
        return None
    found = shutil.which("winget")
    if found:
        return found
    home = os.path.expanduser("~")
    cand = os.path.join(home, "AppData", "Local", "Microsoft", "WindowsApps", "winget.exe")
    if os.path.isfile(cand):
        return cand
    return None


def detect_node_npm() -> Tuple[Optional[str], Optional[str]]:
    """Node.js 및 npm 실행 경로를 탐색합니다."""
    node_path = shutil.which("node")
    npm_path = shutil.which("npm")
    if platform.system() == "Windows":
        program_files = os.environ.get("ProgramFiles") or r"C:\Program Files"
        if not node_path:
            cand = os.path.join(program_files, "nodejs", "node.exe")
            if os.path.isfile(cand):
                node_path = cand
        if not npm_path:
            for name in ("npm.cmd", "npm.exe"):
                cand = os.path.join(program_files, "nodejs", name)
                if os.path.isfile(cand):
                    npm_path = cand
                    break
    return node_path, npm_path


def detect_git() -> Optional[str]:
    """Git 실행 경로를 탐색합니다."""
    found = shutil.which("git")
    if found:
        return found
    if platform.system() == "Windows":
        program_files = os.environ.get("ProgramFiles") or r"C:\Program Files"
        cand = os.path.join(program_files, "Git", "cmd", "git.exe")
        if os.path.isfile(cand):
            return cand
    return None


def detect_powershell_execution_policy() -> str:
    """
    윈도우 파워쉘의 유효 실행 정책(ExecutionPolicy)을 레지스트리 우선순위대로 빠르게 조회합니다.
    비윈도우 환경에서는 빈 문자열을 반환합니다.
    """
    if platform.system() != "Windows":
        return ""
    try:
        import winreg  # type: ignore
    except ImportError:
        return "Restricted"

    policy_sources = (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Policies\Microsoft\Windows\PowerShell"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Policies\Microsoft\Windows\PowerShell"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\PowerShell\1\ShellIds\Microsoft.PowerShell"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\PowerShell\1\ShellIds\Microsoft.PowerShell"),
    )
    for root_key, sub_key in policy_sources:
        try:
            with winreg.OpenKey(root_key, sub_key) as key:
                val, _ = winreg.QueryValueEx(key, "ExecutionPolicy")
                if isinstance(val, str) and val.strip():
                    return val.strip()
        except OSError:
            continue
    return "Restricted"


def _is_execution_policy_ok(policy: str) -> bool:
    return (policy or "").strip().lower() in ("remotesigned", "unrestricted", "bypass")


def detect_agent_auth_status(
    agy_path: Optional[str],
    gemini_path: Optional[str],
) -> Dict[str, bool]:
    """
    API 키 환경변수 또는 CLI 로그인 상태 파일의 존재 여부만 읽기 전용으로 확인합니다.
    (키 값이나 토큰 내용은 절대 읽거나 노출하지 않습니다.)
    """
    home = os.path.expanduser("~")
    has_api_key = bool(
        os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    )

    agy_root = os.path.join(home, ".gemini", "antigravity-cli")
    has_agy_session = bool(agy_path) and (
        os.path.isfile(os.path.join(agy_root, "cache", "onboarding.json"))
        or os.path.isdir(os.path.join(agy_root, "conversations"))
    )

    gemini_root = os.path.join(home, ".gemini")
    has_gemini_auth = bool(gemini_path) and (
        os.path.isfile(os.path.join(gemini_root, "oauth_creds.json"))
        or os.path.isfile(os.path.join(gemini_root, "google_accounts.json"))
    )

    return {
        "has_api_key": has_api_key,
        "has_agy_session": has_agy_session,
        "has_gemini_auth": has_gemini_auth,
        "is_ready": has_api_key or has_agy_session or has_gemini_auth,
    }


def _make_env_item(
    item_id: str,
    name: str,
    status: str,
    detail: str,
    level: str = "ok",
    required: bool = True,
    action_id: str = "",
    action_label: str = "",
    action_notice: str = "",
    requires_admin: bool = False,
    can_auto_run: bool = False,
) -> Dict[str, Any]:
    return {
        "id": item_id,
        "name": name,
        "status": status,
        "level": level,
        "required": required,
        "detail": detail,
        "action_id": action_id,
        "action_label": action_label,
        "action_notice": action_notice,
        "requires_admin": requires_admin,
        "can_auto_run": can_auto_run,
    }


def check_environment(workdir: str = "", base_dir: str = "") -> Dict[str, Any]:
    """
    현재 PC의 실행 환경을 읽기 전용으로 정밀 점검합니다.
    항목별 상태와 후속 설치·설정 조치 규격(action_id, 버튼 이름, 사전 안내)을 함께 반환합니다.
    """
    system_name = platform.system()
    is_windows = system_name == "Windows"
    os_label = {
        "Windows": f"Windows {platform.release()}",
        "Darwin": f"macOS {platform.mac_ver()[0]}",
        "Linux": "Linux",
    }.get(system_name, system_name)

    items: List[Dict[str, Any]] = []

    embedded_py = get_embedded_python_path(base_dir)
    running_embedded = is_running_embedded_python(base_dir)
    system_py = detect_system_python(base_dir)
    winget_path = detect_winget()
    node_path, npm_path = detect_node_npm()
    git_path = detect_git()
    agy_path = detect_agy_cli()
    gemini_cli_path = detect_gemini_cli()
    if agy_path:
        agent_kind: Optional[str] = "agy"
        agent_path: Optional[str] = agy_path
    elif gemini_cli_path:
        agent_kind = "gemini"
        agent_path = gemini_cli_path
    else:
        agent_kind = None
        agent_path = None
    ps_policy = detect_powershell_execution_policy() if is_windows else ""
    ps_policy_ok = (not is_windows) or _is_execution_policy_ok(ps_policy)
    auth_info = detect_agent_auth_status(agy_path, gemini_cli_path)

    # 1. 운영체제
    items.append(_make_env_item(
        item_id="os",
        name="운영체제",
        status="정상",
        level="ok",
        required=True,
        detail=os_label,
    ))

    # 2. 작업 폴더
    norm_dir, dir_err = normalize_workdir(workdir)
    if norm_dir:
        items.append(_make_env_item(
            item_id="workdir",
            name="작업 폴더",
            status="정상",
            level="ok",
            required=True,
            detail=norm_dir,
        ))
    else:
        items.append(_make_env_item(
            item_id="workdir",
            name="작업 폴더",
            status="확인 필요",
            level="warning",
            required=True,
            detail=dir_err or "작업 폴더를 지정해 주세요.",
        ))

    # 3. 바딩이 실행 파이썬 (내장 포터블 vs 시스템)
    py_version = f"Python {platform.python_version()}"
    runtime_mode_label = "동봉 포터블 파이썬" if running_embedded else "시스템 파이썬"
    items.append(_make_env_item(
        item_id="runtime_python",
        name="바딩이 실행 파이썬",
        status="정상",
        level="ok",
        required=True,
        detail=f"{py_version} · {runtime_mode_label} ({sys.executable})",
    ))

    # 4. 시스템 파이썬 (사용자 코딩용)
    if system_py:
        items.append(_make_env_item(
            item_id="system_python",
            name="시스템 파이썬 (코딩용)",
            status="정상",
            level="ok",
            required=True,
            detail=f"설치 확인됨 ({system_py})",
        ))
    else:
        items.append(_make_env_item(
            item_id="system_python",
            name="시스템 파이썬 (코딩용)",
            status="미설치",
            level="warning",
            required=True,
            detail="바딩이는 내장 엔진으로 실행 중이지만, 사용자 코딩 프로젝트 실행용 시스템 파이썬이 설치되어 있지 않습니다.",
            action_id="install_python",
            action_label="파이썬 자동 설치",
            action_notice="윈도우 설치 도구(winget)로 Python 3를 설치합니다. 관리자 승인 창이 뜨면 허용을 선택해 주세요.",
            requires_admin=True,
            can_auto_run=bool(winget_path),
        ))

    # 5. 파워쉘 및 실행 정책 (비윈도우는 터미널 쉘)
    shell_name, shell_path = _detect_shell_info()
    if shell_path:
        if is_windows:
            if ps_policy_ok:
                items.append(_make_env_item(
                    item_id="powershell",
                    name="파워쉘 및 실행 정책",
                    status="정상",
                    level="ok",
                    required=True,
                    detail=f"{shell_name} ({shell_path}) · 현재 정책: {ps_policy}",
                ))
            else:
                items.append(_make_env_item(
                    item_id="powershell",
                    name="파워쉘 및 실행 정책",
                    status="확인 필요",
                    level="warning",
                    required=False,
                    detail=(
                        f"{shell_name} ({shell_path}) · 현재 정책이 {ps_policy}로 설정되어 있어 "
                        "외부 스크립트(.ps1) 실행이 차단될 수 있습니다."
                    ),
                    action_id="fix_ps_policy",
                    action_label="파워쉘 실행 정책 허용",
                    action_notice="현재 사용자 계정에 한해 로컬 파워쉘 스크립트 실행(RemoteSigned)을 허용합니다.",
                    requires_admin=False,
                    can_auto_run=True,
                ))
        else:
            items.append(_make_env_item(
                item_id="powershell",
                name="터미널 쉘",
                status="정상",
                level="ok",
                required=True,
                detail=f"{shell_name} ({shell_path})",
            ))
    else:
        items.append(_make_env_item(
            item_id="powershell",
            name="파워쉘 및 실행 정책" if is_windows else "터미널 쉘",
            status="오류",
            level="error",
            required=True,
            detail="실행 가능한 쉘을 찾지 못했습니다.",
        ))

    # 6. 윈도우 자동 설치 도구 (winget)
    if is_windows:
        if winget_path:
            items.append(_make_env_item(
                item_id="winget",
                name="윈도우 자동 설치 도구 (winget)",
                status="정상",
                level="ok",
                required=False,
                detail=f"원클릭 자동 설치 지원 가능 ({winget_path})",
            ))
        else:
            items.append(_make_env_item(
                item_id="winget",
                name="윈도우 자동 설치 도구 (winget)",
                status="미설치",
                level="info",
                required=False,
                detail="winget을 찾지 못했습니다. Microsoft Store에서 '앱 설치 관리자'를 업데이트하면 원클릭 자동 설치를 사용할 수 있습니다.",
            ))

    # 7. Node.js 및 npm (제미나이 CLI 설치용)
    if node_path and npm_path:
        items.append(_make_env_item(
            item_id="nodejs",
            name="Node.js 및 npm",
            status="정상",
            level="ok",
            required=False,
            detail=f"설치 확인됨 ({node_path})",
        ))
    else:
        need_for_cli = not bool(agent_path)
        items.append(_make_env_item(
            item_id="nodejs",
            name="Node.js 및 npm",
            status="미설치" if need_for_cli else "참고",
            level="warning" if need_for_cli else "info",
            required=False,
            detail=(
                "공식 제미나이 CLI(gemini)를 설치하고 실행하려면 Node.js(npm)가 필요합니다."
                if need_for_cli
                else "미설치 상태입니다. 현재 안티그래비티 CLI(agy)가 있으므로 필수는 아니지만, 제미나이 CLI 사용 시 필요합니다."
            ),
            action_id="install_nodejs",
            action_label="Node.js 자동 설치",
            action_notice="윈도우 설치 도구(winget)로 Node.js LTS 버전을 설치합니다. 관리자 승인 창이 뜨면 허용을 선택해 주세요.",
            requires_admin=True,
            can_auto_run=bool(winget_path),
        ))

    # 8. Git (선택 도구)
    if git_path:
        items.append(_make_env_item(
            item_id="git",
            name="Git (버전 관리)",
            status="정상",
            level="ok",
            required=False,
            detail=f"설치 확인됨 ({git_path})",
        ))
    else:
        items.append(_make_env_item(
            item_id="git",
            name="Git (버전 관리)",
            status="참고",
            level="info",
            required=False,
            detail="설치되어 있지 않습니다. 일반 사용에는 필수가 아니며, 코드 이력 관리가 필요할 때 설치할 수 있습니다.",
            action_id="install_git",
            action_label="Git 자동 설치",
            action_notice="윈도우 설치 도구(winget)로 Git을 설치합니다. 관리자 승인 창이 뜨면 허용을 선택해 주세요.",
            requires_admin=True,
            can_auto_run=bool(winget_path),
        ))

    # 9. AI 에이전트 CLI (agy · gemini)
    if agy_path and gemini_cli_path:
        items.append(_make_env_item(
            item_id="agent_cli",
            name="AI 에이전트 CLI (agy · gemini)",
            status="정상",
            level="ok",
            required=True,
            detail=f"안티그래비티 CLI(agy)와 제미나이 CLI(gemini)가 모두 감지되었습니다. 기본으로 agy가 사용됩니다. ({agy_path})",
        ))
    elif agy_path:
        items.append(_make_env_item(
            item_id="agent_cli",
            name="AI 에이전트 CLI (agy · gemini)",
            status="정상",
            level="ok",
            required=True,
            detail=f"안티그래비티 CLI (agy) 감지됨 ({agy_path})",
        ))
    elif gemini_cli_path:
        items.append(_make_env_item(
            item_id="agent_cli",
            name="AI 에이전트 CLI (agy · gemini)",
            status="정상",
            level="ok",
            required=True,
            detail=f"제미나이 CLI (gemini) 감지됨 ({gemini_cli_path})",
        ))
    else:
        items.append(_make_env_item(
            item_id="agent_cli",
            name="AI 에이전트 CLI (agy · gemini)",
            status="미설치",
            level="warning",
            required=True,
            detail=(
                "안티그래비티 CLI(agy)와 제미나이 CLI(gemini)를 모두 찾지 못했습니다. "
                "제미나이 CLI를 설치하면 바로 AI 코딩을 시작할 수 있습니다."
            ),
            action_id="install_gemini_cli",
            action_label="제미나이 CLI 자동 설치",
            action_notice=(
                "npm을 통해 공식 제미나이 CLI(@google/gemini-cli)를 설치합니다. "
                "Node.js가 없으면 먼저 Node.js 설치가 필요합니다."
            ),
            requires_admin=not bool(npm_path),
            can_auto_run=bool(npm_path or winget_path),
        ))

    # 10. 계정 로그인 및 인증 상태
    if auth_info["has_api_key"]:
        items.append(_make_env_item(
            item_id="agent_auth",
            name="계정 로그인 및 인증",
            status="정상",
            level="ok",
            required=True,
            detail="API 키 환경변수가 설정되어 있습니다.",
        ))
    elif auth_info["has_agy_session"]:
        items.append(_make_env_item(
            item_id="agent_auth",
            name="계정 로그인 및 인증",
            status="정상",
            level="ok",
            required=True,
            detail="안티그래비티 CLI(agy) 구글 계정 로그인 기록이 확인되었습니다.",
        ))
    elif auth_info["has_gemini_auth"]:
        items.append(_make_env_item(
            item_id="agent_auth",
            name="계정 로그인 및 인증",
            status="정상",
            level="ok",
            required=True,
            detail="제미나이 CLI(gemini) 구글 계정 로그인 기록이 확인되었습니다.",
        ))
    elif agent_path:
        items.append(_make_env_item(
            item_id="agent_auth",
            name="계정 로그인 및 인증",
            status="확인 필요",
            level="warning",
            required=True,
            detail="AI 에이전트 CLI는 설치되어 있지만 아직 구글 계정 로그인 또는 API 키 기록이 보이지 않습니다.",
            action_id="login_agent",
            action_label="구글 계정 로그인 열기",
            action_notice="웹 브라우저가 열리면 본인의 구글 계정으로 로그인하고 권한 허용을 눌러 주세요.",
            requires_admin=False,
            can_auto_run=True,
        ))
    else:
        items.append(_make_env_item(
            item_id="agent_auth",
            name="계정 로그인 및 인증",
            status="참고",
            level="info",
            required=False,
            detail="먼저 AI 에이전트 CLI(제미나이 CLI 또는 안티그래비티 CLI)를 설치한 뒤 구글 계정으로 로그인해 주세요.",
        ))

    setup_actions: List[Dict[str, Any]] = [
        {
            "action_id": item["action_id"],
            "item_id": item["id"],
            "name": item["name"],
            "label": item["action_label"],
            "notice": item["action_notice"],
            "requires_admin": item["requires_admin"],
            "can_auto_run": item["can_auto_run"],
        }
        for item in items
        if item.get("action_id")
    ]

    required_issues = [
        item for item in items
        if item["required"] and item["level"] in ("warning", "error")
    ]
    optional_issues = [
        item for item in items
        if (not item["required"]) and item["level"] == "warning"
    ]
    ready_for_coding = len(required_issues) == 0

    if ready_for_coding and not optional_issues:
        summary = "모든 핵심 도구가 준비되어 바로 바이브코딩을 시작할 수 있습니다."
    elif ready_for_coding:
        summary = (
            f"핵심 도구는 모두 준비되었습니다. 편의 개선을 위한 권장 설정 {len(optional_issues)}건이 있습니다."
        )
    else:
        summary = (
            f"원활한 사용을 위해 필수 항목 {len(required_issues)}건의 설치 또는 확인이 필요합니다."
        )

    return {
        "os": system_name,
        "os_label": os_label,
        "is_windows": is_windows,
        "agent_available": bool(agent_path),
        "agent_kind": agent_kind or "",
        "agent_path": agent_path or "",
        "gemini_available": bool(agent_path),
        "gemini_path": agent_path or "",
        "summary": summary,
        "ready_for_coding": ready_for_coding,
        "actionable_count": len(setup_actions),
        "setup_actions": setup_actions,
        "capabilities": {
            "running_embedded_python": running_embedded,
            "embedded_python_path": embedded_py or "",
            "system_python_path": system_py or "",
            "powershell_policy": ps_policy,
            "powershell_policy_ok": ps_policy_ok,
            "winget_available": bool(winget_path),
            "winget_path": winget_path or "",
            "node_available": bool(node_path),
            "npm_available": bool(npm_path),
            "git_available": bool(git_path),
            "agy_available": bool(agy_path),
            "agy_path": agy_path or "",
            "gemini_cli_available": bool(gemini_cli_path),
            "gemini_cli_path": gemini_cli_path or "",
            "has_api_key": auth_info["has_api_key"],
            "auth_ready": auth_info["is_ready"],
        },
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
