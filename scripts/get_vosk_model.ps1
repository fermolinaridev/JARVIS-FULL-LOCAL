# Baixa o modelo Vosk PT-BR (32,5 MB, Apache 2.0) usado pelo app Android para a palavra de
# ativação e a voz sem internet. Fica fora do Git. Rode antes de compilar o APK.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$dest = Join-Path $root 'android\app\src\main\assets\vosk-pt'
if (Test-Path (Join-Path $dest 'final.mdl')) { Write-Host "Modelo ja instalado em $dest"; exit 0 }
$sha = '6E1CE909032E1AFA7A88E68A3D628ECAFFF302BDF195BEFAB308826C395E93B7'
$tmp = Join-Path $env:TEMP ('vosk-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $tmp | Out-Null
try {
    $zip = Join-Path $tmp 'm.zip'
    [Net.ServicePointManager]::SecurityProtocol = 'Tls12'
    $ProgressPreference = 'SilentlyContinue'
    Invoke-WebRequest 'https://alphacephei.com/vosk/models/vosk-model-small-pt-0.3.zip' -OutFile $zip -UseBasicParsing
    if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $sha) { throw 'SHA-256 nao confere; nada foi instalado.' }
    Expand-Archive $zip $tmp
    New-Item -ItemType Directory -Force $dest | Out-Null
    Copy-Item (Join-Path $tmp 'vosk-model-small-pt-0.3\*') $dest -Recurse -Force
    Write-Host "Modelo instalado em $dest"
} finally { Remove-Item $tmp -Recurse -Force }
