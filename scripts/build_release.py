# -*- coding: utf-8 -*-
"""
바딩이 배포 패키지 자동 생성기 (순수 Python 3.9+ 표준 라이브러리 기반).
공식 윈도우 포터블 파이썬(Windows Embeddable Python)을 runtime/python에 자동 구성하고,
개인 설정·오류 로그·개발 메모·임시 파일을 제외한 깨끗한 배포용 ZIP을 dist 폴더에 생성합니다.

사용 예:
  python scripts/build_release.py
  python scripts/build_release.py --no-runtime
  python scripts/build_release.py --python-version 3.12.10
"""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import pathlib
import sys
import urllib.request
import zipfile
from typing import List, Optional, Tuple

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_PYTHON_VERSION = "3.12.10"

# 배포 ZIP에서 제외할 디렉터리 (소문자 비교)
EXCLUDED_DIRS = {
    ".git",
    "__pycache__",
    "backup",
    "dist",
    "runtime",
    "scripts",
    ".venv",
    "venv",
    "env",
    "바딩이.app",
    "관련 문서들",
}

# 배포 ZIP에서 제외할 개인 설정·로그·내부 개발 문서 (소문자 비교)
EXCLUDED_FILES = {
    "badingi_settings.json",
    "error.log",
    ".badingi_release_commit",
    ".ds_store",
    ".gitignore",
    "개발노트.txt",
    "윈도우 바딩이 개발노트.txt",
    "단계별 작업 계획서.txt",
    "바딩이 개발계획서.txt",
    "바딩이_배포패키지_만들기.bat",
    "바딩이_깃허브_로그인_푸시.bat",
    "배포패키지_만들기_안내.txt",
    "바딩이_재실행_및_테스트_매뉴얼.txt",
    "깃허브_로그인_및_푸시_매뉴얼.txt",
}


def read_project_version(project_root: pathlib.Path = PROJECT_ROOT) -> str:
    ver_file = project_root / "VERSION"
    if ver_file.is_file():
        lines = ver_file.read_text(encoding="utf-8", errors="ignore").strip().splitlines()
        if lines and lines[0].strip():
            return lines[0].strip()
    return "0.0.0"


def build_embeddable_python_url(python_version: str) -> str:
    ver = python_version.strip()
    return f"https://www.python.org/ftp/python/{ver}/python-{ver}-embed-amd64.zip"


def patch_pth_content(pth_text: str) -> str:
    """
    Windows Embeddable Python의 python3XX._pth 파일에 바딩이 루트 경로(../..)를 추가해
    runtime/python/pythonw.exe server.py 실행 시 core 패키지를 정상 임포트하도록 보정합니다.
    """
    lines = [line.rstrip("\r\n") for line in pth_text.splitlines()]
    has_parent = any(line.strip() in ("../..", r"..\..") for line in lines)
    if not has_parent:
        lines.append("../..")
    return "\r\n".join(lines) + "\r\n"


def collect_project_files(project_root: pathlib.Path = PROJECT_ROOT) -> List[Tuple[pathlib.Path, str]]:
    """배포에 포함할 프로젝트 파일 목록 (절대 경로, ZIP 내부 상대 POSIX 경로)을 수집합니다."""
    collected: List[Tuple[pathlib.Path, str]] = []
    for root, dirs, files in os.walk(project_root):
        rel_root = pathlib.Path(root).relative_to(project_root)
        dirs[:] = sorted(
            d for d in dirs
            if d.lower() not in EXCLUDED_DIRS and not d.startswith(".")
        )
        for fname in sorted(files):
            low = fname.lower()
            if low.endswith((".pyc", ".pyo")):
                continue
            if rel_root == pathlib.Path(".") and low in EXCLUDED_FILES:
                continue
            if low == ".ds_store":
                continue
            full_path = pathlib.Path(root) / fname
            rel_posix = (rel_root / fname).as_posix()
            collected.append((full_path, rel_posix))
    return collected


def download_embeddable_python(
    python_version: str,
    cache_dir: pathlib.Path,
    timeout: float = 120.0,
) -> pathlib.Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached_zip = cache_dir / f"python-{python_version}-embed-amd64.zip"
    if cached_zip.is_file() and cached_zip.stat().st_size > 0:
        print(f"[캐시 사용] 기존 포터블 파이썬 파일 재사용: {cached_zip}")
        return cached_zip

    url = build_embeddable_python_url(python_version)
    print(f"[다운로드] 공식 윈도우 포터블 파이썬({python_version})을 내려받는 중입니다...")
    print(f"  주소: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "Badingi-ReleaseBuilder/1.0"})
    tmp_path = cached_zip.with_suffix(".zip.tmp")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    tmp_path.write_bytes(data)
    os.replace(tmp_path, cached_zip)
    print(f"[완료] 다운로드 완료 ({len(data):,} 바이트)")
    return cached_zip


def build_release_zip(
    project_root: pathlib.Path = PROJECT_ROOT,
    output_dir: Optional[pathlib.Path] = None,
    include_runtime: bool = True,
    python_version: str = DEFAULT_PYTHON_VERSION,
    embed_zip_path: Optional[pathlib.Path] = None,
) -> dict:
    """배포용 ZIP 파일을 생성하고 결과 요약을 반환합니다."""
    version = read_project_version(project_root)
    out_dir = output_dir or (project_root / "dist")
    out_dir.mkdir(parents=True, exist_ok=True)

    suffix = "win64-portable" if include_runtime else "source"
    zip_name = f"badingi-{version}-{suffix}.zip"
    out_zip = out_dir / zip_name
    root_folder = "badingi"

    project_files = collect_project_files(project_root)
    if not project_files:
        raise RuntimeError("배포할 프로젝트 파일을 찾지 못했습니다.")

    runtime_bytes: Optional[bytes] = None
    if include_runtime:
        if embed_zip_path is not None:
            runtime_bytes = pathlib.Path(embed_zip_path).read_bytes()
        else:
            cached = download_embeddable_python(python_version, out_dir / ".cache")
            runtime_bytes = cached.read_bytes()

    total_files = 0
    runtime_files = 0
    pth_patched = False

    tmp_out = out_zip.with_suffix(".zip.tmp")
    with zipfile.ZipFile(tmp_out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as out_zf:
        # 1) 바딩이 프로젝트 파일 추가
        for full_path, rel_posix in project_files:
            arcname = f"{root_folder}/{rel_posix}"
            out_zf.write(full_path, arcname=arcname)
            total_files += 1

        # 2) 동봉 포터블 파이썬(runtime/python) 추가 및 ._pth 보정
        if include_runtime and runtime_bytes is not None:
            with zipfile.ZipFile(io.BytesIO(runtime_bytes), "r") as py_zf:
                for info in py_zf.infolist():
                    if info.is_dir():
                        continue
                    inner = info.filename.replace("\\", "/").lstrip("/")
                    if not inner or ".." in inner.split("/"):
                        continue
                    raw_data = py_zf.read(info)
                    if inner.lower().endswith("._pth"):
                        patched_text = patch_pth_content(raw_data.decode("utf-8", errors="ignore"))
                        raw_data = patched_text.encode("utf-8")
                        pth_patched = True
                    arcname = f"{root_folder}/runtime/python/{inner}"
                    out_zf.writestr(arcname, raw_data)
                    runtime_files += 1
                    total_files += 1

    os.replace(tmp_out, out_zip)

    zip_bytes = out_zip.read_bytes()
    sha256 = hashlib.sha256(zip_bytes).hexdigest()
    return {
        "ok": True,
        "version": version,
        "output_path": str(out_zip),
        "size_bytes": len(zip_bytes),
        "project_files": len(project_files),
        "runtime_files": runtime_files,
        "total_files": total_files,
        "pth_patched": pth_patched,
        "sha256": sha256,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="바딩이 배포 패키지(ZIP) 자동 생성기")
    parser.add_argument(
        "--no-runtime",
        action="store_true",
        help="포터블 파이썬 없이 순수 소스 배포본 ZIP만 생성합니다.",
    )
    parser.add_argument(
        "--python-version",
        default=DEFAULT_PYTHON_VERSION,
        help=f"동봉할 공식 Windows Embeddable Python 버전 (기본: {DEFAULT_PYTHON_VERSION})",
    )
    parser.add_argument(
        "--embed-zip",
        default="",
        help="미리 내려받은 Windows Embeddable Python ZIP 경로 (오프라인 빌드용)",
    )
    args = parser.parse_args(argv)

    embed_path = pathlib.Path(args.embed_zip) if args.embed_zip else None
    result = build_release_zip(
        project_root=PROJECT_ROOT,
        include_runtime=not args.no_runtime,
        python_version=args.python_version,
        embed_zip_path=embed_path,
    )
    size_mb = result["size_bytes"] / (1024 * 1024)
    print("")
    print("=== 바딩이 배포 패키지 생성 완료 ===")
    print(f"버전: {result['version']}")
    print(f"출력 파일: {result['output_path']}")
    print(f"파일 크기: {size_mb:.2f} MB ({result['size_bytes']:,} 바이트)")
    print(f"포함 파일: 프로젝트 {result['project_files']}개 + 포터블 파이썬 {result['runtime_files']}개 = 총 {result['total_files']}개")
    if not args.no_runtime:
        print(f"포터블 파이썬 경로 설정(._pth) 보정: {'완료' if result['pth_patched'] else '해당 파일 없음'}")
    print(f"SHA-256: {result['sha256']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
