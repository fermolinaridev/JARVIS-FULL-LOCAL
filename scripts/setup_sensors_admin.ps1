# JARVIS - libera os sensores que exigem administrador (FPS e temperatura da CPU).
#
# O que faz, com UMA confirmacao de administrador (UAC):
#   1. Adiciona a conta atual ao grupo "Usuarios do log de desempenho"
#      (SID S-1-5-32-559). E o que permite ao PresentMon capturar FPS via ETW
#      sem rodar o JARVIS como administrador. Vale depois de sair e entrar na conta.
#   2. Abre o LibreHardwareMonitor (tools\lhm) como administrador. Ele pode
#      oferecer instalar o driver PawnIO: a decisao e sua.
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
    if (Get-Process -Name 'LibreHardwareMonitor' -ErrorAction SilentlyContinue) {
        Write-Host '[ok] LibreHardwareMonitor ja esta aberto.' -ForegroundColor Green
    } else {
        Start-Process -FilePath $lhm -WorkingDirectory (Split-Path $lhm)
        Write-Host '[ok] LibreHardwareMonitor aberto (fica na bandeja, perto do relogio).' -ForegroundColor Green
    }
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
