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

DEFAULT_SETTINGS: Dict[str, Any] = {
    "workdir": _BASE_DIR,
    "mode": "gemini",
    "resume_session": False,
    "announce_lines": True,
}


class SettingsStore:
    def __init__(self, path: str = SETTINGS_PATH) -> None:
        self.path = path

    def load(self) -> Dict[str, Any]:
        data = dict(DEFAULT_SETTINGS)
        if not os.path.exists(self.path):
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
        return data

    def save(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        current = self.load()
        for key in DEFAULT_SETTINGS:
            if key in updates:
                current[key] = updates[key]
        try:
            with open(self.path, "w", encoding="utf-8") as fh:
                json.dump(current, fh, ensure_ascii=False, indent=2)
        except Exception as exc:
            log_exception("설정 파일 저장 오류", exc)
        return current
