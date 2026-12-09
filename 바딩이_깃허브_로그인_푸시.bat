@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo 바딩이 깃허브 최초 1회 로그인 및 푸시 도우미
echo ============================================================
echo.
echo 잠시 뒤 "Connect to GitHub" 로그인 창이 열립니다.
echo  - ghp_ 토큰이 있으면: Token 탭에 붙여넣고 Sign in 선택
echo  - 브라우저로 로그인하려면: Sign in with your browser 선택
echo.
echo 자세한 영어 화면 안내는 깃허브_로그인_및_푸시_매뉴얼.txt를 참고해 주세요.
echo.
git push origin main
if %errorlevel% neq 0 (
    echo.
    echo [안내] 깃허브 반영이 완료되지 않았습니다. 위 메시지를 확인하거나 매뉴얼을 참고해 다시 시도해 주세요.
    pause
    exit /b 1
)
echo.
echo [완료] 깃허브(origin/main) 반영과 로그인 저장이 모두 완료되었습니다!
echo 앞으로는 바딩이 안에서도 로그인 창 없이 바로 깃허브 반영이 가능합니다.
echo.
pause
