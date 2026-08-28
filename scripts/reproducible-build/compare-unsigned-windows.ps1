#Requires -Version 5.1
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..")
Set-Location $repoRoot

$sourceDateEpoch = if ($env:SOURCE_DATE_EPOCH) { $env:SOURCE_DATE_EPOCH } else { "946684800" }
$env:SOURCE_DATE_EPOCH = $sourceDateEpoch
$env:TZ = "UTC"

$targetA = if ($env:BG_DESTROYER_REPRO_TARGET_A) { $env:BG_DESTROYER_REPRO_TARGET_A } else { Join-Path $env:TEMP "bg-destroyer-repro-a" }
$targetB = if ($env:BG_DESTROYER_REPRO_TARGET_B) { $env:BG_DESTROYER_REPRO_TARGET_B } else { Join-Path $env:TEMP "bg-destroyer-repro-b" }

Write-Host "Building unsigned release binary twice with SOURCE_DATE_EPOCH=$sourceDateEpoch"
$env:CARGO_TARGET_DIR = $targetA
cargo build --release -p bg-destroyer-desktop --locked -q
$env:CARGO_TARGET_DIR = $targetB
cargo build --release -p bg-destroyer-desktop --locked -q

$binaryA = Join-Path $targetA "release/bg-destroyer-desktop.exe"
$binaryB = Join-Path $targetB "release/bg-destroyer-desktop.exe"
$hashA = (Get-FileHash -Algorithm SHA256 -LiteralPath $binaryA).Hash.ToLowerInvariant()
$hashB = (Get-FileHash -Algorithm SHA256 -LiteralPath $binaryB).Hash.ToLowerInvariant()
$byteIdentical = $hashA -eq $hashB

$reportDir = Join-Path $repoRoot "dist/reproducible-build"
New-Item -ItemType Directory -Force -Path $reportDir | Out-Null
$reportPath = Join-Path $reportDir "windows-x64-unsigned-binary.json"
@{
    schemaVersion = 1
    target = "windows-x64"
    artifact = "bg-destroyer-desktop release executable"
    sourceDateEpoch = [int64]$sourceDateEpoch
    buildA = @{
        cargoTargetDir = $targetA
        sha256 = $hashA
    }
    buildB = @{
        cargoTargetDir = $targetB
        sha256 = $hashB
    }
    byteIdentical = $byteIdentical
} | ConvertTo-Json -Depth 4 | Set-Content -Encoding utf8 -LiteralPath $reportPath

if (-not $byteIdentical) {
    Write-Error "unsigned release binaries differ:`n  A $hashA`n  B $hashB"
}
Write-Host "unsigned release binaries are byte-identical: $hashA"
Write-Host "wrote $reportPath"
