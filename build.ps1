# Builds dist\blender_puppeteer-<version>.zip, the file to install in Blender.
param([string]$Blender = 'C:\Program Files\Blender\blender.exe')
$ErrorActionPreference = 'Stop'
$dist = Join-Path $PSScriptRoot 'dist'
$source = Join-Path $dist 'blender_puppeteer'
if (Test-Path $source) { Remove-Item -Recurse -Force $source }
New-Item -ItemType Directory -Force $dist | Out-Null
Copy-Item -Recurse (Join-Path $PSScriptRoot 'blender_puppeteer') $source
Copy-Item (Join-Path $PSScriptRoot 'LICENSE') $source
& $Blender --factory-startup --command extension build --source-dir $source --output-dir $dist
$result = $LASTEXITCODE
Remove-Item -Recurse -Force $source
exit $result
