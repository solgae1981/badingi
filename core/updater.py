# -*- coding: utf-8 -*-
"""
깃허브 연동 원클릭 최신 버전 확인 및 자동 업데이트 모듈 (순수 Python 3.9+ 표준 라이브러리 기반).
Git이 설치되어 있지 않은 초심자 PC에서도 깃허브 공개 저장소의 최신 압축본을 내려받아
안전하게 업데이트하며, 개인 설정·오류 로그·포터블 파이썬·사용자 메모 파일은 절대 덮어쓰지 않고 보존합니다.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.request
import zipfile
from typing import Any, Callable, Dict, List, Optional, Tuple

from .logger import log_exception

GITHUB_OWNER = "solgae1981"
GITHUB_REPO = "badingi"
GITHUB_BRANCH = "main"

GITHUB_COMMIT_API = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/commits/{GITHUB_BRANCH}"
GITHUB_RAW_VERSION_URL = f"https://raw.githubusercontent.com/{GITHUB_OWNER}/{GITHUB_REPO}/{GITHUB_BRANCH}/VERSION"
GITHUB_ZIP_URL = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/archive/refs/heads/{GITHUB_BRANCH}.zip"

RELEASE_COMMIT_FILE = ".badingi_release_commit"

# 업데이트 시 절대 덮어쓰지 않고 보존할 최상위 디렉터리
PROTECTED_DIRS = {
    ".git",
    "__pycache__",
    "backup",
    "runtime",
    ".venv",
    "venv",
    "env",
}

# 업데이트 시 절대 덮어쓰지 않고 보존할 개인 설정·로그·작업 메모 파일 (소문자 비교)
PROTECTED_FILES = {
    "badingi_settings.json",
    "error.log",
    RELEASE_COMMIT_FILE,
    "개발노트.txt",
    "단계별 작업 계획서.txt",
    "바딩이 개발계획서.txt",
}


def _parse_version_tuple(version_str: str) -> Optional[Tuple[int, ...]]:
    cleaned = (version_str or "").strip()
    if not cleaned:
        return None
    parts = re.findall(r"\d+", cleaned)
    if not parts:
        return None
    return tuple(int(p) for p in parts)


def _read_git_head_sha(base_dir: str) -> str:
    """git 명령어 없이 .git/HEAD 파일을 직접 읽어 현재 커밋 SHA를 반환합니다."""
    git_dir = os.path.join(base_dir, ".git")
    head_path = os.path.join(git_dir, "HEAD")
    if not os.path.isfile(head_path):
        return ""
    try:
        with open(head_path, "r", encoding="utf-8", errors="ignore") as fh:
            head_val = fh.read().strip()
        if head_val.startswith("ref:"):
            ref_rel = head_val.split(":", 1)[1].strip()
            ref_path = os.path.join(git_dir, *ref_rel.split("/"))
            if os.path.isfile(ref_path):
                with open(ref_path, "r", encoding="utf-8", errors="ignore") as rfh:
                    return rfh.read().strip()
            packed = os.path.join(git_dir, "packed-refs")
            if os.path.isfile(packed):
                with open(packed, "r", encoding="utf-8", errors="ignore") as pfh:
                    for line in pfh:
                        line = line.strip()
                        if not line or line.startswith("#") or line.startswith("^"):
                            continue
                        pieces = line.split()
                        if len(pieces) >= 2 and pieces[1] == ref_rel:
                            return pieces[0]
            return ""
        if re.fullmatch(r"[0-9a-fA-F]{7,40}", head_val):
            return head_val
    except OSError:
        return ""
    return ""


def get_local_version_info(base_dir: str) -> Dict[str, str]:
    """현재 설치된 바딩이의 VERSION 문자열과 커밋 SHA를 반환합니다."""
    version_str = ""
    version_path = os.path.join(base_dir, "VERSION")
    if os.path.isfile(version_path):
        try:
            with open(version_path, "r", encoding="utf-8", errors="ignore") as fh:
                version_str = fh.read().strip().splitlines()[0].strip()
        except (OSError, IndexError):
            version_str = ""

    commit_sha = ""
    stamp_path = os.path.join(base_dir, RELEASE_COMMIT_FILE)
    if os.path.isfile(stamp_path):
        try:
            with open(stamp_path, "r", encoding="utf-8", errors="ignore") as fh:
                commit_sha = fh.read().strip().splitlines()[0].strip()
        except (OSError, IndexError):
            commit_sha = ""
    if not commit_sha:
        commit_sha = _read_git_head_sha(base_dir)

    return {
        "version": version_str or "0.0.0",
        "commit_sha": commit_sha,
        "short_sha": commit_sha[:7] if commit_sha else "",
    }


def _format_eta_korean(remaining_seconds: float) -> str:
    sec = max(1, int(round(remaining_seconds)))
    if sec < 60:
        return f"약 {sec}초 남음"
    mins, rem = divmod(sec, 60)
    if rem >= 15:
        return f"약 {mins}분 {rem}초 남음"
    return f"약 {mins}분 남음"


def _http_get_bytes(url: str, timeout: float = 12.0) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Badingi-Updater/1.0",
            "Accept": "application/vnd.github+json, text/plain, */*",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _http_get_bytes_with_progress(
    url: str,
    timeout: float = 60.0,
    on_progress: Optional[Callable[[str], None]] = None,
) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Badingi-Updater/1.0",
            "Accept": "application/octet-stream, */*",
        },
        method="GET",
    )
    started = time.monotonic()
    chunks: List[bytes] = []
    downloaded = 0
    last_reported = 0.0
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        total_hdr = resp.headers.get("Content-Length")
        try:
            total_bytes = int(total_hdr) if total_hdr else 0
        except (TypeError, ValueError):
            total_bytes = 0

        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            chunks.append(chunk)
            downloaded += len(chunk)
            now = time.monotonic()
            if on_progress and (now - last_reported >= 0.6):
                last_reported = now
                dl_kb = downloaded / 1024.0
                if total_bytes > 0:
                    pct = min(99, int(round((downloaded / total_bytes) * 100)))
                    total_kb = total_bytes / 1024.0
                    elapsed = max(0.1, now - started)
                    speed = downloaded / elapsed
                    eta = _format_eta_korean((total_bytes - downloaded) / speed) if speed > 0 else ""
                    eta_part = f" · {eta}" if eta else ""
                    on_progress(
                        f"최신 파일 내려받는 중: 전체 {total_kb:.0f}KB 중 {dl_kb:.0f}KB ({pct}%{eta_part})"
                    )
                else:
                    on_progress(f"최신 파일 내려받는 중: {dl_kb:.0f}KB 완료")
    return b"".join(chunks)


def check_for_updates(base_dir: str, timeout: float = 10.0) -> Dict[str, Any]:
    """깃허브 공개 저장소의 최신 커밋·버전 정보를 조회해 업데이트 가능 여부를 반환합니다."""
    local = get_local_version_info(base_dir)
    local_ver = local["version"]
    local_sha = local["commit_sha"]

    try:
        commit_raw = _http_get_bytes(GITHUB_COMMIT_API, timeout=timeout)
        commit_data = json.loads(commit_raw.decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            err = "깃허브 요청 한도에 잠시 도달했습니다. 몇 분 뒤 다시 확인해 주세요."
        else:
            err = f"깃허브 서버 응답 오류(HTTP {exc.code})로 최신 버전을 확인하지 못했습니다."
        return {
            "ok": False,
            "error": err,
            "local_version": local_ver,
            "local_sha": local["short_sha"],
            "update_available": False,
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": f"인터넷 연결 또는 깃허브 접속에 실패했습니다: {exc}",
            "local_version": local_ver,
            "local_sha": local["short_sha"],
            "update_available": False,
        }

    remote_sha = str(commit_data.get("sha") or "").strip()
    commit_obj = commit_data.get("commit") if isinstance(commit_data.get("commit"), dict) else {}
    commit_msg_raw = str(commit_obj.get("message") or "").strip()
    commit_title = commit_msg_raw.splitlines()[0].strip() if commit_msg_raw else ""
    committer = commit_obj.get("committer") if isinstance(commit_obj.get("committer"), dict) else {}
    commit_date = str(committer.get("date") or "").strip()

    remote_ver = ""
    try:
        ver_raw = _http_get_bytes(GITHUB_RAW_VERSION_URL, timeout=6.0)
        lines = ver_raw.decode("utf-8", errors="ignore").strip().splitlines()
        if lines:
            remote_ver = lines[0].strip()
    except Exception:
        remote_ver = ""

    local_t = _parse_version_tuple(local_ver)
    remote_t = _parse_version_tuple(remote_ver)

    update_available = False
    is_local_ahead = False

    if remote_t is not None and local_t is not None:
        if remote_t > local_t:
            update_available = True
        elif remote_t < local_t:
            update_available = False
            is_local_ahead = True
        else:
            update_available = bool(remote_sha and local_sha and remote_sha != local_sha)
    else:
        if remote_sha and local_sha:
            if remote_sha == local_sha:
                update_available = False
            elif local_t is not None and local_t > (0, 0, 0) and not remote_ver:
                # 로컬에 이미 새 VERSION 파일이 있고 원격에는 아직 반영 전인 경우
                update_available = False
                is_local_ahead = True
            else:
                update_available = True
        elif remote_sha and not local_sha:
            update_available = True

    if update_available:
        summary = (
            f"새 버전이 있습니다! (현재: {local_ver}"
            + (f" / 깃허브 최신: {remote_ver})" if remote_ver else f" / 최신 커밋: {remote_sha[:7]})")
        )
    elif is_local_ahead:
        summary = f"현재 PC의 바딩이({local_ver})가 깃허브 공개 버전보다 최신 상태입니다."
    else:
        summary = f"이미 최신 버전({local_ver})을 사용 중입니다."

    return {
        "ok": True,
        "local_version": local_ver,
        "local_sha": local["short_sha"],
        "remote_version": remote_ver or "(버전 파일 미등록)",
        "remote_sha": remote_sha[:7] if remote_sha else "",
        "remote_full_sha": remote_sha,
        "commit_title": commit_title,
        "commit_date": commit_date,
        "update_available": update_available,
        "is_local_ahead": is_local_ahead,
        "summary": summary,
    }


def _is_protected_rel_path(rel_parts: Tuple[str, ...]) -> bool:
    if not rel_parts:
        return True
    first = rel_parts[0].lower()
    if first in PROTECTED_DIRS:
        return True
    if any(p.lower() == "__pycache__" for p in rel_parts):
        return True
    if len(rel_parts) == 1 and first in PROTECTED_FILES:
        return True
    if rel_parts[-1].lower().endswith((".pyc", ".pyo")):
        return True
    return False


def apply_update_from_zip(
    zip_bytes: bytes,
    base_dir: str,
    remote_sha: str = "",
    on_progress: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """
    깃허브 저장소 ZIP 바이트를 검증하고, 기존 파일을 backup 폴더에 백업한 뒤
    보호 대상 파일(설정·로그·포터블 파이썬·개인 메모)을 제외하고 안전하게 교체합니다.
    """
    real_base = os.path.realpath(base_dir)
    if not os.path.isdir(real_base):
        return {"ok": False, "error": f"대상 폴더를 찾을 수 없습니다: {base_dir}"}

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile:
        return {"ok": False, "error": "내려받은 업데이트 압축 파일이 손상되었습니다."}

    with zf:
        infos = [info for info in zf.infolist() if not info.is_dir()]
        if not infos:
            return {"ok": False, "error": "업데이트 압축 파일에 적용할 파일이 없습니다."}

        # 깃허브 ZIP 아카이브의 최상위 래퍼 폴더(예: badingi-main/) 제거
        top_prefixes = {
            info.filename.replace("\\", "/").split("/", 1)[0]
            for info in infos
            if "/" in info.filename.replace("\\", "/")
        }
        strip_prefix = next(iter(top_prefixes)) if len(top_prefixes) == 1 else ""

        file_plan: List[Tuple[zipfile.ZipInfo, str, str]] = []
        skipped_files: List[str] = []

        for info in infos:
            raw_name = info.filename.replace("\\", "/")
            if strip_prefix and raw_name.startswith(strip_prefix + "/"):
                rel_posix = raw_name[len(strip_prefix) + 1 :]
            else:
                rel_posix = raw_name
            rel_posix = rel_posix.lstrip("/")
            if not rel_posix:
                continue

            parts = tuple(p for p in rel_posix.split("/") if p and p != ".")
            if not parts or any(p == ".." for p in parts):
                return {"ok": False, "error": f"보안상 허용되지 않는 경로가 포함되어 있습니다: {rel_posix}"}

            if _is_protected_rel_path(parts):
                skipped_files.append("/".join(parts))
                continue

            target_path = os.path.realpath(os.path.join(real_base, *parts))
            if not (
                os.path.normcase(target_path) == os.path.normcase(real_base)
                or os.path.normcase(target_path).startswith(os.path.normcase(real_base) + os.sep)
            ):
                return {"ok": False, "error": f"폴더 경계를 벗어나는 경로가 감지되었습니다: {rel_posix}"}

            file_plan.append((info, "/".join(parts), target_path))

        if not file_plan:
            return {"ok": False, "error": "업데이트할 파일 목록이 비어 있습니다."}

        stamp = time.strftime("%Y%m%d_%H%M%S")
        backup_dir = os.path.join(real_base, "backup", f"update_{stamp}")
        backed_up = 0
        updated_files: List[str] = []

        if on_progress:
            on_progress(f"기존 파일 안전 백업을 생성하는 중입니다... ({len(file_plan)}개 대상)")

        for info, rel_display, target_path in file_plan:
            if os.path.isfile(target_path):
                bk_path = os.path.join(backup_dir, *rel_display.split("/"))
                os.makedirs(os.path.dirname(bk_path), exist_ok=True)
                shutil.copy2(target_path, bk_path)
                backed_up += 1

        if on_progress:
            on_progress(f"최신 파일 적용 시작: 전체 {len(file_plan)}개 파일 교체 준비 (백업 {backed_up}개 완료)")

        apply_started = time.monotonic()
        total_plan = len(file_plan)
        report_step = max(1, total_plan // 4)
        for idx, (info, rel_display, target_path) in enumerate(file_plan, start=1):
            parent_dir = os.path.dirname(target_path)
            os.makedirs(parent_dir, exist_ok=True)
            data = zf.read(info)
            tmp_path = f"{target_path}.badingi_tmp"
            with open(tmp_path, "wb") as out_fh:
                out_fh.write(data)
            os.replace(tmp_path, target_path)
            updated_files.append(rel_display)
            if on_progress and (idx % report_step == 0 or idx == total_plan):
                pct = int(round((idx / total_plan) * 100))
                elapsed = time.monotonic() - apply_started
                eta_part = ""
                if idx < total_plan and elapsed > 0.3:
                    rate = idx / elapsed
                    if rate > 0:
                        eta_part = f" · {_format_eta_korean((total_plan - idx) / rate)}"
                on_progress(
                    f"최신 파일 적용 중: 전체 {total_plan}개 중 {idx}개 완료 ({pct}%{eta_part})"
                )

        if remote_sha:
            stamp_path = os.path.join(real_base, RELEASE_COMMIT_FILE)
            try:
                with open(stamp_path, "w", encoding="utf-8") as sfh:
                    sfh.write(remote_sha.strip() + "\n")
            except OSError:
                pass

    new_local = get_local_version_info(real_base)
    return {
        "ok": True,
        "updated_count": len(updated_files),
        "updated_files": updated_files,
        "skipped_files": skipped_files,
        "backed_up_count": backed_up,
        "backup_dir": backup_dir if backed_up > 0 else "",
        "new_version": new_local["version"],
        "new_sha": new_local["short_sha"],
    }


class UpdateManager:
    """깃허브 최신 버전 확인 및 백그라운드 원클릭 업데이트를 관리합니다."""

    def __init__(
        self,
        base_dir: str,
        on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        self._lock = threading.Lock()
        self._base_dir = os.path.abspath(base_dir)
        self._on_event = on_event
        self._state: str = "idle"  # idle, checking, updating, done, error
        self._message: str = ""
        self._restart_required: bool = False
        self._last_check: Optional[Dict[str, Any]] = None
        self._last_result: Optional[Dict[str, Any]] = None
        self._worker: Optional[threading.Thread] = None

    def is_running(self) -> bool:
        with self._lock:
            return self._state in ("checking", "updating")

    def get_snapshot(self) -> Dict[str, Any]:
        local = get_local_version_info(self._base_dir)
        with self._lock:
            return {
                "state": self._state,
                "is_running": self._state in ("checking", "updating"),
                "message": self._message,
                "restart_required": self._restart_required,
                "local_version": local["version"],
                "local_sha": local["short_sha"],
                "last_check": dict(self._last_check) if self._last_check else None,
                "last_result": dict(self._last_result) if self._last_result else None,
            }

    def _emit_status(self) -> None:
        cb = self._on_event
        if cb is not None:
            try:
                cb({
                    "type": "update_status",
                    "update": self.get_snapshot(),
                })
            except Exception as exc:
                log_exception("업데이트 상태 브로드캐스트 오류", exc)

    def check(self) -> Dict[str, Any]:
        if self.is_running():
            return {"ok": False, "error": "이미 업데이트 확인 또는 적용이 진행 중입니다."}
        res = check_for_updates(self._base_dir)
        with self._lock:
            self._last_check = res
            if res.get("ok"):
                self._message = str(res.get("summary") or "")
            else:
                self._message = str(res.get("error") or "업데이트 확인에 실패했습니다.")
        return res

    def start_update(self) -> Dict[str, Any]:
        with self._lock:
            if self._state in ("checking", "updating"):
                return {"ok": False, "error": "이미 업데이트 작업이 진행 중입니다."}
            self._state = "updating"
            self._message = "깃허브에서 최신 버전을 확인하고 내려받는 중입니다."
            self._last_result = None

        self._emit_status()
        worker = threading.Thread(target=self._run_update_worker, daemon=True)
        with self._lock:
            self._worker = worker
        worker.start()
        return {"ok": True, "message": "바딩이 업데이트를 시작했습니다."}

    def _run_update_worker(self) -> None:
        try:
            check_res = check_for_updates(self._base_dir)
            with self._lock:
                self._last_check = check_res
            remote_sha = str(check_res.get("remote_full_sha") or "")

            with self._lock:
                self._message = "깃허브에서 최신 바딩이 파일을 내려받는 중입니다."
            self._emit_status()

            def _progress(msg: str) -> None:
                with self._lock:
                    self._message = msg
                self._emit_status()

            zip_bytes = _http_get_bytes_with_progress(
                GITHUB_ZIP_URL,
                timeout=60.0,
                on_progress=_progress,
            )

            apply_res = apply_update_from_zip(
                zip_bytes=zip_bytes,
                base_dir=self._base_dir,
                remote_sha=remote_sha,
                on_progress=_progress,
            )
            if not apply_res.get("ok"):
                with self._lock:
                    self._state = "error"
                    self._message = str(apply_res.get("error") or "업데이트 적용에 실패했습니다.")
                    self._last_result = apply_res
                self._emit_status()
                return

            done_msg = (
                f"최신 버전({apply_res['new_version']}) 업데이트가 완료되었습니다 "
                f"({apply_res['updated_count']}개 파일 갱신, 개인 설정 및 로그는 보존됨). "
                "아래 '프로그램 종료' 버튼으로 서버를 닫은 뒤 바딩이를 다시 실행해 주세요."
            )
            with self._lock:
                self._state = "done"
                self._restart_required = True
                self._message = done_msg
                self._last_result = apply_res
            self._emit_status()
        except Exception as exc:
            log_exception("자동 업데이트 실행 오류", exc)
            with self._lock:
                self._state = "error"
                self._message = f"업데이트 중 오류가 발생했습니다: {exc}"
            self._emit_status()
