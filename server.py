# -*- coding: utf-8 -*-
"""
바딩이 로컬 웹 서버 (순수 Python 3.9+ 표준 라이브러리 기반).
외부 패키지 설치 없이 Windows 10과 macOS에서 동일하게 동작합니다.
- 기본 포트: 5070 (환경변수 BADINGI_PORT로 변경 가능)
- 실시간 줄 단위 스트리밍: Server-Sent Events (/api/stream)
- 자동 종료: 브라우저 닫힘(/closing) 후 5초 유예, 작업 실행 중에는 종료 보호
- 오류 기록: 예외 발생 시 프로젝트 폴더의 error.log에 자동 기록
"""

from __future__ import annotations

import json
import mimetypes
import os
import platform
import queue
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional

# 포터블 파이썬(Windows Embeddable Python) 실행 시에도 core 패키지를 안전하게 찾도록 경로 보강
_SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
if _SERVER_DIR not in sys.path:
    sys.path.insert(0, _SERVER_DIR)

from core import (
    CommandRunner,
    DEFAULT_AUTO_VERIFY_RETRIES,
    SettingsStore,
    SetupManager,
    UpdateManager,
    check_environment,
    get_sound_catalog,
    is_valid_http_url,
    log_exception,
    normalize_auto_verify_retries,
    open_badingi_window,
    open_external_window,
    refresh_windows_path,
    resolve_allowed_sound_path,
)
from core.logger import install_excepthook

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(BASE_DIR, "web")
HOST = "127.0.0.1"
PORT = int(os.environ.get("BADINGI_PORT", "5070"))

INITIAL_GRACE_SECONDS = 60.0
CLOSING_DELAY_SECONDS = 5.0
INACTIVITY_TIMEOUT_SECONDS = 180.0

settings_store = SettingsStore()
runner = CommandRunner()
setup_manager = SetupManager(on_event=runner.broadcast_event)
update_manager = UpdateManager(base_dir=BASE_DIR, on_event=runner.broadcast_event)

_lifecycle_lock = threading.Lock()
_server_start_time = time.monotonic()
_last_heartbeat = _server_start_time
_has_seen_client = False
_closing_requested_at: Optional[float] = None
_active_requests = 0
_disable_auto_shutdown = os.environ.get("BADINGI_NO_AUTO_SHUTDOWN") == "1"
_server_instance: Optional["BadingiHTTPServer"] = None
_shutdown_started = False


def _graceful_shutdown(delay: float = 0.25) -> None:
    """로컬 웹 서버만 안전하게 종료합니다. 외부 프로그램 창에는 관여하지 않습니다."""
    global _shutdown_started
    with _lifecycle_lock:
        if _shutdown_started:
            return
        _shutdown_started = True
        srv = _server_instance

    setup_manager.shutdown()
    runner.shutdown()
    runner.broadcast_shutdown()

    def _do_shutdown() -> None:
        if delay > 0:
            time.sleep(delay)
        fallback = threading.Timer(2.0, lambda: os._exit(0))
        fallback.daemon = True
        fallback.start()
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception as exc:
                log_exception("서버 정상 종료 처리 오류", exc)

    threading.Thread(target=_do_shutdown, daemon=True).start()


def _touch_client() -> None:
    global _last_heartbeat, _has_seen_client, _closing_requested_at
    with _lifecycle_lock:
        _last_heartbeat = time.monotonic()
        _has_seen_client = True
        _closing_requested_at = None


def _request_closing() -> None:
    global _closing_requested_at
    with _lifecycle_lock:
        _closing_requested_at = time.monotonic()


def _monitor_auto_shutdown() -> None:
    while True:
        time.sleep(1.0)
        if _disable_auto_shutdown:
            continue
        if runner.is_running() or setup_manager.is_running() or update_manager.is_running():
            # 긴 작업·환경 설치·업데이트 처리 중에는 절대 자동 종료하지 않도록 보호
            continue
        now = time.monotonic()
        should_exit = False
        with _lifecycle_lock:
            if _shutdown_started:
                return
            if _active_requests > 0:
                continue
            if _closing_requested_at is not None:
                if now - _closing_requested_at >= CLOSING_DELAY_SECONDS:
                    should_exit = True
                else:
                    continue
            elif _has_seen_client:
                if now - _last_heartbeat >= INACTIVITY_TIMEOUT_SECONDS:
                    should_exit = True
            else:
                if now - _server_start_time >= INITIAL_GRACE_SECONDS:
                    should_exit = True
        if should_exit:
            _graceful_shutdown(delay=0.0)
            return


def _pick_folder_native(initial_dir: str = "") -> Dict[str, Any]:
    """OS 네이티브 폴더 선택 대화상자를 열어 절대 경로를 반환합니다."""
    system_name = platform.system()
    start_dir = initial_dir if initial_dir and os.path.isdir(initial_dir) else BASE_DIR

    try:
        if system_name == "Darwin":
            escaped = start_dir.replace("\\", "\\\\").replace('"', '\\"')
            script = (
                f'POSIX path of (choose folder with prompt "바딩이 작업 폴더를 선택해 주세요." '
                f'default location (POSIX file "{escaped}"))'
            )
            res = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if res.returncode == 0 and res.stdout.strip():
                return {"ok": True, "path": res.stdout.strip().rstrip("/") or "/"}
            return {"ok": False, "cancelled": True, "message": "폴더 선택이 취소되었습니다."}

        if system_name == "Windows":
            ps_exe = shutil.which("powershell") or shutil.which("pwsh") or "powershell.exe"
            escaped = start_dir.replace("'", "''")
            ps_script = (
                "Add-Type -AssemblyName System.Windows.Forms\n"
                "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog\n"
                "$dlg.Description = '바딩이 작업 폴더를 선택해 주세요.'\n"
                f"$dlg.SelectedPath = '{escaped}'\n"
                "$dlg.ShowNewFolderButton = $true\n"
                "if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {\n"
                "  [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)\n"
                "  Write-Output $dlg.SelectedPath\n"
                "}\n"
            )
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            res = subprocess.run(
                [ps_exe, "-NoProfile", "-STA", "-Command", ps_script],
                capture_output=True,
                timeout=120,
                creationflags=creationflags,
            )
            output = res.stdout.decode("utf-8", errors="replace").strip()
            if res.returncode == 0 and output:
                return {"ok": True, "path": output}
            return {"ok": False, "cancelled": True, "message": "폴더 선택이 취소되었습니다."}

        return {
            "ok": False,
            "cancelled": False,
            "message": "이 운영체제에서는 폴더 찾기 창 대신 경로를 직접 입력해 주세요.",
        }
    except Exception as exc:
        log_exception("폴더 선택 창 호출 오류", exc)
        return {
            "ok": False,
            "cancelled": False,
            "message": "폴더 선택 창을 열지 못했습니다. 작업 폴더 경로를 직접 입력해 주세요.",
        }


def _pick_files_native(initial_dir: str = "") -> Dict[str, Any]:
    """OS 네이티브 파일 선택 대화상자를 열어 선택한 파일의 절대 경로 목록을 반환합니다."""
    system_name = platform.system()
    start_dir = initial_dir if initial_dir and os.path.isdir(initial_dir) else BASE_DIR

    try:
        if system_name == "Darwin":
            escaped = start_dir.replace("\\", "\\\\").replace('"', '\\"')
            script = (
                f'set pickedFiles to choose file with prompt "바딩이에 첨부할 파일을 선택해 주세요." '
                f'default location (POSIX file "{escaped}") with multiple selections allowed\n'
                'set outLines to ""\n'
                'repeat with f in pickedFiles\n'
                '  set outLines to outLines & (POSIX path of f) & linefeed\n'
                'end repeat\n'
                'return outLines'
            )
            res = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                timeout=120,
            )
            if res.returncode == 0 and res.stdout.strip():
                paths = [line.strip() for line in res.stdout.splitlines() if line.strip()]
                if paths:
                    return {"ok": True, "paths": paths}
            return {"ok": False, "cancelled": True, "message": "파일 선택이 취소되었습니다."}

        if system_name == "Windows":
            ps_exe = shutil.which("powershell") or shutil.which("pwsh") or "powershell.exe"
            escaped = start_dir.replace("'", "''")
            ps_script = (
                "Add-Type -AssemblyName System.Windows.Forms\n"
                "$dlg = New-Object System.Windows.Forms.OpenFileDialog\n"
                "$dlg.Title = '바딩이에 첨부할 파일을 선택해 주세요.'\n"
                f"$dlg.InitialDirectory = '{escaped}'\n"
                "$dlg.Multiselect = $true\n"
                "$dlg.Filter = '모든 파일 (*.*)|*.*'\n"
                "if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {\n"
                "  [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)\n"
                "  foreach ($f in $dlg.FileNames) { Write-Output $f }\n"
                "}\n"
            )
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            res = subprocess.run(
                [ps_exe, "-NoProfile", "-STA", "-Command", ps_script],
                capture_output=True,
                timeout=120,
                creationflags=creationflags,
            )
            output = res.stdout.decode("utf-8", errors="replace").strip()
            if res.returncode == 0 and output:
                paths = [line.strip() for line in output.splitlines() if line.strip()]
                if paths:
                    return {"ok": True, "paths": paths}
            return {"ok": False, "cancelled": True, "message": "파일 선택이 취소되었습니다."}

        return {
            "ok": False,
            "cancelled": False,
            "message": "이 운영체제에서는 파일 선택 창을 지원하지 않습니다.",
        }
    except Exception as exc:
        log_exception("파일 선택 창 호출 오류", exc)
        return {
            "ok": False,
            "cancelled": False,
            "message": "파일 선택 창을 열지 못했습니다.",
        }


class BadingiRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        # 콘솔 출력 최소화 (오류만 error.log에 기록)
        if os.environ.get("BADINGI_DEBUG") == "1":
            super().log_message(format, *args)

    def _send_json(self, payload: Dict[str, Any], status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> Dict[str, Any]:
        length_str = self.headers.get("Content-Length", "0")
        try:
            length = int(length_str)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        raw = self.rfile.read(min(length, 2 * 1024 * 1024))
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _serve_static(self, rel_path: str) -> None:
        safe_path = os.path.normpath(rel_path).lstrip(os.sep)
        if safe_path.startswith(".."):
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        full_path = os.path.join(WEB_DIR, safe_path)
        if not os.path.isfile(full_path):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        mime, _ = mimetypes.guess_type(full_path)
        if not mime:
            mime = "application/octet-stream"
        if mime.startswith("text/") or mime in ("application/javascript", "application/json"):
            mime = f"{mime}; charset=utf-8"
        with open(full_path, "rb") as fh:
            data = fh.read()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _handle_sse_stream(self) -> None:
        _touch_client()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        q = runner.subscribe()
        try:
            # 최초 연결 확인 이벤트 전송
            init_payload = json.dumps({"type": "connected"}, ensure_ascii=False)
            self.wfile.write(f"data: {init_payload}\n\n".encode("utf-8"))
            self.wfile.flush()

            while True:
                try:
                    event = q.get(timeout=15.0)
                    data_str = json.dumps(event, ensure_ascii=False)
                    self.wfile.write(f"data: {data_str}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    if event.get("type") == "shutdown":
                        break
                except queue.Empty:
                    # 연결 유지용 주석 패킷
                    self.wfile.write(b": keep-alive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            runner.unsubscribe(q)

    def do_GET(self) -> None:
        global _active_requests
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/api/stream":
            self._handle_sse_stream()
            return

        with _lifecycle_lock:
            _active_requests += 1
        try:
            if path == "/health":
                self._send_json({"ok": True, "service": "badingi", "port": PORT})
                return

            if path == "/":
                _touch_client()
                self._serve_static("index.html")
                return

            if path == "/sounds":
                _touch_client()
                self._serve_static("sounds.html")
                return

            if path == "/favicon.ico":
                self._serve_static("solgae-icon.png")
                return

            if path.startswith("/static/"):
                _touch_client()
                self._serve_static(path[len("/static/"):])
                return

            if path == "/api/sounds/catalog":
                _touch_client()
                cfg = settings_store.load()
                self._send_json({
                    "ok": True,
                    "categories": get_sound_catalog(),
                    "selection": cfg.get("sound_selection") or {},
                    "sound_volume": cfg.get("sound_volume", 80),
                    "sound_enabled": cfg.get("sound_enabled", True),
                })
                return

            if path.startswith("/api/sounds/file/"):
                _touch_client()
                raw_name = urllib.parse.unquote(path[len("/api/sounds/file/"):])
                sound_path = resolve_allowed_sound_path(raw_name)
                if not sound_path:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                with open(sound_path, "rb") as fh:
                    audio_data = fh.read()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(audio_data)))
                self.send_header("Cache-Control", "private, max-age=3600")
                self.end_headers()
                self.wfile.write(audio_data)
                return

            if path == "/api/state":
                _touch_client()
                cfg = settings_store.load()
                env_info = check_environment(cfg.get("workdir", BASE_DIR))
                snapshot = runner.get_snapshot()
                self._send_json({
                    "ok": True,
                    "settings": cfg,
                    "env": env_info,
                    "runner": snapshot,
                    "setup": setup_manager.get_snapshot(),
                    "update": update_manager.get_snapshot(),
                })
                return

            if path == "/api/update/check":
                _touch_client()
                result = update_manager.check()
                result["update"] = update_manager.get_snapshot()
                status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
                self._send_json(result, status=status)
                return

            if path == "/api/env-check":
                _touch_client()
                refresh_windows_path()
                qs = urllib.parse.parse_qs(parsed.query)
                workdir = qs.get("workdir", [settings_store.load().get("workdir", BASE_DIR)])[0]
                self._send_json({
                    "ok": True,
                    "env": check_environment(workdir),
                    "setup": setup_manager.get_snapshot(),
                })
                return

            self.send_error(HTTPStatus.NOT_FOUND)
        except Exception as exc:
            log_exception(f"GET {path} 처리 오류", exc)
            self._send_json({"ok": False, "error": "요청 처리 중 내부 오류가 발생했습니다."}, 500)
        finally:
            with _lifecycle_lock:
                _active_requests = max(0, _active_requests - 1)

    def do_POST(self) -> None:
        global _active_requests
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        with _lifecycle_lock:
            _active_requests += 1
        try:
            if path == "/heartbeat":
                _touch_client()
                self._send_json({"ok": True})
                return

            if path == "/closing":
                _request_closing()
                self._send_json({"ok": True})
                return

            if path == "/shutdown":
                self._send_json({
                    "ok": True,
                    "message": "바딩이 로컬 서버가 안전하게 종료되었습니다. 이제 브라우저 탭(Ctrl+W)을 닫아 주세요.",
                })
                _graceful_shutdown(delay=0.25)
                return

            _touch_client()
            body = self._read_json_body()

            if path == "/api/settings":
                saved = settings_store.save(body)
                runner.broadcast_settings(saved)
                self._send_json({"ok": True, "settings": saved})
                return

            if path == "/api/pick-folder":
                initial_dir = str(body.get("workdir") or settings_store.load().get("workdir") or BASE_DIR)
                result = _pick_folder_native(initial_dir)
                if result.get("ok") and result.get("path"):
                    settings_store.save({"workdir": result["path"]})
                self._send_json(result)
                return

            if path == "/api/pick-file":
                initial_dir = str(body.get("workdir") or settings_store.load().get("workdir") or BASE_DIR)
                result = _pick_files_native(initial_dir)
                self._send_json(result)
                return

            if path == "/api/reset-session":
                result = runner.reset_session()
                status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
                self._send_json(result, status=status)
                return

            if path == "/api/run":
                if setup_manager.is_running():
                    self._send_json(
                        {"ok": False, "error": "환경 설치 작업이 진행 중입니다. 완료되거나 중단한 뒤 요청해 주세요."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                if update_manager.is_running():
                    self._send_json(
                        {"ok": False, "error": "바딩이 업데이트가 진행 중입니다. 완료된 뒤 요청해 주세요."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                cfg = settings_store.load()
                mode = str(body.get("mode") or "gemini")
                prompt = str(body.get("prompt") or "")
                workdir = str(body.get("workdir") or cfg.get("workdir") or BASE_DIR)
                resume_session = bool(body.get("resume_session", True))
                permission_mode = str(
                    body.get("permission_mode") or cfg.get("permission_mode") or "auto"
                )
                auto_verify = bool(
                    body.get("auto_verify_enabled", cfg.get("auto_verify_enabled", True))
                )
                auto_verify_max_retries = normalize_auto_verify_retries(
                    body.get(
                        "auto_verify_max_retries",
                        cfg.get("auto_verify_max_retries", DEFAULT_AUTO_VERIFY_RETRIES),
                    )
                )
                attachments = body.get("attachments") if isinstance(body.get("attachments"), list) else []
                settings_store.save({
                    "workdir": workdir,
                    "mode": mode,
                    "resume_session": resume_session,
                    "permission_mode": permission_mode,
                    "auto_verify_enabled": auto_verify,
                    "auto_verify_max_retries": auto_verify_max_retries,
                })
                result = runner.start(
                    mode=mode,
                    prompt=prompt,
                    workdir=workdir,
                    resume_session=resume_session,
                    permission_mode=permission_mode,
                    attachments=attachments,
                    auto_verify=auto_verify,
                    auto_verify_max_retries=auto_verify_max_retries,
                )
                if result.get("ok") and result.get("workdir"):
                    settings_store.save({"workdir": result["workdir"]})
                status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
                self._send_json(result, status=status)
                return

            if path == "/api/interact":
                request_id = str(body.get("request_id") or "")
                option_id = str(body.get("option_id") or "")
                cancel = bool(body.get("cancel", False))
                result = runner.respond_interaction(
                    request_id=request_id,
                    option_id=option_id,
                    cancel=cancel,
                )
                status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
                self._send_json(result, status=status)
                return

            if path == "/api/stop":
                result = runner.stop()
                self._send_json(result)
                return

            if path == "/api/clear-log":
                runner.clear_logs()
                self._send_json({"ok": True})
                return

            if path == "/api/open-url":
                target_url = str(body.get("url") or "").strip()
                if not is_valid_http_url(target_url):
                    self._send_json(
                        {"ok": False, "error": "유효한 http 또는 https 주소만 별도 창으로 열 수 있습니다."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                result = open_external_window(target_url)
                status = HTTPStatus.OK if result.get("ok") else HTTPStatus.INTERNAL_SERVER_ERROR
                self._send_json(result, status=status)
                return

            if path == "/api/setup/run":
                if runner.is_running():
                    self._send_json(
                        {"ok": False, "error": "AI 작업이 실행 중일 때는 환경 설치를 시작할 수 없습니다."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                if update_manager.is_running():
                    self._send_json(
                        {"ok": False, "error": "업데이트가 진행 중일 때는 환경 설치를 시작할 수 없습니다."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                action_id = str(body.get("action_id") or "")
                workdir = str(body.get("workdir") or settings_store.load().get("workdir") or BASE_DIR)
                result = setup_manager.start(action_id=action_id, workdir=workdir)
                status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
                self._send_json(result, status=status)
                return

            if path == "/api/setup/stop":
                result = setup_manager.stop()
                self._send_json(result)
                return

            if path == "/api/update/apply":
                if runner.is_running() or setup_manager.is_running():
                    self._send_json(
                        {"ok": False, "error": "실행 중인 작업이나 환경 설치가 끝난 뒤 업데이트를 진행해 주세요."},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                result = update_manager.start_update()
                status = HTTPStatus.OK if result.get("ok") else HTTPStatus.BAD_REQUEST
                self._send_json(result, status=status)
                return

            self.send_error(HTTPStatus.NOT_FOUND)
        except Exception as exc:
            log_exception(f"POST {path} 처리 오류", exc)
            self._send_json({"ok": False, "error": "요청 처리 중 내부 오류가 발생했습니다."}, 500)
        finally:
            with _lifecycle_lock:
                _active_requests = max(0, _active_requests - 1)


def _is_already_running() -> bool:
    import urllib.request

    url = f"http://{HOST}:{PORT}/health"
    try:
        with urllib.request.urlopen(url, timeout=1.0) as resp:
            return resp.status == 200
    except Exception:
        return False


class BadingiHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
            return
        log_exception(f"HTTP 요청 처리 예외 ({client_address})", exc)


def main() -> None:
    install_excepthook()
    open_browser = "--open" in sys.argv or os.environ.get("BADINGI_OPEN_BROWSER") == "1"
    url = f"http://{HOST}:{PORT}/"

    if _is_already_running():
        if open_browser:
            open_badingi_window(url)
        return

    monitor_thread = threading.Thread(target=_monitor_auto_shutdown, daemon=True)
    monitor_thread.start()

    global _server_instance
    try:
        server = BadingiHTTPServer((HOST, PORT), BadingiRequestHandler)
        _server_instance = server
    except OSError as exc:
        log_exception(f"포트 {PORT} 바인딩 실패", exc)
        if _is_already_running() and open_browser:
            open_badingi_window(url)
        sys.exit(1)

    if open_browser:
        threading.Timer(0.4, lambda: open_badingi_window(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        setup_manager.shutdown()
        runner.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
