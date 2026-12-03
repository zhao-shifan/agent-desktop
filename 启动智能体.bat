@echo off
title XiaoFan Agent
chcp 65001 >nul
rem 启动前先清掉旧的 server.py 进程，避免端口占用导致新实例静默退出
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name like 'python%%'\" | Where-Object { $_.CommandLine -like '*server.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 1 /nobreak >nul
start "" http://127.0.0.1:8765
"C:\Users\18146\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" "%~dp0server.py"
pause
