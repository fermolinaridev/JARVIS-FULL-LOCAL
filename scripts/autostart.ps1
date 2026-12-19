# Liga ou desliga o inicio do JARVIS Core junto com o Windows (so para o seu usuario).
# Cria/apaga um atalho na pasta Inicializar. Sem administrador, sem servico e sem tarefa agendada.
# Uso: .\scripts\autostart.ps1 on | off | status
param([ValidateSet("on", "off", "status")][string]$Acao = "status")
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$link = Join-Path ([Environment]::GetFolderPath("Startup")) "JARVIS Core.lnk"
if ($Acao -eq "on") {
    $s = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
    $s.TargetPath = Join-Path $root "start.bat"
    $s.Arguments = "--background"
    $s.WorkingDirectory = $root
    $s.WindowStyle = 7
    $s.Description = "JARVIS em segundo plano (scripts\autostart.ps1 off desfaz)"
    $s.Save()
} elseif ($Acao -eq "off" -and (Test-Path -LiteralPath $link)) {
    Remove-Item -LiteralPath $link
}
if (Test-Path -LiteralPath $link) { "Inicio com o Windows: LIGADO ($link)" } else { "Inicio com o Windows: desligado" }
