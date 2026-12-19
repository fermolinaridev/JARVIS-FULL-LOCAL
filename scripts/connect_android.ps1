# Cria o túnel USB (adb reverse): celular 127.0.0.1:8775 -> PC 127.0.0.1:8775.
# Não sobrescreve uma regra criada por outro programa (ex.: PhoneBox).
# Uso: .\scripts\connect_android.ps1 [--serial SERIAL] [--pc-port 8775] [--phone-port 8775]
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"
$root = Split-Path -Parent $PSScriptRoot
$py = @("$root\venv\Scripts\python.exe", "$root\.venv\Scripts\python.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $py) { $py = "python" }
Push-Location $root
try { & $py -m link.usb connect @args; exit $LASTEXITCODE } finally { Pop-Location }
