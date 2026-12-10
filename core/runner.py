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
from .auto_verify import (
    DEFAULT_AUTO_VERIFY_RETRIES,
    VERDICT_FIXED,
    VERDICT_PASSED,
    VERDICT_RETRY,
    attach_past_logs_to_prompt,
    build_verify_prompt,
    collect_recent_error_logs,
    diff_workdir_snapshots,
    extract_edited_file_path,
    is_non_recoverable_tool_error,
    is_recoverable_error_guide,
    normalize_auto_verify_retries,
    parse_verify_verdict,
    partition_tool_errors,
    prompt_mentions_error_fix,
    snapshot_workdir_files,
)
from .browser import (
    SEPARATE_BROWSER_PROMPT_RULE,
    apply_separate_browser_env,
)
from .error_buffer import (
    analyze_error_output,
    build_powershell_utf8_script,
    detect_agent_cli,
    normalize_workdir,
)
from .logger import log_exception
from .permission_policy import (
    evaluate_partial_auto_permission,
    pick_allow_option_id,
)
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
            # Windows agy CLI는 auto(OS 샌드박스) 미지원이므로 accept-edits로 맞춤
            if platform.system() == "Windows":
                return ["--mode", "accept-edits"]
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
        self._workdir_error_history: Dict[str, List[str]] = {}

    def _record_workdir_error(self, workdir: str, message: str) -> None:
        cleaned = clean_line_for_reader(message)
        if not cleaned or not workdir:
            return
        key = os.path.normcase(os.path.realpath(workdir))
        stamped = f"[{time.strftime('%H:%M:%S')}] {cleaned[:350]}"
        with self._lock:
            history = self._workdir_error_history.setdefault(key, [])
            if history and history[-1].endswith(cleaned[:350]):
                return
            history.append(stamped)
            if len(history) > 10:
                self._workdir_error_history[key] = history[-10:]

    def _get_workdir_error_history(self, workdir: str) -> List[str]:
        if not workdir:
            return []
        key = os.path.normcase(os.path.realpath(workdir))
        with self._lock:
            return list(self._workdir_error_history.get(key) or [])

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

    def broadcast_settings(self, settings: Dict[str, Any]) -> None:
        self._broadcast({
            "type": "settings_updated",
            "settings": settings,
        })

    def broadcast_event(self, event: Dict[str, Any]) -> None:
        """외부 코어 모듈(예: SetupManager)의 실시간 이벤트를 SSE 구독자에게 전달합니다."""
        if isinstance(event, dict):
            self._broadcast(dict(event))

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
        auto_verify: bool = True,
        auto_verify_max_retries: int = DEFAULT_AUTO_VERIFY_RETRIES,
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
        norm_auto_verify = bool(auto_verify)
        norm_max_retries = normalize_auto_verify_retries(auto_verify_max_retries)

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
            args=(
                mode,
                prompt_text,
                norm_dir,
                bool(resume_session),
                norm_perm,
                norm_attachments,
                norm_auto_verify,
                norm_max_retries,
            ),
            daemon=True,
        )
        with self._lock:
            self._worker_thread = worker
        worker.start()
        return {
            "ok": True,
            "workdir": norm_dir,
            "permission_mode": norm_perm,
            "auto_verify_enabled": norm_auto_verify,
            "auto_verify_max_retries": norm_max_retries,
        }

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
        auto_verify: bool = True,
        auto_verify_max_retries: int = DEFAULT_AUTO_VERIFY_RETRIES,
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
            verify_tag = (
                f" · 자동점검 켜짐(최대 {auto_verify_max_retries}회)"
                if auto_verify
                else " · 자동점검 꺼짐"
            )
            self._emit_line(
                "system",
                f"[{mode_label}{resume_tag} · 권한: {perm_label}{verify_tag}] 작업 폴더: {workdir}",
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
                self._run_gemini(
                    effective_prompt,
                    workdir,
                    resume_session,
                    permission_mode,
                    auto_verify=auto_verify,
                    auto_verify_max_retries=auto_verify_max_retries,
                )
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
                title="사용자 판단 요청 (테스트)",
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
                title="사용자 판단 요청 (테스트)",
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

        if "자동점검" in prompt or "검증" in prompt:
            raw_lines = [
                ("system", "detail", "[진행] 파일 수정: app_sample.py"),
                ("system", "detail", "[완료] 파일 수정: app_sample.py"),
                ("assistant", "chat", "요청하신 기능 코드를 app_sample.py에 작성했습니다."),
                ("system", "chat", "[자동 점검 시작] 변경된 파일 1개의 충돌·로직 오류 테스트 점검을 진행합니다. (1/2회)"),
                ("system", "detail", "[자동 점검] 과거 오류 로그(error.log) 확인 및 문법·로직 테스트 실행"),
                ("stderr", "detail", "[실패] 명령어 실행: python -m unittest (TypeError 감지)"),
                ("assistant", "chat", "자동 테스트에서 인자 개수 불일치 오류를 발견하여 과거 로그와 함께 원인을 확인한 뒤 수정했습니다."),
                ("system", "detail", "[완료] 명령어 실행: 재테스트 전체 통과"),
                ("system", "chat", "[자동 점검 완료] 발견된 오류를 자동 수정하고 재테스트까지 통과했습니다."),
            ]
            self._stream_demo_lines(raw_lines, exit_code=0, mode="demo", delay=0.45)
            return

        if "긴작업" in prompt:
            total_steps = 15
            delay = 0.7
            for i in range(1, total_steps + 1):
                if self._stop_event.is_set():
                    self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.", channel="detail")
                    self._set_status("stopped", "실행이 중단되었습니다.")
                    return
                pct = int(round((i / total_steps) * 100))
                rem_sec = max(1, int(round((total_steps - i) * delay)))
                eta_text = f"약 {rem_sec}초 남음" if i < total_steps else "곧 완료"
                self._set_status(
                    "running",
                    f"긴 작업 테스트: 전체 {total_steps}단계 중 {i}단계 진행 중 ({pct}% · {eta_text})",
                )
                self._emit_line("system", f"[진행] 긴 작업 내부 단계 {i}/{total_steps} 처리 중 ({pct}%)", channel="detail")
                steps = max(1, int(delay / 0.05))
                for _ in range(steps):
                    if self._stop_event.is_set():
                        self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.", channel="detail")
                        self._set_status("stopped", "실행이 중단되었습니다.")
                        return
                    time.sleep(0.05)
            self._emit_line("assistant", "긴 작업 테스트가 모두 완료되었습니다.", channel="chat")
            self._set_status("done", "작업이 완료되었습니다.")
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
            ("assistant", "chat", "'자동점검', '승인', '선택', '정책', '인코딩', '경로', '긴작업' 키워드로 각 시나리오를 바로 시험해 볼 수 있습니다."),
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
        auto_verify: bool = True,
        auto_verify_max_retries: int = DEFAULT_AUTO_VERIFY_RETRIES,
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
                auto_verify=auto_verify,
                auto_verify_max_retries=auto_verify_max_retries,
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
            auto_verify=auto_verify,
            auto_verify_max_retries=auto_verify_max_retries,
        )

    def _execute_acp_turn(
        self,
        agent_path: str,
        prompt: str,
        workdir: str,
        resume_session: bool,
        permission_mode: str,
        status_prefix: str = "",
    ) -> Dict[str, Any]:
        """
        agy acp 단일 턴을 실행하고 수정 파일, 도구 실패, AI 응답 원문을 함께 반환합니다.
        """
        norm_perm = normalize_permission_mode(permission_mode)
        msg_buf_lock = threading.Lock()
        msg_buf: List[str] = []
        assistant_lines: List[str] = []
        tool_states: Dict[str, str] = {}
        tool_labels: Dict[str, str] = {}
        pending_edit_paths: Dict[str, str] = {}
        edited_files: List[str] = []
        edited_seen: set[str] = set()
        thought_announced = {"done": False}
        permission_denied = {"value": False}
        tool_step_counter = {"count": 0}
        collected_errors: List[str] = []

        def _record_edited_file(path: Optional[str]) -> None:
            if not path:
                return
            norm_key = os.path.normcase(path)
            if norm_key not in edited_seen:
                edited_seen.add(norm_key)
                edited_files.append(path)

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
                cleaned = clean_line_for_reader(line)
                if cleaned:
                    assistant_lines.append(cleaned)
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
                    msg = (
                        f"{status_prefix} 원인과 수정 계획을 분석하는 중입니다."
                        if status_prefix
                        else "에이전트가 요청을 분석하고 작업 계획을 세우는 중입니다."
                    )
                    self._set_status("running", msg)
                return

            if kind in ("tool_call", "tool_call_update"):
                _flush_msg_buf(force_partial=True)
                call_id = str(upd.get("toolCallId") or "")
                status = str(upd.get("status") or "")
                raw_name = str(upd.get("name") or "")
                tool_name = translate_tool_name(raw_name)
                target = _summarize_tool_target(upd, workdir)
                computed_label = f"{tool_name}: {target}" if target else tool_name
                if call_id:
                    if raw_name or target:
                        tool_labels[call_id] = computed_label
                    label = tool_labels.get(call_id, computed_label)
                else:
                    label = computed_label

                edited_path = extract_edited_file_path(upd, workdir)
                if edited_path and call_id:
                    pending_edit_paths[call_id] = edited_path

                prev_status = tool_states.get(call_id) if call_id else None
                if call_id and prev_status == status:
                    return
                if call_id:
                    tool_states[call_id] = status

                if status == "in_progress":
                    tool_step_counter["count"] += 1
                    step_no = tool_step_counter["count"]
                    self._emit_line("system", f"[진행] {label}")
                    step_msg = (
                        f"{status_prefix} {tool_name} ({step_no}번째 단계)"
                        if status_prefix
                        else f"작업 진행 중: {tool_name} ({step_no}번째 단계)"
                    )
                    self._set_status("running", step_msg)
                elif status == "completed":
                    completed_path = edited_path or (
                        pending_edit_paths.pop(call_id, None) if call_id else None
                    )
                    _record_edited_file(completed_path)
                    self._emit_line("system", f"[완료] {label}")
                elif status == "failed":
                    if call_id:
                        pending_edit_paths.pop(call_id, None)
                    self._emit_line("stderr", f"[실패] {label}")
                    raw_out = upd.get("rawOutput")
                    if isinstance(raw_out, str) and raw_out.strip():
                        first_line = raw_out.strip().splitlines()[0][:200]
                        self._emit_line("stderr", f"사유: {first_line}")
                        err_summary = f"{label} -> {raw_out.strip()}"
                        collected_errors.append(err_summary)
                        if is_non_recoverable_tool_error(err_summary):
                            permission_denied["value"] = True
                        else:
                            self._record_workdir_error(workdir, f"{label}: {first_line}")
                    else:
                        err_summary = f"{label} 실패"
                        collected_errors.append(err_summary)
                        self._record_workdir_error(workdir, err_summary)
                elif status == "cancelled":
                    if call_id:
                        pending_edit_paths.pop(call_id, None)
                return

        def _on_permission(_req_id: Any, params: Dict[str, Any]) -> Dict[str, Any]:
            _flush_msg_buf(force_partial=True)
            tool_call = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
            options = _format_permission_options(params.get("options"))
            call_id = str(tool_call.get("toolCallId") or "")
            raw_tool_name = str(tool_call.get("name") or "")
            tool_name = translate_tool_name(raw_tool_name)
            target = _summarize_tool_target(tool_call, workdir)
            summary = f"{tool_name}: {target}" if target else tool_name

            edited_path = extract_edited_file_path(tool_call, workdir)
            if edited_path and call_id:
                pending_edit_paths[call_id] = edited_path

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
                allow_id = pick_allow_option_id(options, prefer_once=False)
                if allow_id:
                    self._emit_line("system", f"[자동 허용] {summary}", channel="detail")
                    return {"outcome": "selected", "optionId": allow_id}

            # 부분개방 모드: 작업 폴더 내 읽기/수정 및 안전한 조회·테스트 명령만 1회 자동 허용
            if norm_perm == "auto" and not is_question_choice:
                auto_ok, auto_reason = evaluate_partial_auto_permission(
                    tool_call=tool_call,
                    workdir=workdir,
                    is_question_choice=is_question_choice,
                )
                if auto_ok:
                    allow_id = pick_allow_option_id(options, prefer_once=True)
                    if allow_id:
                        self._emit_line(
                            "system",
                            f"[부분개방 자동 허용] {summary} ({auto_reason})",
                            channel="detail",
                        )
                        return {"outcome": "selected", "optionId": allow_id}

            # 화면에 선택 응답(권한 승인 또는 객관식 보기) 요청을 띄우고 사용자 응답 대기
            detail = _build_tool_detail(tool_call, workdir)
            req_kind = "question" if is_question_choice else "permission"
            req_title = "사용자 판단 요청"
            self._emit_line("system", f"[{req_title}] {summary}", channel="detail")
            choice = self._request_user_interaction(
                kind=req_kind,
                title=req_title,
                summary=summary,
                detail=detail,
                options=options,
            )
            if choice["cancelled"] or not choice["option_id"]:
                if call_id:
                    pending_edit_paths.pop(call_id, None)
                if not is_question_choice:
                    permission_denied["value"] = True
                self._emit_line("system", f"[{req_title} 취소] 요청을 취소했습니다.", channel="detail")
                return {"outcome": "cancelled"}

            chosen_kind = ""
            for opt in options:
                if opt["option_id"] == choice["option_id"]:
                    chosen_kind = opt["kind"].lower()
                    break
            if not is_question_choice and (
                "reject" in chosen_kind
                or "deny" in choice["option_id"].lower()
                or "reject" in choice["option_id"].lower()
            ):
                permission_denied["value"] = True
                if call_id:
                    pending_edit_paths.pop(call_id, None)

            self._emit_line("system", f"[선택 완료] {choice['label']}", channel="detail")
            if is_question_choice:
                self._emit_line("choice", f"[선택 완료] {choice['label']}", channel="chat")
            return {"outcome": "selected", "optionId": choice["option_id"]}

        try:
            acp_res = self._acp.run_prompt(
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
            return {
                "ok": True,
                "stopped": self._stop_event.is_set(),
                "stop_reason": str((acp_res or {}).get("stop_reason") or "end_turn"),
                "permission_denied": permission_denied["value"],
                "fallback_reason": None,
                "edited_files": edited_files,
                "tool_errors": collected_errors,
                "assistant_text": "\n".join(assistant_lines),
                "error_msg": "",
            }
        except AcpError as exc:
            _flush_msg_buf(force_partial=True)
            err_msg = str(exc)
            if self._stop_event.is_set():
                return {
                    "ok": False,
                    "stopped": True,
                    "stop_reason": "cancelled",
                    "permission_denied": permission_denied["value"],
                    "fallback_reason": None,
                    "edited_files": edited_files,
                    "tool_errors": collected_errors,
                    "assistant_text": "\n".join(assistant_lines),
                    "error_msg": err_msg,
                }
            if "agy acp 실행 실패" in err_msg or "ACP 초기화 실패" in err_msg:
                return {
                    "ok": False,
                    "stopped": False,
                    "stop_reason": "error",
                    "permission_denied": permission_denied["value"],
                    "fallback_reason": err_msg,
                    "edited_files": edited_files,
                    "tool_errors": collected_errors,
                    "assistant_text": "\n".join(assistant_lines),
                    "error_msg": err_msg,
                }
            if not is_non_recoverable_tool_error(err_msg):
                self._record_workdir_error(workdir, f"ACP 실행 오류: {err_msg}")
            return {
                "ok": False,
                "stopped": False,
                "stop_reason": "error",
                "permission_denied": permission_denied["value"] or is_non_recoverable_tool_error(err_msg),
                "fallback_reason": None,
                "edited_files": edited_files,
                "tool_errors": collected_errors,
                "assistant_text": "\n".join(assistant_lines),
                "error_msg": err_msg,
            }

    def _run_gemini_acp(
        self,
        agent_path: str,
        prompt: str,
        workdir: str,
        resume_session: bool,
        permission_mode: str,
        auto_verify: bool = True,
        auto_verify_max_retries: int = DEFAULT_AUTO_VERIFY_RETRIES,
    ) -> Optional[str]:
        """
        agy acp 양방향 프로토콜로 프롬프트를 실행하고,
        자동 점검이 켜져 있으면 과거 로그 참조·충돌/로직 테스트·자동 수정 루프를 수행합니다.
        반환값: None이면 ACP로 완료(또는 중단/오류 처리 완료), 문자열이면 비대화형 폴백 사유.
        """
        norm_perm = normalize_permission_mode(permission_mode)
        max_retries = normalize_auto_verify_retries(auto_verify_max_retries)
        self._set_status("running", "안티그래비티(agy) 양방향 대화 채널을 준비하는 중입니다.")
        with self._lock:
            self._active_acp = True

        initial_prompt = prompt
        if auto_verify and prompt_mentions_error_fix(prompt):
            past_logs = collect_recent_error_logs(
                workdir=workdir,
                workdir_error_history=self._get_workdir_error_history(workdir),
            )
            if past_logs:
                self._emit_line(
                    "system",
                    "[자동 점검] 오류 대응을 위해 작업 폴더의 과거 오류 로그를 함께 전달합니다.",
                    channel="detail",
                )
                initial_prompt = attach_past_logs_to_prompt(prompt, past_logs)

        acp_info = self._acp.get_session_info()
        is_new_acp_session = (
            (not resume_session)
            or (not acp_info.get("has_session"))
            or (
                os.path.normcase(os.path.abspath(str(acp_info.get("workdir") or "")))
                != os.path.normcase(os.path.abspath(workdir))
            )
        )
        if is_new_acp_session and SEPARATE_BROWSER_PROMPT_RULE not in initial_prompt:
            initial_prompt = f"{SEPARATE_BROWSER_PROMPT_RULE}\n\n{initial_prompt}"

        first_res = self._execute_acp_turn(
            agent_path=agent_path,
            prompt=initial_prompt,
            workdir=workdir,
            resume_session=resume_session,
            permission_mode=norm_perm,
        )

        if first_res["fallback_reason"] is not None:
            return first_res["fallback_reason"]

        if first_res["stopped"] or self._stop_event.is_set():
            self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.", channel="detail")
            self._set_status("stopped", "실행이 중단되었습니다.")
            return None

        all_edited: List[str] = list(first_res["edited_files"])
        all_edited_seen: set[str] = {os.path.normcase(p) for p in all_edited}
        recoverable_errors, non_recoverable_errors = partition_tool_errors(first_res["tool_errors"])
        latest_errors: List[str] = list(recoverable_errors)
        was_permission_denied = bool(first_res.get("permission_denied")) or bool(non_recoverable_errors)
        was_cancelled = str(first_res.get("stop_reason") or "").lower() == "cancelled"

        if not first_res["ok"]:
            err_msg = first_res["error_msg"]
            combined = "\n".join(latest_errors + non_recoverable_errors + [err_msg])
            guide = analyze_error_output(combined, 1, "gemini")
            if (
                not auto_verify
                or not is_recoverable_error_guide(guide)
                or is_non_recoverable_tool_error(err_msg)
            ):
                self._emit_line("stderr", f"에이전트 실행 오류: {err_msg}", channel="chat")
                self._set_error_guide(guide)
                self._set_status(
                    "error",
                    f"오류가 감지되었습니다: {guide['title']}. 아래 오류 완충 안내를 확인해 주세요."
                    if guide
                    else "에이전트 실행 중 오류가 발생했습니다.",
                )
                return None
            latest_errors.append(err_msg)
            self._emit_line(
                "system",
                f"[자동 대응] 실행 오류를 감지해 과거 로그를 참고한 자동 수정 절차를 시작합니다: {err_msg}",
                channel="detail",
            )

        if first_res["ok"] and not all_edited and not latest_errors and (was_permission_denied or was_cancelled):
            has_reply = bool(first_res["assistant_text"].strip())
            if not has_reply:
                if was_permission_denied:
                    self._emit_line(
                        "assistant",
                        "권한 확인이 거부되거나 보안 경계 제한으로 요청한 작업을 수행하지 못했습니다. 작업 폴더 경로를 변경하거나 권한 요청 시 허용을 선택한 뒤 다시 시도해 주세요.",
                        channel="chat",
                    )
                else:
                    self._emit_line(
                        "assistant",
                        "요청이 취소되어 작업을 마무리했습니다.",
                        channel="chat",
                    )
            if auto_verify:
                self._emit_line(
                    "system",
                    "[자동 점검] 권한 거부 또는 취소로 자동 수정 대상이 아니므로 자동 점검을 건너뜁니다.",
                    channel="detail",
                )
            self._emit_line("system", "[완료] 이번 요청 처리가 마무리되었습니다.", channel="detail")
            if was_permission_denied and not has_reply:
                self._set_status("done", "권한 거부로 파일 작업을 진행하지 않고 마무리했습니다.")
            else:
                self._set_status("done", "작업이 완료되었습니다.")
            return None

        if not auto_verify:
            self._emit_line("system", "[완료] 이번 요청 처리가 완료되었습니다.", channel="detail")
            self._set_status("done", "작업이 완료되었습니다.")
            return None

        needs_verify = bool(all_edited) or bool(latest_errors) or (not first_res["ok"])
        if not needs_verify:
            self._emit_line(
                "system",
                "[자동 점검] 파일 수정이나 실행 오류가 없어 자동 테스트 점검을 건너뜁니다.",
                channel="detail",
            )
            self._emit_line("system", "[완료] 이번 요청 처리가 완료되었습니다.", channel="detail")
            self._set_status("done", "작업이 완료되었습니다.")
            return None

        # 코딩 완료 후 충돌·로직 오류 자동 테스트 점검 및 자동 수정 루프
        for attempt in range(1, max_retries + 1):
            if self._stop_event.is_set():
                self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.", channel="detail")
                self._set_status("stopped", "실행이 중단되었습니다.")
                return None

            past_logs = collect_recent_error_logs(
                workdir=workdir,
                session_errors=latest_errors,
                workdir_error_history=self._get_workdir_error_history(workdir),
            )
            recovery_only = (not all_edited) and (bool(latest_errors) or not first_res["ok"])
            verify_prompt = build_verify_prompt(
                edited_files=all_edited,
                past_logs=past_logs,
                attempt=attempt,
                max_attempts=max_retries,
                recovery_only=recovery_only,
            )

            if attempt == 1:
                if all_edited:
                    self._emit_line(
                        "system",
                        f"[자동 점검 시작] 변경된 파일 {len(all_edited)}개의 충돌·로직 오류 테스트 점검을 진행합니다. ({attempt}/{max_retries}회)",
                        channel="chat",
                    )
                    self._emit_line(
                        "system",
                        f"[자동 점검] 대상 파일: {', '.join(all_edited[:10])}",
                        channel="detail",
                    )
                else:
                    self._emit_line(
                        "system",
                        f"[자동 오류 대응 시작] 과거 로그와 직전 오류를 바탕으로 자동 수정을 진행합니다. ({attempt}/{max_retries}회)",
                        channel="chat",
                    )
            else:
                self._emit_line(
                    "system",
                    f"[자동 수정 재시도] 남은 오류를 해결하기 위해 재수정 및 재테스트를 진행합니다. ({attempt}/{max_retries}회)",
                    channel="chat",
                )

            if past_logs:
                self._emit_line(
                    "system",
                    "[자동 점검] 과거 오류 로그 및 직전 오류 내역을 에이전트에 함께 전달했습니다.",
                    channel="detail",
                )

            verify_pct = int(round((attempt / max_retries) * 100))
            status_prefix = f"자동 점검·수정 중 ({attempt}/{max_retries}회 · {verify_pct}%):"
            self._set_status(
                "running",
                f"전체 {max_retries}회 중 {attempt}회차 자동 테스트 점검 진행 중 ({verify_pct}%)",
            )

            verify_res = self._execute_acp_turn(
                agent_path=agent_path,
                prompt=verify_prompt,
                workdir=workdir,
                resume_session=True,
                permission_mode=norm_perm,
                status_prefix=status_prefix,
            )

            if verify_res["stopped"] or self._stop_event.is_set():
                self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.", channel="detail")
                self._set_status("stopped", "실행이 중단되었습니다.")
                return None

            for p in verify_res["edited_files"]:
                k = os.path.normcase(p)
                if k not in all_edited_seen:
                    all_edited_seen.add(k)
                    all_edited.append(p)

            v_recoverable, v_non_recoverable = partition_tool_errors(verify_res["tool_errors"])

            if not verify_res["ok"]:
                err_msg = verify_res["error_msg"]
                combined = "\n".join(v_recoverable + v_non_recoverable + [err_msg])
                guide = analyze_error_output(combined, 1, "gemini")
                if not is_recoverable_error_guide(guide) or is_non_recoverable_tool_error(err_msg):
                    self._emit_line("stderr", f"자동 점검 중 실행 오류: {err_msg}", channel="chat")
                    self._set_error_guide(guide)
                    self._set_status(
                        "error",
                        f"자동 점검 중 오류가 발생했습니다: {guide['title']}. 아래 안내를 확인해 주세요."
                        if guide
                        else "자동 점검 중 오류가 발생했습니다.",
                    )
                    return None
                latest_errors = list(v_recoverable) + [err_msg]
                continue

            verdict = parse_verify_verdict(
                verify_res["assistant_text"],
                had_tool_errors=bool(v_recoverable),
                exit_code=0,
            )

            if verdict == VERDICT_PASSED:
                self._emit_line(
                    "system",
                    "[자동 점검 완료] 코드 충돌 및 로직 오류가 발견되지 않았습니다.",
                    channel="chat",
                )
                self._set_status("done", "작업과 자동 테스트 점검이 모두 완료되었습니다.")
                return None

            if verdict == VERDICT_FIXED:
                self._emit_line(
                    "system",
                    "[자동 점검 완료] 발견된 오류를 자동 수정하고 재테스트까지 통과했습니다.",
                    channel="chat",
                )
                self._set_status("done", "오류를 자동 수정하고 테스트 점검까지 통과했습니다.")
                return None

            latest_errors = list(v_recoverable)
            if not latest_errors:
                latest_errors.append("직전 자동 점검에서 해결되지 않은 오류가 보고되었습니다.")

        # 최대 반복 횟수 도달
        self._emit_line(
            "stderr",
            f"[자동 점검 미완료] 최대 {max_retries}회 자동 수정을 시도했으나 일부 오류가 남아 있습니다. 위 보고 내용을 확인해 주세요.",
            channel="chat",
        )
        self._set_status(
            "error",
            f"자동 수정 최대 횟수({max_retries}회)에 도달했습니다. 남은 오류 내용을 확인해 주세요.",
        )
        return None

    def _run_oneshot_turn(
        self,
        agent_kind: str,
        agent_path: str,
        prompt: str,
        workdir: str,
        resume_session: bool,
        permission_mode: str,
    ) -> Dict[str, Any]:
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["NO_COLOR"] = "1"
        env["FORCE_COLOR"] = "0"
        env["TERM"] = "dumb"
        env["CI"] = "1"
        apply_separate_browser_env(env)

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
            return self._execute_subprocess(
                cmd=[ps_exe, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "-"],
                workdir=workdir,
                env=env,
                mode="gemini",
                stdin_text=script,
                finalize_status=False,
            )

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
        return self._execute_subprocess(
            cmd=cmd,
            workdir=workdir,
            env=env,
            mode="gemini",
            stdin_text=None,
            finalize_status=False,
        )

    def _run_gemini_oneshot(
        self,
        agent_kind: str,
        agent_path: str,
        prompt: str,
        workdir: str,
        resume_session: bool,
        permission_mode: str = "auto",
        auto_verify: bool = True,
        auto_verify_max_retries: int = DEFAULT_AUTO_VERIFY_RETRIES,
    ) -> None:
        max_retries = normalize_auto_verify_retries(auto_verify_max_retries)
        agent_label = "안티그래비티 CLI(agy)" if agent_kind == "agy" else "제미나이 CLI(gemini)"
        self._set_status("running", f"{agent_label}에 요청을 전달하고 응답을 기다리는 중입니다.")

        initial_prompt = prompt
        if auto_verify and prompt_mentions_error_fix(prompt):
            past_logs = collect_recent_error_logs(
                workdir=workdir,
                workdir_error_history=self._get_workdir_error_history(workdir),
            )
            if past_logs:
                self._emit_line(
                    "system",
                    "[자동 점검] 오류 대응을 위해 작업 폴더의 과거 오류 로그를 함께 전달합니다.",
                    channel="detail",
                )
                initial_prompt = attach_past_logs_to_prompt(prompt, past_logs)

        if (not resume_session) and SEPARATE_BROWSER_PROMPT_RULE not in initial_prompt:
            initial_prompt = f"{SEPARATE_BROWSER_PROMPT_RULE}\n\n{initial_prompt}"

        before_snap = snapshot_workdir_files(workdir) if auto_verify else {}
        first_res = self._run_oneshot_turn(
            agent_kind=agent_kind,
            agent_path=agent_path,
            prompt=initial_prompt,
            workdir=workdir,
            resume_session=resume_session,
            permission_mode=permission_mode,
        )

        if first_res["stopped"] or self._stop_event.is_set():
            self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.")
            self._set_status("stopped", "실행이 중단되었습니다.")
            return

        exit_code = first_res["exit_code"]
        combined_text = first_res["combined_text"]
        guide = analyze_error_output(combined_text, exit_code, "gemini")

        if exit_code != 0:
            self._record_workdir_error(workdir, f"CLI 오류(코드 {exit_code}): {combined_text[-300:]}")

        if not auto_verify:
            if guide is not None:
                self._set_error_guide(guide)
                self._set_status(
                    "error",
                    f"오류가 감지되었습니다: {guide['title']}. 아래 오류 완충 안내를 확인해 주세요.",
                )
            else:
                self._emit_line("system", "작업이 정상적으로 완료되었습니다.")
                self._set_status("done", "작업이 완료되었습니다.")
            return

        if guide is not None and not is_recoverable_error_guide(guide):
            self._set_error_guide(guide)
            self._set_status(
                "error",
                f"오류가 감지되었습니다: {guide['title']}. 아래 오류 완충 안내를 확인해 주세요.",
            )
            return

        after_snap = snapshot_workdir_files(workdir)
        all_edited = diff_workdir_snapshots(before_snap, after_snap)
        latest_errors: List[str] = []
        if exit_code != 0:
            latest_errors.append(f"종료 코드 {exit_code}: {combined_text[-400:]}")

        if not all_edited and exit_code == 0:
            self._emit_line(
                "system",
                "[자동 점검] 파일 수정이나 실행 오류가 없어 자동 테스트 점검을 건너뜁니다.",
                channel="detail",
            )
            self._emit_line("system", "작업이 정상적으로 완료되었습니다.")
            self._set_status("done", "작업이 완료되었습니다.")
            return

        prev_snap = after_snap
        for attempt in range(1, max_retries + 1):
            if self._stop_event.is_set():
                self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.")
                self._set_status("stopped", "실행이 중단되었습니다.")
                return

            past_logs = collect_recent_error_logs(
                workdir=workdir,
                session_errors=latest_errors,
                workdir_error_history=self._get_workdir_error_history(workdir),
            )
            verify_prompt = build_verify_prompt(
                edited_files=all_edited,
                past_logs=past_logs,
                attempt=attempt,
                max_attempts=max_retries,
                recovery_only=(not all_edited and bool(latest_errors)),
            )

            if attempt == 1:
                self._emit_line(
                    "system",
                    f"[자동 점검 시작] 변경된 파일 {len(all_edited)}개의 충돌·로직 오류 테스트 점검을 진행합니다. ({attempt}/{max_retries}회)"
                    if all_edited
                    else f"[자동 오류 대응 시작] 과거 로그와 직전 오류를 바탕으로 자동 수정을 진행합니다. ({attempt}/{max_retries}회)",
                    channel="chat",
                )
            else:
                self._emit_line(
                    "system",
                    f"[자동 수정 재시도] 남은 오류를 해결하기 위해 재수정 및 재테스트를 진행합니다. ({attempt}/{max_retries}회)",
                    channel="chat",
                )

            verify_pct = int(round((attempt / max_retries) * 100))
            self._set_status(
                "running",
                f"전체 {max_retries}회 중 {attempt}회차 자동 테스트 점검 진행 중 ({verify_pct}%)",
            )

            verify_res = self._run_oneshot_turn(
                agent_kind=agent_kind,
                agent_path=agent_path,
                prompt=verify_prompt,
                workdir=workdir,
                resume_session=True,
                permission_mode=permission_mode,
            )

            if verify_res["stopped"] or self._stop_event.is_set():
                self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.")
                self._set_status("stopped", "실행이 중단되었습니다.")
                return

            next_snap = snapshot_workdir_files(workdir)
            for changed in diff_workdir_snapshots(prev_snap, next_snap):
                if changed not in all_edited:
                    all_edited.append(changed)
            prev_snap = next_snap

            v_exit = verify_res["exit_code"]
            v_combined = verify_res["combined_text"]
            v_guide = analyze_error_output(v_combined, v_exit, "gemini")
            if v_exit != 0:
                self._record_workdir_error(workdir, f"자동 점검 오류(코드 {v_exit}): {v_combined[-300:]}")
                if v_guide is not None and not is_recoverable_error_guide(v_guide):
                    self._set_error_guide(v_guide)
                    self._set_status(
                        "error",
                        f"자동 점검 중 오류가 감지되었습니다: {v_guide['title']}. 아래 안내를 확인해 주세요.",
                    )
                    return

            verdict = parse_verify_verdict(
                verify_res["assistant_text"],
                had_tool_errors=(v_exit != 0),
                exit_code=v_exit,
            )
            if verdict == VERDICT_PASSED:
                self._emit_line(
                    "system",
                    "[자동 점검 완료] 코드 충돌 및 로직 오류가 발견되지 않았습니다.",
                    channel="chat",
                )
                self._set_status("done", "작업과 자동 테스트 점검이 모두 완료되었습니다.")
                return
            if verdict == VERDICT_FIXED:
                self._emit_line(
                    "system",
                    "[자동 점검 완료] 발견된 오류를 자동 수정하고 재테스트까지 통과했습니다.",
                    channel="chat",
                )
                self._set_status("done", "오류를 자동 수정하고 테스트 점검까지 통과했습니다.")
                return

            latest_errors = [
                f"자동 점검 {attempt}회차 오류(코드 {v_exit}): {v_combined[-400:]}"
                if v_exit != 0
                else "직전 자동 점검에서 해결되지 않은 오류가 보고되었습니다."
            ]

        self._emit_line(
            "stderr",
            f"[자동 점검 미완료] 최대 {max_retries}회 자동 수정을 시도했으나 일부 오류가 남아 있습니다. 위 보고 내용을 확인해 주세요.",
            channel="chat",
        )
        self._set_status(
            "error",
            f"자동 수정 최대 횟수({max_retries}회)에 도달했습니다. 남은 오류 내용을 확인해 주세요.",
        )

    def _run_shell(self, command: str, workdir: str) -> None:
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["NO_COLOR"] = "1"
        env["FORCE_COLOR"] = "0"
        env["TERM"] = "dumb"
        apply_separate_browser_env(env)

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
        finalize_status: bool = True,
    ) -> Dict[str, Any]:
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
            self._record_workdir_error(workdir, err_msg)
            if finalize_status:
                guide = analyze_error_output(err_msg, 127, mode)
                self._set_error_guide(guide)
                self._set_status("error", "실행 파일을 찾지 못했습니다.")
            return {
                "exit_code": 127,
                "stopped": False,
                "combined_text": err_msg,
                "assistant_text": "",
            }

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
        stdout_lines: List[str] = []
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
                                if stream_name == "stdout":
                                    stdout_lines.append(cleaned)
                            out_ch = "chat" if (stream_name == "stdout" or mode == "shell") else "detail"
                            out_stream = "assistant" if (stream_name == "stdout" and mode == "gemini") else stream_name
                            self._emit_line(out_stream, cleaned, channel=out_ch)
                if buffer:
                    decoded = decode_bytes_safe(bytes(buffer))
                    cleaned = clean_line_for_reader(decoded)
                    if cleaned:
                        with collect_lock:
                            collected_lines.append(cleaned)
                            if stream_name == "stdout":
                                stdout_lines.append(cleaned)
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

        with self._lock:
            if self._current_proc is proc:
                self._current_proc = None

        combined_text = "\n".join(collected_lines)
        assistant_text = "\n".join(stdout_lines)

        if self._stop_event.is_set():
            if finalize_status:
                self._emit_line("system", "사용자 요청으로 작업을 중단했습니다.")
                self._set_status("stopped", "실행이 중단되었습니다.")
            return {
                "exit_code": exit_code,
                "stopped": True,
                "combined_text": combined_text,
                "assistant_text": assistant_text,
            }

        if exit_code != 0:
            self._record_workdir_error(workdir, f"명령 오류(코드 {exit_code}): {combined_text[-300:]}")

        if finalize_status:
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

        return {
            "exit_code": exit_code,
            "stopped": False,
            "combined_text": combined_text,
            "assistant_text": assistant_text,
        }
