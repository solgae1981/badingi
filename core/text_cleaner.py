# -*- coding: utf-8 -*-
"""
바이트 인코딩 안전 디코딩 및 스크린리더용 텍스트 정리 모듈.
UTF-8과 윈도우 한글 인코딩(CP949/EUC-KR)을 일관되게 처리하고,
ANSI 색상·커서 제어코드 및 낭독을 방해하는 제어·장식 문자를 제거합니다.
"""

from __future__ import annotations

import re

# ANSI CSI 시퀀스 (색상, 커서 이동, 화면 지우기 등)
_ANSI_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
# ANSI OSC 시퀀스 (창 제목 변경, 하이퍼링크 등)
_ANSI_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
# 기타 단일 ESC 시퀀스
_ANSI_SINGLE_RE = re.compile(r"\x1b[@-Z\\-_]")
# 터미널 스피너/박스 그리기 등 낭독에 방해되는 순수 장식 문자
_DECORATION_RE = re.compile(r"[\u2500-\u257f\u2580-\u259f\u2800-\u28ff]+")
# 허용되지 않는 제어문자 (탭 제외)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def decode_bytes_safe(raw: bytes) -> str:
    """UTF-8 우선, 실패 시 CP949/EUC-KR 순으로 안전하게 디코딩합니다."""
    if not raw:
        return ""
    for encoding in ("utf-8", "cp949", "euc-kr"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def clean_line_for_reader(text: str) -> str:
    """
    스크린리더(센스리더·보이스오버) 낭독을 방해하는 ANSI 제어코드,
    캐리지 리턴 덮어쓰기 흔적, 터미널 박스·스피너 장식 문자를 정리합니다.
    """
    if not text:
        return ""

    # 캐리지 리턴(\r)으로 덮어쓴 진행률 줄은 마지막 의미 있는 조각만 취함
    if "\r" in text:
        parts = [p for p in text.split("\r") if p.strip()]
        text = parts[-1] if parts else ""

    text = _ANSI_OSC_RE.sub("", text)
    text = _ANSI_CSI_RE.sub("", text)
    text = _ANSI_SINGLE_RE.sub("", text)
    text = _CONTROL_RE.sub("", text)
    text = _DECORATION_RE.sub(" ", text)

    # 앞뒤 불필요한 개행 정리 (들여쓰기는 보존하되 오른쪽 공백 제거)
    text = text.rstrip(" \t\r\n")
    # 장식 문자 치환 후 공백만 남은 줄은 빈 줄로 정리
    if not text.strip():
        return ""
    return text
