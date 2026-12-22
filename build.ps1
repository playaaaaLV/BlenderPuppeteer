# Builds dist\blender_puppeteer-<version>.zip, the file to install in Blender.
param([string]$Blender = 'C:\Program Files\Blender\blender.exe')
$ErrorActionPreference = 'Stop'
# Built outside the project: a sync program there can lock files while they are written.
$work = Join-Path ([IO.Path]::GetTempPath()) "blender_puppeteer-$PID"
$source = Join-Path $work 'source'
New-Item -ItemType Directory -Force $work | Out-Null
try {
    Copy-Item -Recurse (Join-Path $PSScriptRoot 'blender_puppeteer') $source
    Copy-Item (Join-Path $PSScriptRoot 'LICENSE') $source
    & $Blender --factory-startup --command extension build --source-dir $source --output-dir $work
    if ($LASTEXITCODE) { throw 'Blender could not build the extension' }
    $dist = Join-Path $PSScriptRoot 'dist'
    New-Item -ItemType Directory -Force $dist | Out-Null
    Copy-Item -Force (Join-Path $work '*.zip') $dist
    Get-ChildItem $dist -Filter *.zip | ForEach-Object FullName
} finally {
    Remove-Item -Recurse -Force $work
}
