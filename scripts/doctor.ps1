$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath (Split-Path $PSScriptRoot -Parent)
try {
    uv run --no-sync lyricsync doctor @args
    if ($LASTEXITCODE) { throw "lyricsync doctor exited $LASTEXITCODE" }
} finally {
    Pop-Location
}
