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
Write-Host "Running packaged smoke: $BinaryPath"
$output = & $BinaryPath --packaged-smoke
if ($LASTEXITCODE -ne 0) {
    throw "packaged smoke exited with code $LASTEXITCODE"
}
Assert-PackagedSmokeReport -Json (($output | Out-String).Trim())
Write-Host "Windows packaged smoke passed"
