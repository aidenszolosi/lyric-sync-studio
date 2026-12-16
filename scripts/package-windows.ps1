param(
    [switch] $DebugBuild,
    [string] $ArtifactDir,
    [string] $ScratchDir = [IO.Path]::GetTempPath()
)
$ErrorActionPreference = 'Stop'
$repository = Split-Path $PSScriptRoot -Parent
$scratch = (Resolve-Path -LiteralPath $ScratchDir).Path
$uvArchive = Join-Path $scratch 'uv-0.5.2-windows-x64.zip'
$uvChecksum = '0E97899B5C800DA39730D3A612D8359AD2F346BDEA540F973FA6C6AD17129A17'
if (-not (Test-Path -LiteralPath $uvArchive) -or (Get-FileHash -LiteralPath $uvArchive).Hash -ne $uvChecksum) {
    $download = Join-Path $scratch ("uv-download-" + [Guid]::NewGuid() + ".zip")
    try {
        Invoke-WebRequest -Uri 'https://github.com/astral-sh/uv/releases/download/0.5.2/uv-x86_64-pc-windows-msvc.zip' -OutFile $download
        if ((Get-FileHash -LiteralPath $download).Hash -ne $uvChecksum) { throw 'Unexpected uv archive checksum.' }
        Move-Item -LiteralPath $download -Destination $uvArchive -Force
    } finally {
        if (Test-Path -LiteralPath $download) { Remove-Item -LiteralPath $download }
    }
}
$uvStage = Join-Path $scratch ("lyricsync-uv-" + [Guid]::NewGuid())
Expand-Archive -LiteralPath $uvArchive -DestinationPath $uvStage
$resources = @{}
$resources[(Join-Path $uvStage 'uv.exe')] = 'setup-tools/uv.exe'
$resources[(Join-Path $repository 'docs/licenses/uv-MIT.txt')] = 'setup-tools/uv-MIT.txt'
$resources[(Join-Path $repository 'docs/licenses/uv-APACHE.txt')] = 'setup-tools/uv-APACHE.txt'
$resources[(Join-Path $repository 'scripts/setup-runtime.ps1')] = 'setup-runtime.ps1'
$resources[(Join-Path $repository 'docs/NOTICES.md')] = 'NOTICES.md'
foreach ($file in @('pyproject.toml','uv.lock','.python-version')) {
    $resources[(Join-Path $repository $file)] = "runtime-source/$file"
}
foreach ($directory in @('engine','packages','integrations')) {
    Get-ChildItem -LiteralPath (Join-Path $repository $directory) -Recurse -File | Where-Object {
        $_.Extension -in @('.py','.json')
    } | ForEach-Object {
        $relative = $_.FullName.Substring($repository.Length + 1).Replace('\','/')
        $resources[$_.FullName] = "runtime-source/$relative"
    }
}
$profile = if ($DebugBuild) { 'debug' } else { 'release' }
$configPath = Join-Path (Resolve-Path -LiteralPath $ScratchDir).Path ("lyricsync-bundle-" + [Guid]::NewGuid() + ".json")
[IO.File]::WriteAllText($configPath, (@{
    bundle = @{
        active = $true
        targets = @('nsis')
        resources = $resources
        windows = @{ nsis = @{ installMode = 'currentUser' } }
    }
} | ConvertTo-Json -Depth 12))
Push-Location -LiteralPath (Join-Path $repository 'apps/desktop')
try {
    npm ci --no-fund --no-audit
    if ($LASTEXITCODE) { throw "npm ci exited $LASTEXITCODE" }
    $buildArgs = @('run','tauri','--','build','--ci','--no-sign','--config',$configPath)
    if ($DebugBuild) { $buildArgs += '--debug' }
    & npm @buildArgs -- --locked
    if ($LASTEXITCODE) { throw "Windows packaging exited $LASTEXITCODE" }
    if ($ArtifactDir) {
        $destination = New-Item -Path $ArtifactDir -ItemType Directory -Force
        $version = (Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot '../apps/desktop/src-tauri/tauri.conf.json') | ConvertFrom-Json).version
        $bundles = @(Get-ChildItem -LiteralPath (Join-Path $repository "target/$profile/bundle/nsis") -Filter "*_${version}_x64-setup.exe" -File)
        if ($bundles.Count -ne 1) { throw 'Expected exactly one NSIS installer for the selected profile.' }
        Copy-Item -LiteralPath $bundles[0].FullName -Destination $destination.FullName -ErrorAction Stop
    }
} finally {
    Pop-Location
    Remove-Item -LiteralPath $configPath -ErrorAction SilentlyContinue
}
