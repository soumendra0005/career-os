#requires -Version 7.0
# Run one isolated UI suite with an external deadline, including pytest startup.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$temp = "local/ui-$([guid]::NewGuid())"
$python = Join-Path $root '.venv/Scripts/python.exe'
$arguments = @('-m','pytest','-m','ui','tests/test_app_smoke.py','-v','-s',
    '--tb=short','-p','no:cacheprovider','-o','faulthandler_timeout=18',"--basetemp=$temp")
$log = Join-Path $root $temp
New-Item -ItemType Directory -Path (Split-Path $log) -Force | Out-Null
$process = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $root -WindowStyle Hidden -PassThru -RedirectStandardOutput "$log.out" -RedirectStandardError "$log.err"
try {
    if (-not $process.WaitForExit(30000)) {
        throw 'AppTest exceeded the 30 second process limit.'
    }
    if ($process.ExitCode -ne 0) { throw "UI pytest failed ($($process.ExitCode))." }
} finally {
    if (-not $process.HasExited) {
        $process.Kill($true)
        $process.WaitForExit()
    }
    $process.Dispose()
    Get-Content "$log.out", "$log.err"
}
