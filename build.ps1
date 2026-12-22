# Builds dist\blender_puppeteer-<version>.zip, the file to install in Blender.
param([string]$Blender = 'C:\Program Files\Blender\blender.exe')
$ErrorActionPreference = 'Stop'
$dist = Join-Path $PSScriptRoot 'dist'
New-Item -ItemType Directory -Force $dist | Out-Null
# Staged outside the project: a sync program may lock new folders there.
$source = Join-Path ([IO.Path]::GetTempPath()) "blender_puppeteer-$PID"
Copy-Item -Recurse (Join-Path $PSScriptRoot 'blender_puppeteer') $source
try {
    Copy-Item (Join-Path $PSScriptRoot 'LICENSE') $source
    & $Blender --factory-startup --command extension build --source-dir $source --output-dir $dist
    $result = $LASTEXITCODE
} finally {
    Remove-Item -Recurse -Force $source
}
exit $result
