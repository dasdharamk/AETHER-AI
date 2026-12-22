@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo AETHER startup failed: .venv\Scripts\python.exe is missing. Check the workspace path. 1>&2
    if "%~1"=="" pause
    popd
    exit /b 1
)
".venv\Scripts\python.exe" -m scripts.start_aether %*
set "AETHER_EXIT=%ERRORLEVEL%"
if "%~1"=="" if not "%AETHER_EXIT%"=="0" pause
popd
exit /b %AETHER_EXIT%
xc