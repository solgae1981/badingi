# -*- coding: utf-8 -*-
"""
Windows 10 기본 효과음(C:\\Windows\\Media) 카탈로그 및 선택 설정 정규화 모듈.
허용된 화이트리스트 파일만 안전하게 조회·스트리밍할 수 있도록 제한합니다.
"""

from __future__ import annotations

import os
import struct
import urllib.parse
from typing import Any, Dict, List, Optional

WINDOWS_MEDIA_DIR = r"C:\Windows\Media"

SOUND_EVENTS = ("working", "waiting", "error", "completed")

SOUND_CATALOG: List[Dict[str, Any]] = [
    {
        "id": "working",
        "name": "작업중",
        "short_name": "작업중",
        "description": "작업이 시작되거나 진행 중임을 가볍고 부담 없이 알려주는 효과음 후보입니다.",
        "sounds": [
            {
                "id": "working-1",
                "title": "탐색 시작 클릭음",
                "file_name": "Windows Navigation Start.wav",
                "description": "아주 짧고 경쾌한 클릭음으로 작업 진입을 방해 없이 알립니다.",
            },
            {
                "id": "working-2",
                "title": "메뉴 명령 실행음",
                "file_name": "Windows Menu Command.wav",
                "description": "가볍게 명령이 접수되어 처리를 시작하는 느낌의 짧은 효과음입니다.",
            },
            {
                "id": "working-3",
                "title": "피드 발견 신호음",
                "file_name": "Windows Feed Discovered.wav",
                "description": "산뜻하고 깔끔하게 울리는 초단기 작업 진행 알림음입니다.",
            },
            {
                "id": "working-4",
                "title": "음성 인식 시작음",
                "file_name": "Speech On.wav",
                "description": "부드럽게 상승하는 톤으로 작업을 시작하는 느낌을 줍니다.",
            },
            {
                "id": "working-5",
                "title": "장치 연결 상승음",
                "file_name": "Windows Hardware Insert.wav",
                "description": "새로운 작업 단계로 진입·연결되는 느낌의 2단 상승 효과음입니다.",
            },
        ],
    },
    {
        "id": "waiting",
        "name": "선택대기중 (승인요청 등)",
        "short_name": "선택대기중",
        "description": "사용자의 선택, 확인 또는 승인을 기다리고 있음을 명확히 알려주는 알림음 후보입니다.",
        "sounds": [
            {
                "id": "waiting-1",
                "title": "사용자 계정 컨트롤(UAC) 승인음",
                "file_name": "Windows User Account Control.wav",
                "description": "Windows 대표 승인 요청 효과음으로 즉각적인 확인이 필요할 때 적합합니다.",
            },
            {
                "id": "waiting-2",
                "title": "시스템 일반 알림음",
                "file_name": "Windows Notify System Generic.wav",
                "description": "Windows 10 표준 알림음으로 부드럽지만 분명하게 주의를 환기합니다.",
            },
            {
                "id": "waiting-3",
                "title": "메시징 도착 알림음",
                "file_name": "Windows Notify Messaging.wav",
                "description": "질문이나 승인 요청 메시지가 도착해 응답을 기다리는 느낌의 알림음입니다.",
            },
            {
                "id": "waiting-4",
                "title": "풍선 도움말 안내음",
                "file_name": "Windows Balloon.wav",
                "description": "가볍게 팝업이 뜨며 확인을 요청하는 차분한 안내 효과음입니다.",
            },
            {
                "id": "waiting-5",
                "title": "일정 알림 멜로디",
                "file_name": "Windows Notify Calendar.wav",
                "description": "은은하고 친근한 멜로디로 대기 중인 선택 항목을 알려줍니다.",
            },
        ],
    },
    {
        "id": "error",
        "name": "오류발생",
        "short_name": "오류발생",
        "description": "실행 실패나 예외 상황을 즉시 인지할 수 있는 경고 및 오류 효과음 후보입니다.",
        "sounds": [
            {
                "id": "error-1",
                "title": "치명적 중단 경고음",
                "file_name": "Windows Critical Stop.wav",
                "description": "작업이 중단되었음을 강하고 분명하게 알리는 대표 오류음입니다.",
            },
            {
                "id": "error-2",
                "title": "Windows 기본 오류음",
                "file_name": "Windows Error.wav",
                "description": "익숙하고 명확한 Windows 10 표준 오류 알림음입니다.",
            },
            {
                "id": "error-3",
                "title": "느낌표 주의 경고음",
                "file_name": "Windows Exclamation.wav",
                "description": "주의나 확인이 필요한 문제가 생겼음을 알리는 경고 톤입니다.",
            },
            {
                "id": "error-4",
                "title": "하드웨어 실패 하강음",
                "file_name": "Windows Hardware Fail.wav",
                "description": "음이 아래로 떨어지며 작업 실패를 직관적으로 전달하는 효과음입니다.",
            },
            {
                "id": "error-5",
                "title": "배터리 위험 경고음",
                "file_name": "Windows Battery Critical.wav",
                "description": "긴급히 조치해야 하는 오류를 강조해서 알리는 경고 효과음입니다.",
            },
        ],
    },
    {
        "id": "completed",
        "name": "작업완료",
        "short_name": "작업완료",
        "description": "작업이 성공적으로 마무리되었음을 기분 좋고 또렷하게 알려주는 완료 멜로디 후보입니다.",
        "sounds": [
            {
                "id": "completed-1",
                "title": "짜잔(Tada) 완료 팡파르",
                "file_name": "tada.wav",
                "description": "작업 완료를 가장 확실하고 경쾌하게 축하해 주는 클래식 멜로디입니다.",
            },
            {
                "id": "completed-2",
                "title": "인쇄 완료 멜로디",
                "file_name": "Windows Print complete.wav",
                "description": "처리 작업이 깔끔하게 끝났음을 알려주는 밝은 완료 효과음입니다.",
            },
            {
                "id": "completed-3",
                "title": "맑은 차임벨(Chimes)",
                "file_name": "chimes.wav",
                "description": "부드럽고 은은하게 울려 부담 없는 완료 알림을 제공합니다.",
            },
            {
                "id": "completed-4",
                "title": "이메일 도착 밝은 멜로디",
                "file_name": "Windows Notify Email.wav",
                "description": "산뜻하게 올라가는 짧은 멜로디로 결과 도착과 완료를 알립니다.",
            },
            {
                "id": "completed-5",
                "title": "잠금 해제 완료 멜로디",
                "file_name": "Windows Unlock.wav",
                "description": "밝고 안정감 있게 마무리되는 멜로디형 완료 효과음입니다.",
            },
        ],
    },
]

_ALLOWED_FILENAMES = {
    sound["file_name"]
    for cat in SOUND_CATALOG
    for sound in cat["sounds"]
}


def default_sound_selection() -> Dict[str, str]:
    return {event: "" for event in SOUND_EVENTS}


def normalize_sound_selection(
    raw: Any,
    base: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    result = default_sound_selection()
    if isinstance(base, dict):
        for event in SOUND_EVENTS:
            val = base.get(event)
            if isinstance(val, str) and val in _ALLOWED_FILENAMES:
                result[event] = val
    if isinstance(raw, dict):
        for event in SOUND_EVENTS:
            if event not in raw:
                continue
            val = raw.get(event)
            if val is None or val == "":
                result[event] = ""
            elif isinstance(val, str):
                cleaned = val.strip()
                if cleaned in _ALLOWED_FILENAMES:
                    result[event] = cleaned
    return result


def normalize_sound_volume(raw: Any, default: int = 80) -> int:
    try:
        val = int(round(float(raw)))
    except (TypeError, ValueError):
        return default
    return max(0, min(100, val))


def resolve_allowed_sound_path(file_name: str, media_dir: str = WINDOWS_MEDIA_DIR) -> Optional[str]:
    cleaned = (file_name or "").strip()
    if cleaned not in _ALLOWED_FILENAMES:
        return None
    full_path = os.path.join(media_dir, cleaned)
    if not os.path.isfile(full_path):
        return None
    return full_path


def _read_wav_duration_seconds(file_path: str) -> float:
    try:
        with open(file_path, "rb") as fh:
            data = fh.read()
        if len(data) < 44 or data[:4] != b"RIFF":
            return 0.0
        byte_rate = struct.unpack_from("<I", data, 28)[0]
        if byte_rate <= 0:
            return 0.0
        idx = data.find(b"data", 12)
        if idx == -1 or idx + 8 > len(data):
            return 0.0
        data_size = struct.unpack_from("<I", data, idx + 4)[0]
        return round(data_size / float(byte_rate), 2)
    except Exception:
        return 0.0


def get_sound_catalog(media_dir: str = WINDOWS_MEDIA_DIR) -> List[Dict[str, Any]]:
    categories: List[Dict[str, Any]] = []
    for cat in SOUND_CATALOG:
        sounds_out: List[Dict[str, Any]] = []
        for sound in cat["sounds"]:
            fname = sound["file_name"]
            full_path = resolve_allowed_sound_path(fname, media_dir=media_dir)
            available = full_path is not None
            duration_sec = _read_wav_duration_seconds(full_path) if full_path else 0.0
            sounds_out.append({
                "id": sound["id"],
                "title": sound["title"],
                "file_name": fname,
                "description": sound["description"],
                "available": available,
                "duration_sec": duration_sec,
                "windows_path": os.path.join(media_dir, fname),
                "url": "/api/sounds/file/" + urllib.parse.quote(fname),
            })
        categories.append({
            "id": cat["id"],
            "name": cat["name"],
            "short_name": cat["short_name"],
            "description": cat["description"],
            "sounds": sounds_out,
        })
    return categories
