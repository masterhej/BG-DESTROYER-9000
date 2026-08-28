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

Write-Host "Installing MSI package: $InstallerPath"
$install = Start-Process -FilePath "msiexec.exe" -ArgumentList @("/i", $InstallerPath, "/quiet", "/norestart") -Wait -PassThru
if ($install.ExitCode -ne 0) {
    throw "msiexec install exited with code $($install.ExitCode)"
}

$binary = Find-InstalledDesktopBinary
if (-not $binary) {
    throw "installed package did not provide bg-destroyer-desktop.exe"
}

$productCode = Find-InstalledMsiProductCode -BinaryPath $binary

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
    if ($productCode) {
        Write-Host "Removing installed package via msiexec /x $productCode"
        $remove = Start-Process -FilePath "msiexec.exe" -ArgumentList @("/x", $productCode, "/quiet", "/norestart") -Wait -PassThru
        if ($remove.ExitCode -ne 0) {
            throw "msiexec uninstall exited with code $($remove.ExitCode)"
        }
    }
    else {
        $uninstaller = Find-InstalledUninstaller -BinaryPath $binary
        if ($uninstaller) {
            Write-Host "Removing installed package via $uninstaller"
            $remove = Start-Process -FilePath $uninstaller -ArgumentList "/S" -Wait -PassThru
            if ($remove.ExitCode -ne 0) {
                throw "uninstaller exited with code $($remove.ExitCode)"
            }
        }
        else {
            Write-Warning "could not locate MSI product code or uninstaller for $binary"
        }
    }
}

Write-Host "Windows MSI packaged smoke passed"
