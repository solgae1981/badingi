@echo off
setlocal
if "%~1"=="" exit /b 1

for %%I in ("%~dp0..") do set "BASE_DIR=%%~fI"

if exist "%BASE_DIR%\runtime\python\pythonw.exe" goto :run_rt_pyw
if exist "%BASE_DIR%\runtime\python\python.exe" goto :run_rt_py
where pyw >nul 2>&1
if %errorlevel%==0 goto :run_pyw
where pythonw >nul 2>&1
if %errorlevel%==0 goto :run_pythonw
where python >nul 2>&1
if %errorlevel%==0 goto :run_python
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" goto :run_chrome
if exist "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" goto :run_edge86
if exist "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" goto :run_edge64
start "" "%~1"
exit /b 0

:run_rt_pyw
start "" /b "%BASE_DIR%\runtime\python\pythonw.exe" "%BASE_DIR%\core\browser.py" --external "%~1"
exit /b 0

:run_rt_py
start "" /b "%BASE_DIR%\runtime\python\python.exe" "%BASE_DIR%\core\browser.py" --external "%~1"
exit /b 0

:run_pyw
start "" /b pyw -3 "%BASE_DIR%\core\browser.py" --external "%~1"
exit /b 0

:run_pythonw
start "" /b pythonw "%BASE_DIR%\core\browser.py" --external "%~1"
exit /b 0

:run_python
start "" /b python "%BASE_DIR%\core\browser.py" --external "%~1"
exit /b 0

:run_chrome
start "" "%ProgramFiles%\Google\Chrome\Application\chrome.exe" --new-window "%~1"
exit /b 0

:run_edge86
start "" "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" --new-window "%~1"
exit /b 0

:run_edge64
start "" "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" --new-window "%~1"
exit /b 0
