function Set-GoldenSmokeEnv {
    $repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..\..")
    $materializer = Join-Path $repoRoot "scripts\packaged-smoke\materialize-golden-fixtures.py"
    $cacheRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("bg-golden-smoke-" + [guid]::NewGuid().ToString())
    New-Item -ItemType Directory -Path $cacheRoot | Out-Null
    $env:BG_DESTROYER_GOLDEN_SMOKE_CACHE = $cacheRoot

    $uvLock = Join-Path $repoRoot "tools\model-export\uv.lock"
    $venvPython = Join-Path $repoRoot "tools\model-export\.venv\Scripts\python.exe"
    if (Test-Path -LiteralPath $venvPython) {
        $output = & $venvPython $materializer --cache-root $cacheRoot --json
    }
    elseif ((Get-Command uv -ErrorAction SilentlyContinue) -and (Test-Path -LiteralPath $uvLock)) {
        $output = uv run --directory (Join-Path $repoRoot "tools\model-export") --frozen python $materializer --cache-root $cacheRoot --json
    }
    else {
        $output = python $materializer --cache-root $cacheRoot --json
    }
    if ($LASTEXITCODE -ne 0) {
        throw "golden smoke fixture materialization failed"
    }

    $paths = $output | ConvertFrom-Json
    $env:BG_DESTROYER_SMOKE_PORTRAIT_INPUT = $paths.portrait
    $env:BG_DESTROYER_SMOKE_LANDSCAPE_INPUT = $paths.landscape
}
