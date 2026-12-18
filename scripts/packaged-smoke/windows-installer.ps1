#Requires -Version 5.1
param(
    [Parameter(Mandatory = $true)]
    [string]$BinaryPath,

    [switch]$SkipStartupNetworkCheck
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

. (Join-Path $PSScriptRoot "lib/startup-network.ps1")
. (Join-Path $PSScriptRoot "lib/GoldenSmokeEnv.ps1")

if (-not (Test-Path -LiteralPath $BinaryPath)) {
    throw "binary not found: $BinaryPath"
}

if (-not $SkipStartupNetworkCheck) {
    Write-Host "Phase 1: startup without network"
    Assert-StartupNetworkBinary -BinaryPath $BinaryPath
}

if (-not $env:BG_DESTROYER_TEST_MODEL) {
    Write-Host "BG_DESTROYER_TEST_MODEL is not set; the smoke will download the manifest model"
}

Write-Host "Phase 2: packaged smoke with model verification and batch cancellation"
Set-GoldenSmokeEnv
$stdoutFile = Join-Path ([System.IO.Path]::GetTempPath()) ("bg-smoke-stdout-" + [guid]::NewGuid().ToString() + ".json")
$stderrFile = Join-Path ([System.IO.Path]::GetTempPath()) ("bg-smoke-stderr-" + [guid]::NewGuid().ToString() + ".log")
try {
    Write-Host "Running packaged smoke: $BinaryPath"
    $proc = Start-Process -FilePath $BinaryPath `
        -ArgumentList "--packaged-smoke" `
        -Wait `
        -PassThru `
        -NoNewWindow `
        -RedirectStandardOutput $stdoutFile `
        -RedirectStandardError $stderrFile
    $stderrText = if (Test-Path -LiteralPath $stderrFile) { Get-Content -Raw -LiteralPath $stderrFile } else { "" }
    $stdoutText = if (Test-Path -LiteralPath $stdoutFile) { Get-Content -Raw -LiteralPath $stdoutFile } else { "" }
    if ($stderrText) {
        Write-Host $stderrText
    }
    if ($proc.ExitCode -ne 0) {
        throw "packaged smoke exited with code $($proc.ExitCode)"
    }
    $trimmed = if ($null -ne $stdoutText) { $stdoutText.Trim() } else { "" }
    Write-Host $trimmed
    Assert-PackagedSmokeReport -Json $trimmed
}
finally {
    foreach ($tempPath in @($stdoutFile, $stderrFile, $env:BG_DESTROYER_GOLDEN_SMOKE_CACHE)) {
        if ($tempPath -and (Test-Path -LiteralPath $tempPath)) {
            Remove-Item -LiteralPath $tempPath -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}
Write-Host "Windows packaged smoke passed"
