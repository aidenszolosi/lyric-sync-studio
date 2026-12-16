param(
    [string] $RuntimeDir = (Join-Path $env:LOCALAPPDATA 'com.lyricsync.studio/runtime'),
    [switch] $InstallModel,
    [switch] $InstallTagSupport
)
$ErrorActionPreference = 'Stop'
$uv = Join-Path $PSScriptRoot 'setup-tools/uv.exe'
if (-not (Test-Path -LiteralPath $uv -PathType Leaf)) {
    $uv = (Get-Command uv -ErrorAction Stop).Source
}
$source = Join-Path $PSScriptRoot 'runtime-source'
if (-not (Test-Path -LiteralPath (Join-Path $source 'pyproject.toml'))) {
    throw 'The installed runtime source files were not found. Run setup-runtime.ps1 from the LyricSync Studio installation folder.'
}
New-Item -ItemType Directory -Force -Path $RuntimeDir | Out-Null
foreach ($file in @('pyproject.toml','uv.lock','.python-version')) {
    Copy-Item -LiteralPath (Join-Path $source $file) -Destination $RuntimeDir -Force
}
foreach ($directory in @('engine','packages','integrations')) {
    Copy-Item -LiteralPath (Join-Path $source $directory) -Destination $RuntimeDir -Recurse -Force
}
Push-Location -LiteralPath $RuntimeDir
try {
    $setup = @('sync','--locked','--no-dev')
    if ($InstallTagSupport) { $setup += @('--extra','tags') }
    & $uv @setup
    if ($LASTEXITCODE) { throw "Runtime setup exited $LASTEXITCODE" }
    & $uv run --no-sync lyricsync doctor
    if ($LASTEXITCODE) { throw "Doctor exited $LASTEXITCODE" }
    if ($InstallModel) {
        & $uv run --no-sync lyricsync model-install
        if ($LASTEXITCODE) { throw "Model setup exited $LASTEXITCODE" }
    }
} finally {
    Pop-Location
}
