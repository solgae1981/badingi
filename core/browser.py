# -*- coding: utf-8 -*-
"""
바딩이 브라우저 창 분리 실행 모듈 (순수 Python 3.9+ 표준 라이브러리 기반).

목적:
1. 바딩이 화면 자체를 전용 독립 앱 창(--app=)으로 열어, 외부 작업(로그인·인증·링크 열기 등)이
   바딩이 창 안에 탭으로 겹치지 않고 별도 창으로 열리도록 보장합니다.
2. 외부 웹브라우저 URL을 열 때 항상 별도 새 창(--new-window / -new-window)으로 실행해
   시각장애인 사용자가 Alt+Tab 단축키로 바딩이와 외부 웹페이지 사이를 편하게 오갈 수 있게 합니다.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request
import webbrowser
from typing import Any, Dict, List, Optional

try:
    from .logger import log_exception
except ImportError:
    _core_dir = os.path.dirname(os.path.abspath(__file__))
    _project_root = os.path.dirname(_core_dir)
    if _project_root not in sys.path:
        sys.path.insert(0, _project_root)
    from core.logger import log_exception

CHROMIUM_EXES = {
    "chrome.exe",
    "msedge.exe",
    "brave.exe",
    "whale.exe",
    "vivaldi.exe",
    "opera.exe",
    "chromium.exe",
    "google chrome",
    "microsoft edge",
    "brave browser",
    "whale",
    "vivaldi",
    "chromium",
}

FIREFOX_EXES = {
    "firefox.exe",
    "firefox",
}

DEFAULT_SERVER_ORIGIN = "http://127.0.0.1:5070"

SEPARATE_BROWSER_PROMPT_RULE = (
    "[바딩이 필수 환경 규칙] 작업 중 외부 웹브라우저(로그인·인증·안내 페이지 등)를 열어야 할 때는 "
    "바딩이 창과 하나의 브라우저 창 안에서 탭으로 겹치지 않도록, 반드시 환경변수 "
    "BADINGI_BROWSER_HELPER(예: & $env:BADINGI_BROWSER_HELPER 'URL') 또는 브라우저의 "
    "--new-window 옵션으로 별도의 창에서 열어 Alt+Tab 창 전환이 가능하도록 진행해 주세요."
)


def is_valid_http_url(url: str) -> bool:
    """http 또는 https 스킴을 가진 안전한 웹 URL인지 확인합니다."""
    cleaned = (url or "").strip()
    if not cleaned:
        return False
    try:
        parsed = urllib.parse.urlparse(cleaned)
    except Exception:
        return False
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)


def _classify_browser_family(exe_path: str) -> str:
    base = os.path.basename(exe_path or "").strip().lower()
    if base in CHROMIUM_EXES:
        return "chromium"
    if base in FIREFOX_EXES:
        return "firefox"
    return "other"


def _extract_exe_from_command_string(cmd_str: str) -> Optional[str]:
    """윈도우 레지스트리 open\\command 문자열에서 실행 파일(.exe) 경로를 추출합니다."""
    text = (cmd_str or "").strip()
    if not text:
        return None
    if text.startswith('"'):
        end = text.find('"', 1)
        if end > 1:
            candidate = text[1:end].strip()
            if candidate and os.path.isfile(candidate):
                return candidate
    lower = text.lower()
    exe_idx = lower.find(".exe")
    if exe_idx != -1:
        candidate = text[: exe_idx + 4].strip().strip('"')
        if candidate and os.path.isfile(candidate):
            return candidate
    try:
        parts = shlex.split(text, posix=False)
        if parts:
            candidate = parts[0].strip().strip('"')
            if candidate and os.path.isfile(candidate):
                return candidate
    except Exception:
        pass
    return None


def _detect_windows_registry_browser() -> Optional[str]:
    if platform.system() != "Windows":
        return None
    try:
        import winreg
    except Exception:
        return None

    for scheme in ("https", "http"):
        try:
            key_path = rf"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\{scheme}\UserChoice"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                prog_id, _ = winreg.QueryValueEx(key, "ProgId")
            prog_id = str(prog_id or "").strip()
            if not prog_id:
                continue
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{prog_id}\shell\open\command") as cmd_key:
                cmd_val, _ = winreg.QueryValueEx(cmd_key, "")
            exe = _extract_exe_from_command_string(str(cmd_val or ""))
            if exe:
                return exe
        except Exception:
            continue
    return None


def _detect_windows_fallback_browser() -> Optional[str]:
    if platform.system() != "Windows":
        return None

    env_roots = [
        os.environ.get("ProgramFiles", ""),
        os.environ.get("ProgramFiles(x86)", ""),
        os.environ.get("LocalAppData", ""),
    ]
    rel_candidates = [
        r"Google\Chrome\Application\chrome.exe",
        r"Microsoft\Edge\Application\msedge.exe",
        r"BraveSoftware\Brave-Browser\Application\brave.exe",
        r"Naver\Naver Whale\Application\whale.exe",
        r"Vivaldi\Application\vivaldi.exe",
        r"Mozilla Firefox\firefox.exe",
    ]
    for rel in rel_candidates:
        for root in env_roots:
            if not root:
                continue
            full = os.path.join(root, rel)
            if os.path.isfile(full):
                return full

    for name in ("chrome", "msedge", "brave", "whale", "vivaldi", "firefox"):
        found = shutil.which(name)
        if found and os.path.isfile(found):
            return found
    return None


def _detect_macos_browser() -> Optional[str]:
    if platform.system() != "Darwin":
        return None
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        "/Applications/Whale.app/Contents/MacOS/Whale",
        "/Applications/Firefox.app/Contents/MacOS/firefox",
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def detect_default_browser() -> Dict[str, str]:
    """현재 운영체제의 기본(또는 설치된 대표) 웹브라우저 실행 경로와 계열을 반환합니다."""
    system = platform.system()
    if system == "Windows":
        reg_exe = _detect_windows_registry_browser()
        if reg_exe:
            return {
                "exe": reg_exe,
                "family": _classify_browser_family(reg_exe),
                "source": "registry",
            }
        fb_exe = _detect_windows_fallback_browser()
        if fb_exe:
            return {
                "exe": fb_exe,
                "family": _classify_browser_family(fb_exe),
                "source": "fallback",
            }
        return {"exe": "", "family": "other", "source": "none"}

    if system == "Darwin":
        mac_exe = _detect_macos_browser()
        if mac_exe:
            return {
                "exe": mac_exe,
                "family": _classify_browser_family(mac_exe),
                "source": "applications",
            }
        return {"exe": "", "family": "other", "source": "none"}

    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "brave-browser", "firefox"):
        found = shutil.which(name)
        if found:
            family = "firefox" if "firefox" in name else "chromium"
            return {"exe": found, "family": family, "source": "path"}
    return {"exe": "", "family": "other", "source": "none"}


def build_badingi_launch_command(url: str, browser_info: Optional[Dict[str, str]] = None) -> List[str]:
    """바딩이 UI를 독립 전용 창으로 여는 브라우저 실행 명령어를 구성합니다."""
    info = browser_info if browser_info is not None else detect_default_browser()
    exe = str(info.get("exe") or "").strip()
    family = str(info.get("family") or "other").strip()
    if not exe:
        return []
    if family == "chromium":
        return [exe, f"--app={url}"]
    if family == "firefox":
        return [exe, "-new-window", url]
    return []


def build_external_launch_command(url: str, browser_info: Optional[Dict[str, str]] = None) -> List[str]:
    """외부 웹페이지를 기존 창 탭이 아닌 별도의 새 브라우저 창으로 여는 명령어를 구성합니다."""
    info = browser_info if browser_info is not None else detect_default_browser()
    exe = str(info.get("exe") or "").strip()
    family = str(info.get("family") or "other").strip()
    if not exe:
        return []
    if family == "chromium":
        return [exe, "--new-window", url]
    if family == "firefox":
        return [exe, "-new-window", url]
    return []


def _spawn_detached(cmd: List[str]) -> bool:
    try:
        kwargs: Dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
        }
        if platform.system() == "Windows":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen(cmd, **kwargs)
        return True
    except Exception as exc:
        log_exception(f"별도 브라우저 창 실행 실패 ({cmd[0] if cmd else ''})", exc)
        return False


def open_badingi_window(url: str) -> Dict[str, Any]:
    """
    바딩이 웹 화면을 전용 독립 창(--app=)으로 엽니다.
    독립 창으로 열리면 다른 작업이 새 웹페이지를 열더라도 바딩이 창 안에 탭으로 겹치지 않고
    별도 브라우저 창으로 분리되어 Alt+Tab 전환이 원활해집니다.
    """
    if not is_valid_http_url(url):
        return {"ok": False, "error": "유효한 http/https URL이 아닙니다.", "url": url}

    if os.environ.get("BADINGI_BROWSER_MODE", "").strip().lower() == "tab":
        webbrowser.open(url)
        return {"ok": True, "mode": "tab", "browser": "", "url": url}

    info = detect_default_browser()
    cmd = build_badingi_launch_command(url, info)
    if cmd and _spawn_detached(cmd):
        mode = "app" if info.get("family") == "chromium" else "new_window"
        return {
            "ok": True,
            "mode": mode,
            "browser": info.get("exe", ""),
            "url": url,
        }

    try:
        webbrowser.open_new(url)
        return {"ok": True, "mode": "fallback", "browser": "", "url": url}
    except Exception as exc:
        log_exception("바딩이 브라우저 열기 폴백 실패", exc)
        return {"ok": False, "error": str(exc), "url": url}


def open_external_window(url: str) -> Dict[str, Any]:
    """
    외부 웹페이지(로그인·인증·문서 등)를 바딩이와 겹치지 않는 별도의 새 브라우저 창으로 엽니다.
    """
    if not is_valid_http_url(url):
        return {"ok": False, "error": "유효한 http/https URL이 아닙니다.", "url": url}

    info = detect_default_browser()
    cmd = build_external_launch_command(url, info)
    if cmd and _spawn_detached(cmd):
        return {
            "ok": True,
            "mode": "new_window",
            "browser": info.get("exe", ""),
            "url": url,
        }

    try:
        webbrowser.open_new(url)
        return {"ok": True, "mode": "fallback", "browser": "", "url": url}
    except Exception as exc:
        log_exception("외부 브라우저 별도 창 열기 폴백 실패", exc)
        return {"ok": False, "error": str(exc), "url": url}


def get_browser_wrapper_path() -> Optional[str]:
    """바딩이 폴더 내 외부 브라우저 별도 창 실행 도우미(.cmd) 절대 경로를 반환합니다."""
    if platform.system() != "Windows":
        return None
    wrapper = os.path.join(os.path.dirname(os.path.abspath(__file__)), "open_external_browser.cmd")
    return wrapper if os.path.isfile(wrapper) else None


def apply_separate_browser_env(env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """
    하위 프로세스(agy, gemini, gh, 파워쉘 등)가 브라우저를 열 때 바딩이 창과 겹치지 않고
    별도의 새 창으로 열도록 관련 환경변수를 주입합니다.
    """
    target = env if env is not None else os.environ.copy()
    target["BADINGI_SEPARATE_BROWSER_WINDOW"] = "1"
    target.setdefault("BADINGI_SERVER_URL", DEFAULT_SERVER_ORIGIN)
    wrapper = get_browser_wrapper_path()
    if wrapper:
        target["BADINGI_BROWSER_HELPER"] = wrapper
        target["GH_BROWSER"] = wrapper
        target["BROWSER"] = wrapper
    return target


def _request_badingi_server_open_external(
    url: str,
    timeout: float = 2.5,
) -> Optional[Dict[str, Any]]:
    """
    에이전트 하위 프로세스가 격리된 가상 데스크톱(예: exebox)에서 실행되더라도
    사용자의 실제 바탕화면에서 실행 중인 바딩이 로컬 서버(/api/open-url)에 위임해
    외부 브라우저 별도 창이 사용자 눈에 확실히 열리도록 요청합니다.
    """
    if not is_valid_http_url(url):
        return None
    origin = (os.environ.get("BADINGI_SERVER_URL") or DEFAULT_SERVER_ORIGIN).strip().rstrip("/")
    if not origin.startswith(("http://127.0.0.1", "http://localhost")):
        return None
    endpoint = f"{origin}/api/open-url"
    try:
        payload = json.dumps({"url": url}).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("ok"):
                return data
    except Exception:
        return None
    return None


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="바딩이 독립 창 / 외부 브라우저 별도 창 실행기")
    parser.add_argument("url", nargs="?", default="", help="열 웹 주소(http/https)")
    parser.add_argument("--app", dest="app_url", default="", help="바딩이 독립 앱 창으로 열 URL")
    parser.add_argument("--external", "--new-window", dest="ext_url", default="", help="별도 새 창으로 열 외부 URL")
    parser.add_argument("--direct", action="store_true", help="로컬 바딩이 서버 위임을 건너뛰고 직접 실행")
    args = parser.parse_args(argv)

    if args.app_url:
        res = open_badingi_window(args.app_url)
        return 0 if res.get("ok") else 1

    target_url = args.ext_url or args.url
    if not target_url:
        return 1
    if not args.direct:
        delegated = _request_badingi_server_open_external(target_url)
        if delegated and delegated.get("ok"):
            return 0
    res = open_external_window(target_url)
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    # 직접 스크립트 실행 시(python core/browser.py)에도 core 패키지 임포트가 동작하도록 경로 보강
    _core_dir = os.path.dirname(os.path.abspath(__file__))
    _project_root = os.path.dirname(_core_dir)
    if _project_root not in sys.path:
        sys.path.insert(0, _project_root)
    sys.exit(main())
