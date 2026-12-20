@echo off
set "RYO_DIR=%~dp0"

pushd "%RYO_DIR%" >nul

if exist "%RYO_DIR%.venv\Scripts\python.exe" (
    "%RYO_DIR%.venv\Scripts\python.exe" "%RYO_DIR%launcher.py" desktop %*
) else (
    python "%RYO_DIR%launcher.py" desktop %*
)

set "RYO_EXIT=%ERRORLEVEL%"
popd >nul
exit /b %RYO_EXIT%
