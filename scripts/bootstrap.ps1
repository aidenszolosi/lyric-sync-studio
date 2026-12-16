$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath (Split-Path $PSScriptRoot -Parent)
try {
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        throw 'Install uv (https://docs.astral.sh/uv/) and add it to PATH.'
    }
    uv sync --locked
    if ($LASTEXITCODE) { throw "uv sync --locked exited $LASTEXITCODE" }
} finally {
    Pop-Location
}
