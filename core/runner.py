# -*- coding: utf-8 -*-
"""
실시간 줄 단위 명령 및 제미나이/안티그래비티 CLI 실행 엔진.
UI(웹·네이티브 창)와 완전히 분리되어 동작하며,
안티그래비티 CLI(agy) 양방향 ACP 스트리밍·권한 승인·도구 진행 안내,
파워쉘·쉘 실시간 스트리밍, 인코딩/ANSI 정리, 실행 중단, 윈도우 오류 완충을 통합 제공합니다.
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

from .acp_client import (
    AcpError,
    AcpSessionManager,
    _build_tool_detail,
    _format_permission_options,
    _summarize_tool_target,
    translate_tool_name,
)
from .error_buffer import (
    analyze_error_output,
    build_powershell_utf8_script,
    detect_agent_cli,
    normalize_workdir,
)
from .logger import log_exception
from .text_cleaner import clean_line_for_reader, decode_bytes_safe

MAX_LOG_LINES = 2000

PERMISSION_MODE_LABELS: Dict[str, str] = {
    "default": "기본",
    "auto": "부분개방",
    "auto_all": "전면개방",
}

_LEGACY_PERMISSION_MAP: Dict[str, str] = {
    "plan": "default",
    "accept_edits": "auto",
}


def normalize_permission_mode(permission_mode: Optional[str]) -> str:
    mode = (permission_mode or "").strip()
    if mode in _LEGACY_PERMISSION_MAP:
        mode = _LEGACY_PERMISSION_MAP[mode]
    return mode if mode in PERMISSION_MODE_LABELS else "auto"


def normalize_attachments(raw_attachments: Any) -> List[Dict[str, str]]:
    """첨부 항목(파일 경로 또는 URL)을 검증하고 중복을 제거해 정규화합니다."""
    if not isinstance(raw_attachments, list):
        return []
    result: List[Dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw_attachments:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("type") or "").strip().lower()
        value = str(item.get("value") or "").strip()
        if kind not in ("file", "url") or not value:
            continue
        if kind == "file":
            norm_val = os.path.abspath(os.path.expanduser(value))
            label = str(item.get("label") or os.path.basename(norm_val) or norm_val).strip()
            dedup_key = ("file", os.path.normcase(norm_val))
        else:
            norm_val = value
            label = str(item.get("label") or norm_val).strip()
            dedup_key = ("url", norm_val)
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        result.append({"type": kind, "value": norm_val, "label": label})
    return result[:20]


def summarize_attachments(attachments: List[Dict[str, str]]) -> str:
    if not attachments:
        return ""
    parts: List[str] = []
    for item in attachments:
        prefix = "파일" if item["type"] == "file" else "URL"
        parts.append(f"{prefix}({item['label']})")
    return ", ".join(parts)


def compose_prompt_with_attachments(
    prompt: str,
    attachments: List[Dict[str, str]],
    mode: str,
) -> str:
    if not attachments or mode == "shell":
        return prompt
    lines = ["[첨부 자료]"]
    for item in attachments:
        if item["type"] == "file":
            lines.append(f"- 파일 경로: {item['value']}")
        else:
            lines.append(f"- 참고 URL: {item['value']}")
    lines.append("")
    lines.append("[요청 내용]")
    lines.append(prompt)
    return "\n".join(lines)


def build_permission_flags(agent_kind: str, permission_mode: str) -> List[str]:
    """비대화형 CLI 폴백 시 에이전트 종류(agy/gemini)와 3단계 권한 수준에 맞는 옵션을 반환합니다."""
    mode = normalize_permission_mode(permission_mode)
    if agent_kind == "agy":
        if mode == "auto_all":
            return ["--dangerously-skip-permissions"]
        if mode == "auto":
            return ["--mode", "auto"]
        return []

    if agent_kind == "gemini":
        if mode == "auto_all":
            return ["--yolo"]
        if mode == "auto":
            return ["--approval-mode", "auto_edit"]
        return []

    return []


class CommandRunner:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state: str = "idle"  # idle, running, waiting_input, done, stopped, error
        self._status_message: str = "대기 중입니다."
        self._current_proc: Optional[subprocess.Popen] = None
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        self._seq: int = 0
        self._logs: List[Dict[str, Any]] = []
        self._last_error_guide: Optional[Dict[str, Any]] = None
        self._subscribers: List[queue.Queue] = []

        # 3단계: 양방향 ACP 세션 및 사용자 승인·협의 대기 상태
        self._acp = AcpSessionManager()
        self._active_acp: bool = False
        self._pending_interaction: Optional[Dict[str, Any]] = None
        self._interaction_event = threading.Event()
        self._interaction_response: Optional[Dict[str, Any]] = None
        self._interaction_counter: int = 0

    def is_running(self) -> bool:
        with self._lock:
            return self._state in ("running", "waiting_input")

    def get_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "state": self._state,
                "status_message": self._status_message,
                "is_running": self._state in ("running", "waiting_input"),
                "logs": list(self._logs),
                "error_guide": self._last_error_guide,
                "pending_interaction": self._pending_interaction,
                "acp_session": self._acp.get_session_info(),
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
            if self._state not in ("running", "waiting_input"):
                self._state = "idle"
                self._status_message = "대화 기록을 비웠습니다. 대기 중입니다."
        self._broadcast({
            "type": "cleared",
            "state": self._state,
            "status_message": self._status_message,
        })

    def reset_session(self) -> Dict[str, Any]:
        if self.is_running():
            return {"ok": False, "error": "작업이 실행 중일 때는 새 대화를 시작할 수 없습니다."}
        self._acp.reset_session()
        self._emit_line("system", "[세션] 새 대화를 시작합니다. 다음 요청부터 새 대화 맥락이 적용됩니다.", channel="detail")
        self._set_status("idle", "새 대화를 시작할 준비가 되었습니다.")
        return {"ok": True, "message": "새 대화를 시작할 준비가 되었습니다."}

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

    def _emit_line(self, stream: str, text: str, channel: str = "detail") -> None:
        cleaned = clean_line_for_reader(text)
        if not cleaned:
            return
        ch = "chat" if channel == "chat" else "detail"
        entry = {
            "stream": stream,
            "channel": ch,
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
            "channel": ch,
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

    def _set_interaction(self, interaction: Optional[Dict[str, Any]]) -> None:
        with self._lock:
            self._pending_interaction = interaction
        self._broadcast({
            "type": "interaction",
            "interaction": interaction,
        })

    def broadcast_shutdown(
        self,
        message: str = "바딩이 로컬 서버가 안전하게 종료되었습니다. 이제 브라우저 탭(Ctrl+W)을 닫아 주세요.",
    ) -> None:
        self._broadcast({
            "type": "shutdown",
            "message": message,
        })

    def shutdown(self) -> None:
        """서버 종료 시 실행 중인 작업과 상주 ACP 프로세스를 모두 안전하게 정리합니다."""
        try:
            if self.is_running():
                self.stop()
        except Exception as exc:
            log_exception("종료 중 실행 중단 오류", exc)
        try:
            self._acp.shutdown()
        except Exception as exc:
            log_exception("ACP 세션 정리 오류", exc)

    def _request_user_interaction(
        self,
        kind: str,
        title: str,
        summary: str,
        detail: str,
        options: List[Dict[str, str]],
    ) -> Dict[str, Any]:
        """
        화면(UI)에 권한 승인/확인 요청을 표시하고 사용자가 응답할 때까지 대기합니다.
        반환값: {"cancelled": bool, "option_id": str, "label": str}
        """
        with self._lock:
            self._interaction_counter += 1
            request_id = f"req-{self._interaction_counter}"
            self._interaction_response = None
            self._interaction_event.clear()

        numbered_options: List[Dict[str, Any]] = []
        for idx, opt in enumerate(options, start=1):
            item = dict(opt)
            item["index"] = idx
            numbered_options.append(item)

        payload = {
            "request_id": request_id,
            "kind": kind,
            "title": title,
            "summary": summary,
            "detail": detail,
            "options": numbered_options,
        }
        self._set_interaction(payload)
        self._set_status("waiting_input", f"{title}: {summary}")

        while not self._interaction_event.is_set():
            if self._stop_event.is_set():
                break
            self._interaction_event.wait(timeout=0.2)

        with self._lock:
            resp = self._interaction_response
            self._interaction_response = None
        self._set_interaction(None)

        if self._stop_event.is_set() or not resp or resp.get("cancelled"):
            return {"cancelled": True, "option_id": "", "label": "취소"}
        return {
            "cancelled": False,
            "option_id": str(resp.get("option_id") or ""),
            "label": str(resp.get("label") or ""),
        }

    def respond_interaction(
        self,
        request_id: str,
        option_id: str = "",
        cancel: bool = False,
    ) -> Dict[str, Any]:
        with self._lock:
            pending = self._pending_interaction
            if not pending:
                return {"ok": False, "error": "현재 대기 중인 승인·확인 요청이 없습니다."}
            if request_id and pending.get("request_id") != request_id:
                return {"ok": False, "error": "이미 처리되었거나 일치하지 않는 요청입니다."}

            chosen_label = "취소"
            if not cancel:
                matched = None
                for opt in pending.get("options") or []:
                    if opt.get("option_id") == option_id:
                        matched = opt
                        break
                if matched is None:
                    return {"ok": False, "error": "올바른 선택지를 고르지 않았습니다."}
                chosen_label = str(matched.get("label") or option_id)

            self._interaction_response = {
                "cancelled": bool(cancel),
                "option_id": "" if cancel else option_id,
                "label": chosen_label,
            }
            self._interaction_event.set()

        self._set_status("running", f"선택({chosen_label})을 전달하고 작업을 계속 진행합니다.")
        return {"ok": True, "label": chosen_label}

    def start(
        self,
        mode: str,
        prompt: str,
        workdir: str,
        resume_session: bool = True,
        permission_mode: str = "auto",
        attachments: Optional[List[Dict[str, str]]] = None,
    ) -> Dict[str, Any]:
        norm_attachments = normalize_attachments(attachments)
        prompt_text = (prompt or "").strip()
        if not prompt_text:
            if norm_attachments:
                return {"ok": False, "error": "첨부한 자료로 어떤 작업을 할지 요청 내용을 입력해 주세요."}
            return {"ok": False, "error": "요청 내용이나 실행할 명령어를 입력해 주세요."}

        if mode not in ("gemini", "shell", "demo"):
            return {"ok": False, "error": "지원하지 않는 실행 방식입니다."}

        norm_perm = normalize_permission_mode(permission_mode)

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
            if self._state in ("running", "waiting_input"):
                return {"ok": False, "error": "이미 작업이 실행 중입니다. 완료되거나 중단한 뒤 다시 시도해 주세요."}
            self._state = "running"
            self._status_message = "작업을 시작합니다."
            self._last_error_guide = None
            self._pending_interaction = None
            self._stop_event.clear()

        self._broadcast({"type": "error_guide", "error_guide": None})
        self._broadcast({"type": "interaction", "interaction": None})
        self._broadcast({
            "type": "status",
            "state": "running",
            "status_message": "작업을 시작합니다.",
        })

        worker = threading.Thread(
            target=self._run_worker,
            args=(mode, prompt_text, norm_dir, bool(resume_session), norm_perm, norm_attachments),
            daemon=True,
        )
        with self._lock:
            self._worker_thread = worker
        worker.start()
        return {"ok": True, "workdir": norm_dir, "permission_mode": norm_perm}

    def stop(self) -> Dict[str, Any]:
        with self._lock:
            if self._state not in ("running", "waiting_input"):
                return {"ok": False, "message": "현재 실행 중인 작업이 없습니다."}
            self._stop_event.set()
            proc = self._current_proc
            active_acp = self._active_acp
            self._interaction_response = {"cancelled": True, "option_id": "", "label": "중단"}
            self._interaction_event.set()

        self._set_interaction(None)
        self._set_status("running", "실행을 중단하는 중입니다.")
        if active_acp:
            self._acp.cancel_active()
        if proc is not None:
            self._terminate_process_tree(proc)
        return {"ok": True, "message": "실행 중단을 요청했습니다."}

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
        permission_mode: str = "auto",
        attachments: Optional[List[Dict[str, str]]] = None,
    ) -> None:
        att_list = attachments or []
        att_summary = summarize_attachments(att_list)
        effective_prompt = compose_prompt_with_attachments(prompt, att_list, mode)

        mode_label = {
            "gemini": "제미나이 요청",
            "shell": "명령어 실행",
            "demo": "테스트 모드",
        }.get(mode, mode)
        if mode == "gemini":
            perm_label = PERMISSION_MODE_LABELS.get(
                normalize_permission_mode(permission_mode), "부분개방"
            )
            resume_tag = " · 이어가기" if resume_session else " · 새 대화"
            self._emit_line(
                "system",
                f"[{mode_label}{resume_tag} · 권한: {perm_label}] 작업 폴더: {workdir}",
                channel="detail",
            )
        else:
            self._emit_line("system", f"[{mode_label}] 작업 폴더: {workdir}", channel="detail")

        if att_summary:
            self._emit_line("system", f"첨부: {att_summary}", channel="detail")
            self._emit_line("user", f"[나] {prompt} (첨부: {att_summary})", channel="chat")
        else:
            self._emit_line("user", f"[나] {prompt}", channel="chat")

        try:
            if mode == "demo":
                self._run_demo(prompt, att_list)
            elif mode == "gemini":
                self._run_gemini(effective_prompt, workdir, resume_session, permission_mode)
            else:
                self._run_shell(prompt, workdir)
        except Exception as exc:
            log_exception("작업 실행 워커 예외", exc)
            self._emit_line("stderr", f"내부 실행 오류: {exc}", channel="chat")
            guide = analyze_error_output(str(exc), 1, mode)
            self._set_error_guide(guide)
            self._set_status("error", "실행 중 오류가 발생했습니다.")
        finally:
            with self._lock:
                self._current_proc = None
                self._active_acp = False
            self._set_interaction(None)

    def _run_demo(
        self,
        prompt: str,
        attachments: Optional[List[Dict[str, str]]] = None,
    ) -> None:
        """
        외부 API나 파워쉘 없이도 대화/상세 로그 분리, 첨부 전달, 실행 중단,
        윈도우 오류 완충 안내, 권한 승인·객관식 선택 응답까지 검증할 수 있는 내장 테스트 모드입니다.
        """
        self._set_status("running", "테스트 모드로 응답을 준비하고 있습니다.")
        att_list = attachments or []
        if att_list:
            self._emit_line(
                "system",
                f"[진행] 첨부 자료 {len(att_list)}개 확인: {summarize_attachments(att_list)}",
                channel="detail",
            )

        if "선택" in prompt or "질문" in prompt:
            self._emit_line("system", "[진행] 요청 구조를 분석하고 선택지를 구성하는 중입니다.", channel="detail")
            time.sleep(0.35)
            if self._stop_event.is_set():
                self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.", channel="detail")
                self._set_status("stopped", "실행이 중단되었습니다.")
                return
            self._emit_line("system", "[선택 요청] 구현 방식 선택 대기", channel="detail")
            choice = self._request_user_interaction(
                kind="question",
                title="선택 응답 요청 (테스트)",
                summary="어떤 방식으로 작업을 진행할까요? 번호 버튼이나 숫자 키로 선택해 주세요.",
                detail="1. 간단한 단일 파일로 빠르게 제작\n2. 기능별로 폴더를 나눠 확장형으로 제작\n3. 기존 파일에 기능만 추가",
                options=[
                    {"option_id": "single", "kind": "choice", "label": "간단한 단일 파일로 빠르게 제작", "raw_name": "단일 파일"},
                    {"option_id": "modular", "kind": "choice", "label": "기능별로 폴더를 나눠 확장형으로 제작", "raw_name": "확장형"},
                    {"option_id": "extend", "kind": "choice", "label": "기존 파일에 기능만 추가", "raw_name": "기존 파일 수정"},
                ],
            )
            if choice["cancelled"] or self._stop_event.is_set():
                self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.", channel="detail")
                self._set_status("stopped", "실행이 중단되었습니다.")
                return
            self._emit_line("choice", f"[선택 완료] {choice['label']}", channel="chat")
            self._emit_line(
                "assistant",
                f"선택하신 '{choice['label']}' 방향으로 작업을 완료했습니다. 추가로 보완할 점이 있으면 아래 입력창에 바로 답해 주세요.",
                channel="chat",
            )
            self._set_status("done", "선택 응답 테스트가 완료되었습니다.")
            return

        if "승인" in prompt:
            self._emit_line("system", "[진행] 파일 생성·쓰기: demo_sample.py", channel="detail")
            time.sleep(0.35)
            if self._stop_event.is_set():
                self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.", channel="detail")
                self._set_status("stopped", "실행이 중단되었습니다.")
                return
            self._emit_line("system", "[승인 요청] 파일 생성·쓰기: demo_sample.py", channel="detail")
            choice = self._request_user_interaction(
                kind="permission",
                title="권한 승인 요청 (테스트)",
                summary="파일 생성·쓰기: demo_sample.py",
                detail="대상 경로: demo_sample.py\n변경 내용 미리보기:\nprint('안녕하세요, 바딩이 권한 승인 테스트입니다!')",
                options=[
                    {"option_id": "allow", "kind": "allow_once", "label": "허용 (이번 한 번)", "raw_name": "Allow"},
                    {"option_id": "deny", "kind": "reject_once", "label": "거부 (이번 요청)", "raw_name": "Deny"},
                ],
            )
            if choice["cancelled"] or self._stop_event.is_set():
                self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.", channel="detail")
                self._set_status("stopped", "실행이 중단되었습니다.")
                return
            self._emit_line("choice", f"[승인 선택] {choice['label']}", channel="chat")
            if choice["option_id"] == "allow":
                self._emit_line("system", "[완료] 파일 생성·쓰기: demo_sample.py (안전 테스트)", channel="detail")
                self._emit_line(
                    "assistant",
                    "권한 승인을 확인했습니다. 실제 제미나이 요청에서는 이 시점에 파일이 생성되고 작업이 이어집니다.",
                    channel="chat",
                )
                self._set_status("done", "권한 승인 테스트가 완료되었습니다.")
            else:
                self._emit_line("system", "[거부됨] 파일 생성·쓰기: demo_sample.py", channel="detail")
                self._emit_line(
                    "assistant",
                    "요청을 거부하셨으므로 파일을 만들지 않고 안전하게 작업을 마쳤습니다.",
                    channel="chat",
                )
                self._set_status("done", "권한 거부 테스트가 완료되었습니다.")
            return

        if "정책" in prompt:
            raw_lines = [
                ("system", "detail", "\x1b[36m파워쉘 스크립트 실행 테스트를 시작합니다.\x1b[0m"),
                (
                    "stderr",
                    "chat",
                    "PSSecurityException: 이 시스템에서 스크립트를 실행할 수 없으므로 script.ps1 파일을 로드할 수 없습니다.",
                ),
            ]
            self._stream_demo_lines(raw_lines, exit_code=1, mode="shell")
            return

        if "인코딩" in prompt:
            raw_lines = [
                ("system", "detail", "한글 텍스트 파일 읽기 테스트를 진행합니다."),
                (
                    "stderr",
                    "chat",
                    "UnicodeDecodeError: 'cp949' codec can't decode byte 0xec in position 0: illegal multibyte sequence",
                ),
            ]
            self._stream_demo_lines(raw_lines, exit_code=1, mode="shell")
            return

        if "경로" in prompt:
            raw_lines = [
                ("system", "detail", "파일 실행 경로 테스트를 진행합니다."),
                (
                    "stderr",
                    "chat",
                    "Cannot find path 'C:\\Users\\test\\없는폴더\\app.py' because it does not exist.",
                ),
            ]
            self._stream_demo_lines(raw_lines, exit_code=1, mode="shell")
            return

        if "긴작업" in prompt:
            raw_lines = [
                ("system", "detail", f"[진행] 긴 작업 내부 단계 {i}/15 처리 중")
                for i in range(1, 16)
            ] + [("assistant", "chat", "긴 작업 테스트가 모두 완료되었습니다.")]
            self._stream_demo_lines(raw_lines, exit_code=0, mode="demo", delay=0.7)
            return

        att_note = (
            f" 첨부하신 자료({summarize_attachments(att_list)})도 함께 확인했습니다."
            if att_list
            else ""
        )
        raw_lines = [
            ("system", "detail", "[진행] 입력 내용 분석 및 테스트 응답 생성"),
            ("assistant", "chat", f"요청하신 '{prompt}' 내용을 확인했습니다.{att_note}"),
            ("assistant", "chat", "대화 영역에는 AI의 보고와 질문만 깔끔하게 표시되고, 내부 진행 과정은 아래 '작업 상세 로그'에 분리 기록됩니다."),
            ("assistant", "chat", "'승인', '선택', '정책', '인코딩', '경로', '긴작업' 키워드로 각 시나리오를 바로 시험해 볼 수 있습니다."),
        ]
        self._stream_demo_lines(raw_lines, exit_code=0, mode="demo", delay=0.35)

    def _stream_demo_lines(
        self,
        lines: List[tuple],
        exit_code: int,
        mode: str,
        delay: float = 0.4,
    ) -> None:
        collected: List[str] = []
        for item in lines:
            if len(item) == 3:
                stream, channel, raw_line = item
            else:
                stream, raw_line = item
                channel = "chat"
            if self._stop_event.is_set():
                self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.", channel="detail")
                self._set_status("stopped", "실행이 중단되었습니다.")
                return
            self._emit_line(stream, raw_line, channel=channel)
            collected.append(clean_line_for_reader(raw_line))
            steps = max(1, int(delay / 0.05))
            for _ in range(steps):
                if self._stop_event.is_set():
                    self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.", channel="detail")
                    self._set_status("stopped", "실행이 중단되었습니다.")
                    return
                time.sleep(0.05)

        if exit_code != 0:
            guide = analyze_error_output("\n".join(collected), exit_code, mode)
            self._set_error_guide(guide)
            self._set_status("error", "오류가 발생했습니다. 아래 오류 완충 안내를 확인해 주세요.")
        else:
            self._set_status("done", "작업이 완료되었습니다.")

    def _run_gemini(
        self,
        prompt: str,
        workdir: str,
        resume_session: bool,
        permission_mode: str = "auto",
    ) -> None:
        agent_kind, agent_path = detect_agent_cli()
        if not agent_kind or not agent_path:
            msg = "AI 에이전트 CLI(agy 또는 gemini)를 찾지 못했습니다."
            self._emit_line("stderr", msg)
            guide = analyze_error_output(msg, 127, "gemini")
            self._set_error_guide(guide)
            self._set_status("error", "AI 에이전트 CLI를 찾을 수 없습니다. 아래 안내를 확인해 주세요.")
            return

        # 안티그래비티 CLI(agy)는 3단계 양방향 ACP 스트리밍·권한 승인 모드로 우선 실행
        if agent_kind == "agy":
            fallback_reason = self._run_gemini_acp(
                agent_path=agent_path,
                prompt=prompt,
                workdir=workdir,
                resume_session=resume_session,
                permission_mode=permission_mode,
            )
            if fallback_reason is None:
                return
            self._emit_line(
                "system",
                f"[안내] 양방향 ACP 연결이 어려워 일반 모드로 자동 전환합니다: {fallback_reason}",
            )

        self._run_gemini_oneshot(
            agent_kind=agent_kind,
            agent_path=agent_path,
            prompt=prompt,
            workdir=workdir,
            resume_session=resume_session,
            permission_mode=permission_mode,
        )

    def _run_gemini_acp(
        self,
        agent_path: str,
        prompt: str,
        workdir: str,
        resume_session: bool,
        permission_mode: str,
    ) -> Optional[str]:
        """
        agy acp 양방향 프로토콜로 프롬프트를 실행합니다.
        반환값: None이면 ACP로 완료(또는 중단/오류 처리 완료), 문자열이면 비대화형 폴백 사유.
        """
        norm_perm = normalize_permission_mode(permission_mode)
        self._set_status("running", "안티그래비티(agy) 양방향 대화 채널을 준비하는 중입니다.")
        with self._lock:
            self._active_acp = True

        msg_buf_lock = threading.Lock()
        msg_buf: List[str] = []
        tool_states: Dict[str, str] = {}
        thought_announced = {"done": False}
        collected_errors: List[str] = []

        def _flush_msg_buf(force_partial: bool = False) -> None:
            with msg_buf_lock:
                joined = "".join(msg_buf)
                if not joined:
                    return
                if "\n" in joined:
                    parts = joined.split("\n")
                    to_emit = parts[:-1]
                    rem = parts[-1]
                    msg_buf.clear()
                    if force_partial and rem:
                        to_emit.append(rem)
                    elif rem:
                        msg_buf.append(rem)
                elif force_partial:
                    to_emit = [joined]
                    msg_buf.clear()
                else:
                    return
            for line in to_emit:
                self._emit_line("assistant", line, channel="chat")

        def _on_update(params: Dict[str, Any]) -> None:
            upd = params.get("update")
            if not isinstance(upd, dict):
                return
            kind = str(upd.get("sessionUpdate") or "")

            if kind == "agent_message_chunk":
                content = upd.get("content") or {}
                if isinstance(content, dict) and content.get("type") == "text":
                    chunk = str(content.get("text") or "")
                    if chunk:
                        with msg_buf_lock:
                            msg_buf.append(chunk)
                        if "\n" in chunk:
                            _flush_msg_buf(force_partial=False)
                return

            if kind == "agent_thought_chunk":
                if not thought_announced["done"]:
                    thought_announced["done"] = True
                    self._set_status("running", "에이전트가 요청을 분석하고 작업 계획을 세우는 중입니다.")
                return

            if kind in ("tool_call", "tool_call_update"):
                _flush_msg_buf(force_partial=True)
                call_id = str(upd.get("toolCallId") or "")
                status = str(upd.get("status") or "")
                tool_name = translate_tool_name(str(upd.get("name") or ""))
                target = _summarize_tool_target(upd, workdir)
                label = f"{tool_name}: {target}" if target else tool_name

                prev_status = tool_states.get(call_id) if call_id else None
                if call_id and prev_status == status:
                    return
                if call_id:
                    tool_states[call_id] = status

                if status == "in_progress":
                    self._emit_line("system", f"[진행] {label}")
                    self._set_status("running", f"작업 진행 중: {tool_name}")
                elif status == "completed":
                    self._emit_line("system", f"[완료] {label}")
                elif status == "failed":
                    self._emit_line("stderr", f"[실패] {label}")
                    raw_out = upd.get("rawOutput")
                    if isinstance(raw_out, str) and raw_out.strip():
                        first_line = raw_out.strip().splitlines()[0][:200]
                        self._emit_line("stderr", f"사유: {first_line}")
                        collected_errors.append(raw_out.strip())
                return

        def _on_permission(_req_id: Any, params: Dict[str, Any]) -> Dict[str, Any]:
            _flush_msg_buf(force_partial=True)
            tool_call = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
            options = _format_permission_options(params.get("options"))
            raw_tool_name = str(tool_call.get("name") or "")
            tool_name = translate_tool_name(raw_tool_name)
            target = _summarize_tool_target(tool_call, workdir)
            summary = f"{tool_name}: {target}" if target else tool_name

            has_permission_option = any(
                "allow" in opt["kind"].lower()
                or "reject" in opt["kind"].lower()
                or "allow" in opt["option_id"].lower()
                for opt in options
            )
            is_question_choice = (
                "ask_question" in raw_tool_name.lower()
                or (bool(options) and not has_permission_option)
            )

            # 전면개방 모드: 일반 권한 승인만 자동 허용 (객관식 질문 선택은 사용자에게 직접 묻기)
            if norm_perm == "auto_all" and not is_question_choice:
                allow_id = ""
                for opt in options:
                    if "allow" in opt["kind"].lower() or "allow" in opt["option_id"].lower():
                        allow_id = opt["option_id"]
                        break
                if allow_id:
                    self._emit_line("system", f"[자동 허용] {summary}", channel="detail")
                    return {"outcome": "selected", "optionId": allow_id}

            # 화면에 선택 응답(권한 승인 또는 객관식 보기) 요청을 띄우고 사용자 응답 대기
            detail = _build_tool_detail(tool_call, workdir)
            req_kind = "question" if is_question_choice else "permission"
            req_title = "선택 응답 요청" if is_question_choice else "권한 승인 요청"
            self._emit_line("system", f"[{req_title}] {summary}", channel="detail")
            choice = self._request_user_interaction(
                kind=req_kind,
                title=req_title,
                summary=summary,
                detail=detail,
                options=options,
            )
            if choice["cancelled"] or not choice["option_id"]:
                self._emit_line("system", f"[{req_title} 취소] 요청을 취소했습니다.", channel="detail")
                return {"outcome": "cancelled"}

            self._emit_line("system", f"[선택 완료] {choice['label']}", channel="detail")
            if is_question_choice:
                self._emit_line("choice", f"[선택 완료] {choice['label']}", channel="chat")
            return {"outcome": "selected", "optionId": choice["option_id"]}

        try:
            self._acp.run_prompt(
                agent_path=agent_path,
                workdir=workdir,
                prompt=prompt,
                resume_session=resume_session,
                permission_mode=norm_perm,
                on_update=_on_update,
                on_permission=_on_permission,
                stop_event=self._stop_event,
            )
            _flush_msg_buf(force_partial=True)

            if self._stop_event.is_set():
                self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.", channel="detail")
                self._set_status("stopped", "실행이 중단되었습니다.")
                return None

            self._emit_line("system", "[완료] 이번 요청 처리가 완료되었습니다.", channel="detail")
            self._set_status("done", "작업이 완료되었습니다.")
            return None

        except AcpError as exc:
            _flush_msg_buf(force_partial=True)
            err_msg = str(exc)
            if self._stop_event.is_set():
                self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.", channel="detail")
                self._set_status("stopped", "실행이 중단되었습니다.")
                return None

            # ACP 시작·초기화 자체가 안 되는 환경이면 비대화형 폴백 시도
            if "agy acp 실행 실패" in err_msg or "ACP 초기화 실패" in err_msg:
                return err_msg

            self._emit_line("stderr", f"에이전트 실행 오류: {err_msg}", channel="chat")
            combined = "\n".join(collected_errors + [err_msg])
            guide = analyze_error_output(combined, 1, "gemini")
            self._set_error_guide(guide)
            self._set_status(
                "error",
                f"오류가 감지되었습니다: {guide['title']}. 아래 오류 완충 안내를 확인해 주세요."
                if guide
                else "에이전트 실행 중 오류가 발생했습니다.",
            )
            return None

    def _run_gemini_oneshot(
        self,
        agent_kind: str,
        agent_path: str,
        prompt: str,
        workdir: str,
        resume_session: bool,
        permission_mode: str = "auto",
    ) -> None:
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["NO_COLOR"] = "1"
        env["FORCE_COLOR"] = "0"
        env["TERM"] = "dumb"
        env["CI"] = "1"

        agent_label = "안티그래비티 CLI(agy)" if agent_kind == "agy" else "제미나이 CLI(gemini)"
        self._set_status("running", f"{agent_label}에 요청을 전달하고 응답을 기다리는 중입니다.")

        perm_flags = build_permission_flags(agent_kind, permission_mode)

        if platform.system() == "Windows":
            ps_exe = shutil.which("pwsh") or shutil.which("powershell") or "powershell.exe"
            env["BADINGI_PROMPT"] = prompt
            escaped_exe = agent_path.replace("'", "''")
            perm_str = (" " + " ".join(perm_flags)) if perm_flags else ""
            if agent_kind == "agy":
                if resume_session:
                    ps_cmd = f"& '{escaped_exe}'{perm_str} -c -p $env:BADINGI_PROMPT"
                else:
                    ps_cmd = f"& '{escaped_exe}'{perm_str} -p $env:BADINGI_PROMPT"
            else:
                if resume_session:
                    ps_cmd = f"& '{escaped_exe}'{perm_str} --resume latest -p $env:BADINGI_PROMPT"
                else:
                    ps_cmd = f"& '{escaped_exe}'{perm_str} -p $env:BADINGI_PROMPT"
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
            cmd.extend(perm_flags)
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
                            out_ch = "chat" if (stream_name == "stdout" or mode == "shell") else "detail"
                            out_stream = "assistant" if (stream_name == "stdout" and mode == "gemini") else stream_name
                            self._emit_line(out_stream, cleaned, channel=out_ch)
                if buffer:
                    decoded = decode_bytes_safe(bytes(buffer))
                    cleaned = clean_line_for_reader(decoded)
                    if cleaned:
                        with collect_lock:
                            collected_lines.append(cleaned)
                        out_ch = "chat" if (stream_name == "stdout" or mode == "shell") else "detail"
                        out_stream = "assistant" if (stream_name == "stdout" and mode == "gemini") else stream_name
                        self._emit_line(out_stream, cleaned, channel=out_ch)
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
