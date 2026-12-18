# Instala ou atualiza o APK do JARVIS OS mantendo os dados (adb install -r).
# Nunca desinstala nem faz downgrade.
# Uso: .\scripts\install_apk.ps1 caminho\do\app.apk [--serial SERIAL]
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"
$root = Split-Path -Parent $PSScriptRoot
$py = @("$root\venv\Scripts\python.exe", "$root\.venv\Scripts\python.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $py) { $py = "python" }
Push-Location $root
try { & $py -m link.usb install @args; exit $LASTEXITCODE } finally { Pop-Location }
