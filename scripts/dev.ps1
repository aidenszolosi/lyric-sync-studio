$ErrorActionPreference = 'Stop'
$repository = Split-Path $PSScriptRoot -Parent
if (-not $env:LYRICSYNC_PYTHON) {
    $env:LYRICSYNC_PYTHON = Join-Path $repository '.venv/Scripts/python.exe'
}
if (-not (Test-Path -LiteralPath $env:LYRICSYNC_PYTHON -PathType Leaf)) {
    throw 'Run scripts/bootstrap.ps1 before starting the desktop.'
}
Push-Location -LiteralPath (Join-Path $repository 'apps/desktop')
try {
    if (-not (Test-Path -LiteralPath './node_modules/.bin/tauri.cmd')) {
        npm ci
        if ($LASTEXITCODE) { throw "npm ci exited $LASTEXITCODE" }
    }
    npm run tauri -- dev
    if ($LASTEXITCODE) { throw "Tauri exited $LASTEXITCODE" }
} finally {
    Pop-Location
}
