@echo off
rem Local addition (not part of upstream OpenShorts).
rem Starts everything the clip generator needs, then opens the dashboard.
rem Safe to run when everything is already running.
setlocal
title Start Clipper
cd /d "%USERPROFILE%\openshorts"

echo [1/4] Ollama (picks the clips)...
curl.exe -s -f -m 10 -o nul http://127.0.0.1:11434/api/version && goto ollama_ok
taskkill /f /im "ollama app.exe" >nul 2>&1
taskkill /f /im ollama.exe >nul 2>&1
rem Through Explorer, so it does not close with whatever launched this script.
explorer.exe "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe"
set n=0
:ollama_wait
curl.exe -s -f -m 5 -o nul http://127.0.0.1:11434/api/version && goto ollama_ok
set /a n+=1
if %n% geq 40 goto ollama_fail
ping -n 4 127.0.0.1 >nul
goto ollama_wait
:ollama_ok

echo [2/4] Docker Desktop (can take a few minutes after a restart)...
docker version --format "{{.Server.Version}}" >nul 2>&1 && goto docker_ok
start "" "%ProgramFiles%\Docker\Docker\Docker Desktop.exe"
set n=0
:docker_wait
docker version --format "{{.Server.Version}}" >nul 2>&1 && goto docker_ok
set /a n+=1
if %n% geq 90 goto docker_fail
ping -n 4 127.0.0.1 >nul
goto docker_wait
:docker_ok

echo [3/4] OpenShorts...
set NEED=
docker compose ps --services --filter status=running 2>nul | findstr "backend" >nul || set NEED=1
docker compose ps --services --filter status=running 2>nul | findstr "frontend" >nul || set NEED=1
if defined NEED docker compose up -d backend frontend
set n=0
:app_wait
curl.exe -s -f -m 5 -o nul http://localhost:8000/docs && curl.exe -s -f -m 5 -o nul http://localhost:5175/ && goto app_ok
set /a n+=1
if %n% geq 60 goto app_fail
ping -n 4 127.0.0.1 >nul
goto app_wait
:app_ok

echo [4/4] Ready. Opening the dashboard...
set "CHROME="
for %%c in ("%ProgramFiles%\Google\Chrome\Application\chrome.exe" "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe") do if not defined CHROME if exist %%c set "CHROME=%%~c"
if defined CHROME (
  start "" "%CHROME%" "http://localhost:5175/#app"
) else (
  echo Chrome not found, opening your default browser instead.
  start "" "http://localhost:5175/#app"
)
exit /b 0

:ollama_fail
echo.
echo Ollama did not start. Open Ollama from the Start menu, then run this again.
goto failed
:docker_fail
echo.
echo Docker Desktop did not start. Open it from the Start menu, wait for
echo "Engine running", then run this again.
goto failed
:app_fail
echo.
echo OpenShorts did not answer. Restart Docker Desktop, then run this again.
:failed
pause
exit /b 1
