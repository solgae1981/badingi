@echo off
chcp 949 >nul
cd /d "%~dp0"
set "LOGFILE=%TEMP%\badingi_git_push.log"
echo ============================================================
echo 바딩이 깃허브 최초 1회 로그인 및 푸시 도우미
echo ============================================================
echo.
echo 잠시 뒤 "Connect to GitHub" 로그인 창이 열립니다.
echo  - ghp_ 토큰이 있으면: Token 탭에 붙여넣고 Sign in 선택
echo  - 브라우저로 로그인하려면: Sign in with your browser 선택
echo.
echo 브라우저에서 권한 허용을 누른 뒤에는 이 창에 [완료] 또는 [안내] 문구가
echo 나올 때까지 몇 초만 기다려 주세요. (진행 기록은 임시 로그에 자동 저장됩니다.)
echo.
echo === START %DATE% %TIME% === > "%LOGFILE%"
git push origin main >> "%LOGFILE%" 2>&1
set "PUSH_EXIT=%errorlevel%"
echo === EXIT_CODE %PUSH_EXIT% === >> "%LOGFILE%"
echo === GCM_ACCOUNTS === >> "%LOGFILE%"
git credential-manager github list >> "%LOGFILE%" 2>&1
echo === GIT_STATUS === >> "%LOGFILE%"
git status -sb >> "%LOGFILE%" 2>&1
echo === END %DATE% %TIME% === >> "%LOGFILE%"
echo ---------------- 실행 결과 ----------------
type "%LOGFILE%"
echo -------------------------------------------
if not "%PUSH_EXIT%"=="0" (
    echo.
    echo [안내] 깃허브 반영이 완료되지 않았습니다.
    echo 실행 기록이 임시 로그에 저장되었으니 창을 닫고 확인을 요청해 주세요.
    pause
    exit /b 1
)
echo.
echo [완료] 깃허브(origin/main) 반영과 로그인 저장이 모두 완료되었습니다!
echo 앞으로는 바딩이 안에서도 로그인 창 없이 바로 깃허브 반영이 가능합니다.
echo.
pause
