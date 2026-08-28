#Requires -Version 5.1
param(
    [Parameter(Mandatory = $true)]
    [string]$InstallerPath,

    [switch]$SkipStartupNetworkCheck
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

. (Join-Path $PSScriptRoot "lib/startup-network.ps1")

if (-not (Test-Path -LiteralPath $InstallerPath)) {
    throw "installer not found: $InstallerPath"
}

Write-Host "Installing NSIS package: $InstallerPath"
$install = Start-Process -FilePath $InstallerPath -ArgumentList "/S" -Wait -PassThru
if ($install.ExitCode -ne 0) {
    throw "installer exited with code $($install.ExitCode)"
}

$binary = Find-InstalledDesktopBinary
if (-not $binary) {
    throw "installed package did not provide bg-destroyer-desktop.exe"
}

try {
    $installerArgs = @{
        BinaryPath = $binary
    }
    if ($SkipStartupNetworkCheck) {
        $installerArgs.SkipStartupNetworkCheck = $true
    }
    & (Join-Path $PSScriptRoot "windows-installer.ps1") @installerArgs
}
finally {
    $uninstaller = Find-InstalledUninstaller -BinaryPath $binary
    if ($uninstaller) {
        Write-Host "Removing installed package via $uninstaller"
        $remove = Start-Process -FilePath $uninstaller -ArgumentList "/S" -Wait -PassThru
        if ($remove.ExitCode -ne 0) {
            throw "uninstaller exited with code $($remove.ExitCode)"
        }
    }
    else {
        Write-Warning "could not locate uninstaller for $binary"
    }
}

Write-Host "Windows NSIS packaged smoke passed"
