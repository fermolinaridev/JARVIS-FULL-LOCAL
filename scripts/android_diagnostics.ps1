# Mostra adb, aparelho, versão do Android, túneis, app instalado e se o Core
# responde na porta USB com o certificado do JARVIS (mesmo pin que o celular usa).
# Uso: .\scripts\android_diagnostics.ps1 [--serial SERIAL]
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"
$root = Split-Path -Parent $PSScriptRoot
$py = @("$root\venv\Scripts\python.exe", "$root\.venv\Scripts\python.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $py) { $py = "python" }
Push-Location $root
try { & $py -m link.usb diagnose @args; exit $LASTEXITCODE } finally { Pop-Location }
