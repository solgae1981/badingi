# -*- coding: utf-8 -*-
"""
사용자 설정 저장 및 불러오기 모듈.
마지막 작업 폴더, 실행 모드, 옵션 등을 프로젝트 폴더 내 JSON 파일로 관리합니다.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict

from .logger import log_exception

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETTINGS_PATH = os.path.join(_BASE_DIR, "badingi_settings.json")

MAX_RECENT_WORKDIRS = 8

DEFAULT_SETTINGS: Dict[str, Any] = {
    "workdir": _BASE_DIR,
    "recent_workdirs": [],
    "mode": "gemini",
    "resume_session": False,
    "permission_mode": "auto",
    "announce_lines": True,
    "sound_enabled": True,
}


def _normalize_recent_workdirs(items: Any, current_workdir: str = "") -> list[str]:
    result: list[str] = []
    seen: set[str] = set()

    def _add(raw: Any) -> None:
        if not isinstance(raw, str):
            return
        cleaned = raw.strip()
        if not cleaned:
            return
        norm = os.path.abspath(os.path.expanduser(cleaned))
        key = os.path.normcase(norm)
        if key not in seen:
            seen.add(key)
            result.append(norm)

    if current_workdir:
        _add(current_workdir)
    if isinstance(items, list):
        for item in items:
            _add(item)
    return result[:MAX_RECENT_WORKDIRS]


class SettingsStore:
    def __init__(self, path: str = SETTINGS_PATH) -> None:
        self.path = path

    def load(self) -> Dict[str, Any]:
        data = dict(DEFAULT_SETTINGS)
        data["recent_workdirs"] = []
        if not os.path.exists(self.path):
            data["recent_workdirs"] = _normalize_recent_workdirs([], data["workdir"])
            return data
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                for key in DEFAULT_SETTINGS:
                    if key in loaded:
                        data[key] = loaded[key]
        except Exception as exc:
            log_exception("설정 파일 읽기 오류", exc)
        data["recent_workdirs"] = _normalize_recent_workdirs(
            data.get("recent_workdirs"), str(data.get("workdir") or "")
        )
        return data

    def save(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        current = self.load()
        for key in DEFAULT_SETTINGS:
            if key in updates:
                current[key] = updates[key]
        current["recent_workdirs"] = _normalize_recent_workdirs(
            current.get("recent_workdirs"), str(current.get("workdir") or "")
        )
        try:
            with open(self.path, "w", encoding="utf-8") as fh:
                json.dump(current, fh, ensure_ascii=False, indent=2)
        except Exception as exc:
            log_exception("설정 파일 저장 오류", exc)
        return current
