@echo off
rem LLM Wiki search. Double-click to type words, or pass words as arguments (passed to plugin\scripts\wiki_search.py as-is).
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHON=python"
where py >nul 2>&1
if %errorlevel%==0 set "PYTHON=py -3"
if not "%~1"=="" (
  %PYTHON% plugin\scripts\wiki_search.py %*
  set rc=%errorlevel%
  goto end
)
:ask
echo.
set "words="
set /p "words=Search words (empty to quit): "
if not defined words exit /b 0
%PYTHON% plugin\scripts\wiki_search.py %words%
goto ask
:end
echo.
pause
exit /b %rc%
