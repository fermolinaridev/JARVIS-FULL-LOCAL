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
REM Sensores da CPU: LibreHardwareMonitor em tools\lhm (porta 8085, com senha; ver docs/TELEMETRY.md).
if not defined JARVIS_LHM_URL if exist "%~dp0tools\lhm\LibreHardwareMonitor.exe" set "JARVIS_LHM_URL=http://127.0.0.1:8085/data.json"

REM "start.bat --background": usado pelo inicio com o Windows (scripts\autostart.ps1). Sem janela; carrega
REM so a voz (para nao esperar ~20 s na 1a fala), o LLM fica sob demanda. Abrir o start.bat depois mostra a janela deste mesmo JARVIS.
if "%~1"=="--background" (
  set "JARVIS_PORT=8765"
  set "JARVIS_NO_BROWSER=1"
  set "JARVIS_LLM_PREWARM=0"
  set "JARVIS_CLAP=0"
)

REM Com o JARVIS ja aberto o jarvis.log fica preso por ele: sem esta troca, abrir o atalho de novo nao fazia nada.
set "LOG=jarvis.log"
2>nul (>>"%LOG%" (call )) || set "LOG=jarvis-2.log"
2>nul (>>"%LOG%" (call )) || set "LOG=nul"

REM Roda minimizado, redirecionando logs
start "JARVIS" /MIN cmd /c "%PY% -u main.py >> %LOG% 2>&1"

exit /b 0
