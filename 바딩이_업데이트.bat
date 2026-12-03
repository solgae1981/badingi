@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 바딩이 최신 버전을 가져오는 중입니다...
git pull
if %errorlevel% neq 0 (
    echo 업데이트 중 오류가 발생했습니다. 인터넷 연결과 Git 설정을 확인해 주세요.
    pause
    exit /b 1
)
echo 업데이트가 완료되었습니다.
pause
