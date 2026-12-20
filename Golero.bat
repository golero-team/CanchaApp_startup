@echo off
rem ===============================================================
rem  Golero: doble clic aqui para abrir la app.
rem  Prepara Python la primera vez, arranca el servidor escondido
rem  y abre el navegador. Para apagarlo usa Detener_Golero.bat
rem ===============================================================
setlocal
cd /d "%~dp0"
set "URL=http://127.0.0.1:5000"
set "PY=.venv\Scripts\python.exe"

rem Si ya esta encendido, solo abre el navegador
curl -s -o nul "%URL%" && (start "" "%URL%" & exit /b 0)

rem Primera vez: crear el entorno de Python e instalar dependencias
if not exist "%PY%" (
    echo Preparando Golero por primera vez, espera un momento...
    py -3 -m venv .venv 2>nul || python -m venv .venv
    if not exist "%PY%" (
        echo No se encontro Python. Instalalo desde https://www.python.org y marca "Add to PATH".
        pause
        exit /b 1
    )
)
if not exist ".venv\.dependencias_ok" (
    "%PY%" -m pip install -q --upgrade pip
    "%PY%" -m pip install -q -r requirements.txt || (echo Fallo la instalacion de dependencias. & pause & exit /b 1)
    echo ok> ".venv\.dependencias_ok"
)

rem Aplicar cambios pendientes de la base de datos (no borra datos)
"%PY%" -m flask --app app db-upgrade > golero-error.log 2>&1
if errorlevel 1 (
    echo No se pudo preparar la base de datos. Revisa golero-error.log
    pause
    exit /b 1
)

rem Arrancar el servidor escondido (sin ventana negra)
powershell -NoProfile -Command "Start-Process -WindowStyle Hidden -FilePath '%PY%' -ArgumentList '-m','waitress','--listen=127.0.0.1:5000','app:app' -RedirectStandardOutput 'golero.log' -RedirectStandardError 'golero-error.log'"

rem Esperar a que responda (maximo 30 segundos) y abrir el navegador
for /l %%i in (1,1,30) do (
    curl -s -o nul "%URL%" && (start "" "%URL%" & exit /b 0)
    timeout /t 1 /nobreak > nul
)
echo Golero no arranco. Revisa el archivo golero-error.log
pause
exit /b 1
