# Ponte para as sessões globais de mídia do Windows (GSMTC, API oficial WinRT
# Windows.Media.Control). Lê comandos no stdin, um por linha, e responde uma linha JSON:
#   get | cover | toggle | play | pause | next | prev | quit
# Usado por link/media.py. Não lê nada além do que o Windows já mostra no painel de mídia.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskOp = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$type) {
    $t = $asTaskOp.MakeGenericMethod($type).Invoke($null, @($op))
    if (-not $t.Wait(3000)) { throw 'timeout' }
    $t.Result
}
$asStream = [System.IO.WindowsRuntimeStreamExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsStreamForRead' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IInputStream' }
$null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
$mgrType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]
$propsType = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties]
$mgr = Await ($mgrType::RequestAsync()) $mgrType

function Get-State {
    $s = $mgr.GetCurrentSession()
    if ($null -eq $s) { return @{ ok = $true; session = $null } }
    $p = Await ($s.TryGetMediaPropertiesAsync()) $propsType
    $t = $s.GetTimelineProperties()
    $i = $s.GetPlaybackInfo()
    $c = $i.Controls
    return @{
        ok = $true
        session = @{
            app = $s.SourceAppUserModelId
            title = $p.Title; artist = $p.Artist; album = $p.AlbumTitle
            status = "$($i.PlaybackStatus)"
            position_s = [math]::Round($t.Position.TotalSeconds, 1)
            duration_s = [math]::Round(($t.EndTime - $t.StartTime).TotalSeconds, 1)
            updated = $t.LastUpdatedTime.ToUnixTimeMilliseconds()
            can = @{ play = $c.IsPlayEnabled; pause = $c.IsPauseEnabled; next = $c.IsNextEnabled; prev = $c.IsPreviousEnabled }
        }
        sessions = @($mgr.GetSessions() | ForEach-Object { $_.SourceAppUserModelId })
    }
}

# Capa da faixa atual (a miniatura que o Windows mostra), em base64. Nada é gravado em disco.
function Get-Cover {
    $s = $mgr.GetCurrentSession()
    if ($null -eq $s) { return @{ ok = $false; error = 'nenhuma sessão de mídia' } }
    $p = Await ($s.TryGetMediaPropertiesAsync()) $propsType
    if ($null -eq $p.Thumbnail) { return @{ ok = $true; data = $null; title = $p.Title; artist = $p.Artist; album = $p.AlbumTitle } }
    $st = Await ($p.Thumbnail.OpenReadAsync()) ([Windows.Storage.Streams.IRandomAccessStreamWithContentType, Windows.Storage.Streams, ContentType = WindowsRuntime])
    # o objeto WinRT chega sem tipo ao PowerShell: a conversão para Stream é feita por reflexão
    $in = $asStream.Invoke($null, @($st))
    $mem = New-Object System.IO.MemoryStream
    try {
        $in.CopyTo($mem)
        if ($mem.Length -gt 2MB) { return @{ ok = $false; error = 'capa grande demais' } }
        return @{ ok = $true; data = [Convert]::ToBase64String($mem.ToArray()); title = $p.Title; artist = $p.Artist; album = $p.AlbumTitle }
    } finally { $in.Dispose(); $mem.Dispose() }
}

function Invoke-Control([string]$cmd) {
    $s = $mgr.GetCurrentSession()
    if ($null -eq $s) { return @{ ok = $false; error = 'nenhuma sessão de mídia' } }
    $op = switch ($cmd) {
        'toggle' { $s.TryTogglePlayPauseAsync() }
        'play'   { $s.TryPlayAsync() }
        'pause'  { $s.TryPauseAsync() }
        'next'   { $s.TrySkipNextAsync() }
        'prev'   { $s.TrySkipPreviousAsync() }
    }
    return @{ ok = [bool](Await $op ([bool])) }
}

[Console]::Out.WriteLine('{"ready":true}')
while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line -or $line -eq 'quit') { break }
    try {
        $out = if ($line -eq 'get') { Get-State } elseif ($line -eq 'cover') { Get-Cover } elseif ($line -in 'toggle', 'play', 'pause', 'next', 'prev') { Invoke-Control $line } else { @{ ok = $false; error = 'comando desconhecido' } }
    } catch { $out = @{ ok = $false; error = "$($_.Exception.Message)" } }
    [Console]::Out.WriteLine(($out | ConvertTo-Json -Compress -Depth 4))
}
