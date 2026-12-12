@echo off
rem LLM Wiki update: rebuild index.md and log.md. Double-click to run. Arguments are passed to plugin\scripts\wiki_update.py as-is.
setlocal
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>&1
if %errorlevel%==0 (
  py -3 plugin\scripts\wiki_update.py %*
) else (
  python plugin\scripts\wiki_update.py %*
)
set rc=%errorlevel%
echo.
pause
exit /b %rc%
