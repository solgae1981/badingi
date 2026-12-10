# -*- coding: utf-8 -*-
"""
안티그래비티 CLI(agy) 양방향 ACP(Agent Client Protocol) JSON-RPC 클라이언트.
- agy acp stdio 서버와 실시간 양방향 JSON-RPC 2.0 통신을 수행합니다.
- 실시간 텍스트 스트리밍, 도구 진행 상태 요약, 권한 승인 요청(session/request_permission),
  모드 전환(default/auto), 세션 이어가기, 실행 중단(session/cancel)을 지원합니다.
- 순수 파이썬 표준 라이브러리만 사용하며 Windows 10과 macOS에서 동일하게 동작합니다.
"""

from __future__ import annotations

import json
import os
import platform
import queue
import signal
import subprocess
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from .browser import apply_separate_browser_env
from .logger import log_exception

# 도구 이름의 쉬운 한국어 표기
_TOOL_NAME_KO: Dict[str, str] = {
    "read_file": "파일 읽기",
    "write_file": "파일 생성·쓰기",
    "edit_file": "파일 수정",
    "replace_file_content": "파일 내용 수정",
    "multi_replace_file_content": "파일 여러 부분 수정",
    "run_command": "명령어 실행",
    "command": "명령어 실행",
    "execute_command": "명령어 실행",
    "search_web": "웹 검색",
    "read_url_content": "웹 페이지 읽기",
    "find_by_name": "파일 찾기",
    "grep_search": "코드 검색",
    "list_dir": "폴더 목록 보기",
    "ask_question": "질문 확인",
    "manage_task": "작업 관리",
}

# 권한 선택지 한국어 매핑
_OPTION_KIND_KO: Dict[str, str] = {
    "allow_once": "허용 (이번 한 번)",
    "allow_always": "항상 허용",
    "reject_once": "거부 (이번 요청)",
    "reject_always": "항상 거부",
}


def translate_tool_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not cleaned:
        return "도구 작업"
    if cleaned in _TOOL_NAME_KO:
        return _TOOL_NAME_KO[cleaned]
    lower = cleaned.lower()
    for key, label in _TOOL_NAME_KO.items():
        if key in lower:
            return label
    return f"도구 실행 ({cleaned})"


def _summarize_tool_target(tool_call: Dict[str, Any], workdir: str = "") -> str:
    """도구 호출 객체에서 대상 파일이나 실행 명령을 간결하게 추출합니다."""
    args = tool_call.get("args") or tool_call.get("rawInput") or {}
    if isinstance(args, dict):
        for key in ("CommandLine", "command", "cmd", "Command"):
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                text = val.strip().replace("\r", " ").replace("\n", " ")
                return text[:160] + ("..." if len(text) > 160 else "")
        for key in ("Path", "path", "TargetFile", "file_path", "filename"):
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                return _format_display_path(val.strip(), workdir)
        for key in ("query", "Query", "Url", "url"):
            val = args.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()[:140]

    locs = tool_call.get("locations")
    if isinstance(locs, list) and locs:
        first = locs[0]
        if isinstance(first, dict) and first.get("path"):
            return _format_display_path(str(first["path"]), workdir)

    title = str(tool_call.get("title") or "").strip()
    if title:
        return title[:140]
    return ""


def _format_display_path(path_str: str, workdir: str) -> str:
    try:
        if workdir:
            real_w = os.path.realpath(workdir)
            real_p = os.path.realpath(path_str)
            if os.path.normcase(real_p).startswith(os.path.normcase(real_w) + os.sep):
                return os.path.relpath(real_p, real_w)
    except Exception:
        pass
    return path_str


def _build_tool_detail(tool_call: Dict[str, Any], workdir: str = "") -> str:
    """권한 승인·선택 응답 화면에서 사용자가 판단할 수 있도록 상세 내용(질문, 명령어, 파일 내용 일부)을 구성합니다."""
    lines: List[str] = []
    args = tool_call.get("args") or tool_call.get("rawInput") or {}
    if isinstance(args, dict):
        question_val = args.get("question") or args.get("Question") or args.get("prompt")
        if isinstance(question_val, str) and question_val.strip():
            lines.append(f"질문: {question_val.strip()}")
        questions_list = args.get("questions")
        if isinstance(questions_list, list):
            for idx, item in enumerate(questions_list, start=1):
                if isinstance(item, dict):
                    q_text = str(item.get("question") or item.get("text") or "").strip()
                    if q_text:
                        lines.append(f"질문 {idx}: {q_text}")
                elif isinstance(item, str) and item.strip():
                    lines.append(f"질문 {idx}: {item.strip()}")
        cmd_val = args.get("CommandLine") or args.get("command") or args.get("cmd")
        if isinstance(cmd_val, str) and cmd_val.strip():
            lines.append(f"실행 명령: {cmd_val.strip()}")
        path_val = args.get("Path") or args.get("path") or args.get("TargetFile")
        if isinstance(path_val, str) and path_val.strip():
            lines.append(f"대상 경로: {_format_display_path(path_val.strip(), workdir)}")
        content_val = args.get("Content") or args.get("Replacement")
        if isinstance(content_val, str) and content_val.strip():
            preview = content_val.strip()
            if len(preview) > 500:
                preview = preview[:500] + "\n... (이하 생략)"
            lines.append(f"변경 내용 미리보기:\n{preview}")
    if not lines:
        title = str(tool_call.get("title") or "").strip()
        if title:
            lines.append(title)
    return "\n".join(lines)


def _format_permission_options(raw_options: Any) -> List[Dict[str, str]]:
    result: List[Dict[str, str]] = []
    if not isinstance(raw_options, list):
        return result
    for opt in raw_options:
        if not isinstance(opt, dict):
            continue
        opt_id = str(opt.get("optionId") or "").strip()
        if not opt_id:
            continue
        kind = str(opt.get("kind") or "").strip()
        raw_name = str(opt.get("name") or opt_id).strip()
        label = _OPTION_KIND_KO.get(kind)
        if not label:
            low = raw_name.lower()
            if "allow" in low or "approve" in low:
                label = "허용"
            elif "deny" in low or "reject" in low:
                label = "거부"
            else:
                label = raw_name
        result.append({
            "option_id": opt_id,
            "kind": kind,
            "label": label,
            "raw_name": raw_name,
        })
    return result


class AcpError(RuntimeError):
    """ACP 프로토콜 통신 또는 초기화 오류."""


def _extract_available_modes(session_new_result: Any) -> tuple[Optional[str], List[str]]:
    """session/new 응답에서 현재 모드 ID와 지원 모드 목록을 추출합니다."""
    if not isinstance(session_new_result, dict):
        return None, []
    modes_obj = session_new_result.get("modes")
    if not isinstance(modes_obj, dict):
        return None, []
    current_raw = modes_obj.get("currentModeId")
    current_id = str(current_raw).strip() if isinstance(current_raw, str) and current_raw.strip() else None
    available: List[str] = []
    raw_list = modes_obj.get("availableModes")
    if isinstance(raw_list, list):
        for item in raw_list:
            if isinstance(item, dict):
                mid = str(item.get("id") or "").strip()
                if mid and mid not in available:
                    available.append(mid)
            elif isinstance(item, str) and item.strip():
                mid = item.strip()
                if mid not in available:
                    available.append(mid)
    return current_id, available


def resolve_acp_mode_candidates(
    permission_mode: str,
    available_modes: Optional[List[str]] = None,
) -> List[str]:
    """
    바딩이 권한 수준(default/auto/auto_all)을 현재 OS의 agy acp가 지원하는 모드 우선순위로 매핑합니다.
    - default: ["default"]
    - auto / auto_all: macOS 등에서는 "auto" 우선, Windows처럼 "auto" 미지원 환경에서는 "accept-edits"로 자동 대체
    """
    preferred = ["default"] if permission_mode == "default" else ["auto", "accept-edits"]
    if available_modes:
        filtered = [m for m in preferred if m in available_modes]
        if filtered:
            return filtered
    return preferred


def _is_unsupported_mode_error(exc: BaseException) -> bool:
    msg = str(exc or "").lower()
    if not msg:
        return False
    return any(
        token in msg
        for token in (
            "not available",
            "sandbox",
            "unsupported",
            "unknown mode",
            "invalid mode",
        )
    )


class AcpSessionManager:
    """
    agy acp 프로세스를 관리하고 JSON-RPC 요청/알림/역방향 권한 요청을 처리합니다.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._agent_path: str = ""
        self._initialized: bool = False
        self._next_id: int = 1
        self._pending_rpc: Dict[int, queue.Queue] = {}
        self._reader_thread: Optional[threading.Thread] = None
        self._stderr_thread: Optional[threading.Thread] = None
        self._stderr_tail: List[str] = []

        # 현재 유지 중인 세션 정보 (같은 폴더에서 '이전 대화 이어가기' 지원)
        self._session_id: Optional[str] = None
        self._session_workdir: Optional[str] = None
        self._current_mode_id: Optional[str] = None
        self._available_modes: List[str] = []
        self._unsupported_modes: set[str] = set()

        # 현재 실행 중인 턴의 콜백
        self._turn_lock = threading.Lock()
        self._on_update: Optional[Callable[[Dict[str, Any]], None]] = None
        self._on_permission: Optional[Callable[[Any, Dict[str, Any]], Dict[str, Any]]] = None

    def is_alive(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def get_session_info(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "has_session": bool(self._session_id),
                "session_id": self._session_id,
                "workdir": self._session_workdir,
                "alive": self._proc is not None and self._proc.poll() is None,
                "active_mode": self._current_mode_id,
                "available_modes": list(self._available_modes),
            }

    def reset_session(self) -> None:
        with self._lock:
            self._session_id = None
            self._session_workdir = None
            self._current_mode_id = None
            self._available_modes = []

    def _build_acp_cmd(self, agent_path: str) -> List[str]:
        if platform.system() == "Windows":
            lower = agent_path.lower()
            if lower.endswith(".cmd") or lower.endswith(".bat"):
                return ["cmd.exe", "/d", "/c", agent_path, "acp"]
        return [agent_path, "acp"]

    def ensure_started(self, agent_path: str, workdir: str) -> None:
        with self._lock:
            if (
                self._proc is not None
                and self._proc.poll() is None
                and self._initialized
                and self._agent_path == agent_path
            ):
                return

        self.shutdown()

        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["NO_COLOR"] = "1"
        env["FORCE_COLOR"] = "0"
        apply_separate_browser_env(env)

        cmd = self._build_acp_cmd(agent_path)
        popen_kwargs: Dict[str, Any] = {
            "cwd": os.path.realpath(workdir) if os.path.isdir(workdir) else None,
            "env": env,
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "bufsize": 0,
        }
        if platform.system() == "Windows":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            popen_kwargs["start_new_session"] = True

        try:
            proc = subprocess.Popen(cmd, **popen_kwargs)
        except Exception as exc:
            raise AcpError(f"agy acp 실행 실패: {exc}") from exc

        with self._lock:
            self._proc = proc
            self._agent_path = agent_path
            self._initialized = False
            self._current_mode_id = None
            self._available_modes = []
            self._unsupported_modes.clear()
            self._pending_rpc.clear()
            self._stderr_tail.clear()

        self._reader_thread = threading.Thread(target=self._stdout_loop, args=(proc,), daemon=True)
        self._stderr_thread = threading.Thread(target=self._stderr_loop, args=(proc,), daemon=True)
        self._reader_thread.start()
        self._stderr_thread.start()

        try:
            self.call_rpc(
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientCapabilities": {},
                    "clientInfo": {"name": "badingi", "version": "3.0"},
                },
                timeout=15.0,
            )
        except Exception as exc:
            self.shutdown()
            raise AcpError(f"ACP 초기화 실패: {exc}") from exc

        with self._lock:
            self._initialized = True

    def _send_json(self, payload: Dict[str, Any]) -> None:
        with self._lock:
            proc = self._proc
        if proc is None or proc.poll() is not None or proc.stdin is None:
            raise AcpError("ACP 프로세스가 실행 중이지 않습니다.")
        raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        with self._write_lock:
            try:
                proc.stdin.write(raw)
                proc.stdin.flush()
            except Exception as exc:
                raise AcpError(f"ACP 메시지 전송 실패: {exc}") from exc

    def send_notification(self, method: str, params: Dict[str, Any]) -> None:
        self._send_json({
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
        })

    def call_rpc(
        self,
        method: str,
        params: Dict[str, Any],
        timeout: Optional[float] = None,
        stop_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            req_id = self._next_id
            self._next_id += 1
            resp_q: queue.Queue = queue.Queue(maxsize=1)
            self._pending_rpc[req_id] = resp_q

        try:
            self._send_json({
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params,
            })

            deadline = (time.monotonic() + timeout) if timeout is not None else None
            while True:
                if stop_event is not None and stop_event.is_set():
                    raise AcpError("사용자 요청으로 중단되었습니다.")
                wait_slice = 0.2
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise AcpError(f"ACP 요청 시간 초과 ({method})")
                    wait_slice = min(wait_slice, remaining)
                try:
                    msg = resp_q.get(timeout=wait_slice)
                    break
                except queue.Empty:
                    if not self.is_alive():
                        tail = self.get_stderr_tail()
                        detail = f" ({tail})" if tail else ""
                        raise AcpError(f"ACP 서버 연결이 예기치 않게 종료되었습니다.{detail}")

            if "error" in msg:
                err_obj = msg.get("error") or {}
                err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                raise AcpError(str(err_msg or "알 수 없는 ACP 오류"))
            return msg.get("result") or {}
        finally:
            with self._lock:
                self._pending_rpc.pop(req_id, None)

    def _stderr_loop(self, proc: subprocess.Popen) -> None:
        if proc.stderr is None:
            return
        try:
            for raw_line in iter(proc.stderr.readline, b""):
                if not raw_line:
                    break
                text = raw_line.decode("utf-8", errors="replace").strip()
                if text:
                    with self._lock:
                        self._stderr_tail.append(text)
                        if len(self._stderr_tail) > 30:
                            self._stderr_tail = self._stderr_tail[-30:]
        except Exception:
            pass

    def get_stderr_tail(self) -> str:
        with self._lock:
            lines = [
                line for line in self._stderr_tail
                if "E" in line[:2] or "error" in line.lower() or "failed" in line.lower()
            ]
            if not lines:
                lines = self._stderr_tail[-3:]
            return " | ".join(lines[-3:])

    def _stdout_loop(self, proc: subprocess.Popen) -> None:
        if proc.stdout is None:
            return
        try:
            for raw_line in iter(proc.stdout.readline, b""):
                if not raw_line:
                    break
                text = raw_line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict):
                    continue
                self._dispatch_message(msg)
        except Exception as exc:
            log_exception("ACP stdout 읽기 루프 예외", exc)
        finally:
            # 프로세스 종료 시 대기 중인 RPC 호출자 깨우기
            with self._lock:
                pending = list(self._pending_rpc.values())
                self._pending_rpc.clear()
                if self._proc is proc:
                    self._initialized = False
            for q in pending:
                try:
                    q.put_nowait({"error": {"message": "ACP 서버 프로세스가 종료되었습니다."}})
                except queue.Full:
                    pass

    def _dispatch_message(self, msg: Dict[str, Any]) -> None:
        has_method = "method" in msg
        has_id = "id" in msg

        # 1) 클라이언트가 보낸 RPC 요청에 대한 응답
        if not has_method and has_id:
            req_id = msg.get("id")
            with self._lock:
                resp_q = self._pending_rpc.get(req_id)
            if resp_q is not None:
                try:
                    resp_q.put_nowait(msg)
                except queue.Full:
                    pass
            return

        method = str(msg.get("method") or "")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        # 2) 에이전트 -> 클라이언트 알림 (session/update 등)
        if has_method and not has_id:
            if method == "session/update":
                with self._turn_lock:
                    cb = self._on_update
                if cb is not None:
                    try:
                        cb(params)
                    except Exception as exc:
                        log_exception("ACP update 콜백 예외", exc)
            return

        # 3) 에이전트 -> 클라이언트 역방향 요청 (session/request_permission 등)
        if has_method and has_id:
            req_id = msg.get("id")
            threading.Thread(
                target=self._handle_agent_request,
                args=(req_id, method, params),
                daemon=True,
            ).start()

    def _handle_agent_request(self, req_id: Any, method: str, params: Dict[str, Any]) -> None:
        if method == "session/request_permission":
            with self._turn_lock:
                perm_cb = self._on_permission
            if perm_cb is None:
                outcome = {"outcome": "cancelled"}
            else:
                try:
                    outcome = perm_cb(req_id, params)
                except Exception as exc:
                    log_exception("ACP 권한 콜백 예외", exc)
                    outcome = {"outcome": "cancelled"}
            try:
                self._send_json({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"outcome": outcome},
                })
            except Exception as exc:
                log_exception("ACP 권한 응답 전송 실패", exc)
            return

        # 알 수 없는 역방향 요청은 표준 Method not found 응답
        try:
            self._send_json({
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unsupported client method: {method}"},
            })
        except Exception:
            pass

    def run_prompt(
        self,
        agent_path: str,
        workdir: str,
        prompt: str,
        resume_session: bool,
        permission_mode: str,
        on_update: Callable[[Dict[str, Any]], None],
        on_permission: Callable[[Any, Dict[str, Any]], Dict[str, Any]],
        stop_event: threading.Event,
    ) -> Dict[str, Any]:
        real_workdir = os.path.realpath(workdir)
        self.ensure_started(agent_path, real_workdir)

        with self._lock:
            existing_sid = self._session_id
            existing_dir = self._session_workdir

        need_new_session = (
            not resume_session
            or not existing_sid
            or not existing_dir
            or os.path.normcase(existing_dir) != os.path.normcase(real_workdir)
        )

        if need_new_session:
            res = self.call_rpc(
                "session/new",
                {"cwd": real_workdir, "mcpServers": []},
                timeout=30.0,
                stop_event=stop_event,
            )
            session_id = str(res.get("sessionId") or "").strip()
            if not session_id:
                raise AcpError("ACP 세션 ID를 생성하지 못했습니다.")
            initial_mode_id, avail_modes = _extract_available_modes(res)
            with self._lock:
                self._session_id = session_id
                self._session_workdir = real_workdir
                self._current_mode_id = initial_mode_id
                self._available_modes = avail_modes
        else:
            session_id = existing_sid or ""

        # 권한 모드 동기화:
        # - default -> "default"
        # - auto / auto_all -> "auto" 지원 환경(macOS 등)은 "auto", Windows처럼 미지원이면 "accept-edits"로 자동 대체
        #   (추가로 부분개방 안전 명령 허용 및 전면개방 자동 승인은 바딩이 권한 콜백에서 처리)
        with self._lock:
            known_modes = list(self._available_modes)
            current_mode = self._current_mode_id
            unsupported_snapshot = set(self._unsupported_modes)

        candidates = resolve_acp_mode_candidates(permission_mode, known_modes)
        for acp_mode_id in candidates:
            if acp_mode_id in unsupported_snapshot:
                continue
            if current_mode == acp_mode_id:
                break
            try:
                self.call_rpc(
                    "session/set_mode",
                    {"sessionId": session_id, "modeId": acp_mode_id},
                    timeout=10.0,
                    stop_event=stop_event,
                )
                with self._lock:
                    self._current_mode_id = acp_mode_id
                break
            except Exception as exc:
                if _is_unsupported_mode_error(exc):
                    # 현재 OS 환경에서 미지원 모드로 확인되면 같은 프로세스에서는 재시도·error.log 누적 생략하고 다음 후보 시도
                    with self._lock:
                        self._unsupported_modes.add(acp_mode_id)
                    unsupported_snapshot.add(acp_mode_id)
                    continue
                else:
                    # 예기치 못한 모드 전환 실패만 error.log에 기록하고 계속 진행
                    log_exception("ACP session/set_mode 경고", exc)
                    break

        with self._turn_lock:
            self._on_update = on_update
            self._on_permission = on_permission

        try:
            result = self.call_rpc(
                "session/prompt",
                {
                    "sessionId": session_id,
                    "prompt": [{"type": "text", "text": prompt}],
                },
                timeout=None,
                stop_event=stop_event,
            )
            with self._lock:
                active_mode = self._current_mode_id
            return {
                "session_id": session_id,
                "stop_reason": result.get("stopReason", "end_turn"),
                "usage": result.get("usage"),
                "acp_mode": active_mode,
            }
        finally:
            with self._turn_lock:
                self._on_update = None
                self._on_permission = None

    def cancel_active(self) -> None:
        with self._lock:
            sid = self._session_id
        if sid and self.is_alive():
            try:
                self.send_notification("session/cancel", {"sessionId": sid})
            except Exception:
                pass

    def shutdown(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._initialized = False
            self._session_id = None
            self._session_workdir = None
            self._current_mode_id = None
            self._available_modes = []
            self._unsupported_modes.clear()
            pending = list(self._pending_rpc.values())
            self._pending_rpc.clear()

        for q in pending:
            try:
                q.put_nowait({"error": {"message": "ACP 세션이 종료되었습니다."}})
            except queue.Full:
                pass

        if proc is None or proc.poll() is not None:
            return
        if proc.pid is None or proc.pid <= 0 or proc.pid == os.getpid():
            return

        try:
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except Exception:
                    pass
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
            log_exception("ACP 프로세스 종료 오류", exc)
            try:
                proc.kill()
            except Exception:
                pass
