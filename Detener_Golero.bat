@echo off
rem Apaga el servidor de Golero que arranco Golero.bat
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*waitress*app:app*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
echo Golero esta apagado.
timeout /t 2 > nul
