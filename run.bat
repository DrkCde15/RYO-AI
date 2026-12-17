@echo off
REM Atalhos: run.bat cli | api | web | mcp | test
setlocal
cd /d "%~dp0"
if exist .venv\Scripts\activate.bat call .venv\Scripts\activate.bat

if "%~1"=="" goto web
if /I "%~1"=="cli"  ( python main.py -cli & goto :eof )
if /I "%~1"=="api"  ( python -m api.server & goto :eof )
if /I "%~1"=="web"  goto web
if /I "%~1"=="mcp"  ( python -m mcps.server & goto :eof )
if /I "%~1"=="test" ( python -m pytest tests\ -v & goto :eof )
echo Uso: run.bat {cli^|api^|web^|mcp^|test}
exit /b 1

:web
python main.py
