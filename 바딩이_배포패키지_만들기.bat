@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 바딩이 배포 패키지(포터블 파이썬 포함 ZIP)를 생성하는 중입니다...
where py >nul 2>&1
if %errorlevel%==0 (
    py -3 "%~dp0scripts\build_release.py" %*
    goto :done
)
where python >nul 2>&1
if %errorlevel%==0 (
    python "%~dp0scripts\build_release.py" %*
    goto :done
)
echo 파이썬을 찾지 못했습니다. 배포 패키지 빌드를 위해 파이썬이 필요합니다.
:done
echo.
pause
