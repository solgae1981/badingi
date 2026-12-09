@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist "%~dp0runtime\python\pythonw.exe" (
    start "" /b "%~dp0runtime\python\pythonw.exe" "%~dp0server.py" --open
    exit /b 0
)
if exist "%~dp0runtime\python\python.exe" (
    start "" /b "%~dp0runtime\python\python.exe" "%~dp0server.py" --open
    exit /b 0
)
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
echo 파이썬을 찾지 못했습니다. 포터블 파이썬(runtime\python) 포함 배포본을 사용하거나 파이썬(3.9 이상)을 설치한 뒤 다시 실행해 주세요.
pause
