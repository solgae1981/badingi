@echo off
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>&1
if %errorlevel%==0 (
    start "" /b py -3 "%~dp0server.py" --open
    exit /b 0
)
where python >nul 2>&1
if %errorlevel%==0 (
    start "" /b python "%~dp0server.py" --open
    exit /b 0
)
echo 파이썬을 찾지 못했습니다. 파이썬 설치 상태를 확인해 주세요.
pause
