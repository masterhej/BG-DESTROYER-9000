# Shared startup-network assertions for packaged smoke scripts.

function Assert-StartupNetworkBinary {
    param(
        [Parameter(Mandatory = $true)]
        [string]$BinaryPath,

        [int]$TimeoutSeconds = 8
    )

    $proc = Start-Process -FilePath $BinaryPath -PassThru
    try {
        $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
        while ((Get-Date) -lt $deadline) {
            if ($proc.HasExited) {
                break
            }
            $connections = Get-NetTCPConnection -OwningProcess $proc.Id -ErrorAction SilentlyContinue
            if ($connections) {
                throw "unexpected startup TCP connections for pid $($proc.Id)"
            }
            Start-Sleep -Milliseconds 250
        }
    }
    finally {
        if (-not $proc.HasExited) {
            Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        }
    }
}

function Assert-PackagedSmokeReport {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Json
    )

    $report = $Json | ConvertFrom-Json
    $required = @(
        "schemaVersion",
        "portraitOutput",
        "landscapeOutput",
        "modelVerified",
        "cancellationConfirmed"
    )
    foreach ($field in $required) {
        if (-not ($report.PSObject.Properties.Name -contains $field)) {
            throw "missing report field: $field"
        }
    }
    if (-not $report.modelVerified) {
        throw "model was not verified"
    }
    if (-not $report.cancellationConfirmed) {
        throw "inference cancellation was not confirmed"
    }
    if ($null -ne $report.portraitFixtureId) {
        if ($report.portraitFixtureId -ne "orientation-2") {
            throw "unexpected portraitFixtureId: $($report.portraitFixtureId)"
        }
        if ($report.landscapeFixtureId -ne "orientation-3") {
            throw "unexpected landscapeFixtureId: $($report.landscapeFixtureId)"
        }
    }
    Write-Host "packaged smoke report accepted"
}

function Find-InstalledDesktopBinary {
  param(
    [string[]]$SearchRoots = @(
      (Join-Path $env:LOCALAPPDATA "BG Destroyer 9000"),
      (Join-Path $env:LOCALAPPDATA "BG Destroyer 9000 (Offline WebView2)"),
      (Join-Path $env:LOCALAPPDATA "Programs"),
      (Join-Path ${env:ProgramFiles} "BG Destroyer 9000"),
      (Join-Path ${env:ProgramFiles} "BG Destroyer 9000 (Offline WebView2)"),
      (Join-Path ${env:ProgramFiles(x86)} "BG Destroyer 9000")
    )
  )

  foreach ($root in $SearchRoots) {
    if (-not (Test-Path -LiteralPath $root)) {
      continue
    }
    $match = Get-ChildItem -LiteralPath $root -Recurse -Filter "bg-destroyer-desktop.exe" -ErrorAction SilentlyContinue |
      Select-Object -First 1
    if ($match) {
      return $match.FullName
    }
  }
  return $null
}

function Find-InstalledUninstaller {
  param(
    [Parameter(Mandatory = $true)]
    [string]$BinaryPath
  )

  $installDir = Split-Path -Parent $BinaryPath
  foreach ($name in @("uninstall.exe", "Uninstall.exe")) {
    $candidate = Join-Path $installDir $name
    if (Test-Path -LiteralPath $candidate) {
      return $candidate
    }
  }
  return $null
}

function Find-InstalledMsiProductCode {
  param(
    [Parameter(Mandatory = $true)]
    [string]$BinaryPath
  )

  $installDir = (Resolve-Path -LiteralPath (Split-Path -Parent $BinaryPath)).Path.ToLowerInvariant()
  $searchRoots = @(
    "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*",
    "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*",
    "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*"
  )

  foreach ($root in $searchRoots) {
    $entries = Get-ItemProperty $root -ErrorAction SilentlyContinue
    foreach ($entry in $entries) {
      $location = $entry.InstallLocation
      if (-not $location) {
        continue
      }
      $normalized = (Resolve-Path -LiteralPath $location -ErrorAction SilentlyContinue).Path.ToLowerInvariant()
      if ($normalized -eq $installDir -and $entry.PSChildName -match '^\{[0-9A-Fa-f-]+\}$') {
        return $entry.PSChildName
      }
    }
  }
  return $null
}
