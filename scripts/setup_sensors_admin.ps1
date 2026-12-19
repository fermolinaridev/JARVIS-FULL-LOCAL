# JARVIS - libera os sensores que exigem administrador (FPS e temperatura da CPU).
#
# O que faz, com UMA confirmacao de administrador (UAC):
#   1. Adiciona a conta atual ao grupo "Usuarios do log de desempenho"
#      (SID S-1-5-32-559). E o que permite ao PresentMon capturar FPS via ETW
#      sem rodar o JARVIS como administrador. Vale depois de sair e entrar na conta.
#   2. Abre o LibreHardwareMonitor (tools\lhm) como administrador. Ele pode
#      oferecer instalar o driver PawnIO: a decisao e sua.
#      Antes de abrir, liga a senha do servidor web dele (nova a cada execucao):
#      sem senha, qualquer pagina aberta no navegador poderia mandar comandos as
#      ventoinhas. Se o LHM de tools\lhm ja estiver aberto, ele e reiniciado.
#
# Nao altera firewall, servicos, BIOS nem inicializacao automatica.
# Para desfazer o item 1 (PowerShell como administrador):
#   Remove-LocalGroupMember -SID S-1-5-32-559 -Member "<DOMINIO\usuario>"
param([string]$Member)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$lhm = Join-Path $root 'tools\lhm\LibreHardwareMonitor.exe'

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
$isAdmin = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

if (-not $isAdmin) {
    # Guarda quem pediu antes de elevar e pede o UAC uma unica vez.
    $who = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $argList = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"", '-Member', "`"$who`"")
    Start-Process -FilePath 'powershell.exe' -ArgumentList $argList -Verb RunAs
    exit 0
}

if (-not $Member) { $Member = [Security.Principal.WindowsIdentity]::GetCurrent().Name }

Write-Host ''
Write-Host '=== JARVIS: liberar sensores ===' -ForegroundColor Cyan
Write-Host ''

# 1. Grupo Performance Log Users
$group = Get-LocalGroup -SID 'S-1-5-32-559'
$already = Get-LocalGroupMember -SID 'S-1-5-32-559' -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -ieq $Member }
if ($already) {
    Write-Host "[ok] $Member ja esta em '$($group.Name)'." -ForegroundColor Green
    $needRelogin = $false
} else {
    Add-LocalGroupMember -SID 'S-1-5-32-559' -Member $Member
    Write-Host "[ok] $Member adicionado a '$($group.Name)'." -ForegroundColor Green
    $needRelogin = $true
}

# 2. LibreHardwareMonitor como administrador
if (Test-Path $lhm) {
    $running = Get-Process -Name 'LibreHardwareMonitor' -ErrorAction SilentlyContinue | Where-Object { $_.Path -ieq $lhm }
    if ($running) {
        $running | Stop-Process -Force
        $running | Wait-Process -Timeout 10
    }
    $cfg = Join-Path (Split-Path $lhm) 'LibreHardwareMonitor.config'
    $xml = New-Object System.Xml.XmlDocument
    $xml.Load($cfg)
    $settings = $xml.SelectSingleNode('/configuration/appSettings')
    $bytes = New-Object byte[] 24
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $values = @{
        authenticationEnabled  = 'true'
        authenticationUserName = 'jarvis'
        authenticationPassword = -join ($bytes | ForEach-Object { $_.ToString('x2') })
    }
    foreach ($k in $values.Keys) {
        $node = $settings.SelectSingleNode("add[@key='$k']")
        if (-not $node) {
            $node = $xml.CreateElement('add')
            $node.SetAttribute('key', $k)
            [void]$settings.AppendChild($node)
        }
        $node.SetAttribute('value', $values[$k])
    }
    $xml.Save($cfg)
    Start-Process -FilePath $lhm -WorkingDirectory (Split-Path $lhm)
    Write-Host '[ok] LibreHardwareMonitor aberto com senha (fica na bandeja, perto do relogio).' -ForegroundColor Green
    Write-Host '     Se ele pedir para instalar o driver PawnIO, a escolha e sua.'
    Write-Host '     Se o Windows perguntar sobre o firewall, clique em Cancelar: o JARVIS le so pelo proprio PC.'
} else {
    Write-Host "[!] Nao achei $lhm" -ForegroundColor Yellow
}

Write-Host ''
if ($needRelogin) {
    Write-Host 'Falta um passo: SAIA da conta do Windows e entre de novo para o FPS funcionar.' -ForegroundColor Yellow
}
Write-Host 'Depois reinicie o JARVIS pelo start.bat.'
Write-Host ''
Read-Host 'Pressione Enter para fechar'
