param([switch]$OpenBrowser)
$ErrorActionPreference = 'Stop'
$runtimeDirectory = Join-Path $PSScriptRoot '.local-runtime'
$serverFile = Join-Path $PSScriptRoot 'tools/server.cjs'
$localUrl = 'http://localhost:8765/'
$probeUrl = 'http://127.0.0.1:8765/api/health'
if (-not (Test-Path -LiteralPath $serverFile)) { throw 'Otklik server files are missing.' }
$listener = Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue
if ($listener) {
    try { $health = Invoke-RestMethod -Uri $probeUrl -TimeoutSec 3 } catch { throw 'Port 8765 is occupied by another application. Stop the previous local server before starting Otklik.' }
    if ($health.app -ne 'otklik') { throw 'Port 8765 is occupied by another application.' }
    Write-Output "Otklik is already running: $localUrl"
} else {
    $nodeCommand = (Get-Command node -ErrorAction Stop).Source
    [IO.Directory]::CreateDirectory($runtimeDirectory) | Out-Null
    $serverProcess = Start-Process -FilePath $nodeCommand -ArgumentList @(('"' + $serverFile + '"')) -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $runtimeDirectory 'server.out.log') -RedirectStandardError (Join-Path $runtimeDirectory 'server.err.log') -PassThru
    $ready = $false
    for ($attempt = 0; $attempt -lt 40; $attempt++) {
        try { $health = Invoke-RestMethod -Uri $probeUrl -TimeoutSec 1; if ($health.app -eq 'otklik') { $ready = $true; break } } catch { Start-Sleep -Milliseconds 150 }
        $serverProcess.Refresh()
        if ($serverProcess.HasExited) { break }
    }
    if (-not $ready) { throw "Local server failed to start. See $runtimeDirectory" }
    $serverProcess.Id | Set-Content -LiteralPath (Join-Path $runtimeDirectory 'server.pid')
    Write-Output "Otklik is running: $localUrl (PID $($serverProcess.Id))"
}
if ($OpenBrowser) { Start-Process $localUrl }
