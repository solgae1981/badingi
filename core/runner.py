# -*- coding: utf-8 -*-
"""
실시간 줄 단위 명령 및 제미나이 CLI 실행 엔진.
UI(웹·네이티브 창)와 완전히 분리되어 동작하며,
실시간 스트리밍, 인코딩/ANSI 정리, 실행 중단, 윈도우 오류 완충을 통합 제공합니다.
"""

from __future__ import annotations

import os
import platform
import queue
import shutil
import signal
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional

from .error_buffer import (
    analyze_error_output,
    build_powershell_utf8_script,
    detect_agent_cli,
    normalize_workdir,
)
from .logger import log_exception
from .text_cleaner import clean_line_for_reader, decode_bytes_safe

MAX_LOG_LINES = 2000


class CommandRunner:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state: str = "idle"  # idle, running, done, stopped, error
        self._status_message: str = "대기 중입니다."
        self._current_proc: Optional[subprocess.Popen] = None
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        self._seq: int = 0
        self._logs: List[Dict[str, Any]] = []
        self._last_error_guide: Optional[Dict[str, Any]] = None
        self._subscribers: List[queue.Queue] = []

    def is_running(self) -> bool:
        with self._lock:
            return self._state == "running"

    def get_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "state": self._state,
                "status_message": self._status_message,
                "is_running": self._state == "running",
                "logs": list(self._logs),
                "error_guide": self._last_error_guide,
                "seq": self._seq,
            }

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=500)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def clear_logs(self) -> None:
        with self._lock:
            self._logs.clear()
            self._last_error_guide = None
            if self._state != "running":
                self._state = "idle"
                self._status_message = "로그를 비웠습니다. 대기 중입니다."
        self._broadcast({
            "type": "cleared",
            "state": self._state,
            "status_message": self._status_message,
        })

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _broadcast(self, event: Dict[str, Any]) -> None:
        with self._lock:
            event["seq"] = self._next_seq()
            event["timestamp"] = time.strftime("%H:%M:%S")
            dead: List[queue.Queue] = []
            for q in self._subscribers:
                try:
                    q.put_nowait(event)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                if q in self._subscribers:
                    self._subscribers.remove(q)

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
            if len(self._logs) > MAX_LOG_LINES:
                self._logs = self._logs[-MAX_LOG_LINES:]
        self._broadcast({
            "type": "line",
            "stream": stream,
            "text": cleaned,
        })

    def _set_status(self, state: str, message: str) -> None:
        with self._lock:
            self._state = state
            self._status_message = message
        self._broadcast({
            "type": "status",
            "state": state,
            "status_message": message,
        })

    def _set_error_guide(self, guide: Optional[Dict[str, Any]]) -> None:
        with self._lock:
            self._last_error_guide = guide
        self._broadcast({
            "type": "error_guide",
            "error_guide": guide,
        })

    def start(
        self,
        mode: str,
        prompt: str,
        workdir: str,
        resume_session: bool = False,
    ) -> Dict[str, Any]:
        prompt_text = (prompt or "").strip()
        if not prompt_text:
            return {"ok": False, "error": "요청 내용이나 실행할 명령어를 입력해 주세요."}

        if mode not in ("gemini", "shell", "demo"):
            return {"ok": False, "error": "지원하지 않는 실행 방식입니다."}

        norm_dir, dir_err = normalize_workdir(workdir)
        if not norm_dir:
            guide = {
                "id": "invalid_workdir",
                "title": "작업 폴더 확인 필요",
                "cause": dir_err or "작업 폴더 경로가 올바르지 않습니다.",
                "solutions": [
                    "'폴더 찾기' 버튼으로 실제 존재하는 폴더를 선택해 주세요.",
                    "경로를 직접 입력할 때는 오타가 없는지 확인해 주세요.",
                ],
                "exit_code": 1,
            }
            self._set_error_guide(guide)
            self._set_status("error", dir_err or "작업 폴더 경로가 올바르지 않습니다.")
            return {"ok": False, "error": dir_err}

        with self._lock:
            if self._state == "running":
                return {"ok": False, "error": "이미 작업이 실행 중입니다. 완료되거나 중단한 뒤 다시 시도해 주세요."}
            self._state = "running"
            self._status_message = "작업을 시작합니다."
            self._last_error_guide = None
            self._stop_event.clear()

        self._broadcast({"type": "error_guide", "error_guide": None})
        self._broadcast({
            "type": "status",
            "state": "running",
            "status_message": "작업을 시작합니다.",
        })

        worker = threading.Thread(
            target=self._run_worker,
            args=(mode, prompt_text, norm_dir, bool(resume_session)),
            daemon=True,
        )
        with self._lock:
            self._worker_thread = worker
        worker.start()
        return {"ok": True, "workdir": norm_dir}

    def stop(self) -> Dict[str, Any]:
        with self._lock:
            if self._state != "running":
                return {"ok": False, "message": "현재 실행 중인 작업이 없습니다."}
            self._stop_event.set()
            proc = self._current_proc

        self._set_status("running", "실행을 중단하는 중입니다.")
        if proc is not None:
            self._terminate_process_tree(proc)
        return {"ok": True, "message": "실행 중단을 요청했습니다."}

    def _terminate_process_tree(self, proc: subprocess.Popen) -> None:
        if proc.poll() is not None:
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
            log_exception("프로세스 중단 오류", exc)
            try:
                proc.kill()
            except Exception:
                pass

    def _run_worker(
        self,
        mode: str,
        prompt: str,
        workdir: str,
        resume_session: bool,
    ) -> None:
        mode_label = {
            "gemini": "제미나이 요청",
            "shell": "명령어 실행",
            "demo": "테스트 모드",
        }.get(mode, mode)
        self._emit_line("system", f"[{mode_label}] 작업 폴더: {workdir}")
        self._emit_line("system", f"입력: {prompt}")

        try:
            if mode == "demo":
                self._run_demo(prompt)
            elif mode == "gemini":
                self._run_gemini(prompt, workdir, resume_session)
            else:
                self._run_shell(prompt, workdir)
        except Exception as exc:
            log_exception("작업 실행 워커 예외", exc)
            self._emit_line("stderr", f"내부 실행 오류: {exc}")
            guide = analyze_error_output(str(exc), 1, mode)
            self._set_error_guide(guide)
            self._set_status("error", "실행 중 오류가 발생했습니다.")
        finally:
            with self._lock:
                self._current_proc = None

    def _run_demo(self, prompt: str) -> None:
        """
        외부 API나 파워쉘 없이도 실시간 줄 단위 스트리밍, 실행 중단,
        윈도우 오류 완충 안내를 맥·윈도우 어디서나 검증할 수 있는 내장 테스트 모드입니다.
        """
        self._set_status("running", "테스트 모드로 실시간 줄 단위 응답을 생성하고 있습니다.")

        if "정책" in prompt:
            raw_lines = [
                ("stdout", "\x1b[36m파워쉘 스크립트 실행 테스트를 시작합니다.\x1b[0m"),
                (
                    "stderr",
                    "PSSecurityException: 이 시스템에서 스크립트를 실행할 수 없으므로 script.ps1 파일을 로드할 수 없습니다.",
                ),
            ]
            self._stream_demo_lines(raw_lines, exit_code=1, mode="shell")
            return

        if "인코딩" in prompt:
            raw_lines = [
                ("stdout", "한글 텍스트 파일 읽기 테스트를 진행합니다."),
                (
                    "stderr",
                    "UnicodeDecodeError: 'cp949' codec can't decode byte 0xec in position 0: illegal multibyte sequence",
                ),
            ]
            self._stream_demo_lines(raw_lines, exit_code=1, mode="shell")
            return

        if "경로" in prompt:
            raw_lines = [
                ("stdout", "파일 실행 경로 테스트를 진행합니다."),
                (
                    "stderr",
                    "Cannot find path 'C:\\Users\\test\\없는폴더\\app.py' because it does not exist.",
                ),
            ]
            self._stream_demo_lines(raw_lines, exit_code=1, mode="shell")
            return

        if "긴작업" in prompt:
            raw_lines = [
                ("stdout", f"긴 작업 스트리밍 {i}단계 진행 중입니다. 중단 버튼으로 언제든 멈출 수 있습니다.")
                for i in range(1, 16)
            ]
            self._stream_demo_lines(raw_lines, exit_code=0, mode="demo", delay=0.8)
            return

        raw_lines = [
            ("stdout", "\x1b[32m1단계: 요청 내용을 확인했습니다.\x1b[0m"),
            ("stdout", f"2단계: 입력하신 문장은 '{prompt}' 입니다."),
            ("stdout", "3단계: ANSI 색상 코드와 장식 문자를 제거하고 순수 줄 단위 한글로 출력합니다."),
            ("stdout", "4단계: '정책', '인코딩', '경로', '긴작업' 키워드를 입력하면 오류 완충과 중단 기능도 바로 시험할 수 있습니다."),
            ("stdout", "5단계: 테스트 응답이 정상적으로 완료되었습니다."),
        ]
        self._stream_demo_lines(raw_lines, exit_code=0, mode="demo", delay=0.45)

    def _stream_demo_lines(
        self,
        lines: List[tuple],
        exit_code: int,
        mode: str,
        delay: float = 0.4,
    ) -> None:
        collected: List[str] = []
        for stream, raw_line in lines:
            if self._stop_event.is_set():
                self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.")
                self._set_status("stopped", "실행이 중단되었습니다.")
                return
            self._emit_line(stream, raw_line)
            collected.append(clean_line_for_reader(raw_line))
            # 중단 반응성을 높이기 위해 잘게 쪼개 대기
            steps = max(1, int(delay / 0.05))
            for _ in range(steps):
                if self._stop_event.is_set():
                    self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.")
                    self._set_status("stopped", "실행이 중단되었습니다.")
                    return
                time.sleep(0.05)

        if exit_code != 0:
            guide = analyze_error_output("\n".join(collected), exit_code, mode)
            self._set_error_guide(guide)
            self._set_status("error", "오류가 발생했습니다. 아래 오류 완충 안내를 확인해 주세요.")
        else:
            self._set_status("done", "작업이 완료되었습니다.")

    def _run_gemini(self, prompt: str, workdir: str, resume_session: bool) -> None:
        agent_kind, agent_path = detect_agent_cli()
        if not agent_kind or not agent_path:
            msg = "AI 에이전트 CLI(agy 또는 gemini)를 찾지 못했습니다."
            self._emit_line("stderr", msg)
            guide = analyze_error_output(msg, 127, "gemini")
            self._set_error_guide(guide)
            self._set_status("error", "AI 에이전트 CLI를 찾을 수 없습니다. 아래 안내를 확인해 주세요.")
            return

        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["NO_COLOR"] = "1"
        env["FORCE_COLOR"] = "0"
        env["TERM"] = "dumb"
        env["CI"] = "1"

        agent_label = "안티그래비티 CLI(agy)" if agent_kind == "agy" else "제미나이 CLI(gemini)"
        self._set_status("running", f"{agent_label}에 요청을 전달하고 응답을 기다리는 중입니다.")

        if platform.system() == "Windows":
            # 윈도우에서 한글·줄바꿈·특수문자 프롬프트가 깨지지 않도록
            # 환경변수(BADINGI_PROMPT)와 UTF-8 PowerShell 경유 방식을 사용합니다.
            ps_exe = shutil.which("pwsh") or shutil.which("powershell") or "powershell.exe"
            env["BADINGI_PROMPT"] = prompt
            escaped_exe = agent_path.replace("'", "''")
            if agent_kind == "agy":
                if resume_session:
                    ps_cmd = f"& '{escaped_exe}' -c -p $env:BADINGI_PROMPT"
                else:
                    ps_cmd = f"& '{escaped_exe}' -p $env:BADINGI_PROMPT"
            else:
                if resume_session:
                    ps_cmd = f"& '{escaped_exe}' --resume latest -p $env:BADINGI_PROMPT"
                else:
                    ps_cmd = f"& '{escaped_exe}' -p $env:BADINGI_PROMPT"
            script = build_powershell_utf8_script(ps_cmd)
            self._execute_subprocess(
                cmd=[ps_exe, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "-"],
                workdir=workdir,
                env=env,
                mode="gemini",
                stdin_text=script,
            )
        else:
            cmd = [agent_path]
            if agent_kind == "agy":
                if resume_session:
                    cmd.append("-c")
                cmd.extend(["-p", prompt])
            else:
                if resume_session:
                    cmd.extend(["--resume", "latest"])
                cmd.extend(["-p", prompt])
            self._execute_subprocess(
                cmd=cmd,
                workdir=workdir,
                env=env,
                mode="gemini",
                stdin_text=None,
            )

    def _run_shell(self, command: str, workdir: str) -> None:
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["NO_COLOR"] = "1"
        env["FORCE_COLOR"] = "0"
        env["TERM"] = "dumb"

        if platform.system() == "Windows":
            ps_exe = shutil.which("pwsh") or shutil.which("powershell") or "powershell.exe"
            self._set_status("running", "윈도우 파워쉘에서 명령어를 실행하고 있습니다.")
            script = build_powershell_utf8_script(command)
            self._execute_subprocess(
                cmd=[ps_exe, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "-"],
                workdir=workdir,
                env=env,
                mode="shell",
                stdin_text=script,
            )
        else:
            shell_exe = shutil.which("zsh") or shutil.which("bash") or "/bin/sh"
            self._set_status("running", "터미널 쉘에서 명령어를 실행하고 있습니다.")
            self._execute_subprocess(
                cmd=[shell_exe, "-c", command],
                workdir=workdir,
                env=env,
                mode="shell",
                stdin_text=None,
            )

    def _execute_subprocess(
        self,
        cmd: List[str],
        workdir: str,
        env: Dict[str, str],
        mode: str,
        stdin_text: Optional[str],
    ) -> None:
        popen_kwargs: Dict[str, Any] = {
            "cwd": workdir,
            "env": env,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "stdin": subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            "bufsize": 0,
        }
        if platform.system() == "Windows":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            popen_kwargs["start_new_session"] = True

        try:
            proc = subprocess.Popen(cmd, **popen_kwargs)
        except FileNotFoundError as exc:
            err_msg = f"실행 파일을 찾을 수 없습니다: {cmd[0]} ({exc})"
            self._emit_line("stderr", err_msg)
            guide = analyze_error_output(err_msg, 127, mode)
            self._set_error_guide(guide)
            self._set_status("error", "실행 파일을 찾지 못했습니다.")
            return

        with self._lock:
            self._current_proc = proc

        if stdin_text is not None and proc.stdin is not None:
            try:
                proc.stdin.write(stdin_text.encode("utf-8"))
                proc.stdin.flush()
            except Exception as exc:
                log_exception("표준 입력 전달 오류", exc)
            finally:
                try:
                    proc.stdin.close()
                except Exception:
                    pass

        collected_lines: List[str] = []
        collect_lock = threading.Lock()

        def _reader(pipe, stream_name: str) -> None:
            buffer = bytearray()
            fd = pipe.fileno()
            try:
                while True:
                    chunk = os.read(fd, 1024)
                    if not chunk:
                        break
                    buffer.extend(chunk)
                    # 줄바꿈(\n)이 도착하는 즉시 한 줄씩 분리해 실시간 전송
                    while True:
                        nl_idx = buffer.find(b"\n")
                        if nl_idx == -1:
                            break
                        raw_line = bytes(buffer[:nl_idx])
                        del buffer[: nl_idx + 1]
                        decoded = decode_bytes_safe(raw_line)
                        cleaned = clean_line_for_reader(decoded)
                        if cleaned:
                            with collect_lock:
                                collected_lines.append(cleaned)
                            self._emit_line(stream_name, cleaned)
                if buffer:
                    decoded = decode_bytes_safe(bytes(buffer))
                    cleaned = clean_line_for_reader(decoded)
                    if cleaned:
                        with collect_lock:
                            collected_lines.append(cleaned)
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

        if self._stop_event.is_set():
            self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.")
            self._set_status("stopped", "실행이 중단되었습니다.")
            return

        combined_text = "\n".join(collected_lines)
        guide = analyze_error_output(combined_text, exit_code, mode)
        if guide is not None:
            self._set_error_guide(guide)
            self._set_status(
                "error",
                f"오류가 감지되었습니다: {guide['title']}. 아래 오류 완충 안내를 확인해 주세요.",
            )
        else:
            self._emit_line("system", "작업이 정상적으로 완료되었습니다.")
            self._set_status("done", "작업이 완료되었습니다.")
