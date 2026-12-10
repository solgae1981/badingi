@echo off
setlocal
if "%~1"=="" exit /b 1

for %%I in ("%~dp0..") do set "BASE_DIR=%%~fI"

if exist "%BASE_DIR%\runtime\python\python.exe" goto :run_rt_py
if exist "%BASE_DIR%\runtime\python\pythonw.exe" goto :run_rt_pyw
where python >nul 2>&1
if %errorlevel%==0 goto :run_python
where py >nul 2>&1
if %errorlevel%==0 goto :run_py
where pyw >nul 2>&1
if %errorlevel%==0 goto :run_pyw
where pythonw >nul 2>&1
if %errorlevel%==0 goto :run_pythonw
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" goto :run_chrome
if exist "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" goto :run_edge86
if exist "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" goto :run_edge64
start "" "%~1"
exit /b 0

:run_rt_py
"%BASE_DIR%\runtime\python\python.exe" "%BASE_DIR%\core\browser.py" --external "%~1"
exit /b %errorlevel%

:run_rt_pyw
start "" /wait /b "%BASE_DIR%\runtime\python\pythonw.exe" "%BASE_DIR%\core\browser.py" --external "%~1"
exit /b %errorlevel%

:run_python
python "%BASE_DIR%\core\browser.py" --external "%~1"
exit /b %errorlevel%

:run_py
py -3 "%BASE_DIR%\core\browser.py" --external "%~1"
exit /b %errorlevel%

:run_pyw
start "" /wait /b pyw -3 "%BASE_DIR%\core\browser.py" --external "%~1"
exit /b %errorlevel%

:run_pythonw
start "" /wait /b pythonw "%BASE_DIR%\core\browser.py" --external "%~1"
exit /b %errorlevel%

:run_chrome
start "" "%ProgramFiles%\Google\Chrome\Application\chrome.exe" --new-window "%~1"
exit /b 0

:run_edge86
start "" "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" --new-window "%~1"
exit /b 0

:run_edge64
start "" "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" --new-window "%~1"
exit /b 0
