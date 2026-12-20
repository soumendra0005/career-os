#requires -Version 7.0
# Only the process launched here and its descendants are managed.
param(
    [ValidateRange(1,65535)][int]$Port = 18535,
    [ValidateRange(0,3600)][int]$SettleSeconds = 5,
    [ValidateRange(1,3600)][int]$StartupTimeoutSeconds = 60
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$workspace = Join-Path $root "local/lifecycle-$([guid]::NewGuid())"
New-Item -ItemType Directory -Path $workspace | Out-Null
"Diagnostics: $workspace"
$previous = $env:CAREER_OS_ROOT
$server = $null
$url = "http://127.0.0.1:$Port"
$handler = [Net.Http.HttpClientHandler]::new()
$handler.UseProxy = $false
$handler.AllowAutoRedirect = $false
$client = [Net.Http.HttpClient]::new($handler)
$failure = $null
$shutdownError = $null
$phase = 'launch'

function Assert-CareerServerRunning {
    if ($server.HasExited) {
        throw "Server exited before shutdown during $phase (code $($server.ExitCode)). See server.err."
    }
}

function Wait-CareerReadiness {
    $last = 'No HTTP response'
    $deadline = $StartupTimeoutSeconds * 1000
    while ($clock.ElapsedMilliseconds -lt $deadline) {
        Assert-CareerServerRunning
        $remaining = $deadline - $clock.ElapsedMilliseconds
        if ($remaining -le 0) { break }
        $cancel = [Threading.CancellationTokenSource]::new([int][Math]::Min(2000L, $remaining))
        try {
            $body = $client.GetStringAsync("$url/_stcore/health", $cancel.Token).GetAwaiter().GetResult()
            if ($body.Trim() -eq 'ok' -and $clock.ElapsedMilliseconds -le $deadline) {
                Assert-CareerServerRunning
                return $clock.Elapsed.TotalSeconds
            }
            $last = 'Unexpected or late health response'
        } catch {
            $cause = $_.Exception.GetBaseException()
            if ($cause -isnot [Net.Http.HttpRequestException] -and
                $cause -isnot [Net.Sockets.SocketException] -and
                $cause -isnot [OperationCanceledException] -and
                $cause -isnot [TimeoutException] -and $cause -isnot [IO.IOException]) { throw }
            $last = $cause.Message
        } finally {
            $cancel.Dispose()
        }
        Assert-CareerServerRunning
        $remaining = $deadline - $clock.ElapsedMilliseconds
        if ($remaining -gt 0) { Start-Sleep -Milliseconds ([Math]::Min(300L, $remaining)) }
    }
    Assert-CareerServerRunning
    throw "Readiness deadline of $StartupTimeoutSeconds seconds expired at $url. Last probe: $last"
}

function Get-CareerServerTree {
    Assert-CareerServerRunning
    $tree = @($server)
    $children = Get-CimInstance Win32_Process -Property ProcessId,ParentProcessId,CreationDate |
        Group-Object ParentProcessId -AsHashTable -AsString
    for ($i = 0; $i -lt $tree.Count; $i++) {
        $parent = $tree[$i]
        foreach ($child in $children[[string]$parent.Id]) {
            if ($child.CreationDate -lt $parent.StartTime -or $child.ProcessId -in $tree.Id) { continue }
            $process = Get-Process -Id $child.ProcessId
            if ($process.Parent.Id -eq $parent.Id) { $tree += $process }
        }
    }
    foreach ($process in $tree) {
        $process.Refresh()
        if ($process.HasExited) { throw 'Process tree changed during sampling.' }
        [pscustomobject]@{
            Id = $process.Id
            Identity = "$($process.Id)/$($process.StartTime.Ticks)"
            CpuSeconds = $process.TotalProcessorTime.TotalSeconds
            Working = $process.WorkingSet64
            Private = $process.PrivateMemorySize64
        }
    }
}

function Get-CareerUsage($before, $after, [double]$elapsed) {
    if (Compare-Object @($before.Identity) @($after.Identity)) {
        throw 'Process tree changed between samples. CPU measurement is unavailable.'
    }
    $cpu = ($after | Measure-Object CpuSeconds -Sum).Sum - ($before | Measure-Object CpuSeconds -Sum).Sum
    if ($cpu -lt 0 -or $elapsed -le 0) { throw 'Invalid CPU sample.' }
    [pscustomobject]@{
        Processes = $after.Count
        WorkingSetMiB = ($after | Measure-Object Working -Sum).Sum / 1MB
        PrivateMiB = ($after | Measure-Object Private -Sum).Sum / 1MB
        SampleSeconds = $elapsed
        CpuPercentOfMachine = 100 * $cpu / $elapsed / [Environment]::ProcessorCount
        DatabaseCreated = Test-Path "$workspace/local/data/career_os.db"
    }
}

try {
    $ports = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties()
    if ($Port -in $ports.GetActiveTcpListeners().Port) { throw "Port $Port is already occupied." }
    $env:CAREER_OS_ROOT = $workspace
    $arguments = @('scripts/lifecycle_server.py','run','src/career_os/app.py',
        '--server.headless=true','--server.address=127.0.0.1',"--server.port=$Port")
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $server = Start-Process -FilePath (Join-Path $root '.venv/Scripts/python.exe') -ArgumentList $arguments -WorkingDirectory $root -WindowStyle Hidden -PassThru -RedirectStandardOutput "$workspace/server.out" -RedirectStandardError "$workspace/server.err"
    $env:CAREER_OS_ROOT = $previous
    $phase = 'readiness'
    $seconds = Wait-CareerReadiness
    New-Item -ItemType File -Path "$workspace/ready" | Out-Null
    $phase = 'listener verification'
    $ids = (Get-CareerServerTree).Id
    $listeners = @(Get-NetTCPConnection -LocalPort $Port -State Listen)
    if ($listeners.Count -ne 1 -or $listeners[0].LocalAddress -ne '127.0.0.1' -or
        $listeners[0].OwningProcess -notin $ids) { throw 'Could not verify owned loopback listener.' }
    $phase = 'HTTP refresh'
    1..2 | ForEach-Object {
        Assert-CareerServerRunning
        $response = Invoke-WebRequest $url -NoProxy -TimeoutSec 5 -MaximumRedirection 0
        if ($response.StatusCode -ne 200) { throw 'Expected HTTP 200.' }
        "GET / returned $($response.StatusCode)"
    }
    "Ready after $seconds seconds at $url. Open and refresh within $SettleSeconds seconds for a browser session."
    $phase = 'settling'
    if ($server.WaitForExit($SettleSeconds * 1000)) { Assert-CareerServerRunning }
    $phase = 'idle measurement'
    $initial = @(Get-CareerServerTree)
    $interval = [Diagnostics.Stopwatch]::StartNew()
    if ($server.WaitForExit(5000)) { Assert-CareerServerRunning }
    $tree = @(Get-CareerServerTree)
    $interval.Stop()
    Get-CareerUsage $initial $tree $interval.Elapsed.TotalSeconds
    Assert-CareerServerRunning
} catch {
    $failure = "Measurement failed during $phase. $($_.Exception.Message)"
    if ($server -and $server.HasExited) {
        $failure = "Premature server exit during $phase (code $($server.ExitCode)). $($_.Exception.Message)"
    }
} finally {
    $env:CAREER_OS_ROOT = $previous
    $client.Dispose()
    if ($server) {
        try {
            if (-not $server.HasExited) {
                try {
                    New-Item -ItemType File -Path "$workspace/stop" | Out-Null
                    [void]$server.WaitForExit(8000)
                } finally {
                    if (-not $server.HasExited) {
                        $server.Kill($true)
                        if (-not $server.WaitForExit(5000)) { throw 'Server tree did not exit.' }
                        $shutdownError = 'Forced stop of launched server tree after shutdown request.'
                    }
                }
            } elseif (-not $failure) { $failure = 'Server exited before shutdown was requested.' }
            "Server exit code $($server.ExitCode)"
            if (-not $shutdownError -and ($server.ExitCode -ne 0 -or $Port -in $ports.GetActiveTcpListeners().Port)) {
                $shutdownError = 'Clean exit and port release could not be confirmed.'
            }
        } catch {
            $shutdownError = "Cleanup failed. $($_.Exception.Message)"
        } finally {
            $server.Dispose()
            if ($failure -or $shutdownError) {
                Get-Content "$workspace/server.out","$workspace/server.err" -Tail 18 -ErrorAction Continue
            }
        }
    }
}
if ($failure) { throw "$failure $shutdownError Logs: $workspace" }
if ($shutdownError) { throw "$shutdownError Logs: $workspace" }
'Server exited cleanly and released its port.'
