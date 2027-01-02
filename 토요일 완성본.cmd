@echo off
setlocal
title Afterpush
set "APP=http://127.0.0.1:8800"
curl.exe --silent --fail --max-time 2 %APP%/healthz >nul && goto ready
echo Starting Afterpush in Ubuntu. Keep the server window open.
start "Afterpush - server" wsl.exe -d Ubuntu --cd /home/user/projects/26w-w1-c3-01 -- bash -lc "export PATH=$HOME/.local/bin:$PATH CAMPDOCS_HOST=127.0.0.1 CAMPDOCS_PORT=8800; ./run.sh || read -p 'Press Enter to close.'"
for /L %%i in (1,1,20) do (
    timeout /t 1 /nobreak >nul
    curl.exe --silent --fail --max-time 1 %APP%/healthz >nul && goto ready
)
echo Could not start the local server. Check the Ubuntu window.
pause
exit /b 1
:ready
start "" "%APP%/"
