# -*- coding: utf-8 -*-
"""
바딩이 원클릭 환경 세팅 엔진 (순수 Python 3.9+ 표준 라이브러리 기반).
허용된 안전 작업 목록(시스템 파이썬 설치, 파워쉘 실행 정책 허용, Node.js/Git/제미나이 CLI 설치,
구글 계정 로그인 창 열기)만 실행하며, 진행 상황을 실시간 줄 단위로 전달하고
완료 후 윈도우 PATH 재읽기와 환경 재점검을 자동 수행합니다.
"""

from __future__ import annotations

import os
import platform
import shutil
import signal
import subprocess
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from .browser import apply_separate_browser_env
from .error_buffer import (
    check_environment,
    detect_agent_cli,
    detect_node_npm,
    detect_winget,
    refresh_windows_path,
)
from .logger import log_exception
from .text_cleaner import clean_line_for_reader, decode_bytes_safe

MAX_SETUP_LOGS = 400

SETUP_ACTION_SPECS: Dict[str, Dict[str, Any]] = {
    "install_python": {
        "label": "파이썬 자동 설치",
        "requires_windows": True,
        "requires_admin": True,
        "notice": "윈도우 설치 도구(winget)로 Python 3를 설치합니다. 관리자 승인 창이 뜨면 허용을 선택해 주세요.",
    },
    "fix_ps_policy": {
        "label": "파워쉘 실행 정책 허용",
        "requires_windows": True,
        "requires_admin": False,
        "notice": "현재 사용자 계정에 한해 로컬 파워쉘 스크립트 실행(RemoteSigned)을 허용합니다.",
    },
    "install_nodejs": {
        "label": "Node.js 자동 설치",
        "requires_windows": True,
        "requires_admin": True,
        "notice": "윈도우 설치 도구(winget)로 Node.js LTS 버전을 설치합니다. 관리자 승인 창이 뜨면 허용을 선택해 주세요.",
    },
    "install_git": {
        "label": "Git 자동 설치",
        "requires_windows": True,
        "requires_admin": True,
        "notice": "윈도우 설치 도구(winget)로 Git을 설치합니다. 관리자 승인 창이 뜨면 허용을 선택해 주세요.",
    },
    "install_gemini_cli": {
        "label": "제미나이 CLI 자동 설치",
        "requires_windows": False,
        "requires_admin": False,
        "notice": "npm을 통해 공식 제미나이 CLI(@google/gemini-cli)를 설치합니다. Node.js가 없으면 먼저 설치합니다.",
    },
    "login_agent": {
        "label": "구글 계정 로그인 열기",
        "requires_windows": False,
        "requires_admin": False,
        "notice": "로그인 창이 열리면 본인의 구글 계정으로 로그인하고 권한 허용을 눌러 주세요.",
    },
}

ALLOWED_SETUP_ACTIONS = tuple(SETUP_ACTION_SPECS.keys())


class SetupManager:
    """허용된 환경 설치·설정 작업을 비동기로 실행하고 실시간 상태를 전달합니다."""

    def __init__(
        self,
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self._lock = threading.Lock()
        self._on_event = on_event
        self._state: str = "idle"  # idle, running, done, stopped, error
        self._action_id: str = ""
        self._action_label: str = ""
        self._message: str = ""
        self._logs: List[Dict[str, str]] = []
        self._current_proc: Optional[subprocess.Popen] = None
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None

    def is_running(self) -> bool:
        with self._lock:
            return self._state == "running"

    def get_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "state": self._state,
                "is_running": self._state == "running",
                "action_id": self._action_id,
                "action_label": self._action_label,
                "message": self._message,
                "logs": list(self._logs),
            }

    def _emit_event(self, payload: Dict[str, Any]) -> None:
        cb = self._on_event
        if cb is not None:
            try:
                cb(payload)
            except Exception as exc:
                log_exception("환경 세팅 이벤트 브로드캐스트 오류", exc)

    def _emit_line(self, stream: str, text: str) -> None:
        cleaned = clean_line_for_reader(text)
        if not cleaned:
            return
        entry = {
            "stream": stream,
            "text": cleaned,
            "timestamp": time.strftime("%H:%M:%S"),
        }
        with self._lock:
            self._logs.append(entry)
            if len(self._logs) > MAX_SETUP_LOGS:
                self._logs = self._logs[-MAX_SETUP_LOGS:]
        self._emit_event({
            "type": "setup_line",
            "stream": stream,
            "text": cleaned,
        })

    def _set_state(
        self,
        state: str,
        message: str,
        env_data: Optional[Dict[str, Any]] = None,
    ) -> None:
        with self._lock:
            self._state = state
            self._message = message
            snap = {
                "state": self._state,
                "is_running": self._state == "running",
                "action_id": self._action_id,
                "action_label": self._action_label,
                "message": self._message,
            }
        event: Dict[str, Any] = {
            "type": "setup_status",
            "setup": snap,
        }
        if env_data is not None:
            event["env"] = env_data
        self._emit_event(event)

    def start(self, action_id: str, workdir: str = "") -> Dict[str, Any]:
        cleaned_id = (action_id or "").strip()
        spec = SETUP_ACTION_SPECS.get(cleaned_id)
        if not spec:
            return {"ok": False, "error": "지원하지 않는 환경 설치 항목입니다."}

        if spec["requires_windows"] and platform.system() != "Windows":
            return {"ok": False, "error": "이 항목은 윈도우 환경에서만 자동 실행을 지원합니다."}

        with self._lock:
            if self._state == "running":
                return {"ok": False, "error": "이미 다른 환경 설치 작업이 진행 중입니다."}
            self._state = "running"
            self._action_id = cleaned_id
            self._action_label = str(spec["label"])
            self._message = f"{spec['label']} 작업을 시작합니다."
            self._logs.clear()
            self._stop_event.clear()

        self._set_state("running", f"{spec['label']} 작업을 준비하고 있습니다.")

        worker = threading.Thread(
            target=self._run_worker,
            args=(cleaned_id, str(spec["label"]), str(spec["notice"]), workdir),
            daemon=True,
        )
        with self._lock:
            self._worker_thread = worker
        worker.start()

        return {
            "ok": True,
            "action_id": cleaned_id,
            "action_label": spec["label"],
            "notice": spec["notice"],
        }

    def stop(self) -> Dict[str, Any]:
        with self._lock:
            if self._state != "running":
                return {"ok": False, "message": "현재 진행 중인 환경 설치 작업이 없습니다."}
            self._stop_event.set()
            proc = self._current_proc

        self._set_state("running", "환경 설치 작업을 중단하는 중입니다.")
        if proc is not None:
            self._terminate_process_tree(proc)
        return {"ok": True, "message": "환경 설치 중단을 요청했습니다."}

    def shutdown(self) -> None:
        try:
            if self.is_running():
                self.stop()
        except Exception as exc:
            log_exception("종료 중 환경 세팅 중단 오류", exc)

    def _terminate_process_tree(self, proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
            return
        if proc.pid is None or proc.pid <= 0 or proc.pid == os.getpid():
            return
        try:
            if platform.system() == "Windows":
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                    timeout=5,
                )
            else:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                except ProcessLookupError:
                    return
                deadline = time.monotonic() + 1.5
                while proc.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                if proc.poll() is None:
                    try:
                        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                    except ProcessLookupError:
                        pass
        except Exception as exc:
            log_exception("환경 세팅 프로세스 중단 오류", exc)
            try:
                proc.kill()
            except Exception:
                pass

    def _run_command(self, cmd: List[str], step_title: str) -> int:
        self._emit_line("system", f"[진행] {step_title}")
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["NO_COLOR"] = "1"
        env["FORCE_COLOR"] = "0"
        apply_separate_browser_env(env)

        popen_kwargs: Dict[str, Any] = {
            "env": env,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "stdin": subprocess.DEVNULL,
            "bufsize": 0,
        }
        if platform.system() == "Windows":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            popen_kwargs["start_new_session"] = True

        try:
            proc = subprocess.Popen(cmd, **popen_kwargs)
        except FileNotFoundError as exc:
            self._emit_line("stderr", f"실행 파일을 찾을 수 없습니다: {cmd[0]} ({exc})")
            return 127
        except Exception as exc:
            self._emit_line("stderr", f"명령 실행에 실패했습니다: {exc}")
            return 1

        with self._lock:
            self._current_proc = proc

        def _reader(pipe, stream_name: str) -> None:
            buf = bytearray()
            fd = pipe.fileno()
            try:
                while True:
                    chunk = os.read(fd, 1024)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    while True:
                        nl_idx = buf.find(b"\n")
                        cr_idx = buf.find(b"\r")
                        cut = -1
                        if nl_idx != -1 and cr_idx != -1:
                            cut = min(nl_idx, cr_idx)
                        elif nl_idx != -1:
                            cut = nl_idx
                        elif cr_idx != -1:
                            cut = cr_idx
                        if cut == -1:
                            break
                        raw_line = bytes(buf[:cut])
                        del buf[: cut + 1]
                        decoded = decode_bytes_safe(raw_line)
                        cleaned = clean_line_for_reader(decoded)
                        if cleaned and len(cleaned) >= 2:
                            self._emit_line(stream_name, cleaned)
                if buf:
                    decoded = decode_bytes_safe(bytes(buf))
                    cleaned = clean_line_for_reader(decoded)
                    if cleaned:
                        self._emit_line(stream_name, cleaned)
            except OSError:
                pass
            finally:
                try:
                    pipe.close()
                except Exception:
                    pass

        t_out = threading.Thread(target=_reader, args=(proc.stdout, "stdout"), daemon=True)
        t_err = threading.Thread(target=_reader, args=(proc.stderr, "stderr"), daemon=True)
        t_out.start()
        t_err.start()

        exit_code = proc.wait()
        t_out.join(timeout=3.0)
        t_err.join(timeout=3.0)

        with self._lock:
            if self._current_proc is proc:
                self._current_proc = None
        return exit_code

    def _build_winget_cmd(self, package_id: str) -> Optional[List[str]]:
        winget_path = detect_winget()
        if not winget_path:
            return None
        return [
            winget_path,
            "install",
            "--id",
            package_id,
            "-e",
            "--source",
            "winget",
            "--accept-package-agreements",
            "--accept-source-agreements",
        ]

    def _run_winget_install(self, package_id: str, label: str) -> int:
        cmd = self._build_winget_cmd(package_id)
        if not cmd:
            self._emit_line(
                "stderr",
                "윈도우 자동 설치 도구(winget)를 찾지 못했습니다. Microsoft Store에서 '앱 설치 관리자'를 업데이트한 뒤 다시 시도해 주세요.",
            )
            return 127
        return self._run_command(cmd, f"{label} ({package_id})")

    def _launch_login_console(self, agent_kind: str, agent_path: str) -> bool:
        if platform.system() == "Windows":
            ps_exe = shutil.which("powershell") or shutil.which("pwsh") or "powershell.exe"
            escaped = agent_path.replace("'", "''")
            cli_name = "안티그래비티 CLI(agy)" if agent_kind == "agy" else "제미나이 CLI(gemini)"
            ps_script = (
                "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
                f"Write-Host '=== 바딩이 {cli_name} 계정 로그인 안내 ==='; "
                "Write-Host '브라우저가 열리면 본인의 구글 계정으로 로그인하고 권한 허용을 눌러 주세요.'; "
                "Write-Host '로그인이 끝나면 이 창을 닫고 바딩이 화면에서 다시 점검 버튼을 눌러 주세요.'; "
                "Write-Host ''; "
                f"& '{escaped}'"
            )
            creationflags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
            login_env = apply_separate_browser_env(os.environ.copy())
            subprocess.Popen(
                [ps_exe, "-NoLogo", "-NoProfile", "-NoExit", "-Command", ps_script],
                env=login_env,
                creationflags=creationflags,
            )
            return True

        if platform.system() == "Darwin":
            escaped = agent_path.replace("\\", "\\\\").replace('"', '\\"')
            subprocess.Popen(
                ["osascript", "-e", f'tell application "Terminal" to do script "{escaped}"']
            )
            return True

        return False

    def _run_worker(
        self,
        action_id: str,
        label: str,
        notice: str,
        workdir: str,
    ) -> None:
        try:
            self._emit_line("system", f"[시작] {label}")
            if notice:
                self._emit_line("system", f"[안내] {notice}")

            if action_id == "login_agent":
                refresh_windows_path()
                agent_kind, agent_path = detect_agent_cli()
                if not agent_kind or not agent_path:
                    self._emit_line(
                        "stderr",
                        "설치된 AI 에이전트 CLI(agy 또는 gemini)를 찾지 못했습니다. 먼저 CLI를 설치해 주세요.",
                    )
                    fresh_env = check_environment(workdir)
                    self._set_state("error", "AI 에이전트 CLI가 설치되어 있지 않아 로그인 창을 열지 못했습니다.", fresh_env)
                    return
                opened = self._launch_login_console(agent_kind, agent_path)
                fresh_env = check_environment(workdir)
                if opened:
                    self._emit_line(
                        "system",
                        "별도 로그인 터미널 창을 열었습니다. 브라우저에서 구글 계정 로그인을 마친 뒤 '다시 점검' 버튼을 눌러 주세요.",
                    )
                    self._set_state(
                        "done",
                        "로그인 창을 열었습니다. 로그인을 마친 뒤 '다시 점검' 버튼을 눌러 확인해 주세요.",
                        fresh_env,
                    )
                else:
                    self._emit_line("stderr", "이 운영체제에서는 로그인 터미널을 자동으로 열지 못했습니다.")
                    self._set_state("error", "로그인 창을 자동으로 열지 못했습니다. 터미널에서 직접 실행해 주세요.", fresh_env)
                return

            exit_code = 0
            if action_id == "install_python":
                self._set_state("running", "전체 3단계 중 1단계 진행 중 (33%): Python 3를 자동으로 설치하고 있습니다.")
                exit_code = self._run_winget_install("Python.Python.3.12", "Python 3.12 설치")

            elif action_id == "fix_ps_policy":
                self._set_state("running", "전체 3단계 중 1단계 진행 중 (33%): 파워쉘 실행 정책을 RemoteSigned로 설정하고 있습니다.")
                ps_exe = shutil.which("powershell") or shutil.which("pwsh") or "powershell.exe"
                exit_code = self._run_command(
                    [
                        ps_exe,
                        "-NoLogo",
                        "-NoProfile",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-Command",
                        "Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned -Force",
                    ],
                    "파워쉘 실행 정책 허용(RemoteSigned)",
                )

            elif action_id == "install_nodejs":
                self._set_state("running", "전체 3단계 중 1단계 진행 중 (33%): Node.js LTS 버전을 자동으로 설치하고 있습니다.")
                exit_code = self._run_winget_install("OpenJS.NodeJS.LTS", "Node.js LTS 설치")

            elif action_id == "install_git":
                self._set_state("running", "전체 3단계 중 1단계 진행 중 (33%): Git을 자동으로 설치하고 있습니다.")
                exit_code = self._run_winget_install("Git.Git", "Git 설치")

            elif action_id == "install_gemini_cli":
                refresh_windows_path()
                _, npm_path = detect_node_npm()
                if not npm_path:
                    self._emit_line("system", "[사전 설치] Node.js(npm)가 없어 먼저 Node.js LTS를 설치합니다.")
                    self._set_state("running", "전체 4단계 중 1단계 진행 중 (25%): Node.js LTS를 먼저 설치하고 있습니다.")
                    node_code = self._run_winget_install("OpenJS.NodeJS.LTS", "Node.js LTS 설치")
                    if self._stop_event.is_set():
                        fresh_env = check_environment(workdir)
                        self._emit_line("system", "사용자 요청으로 설치를 중단했습니다.")
                        self._set_state("stopped", "환경 설치가 중단되었습니다.", fresh_env)
                        return
                    if node_code != 0:
                        fresh_env = check_environment(workdir)
                        self._emit_line("stderr", f"Node.js 설치가 완료되지 않았습니다 (종료 코드 {node_code}).")
                        self._set_state("error", "Node.js 설치 중 오류가 발생했습니다. 위 진행 로그를 확인해 주세요.", fresh_env)
                        return
                    refresh_windows_path()
                    _, npm_path = detect_node_npm()

                if not npm_path:
                    fresh_env = check_environment(workdir)
                    self._emit_line("stderr", "npm 실행 파일을 찾지 못했습니다. 바딩이를 다시 실행한 뒤 재시도해 주세요.")
                    self._set_state("error", "npm 경로를 인식하지 못했습니다.", fresh_env)
                    return

                self._set_state("running", "전체 3단계 중 2단계 진행 중 (67%): 공식 제미나이 CLI(@google/gemini-cli)를 설치하고 있습니다.")
                if platform.system() == "Windows" and npm_path.lower().endswith((".cmd", ".bat")):
                    npm_cmd = ["cmd.exe", "/d", "/c", npm_path, "install", "-g", "@google/gemini-cli"]
                else:
                    npm_cmd = [npm_path, "install", "-g", "@google/gemini-cli"]
                exit_code = self._run_command(npm_cmd, "공식 제미나이 CLI 설치")

            if self._stop_event.is_set():
                refresh_windows_path()
                fresh_env = check_environment(workdir)
                self._emit_line("system", "사용자 요청으로 설치를 중단했습니다.")
                self._set_state("stopped", "환경 설치가 중단되었습니다.", fresh_env)
                return

            # 설치 완료 후 PATH 즉시 재읽기 및 환경 자동 재점검
            self._set_state("running", "마무리 단계 진행 중 (90%): 새로 설치된 도구 경로(PATH)를 반영하고 환경을 재점검하는 중입니다.")
            path_updated = refresh_windows_path()
            if path_updated:
                self._emit_line("system", "[완료] 새로 설치된 도구 경로(PATH)를 재부팅 없이 자동 반영했습니다.")
            fresh_env = check_environment(workdir)

            if exit_code == 0:
                self._emit_line("system", f"[완료] {label} 작업과 환경 재점검이 완료되었습니다.")
                self._set_state("done", f"{label} 작업이 완료되어 환경 상태를 자동 갱신했습니다.", fresh_env)
            else:
                self._emit_line("stderr", f"[오류] {label} 작업이 종료 코드 {exit_code}(으)로 종료되었습니다.")
                self._set_state("error", f"{label} 중 오류가 발생했습니다(코드 {exit_code}). 진행 로그를 확인해 주세요.", fresh_env)

        except Exception as exc:
            log_exception(f"환경 세팅 워커 예외 ({action_id})", exc)
            self._emit_line("stderr", f"내부 오류: {exc}")
            fresh_env = check_environment(workdir)
            self._set_state("error", f"{label} 실행 중 예기치 못한 오류가 발생했습니다.", fresh_env)
        finally:
            with self._lock:
                self._current_proc = None
