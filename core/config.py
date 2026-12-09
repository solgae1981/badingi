# -*- coding: utf-8 -*-
"""
사용자 설정 저장 및 불러오기 모듈.
마지막 작업 폴더, 실행 모드, 옵션 등을 프로젝트 폴더 내 JSON 파일로 관리합니다.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict

from .auto_verify import (
    DEFAULT_AUTO_VERIFY_RETRIES,
    normalize_auto_verify_retries,
)
from .logger import log_exception
from .sounds import (
    default_sound_selection,
    normalize_sound_selection,
    normalize_sound_volume,
)

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETTINGS_PATH = os.path.join(_BASE_DIR, "badingi_settings.json")

MAX_RECENT_WORKDIRS = 8

DEFAULT_SETTINGS: Dict[str, Any] = {
    "workdir": _BASE_DIR,
    "recent_workdirs": [],
    "mode": "gemini",
    "resume_session": True,
    "permission_mode": "auto",
    "auto_verify_enabled": True,
    "auto_verify_max_retries": DEFAULT_AUTO_VERIFY_RETRIES,
    "announce_lines": True,
    "sound_enabled": True,
    "sound_volume": 80,
    "sound_selection": default_sound_selection(),
}


def _resolve_valid_workdir(raw_workdir: Any, fallback: str = _BASE_DIR) -> str:
    """저장된 작업 폴더가 현재 PC에 실제로 존재하면 반환하고, 없으면 안전한 기본 폴더로 보정합니다."""
    if isinstance(raw_workdir, str):
        cleaned = raw_workdir.strip()
        if (cleaned.startswith('"') and cleaned.endswith('"')) or (
            cleaned.startswith("'") and cleaned.endswith("'")
        ):
            cleaned = cleaned[1:-1].strip()
        if cleaned:
            candidate = os.path.abspath(os.path.expanduser(cleaned))
            if os.path.isdir(candidate):
                return candidate
    return os.path.abspath(fallback)


def _normalize_recent_workdirs(
    items: Any,
    current_workdir: str = "",
    filter_existing: bool = False,
) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()

    def _add(raw: Any) -> None:
        if not isinstance(raw, str):
            return
        cleaned = raw.strip()
        if not cleaned:
            return
        norm = os.path.abspath(os.path.expanduser(cleaned))
        if filter_existing and not os.path.isdir(norm):
            return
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
        data["sound_selection"] = default_sound_selection()
        if not os.path.exists(self.path):
            data["workdir"] = _resolve_valid_workdir(data.get("workdir"), _BASE_DIR)
            data["recent_workdirs"] = _normalize_recent_workdirs(
                [], data["workdir"], filter_existing=True
            )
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
        data["workdir"] = _resolve_valid_workdir(data.get("workdir"), _BASE_DIR)
        data["recent_workdirs"] = _normalize_recent_workdirs(
            data.get("recent_workdirs"),
            str(data.get("workdir") or ""),
            filter_existing=True,
        )
        data["sound_selection"] = normalize_sound_selection(data.get("sound_selection"))
        data["sound_volume"] = normalize_sound_volume(data.get("sound_volume"), 80)
        data["auto_verify_enabled"] = bool(data.get("auto_verify_enabled", True))
        data["auto_verify_max_retries"] = normalize_auto_verify_retries(
            data.get("auto_verify_max_retries"), DEFAULT_AUTO_VERIFY_RETRIES
        )
        return data

    def save(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        current = self.load()
        for key in DEFAULT_SETTINGS:
            if key in updates:
                if key == "sound_selection":
                    current["sound_selection"] = normalize_sound_selection(
                        updates.get("sound_selection"),
                        base=current.get("sound_selection"),
                    )
                elif key == "sound_volume":
                    current["sound_volume"] = normalize_sound_volume(
                        updates.get("sound_volume"),
                        current.get("sound_volume", 80),
                    )
                elif key == "auto_verify_enabled":
                    current["auto_verify_enabled"] = bool(updates.get("auto_verify_enabled"))
                elif key == "auto_verify_max_retries":
                    current["auto_verify_max_retries"] = normalize_auto_verify_retries(
                        updates.get("auto_verify_max_retries"),
                        current.get("auto_verify_max_retries", DEFAULT_AUTO_VERIFY_RETRIES),
                    )
                else:
                    current[key] = updates[key]
        current["recent_workdirs"] = _normalize_recent_workdirs(
            current.get("recent_workdirs"), str(current.get("workdir") or "")
        )
        current["sound_selection"] = normalize_sound_selection(current.get("sound_selection"))
        current["sound_volume"] = normalize_sound_volume(current.get("sound_volume"), 80)
        current["auto_verify_enabled"] = bool(current.get("auto_verify_enabled", True))
        current["auto_verify_max_retries"] = normalize_auto_verify_retries(
            current.get("auto_verify_max_retries"), DEFAULT_AUTO_VERIFY_RETRIES
        )
        try:
            with open(self.path, "w", encoding="utf-8") as fh:
                json.dump(current, fh, ensure_ascii=False, indent=2)
        except Exception as exc:
            log_exception("설정 파일 저장 오류", exc)
        return current
