@echo off
REM Launcher do JARVIS — clique duplo aqui pra ligar.
REM Inicia o servidor + Edge em modo --app (parece um aplicativo desktop).
REM Janela do console fica minimizada; logs vão pra jarvis.log.

cd /d "%~dp0"

REM Se houver venv local, usa ele
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if exist "venv\Scripts\python.exe" set "PY=venv\Scripts\python.exe"

REM JARVIS Link pelo USB (app JARVIS OS no celular). Escuta só em 127.0.0.1:8775,
REM exige token de dispositivo pareado e cria o túnel adb sozinho. Para desligar:
REM   set JARVIS_LINK=off   (antes de rodar este arquivo). Wi-Fi: JARVIS_LINK=lan.
if not defined JARVIS_LINK set "JARVIS_LINK=usb"

REM Roda minimizado, redirecionando logs
start "JARVIS" /MIN cmd /c "%PY% -u main.py >> jarvis.log 2>&1"

exit /b 0
