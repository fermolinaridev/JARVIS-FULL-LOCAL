# Prepara o PC para o JARVIS OS: confere o adb, lista os aparelhos e explica o próximo passo.
# Uso: .\scripts\setup_android.ps1
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"
$root = Split-Path -Parent $PSScriptRoot
$py = @("$root\venv\Scripts\python.exe", "$root\.venv\Scripts\python.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $py) { $py = "python" }
Push-Location $root
try {
    & $py -m link.usb devices
    if ($LASTEXITCODE -eq 2) {
        Write-Host "Instale o adb (Google Platform Tools):  winget install Google.PlatformTools"
        exit 2
    }
    Write-Host ""
    Write-Host "No celular: Configurações > Sobre o telefone > Informações do software > toque 7x em 'Número de compilação'."
    Write-Host "Depois: Opções do desenvolvedor > Depuração USB, e aceite 'Permitir depuração USB' ao conectar o cabo."
    Write-Host "Inicie o JARVIS com o Link:  `$env:JARVIS_LINK = 'usb'; .\start.bat"
} finally { Pop-Location }
