#Requires -Version 5.1
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("online", "offline")]
    [string]$InstallerMode,

    [Parameter(Mandatory = $true)]
    [string]$InstallerPath,

    [switch]$DisconnectNetworkBeforeInstall
)

function Assert-FileExists([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) {
        throw "installer not found: $Path"
    }
}

function Get-InstallerHash([string]$Path) {
    return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLowerInvariant()
}

function Test-StartupNetwork {
    $processName = "BG Destroyer 9000"
    if ($InstallerMode -eq "offline") {
        $processName = "BG Destroyer 9000 (Offline WebView2)"
    }
    $deadline = (Get-Date).AddSeconds(20)
    while ((Get-Date) -lt $deadline) {
        $proc = Get-Process -Name $processName -ErrorAction SilentlyContinue
        if ($proc) {
            $connections = Get-NetTCPConnection -OwningProcess $proc.Id -ErrorAction SilentlyContinue
            if ($connections) {
                throw "unexpected startup TCP connections for $processName"
            }
            return
        }
        Start-Sleep -Milliseconds 250
    }
    throw "application process did not start: $processName"
}

Assert-FileExists $InstallerPath
Write-Host "installer mode: $InstallerMode"
Write-Host "installer sha256: $(Get-InstallerHash $InstallerPath)"

if ($DisconnectNetworkBeforeInstall -and $InstallerMode -eq "online") {
    throw "online bootstrapper installers require network during install when WebView2 is absent"
}

if ($DisconnectNetworkBeforeInstall) {
    Write-Host "disconnect network adapters before running this script on a clean VM"
}

Write-Host "launching installer: $InstallerPath"
Start-Process -FilePath $InstallerPath -Wait

Test-StartupNetwork
Write-Host "windows webview2 policy smoke passed for $InstallerMode installer"
