$ErrorActionPreference = "Stop"
$PluginRoot = Split-Path -Parent $PSScriptRoot
$env:PYTHONUTF8 = "1"
$env:SKYDIVE_PLUGIN_ROOT = $PluginRoot
$SrcDir = Join-Path $PluginRoot "src"
if ($env:PYTHONPATH) {
    $env:PYTHONPATH = "$SrcDir;$($env:PYTHONPATH)"
} else {
    $env:PYTHONPATH = $SrcDir
}

$VenvPython = Join-Path $PluginRoot ".venv\Scripts\python.exe"
if (Test-Path $VenvPython) {
    & $VenvPython -m workbuddy_skydive.mcp_server
    exit $LASTEXITCODE
}

$UvExe = Get-Command uv -ErrorAction SilentlyContinue
if ($UvExe) {
    & $UvExe.Source run --project $PluginRoot python -m workbuddy_skydive.mcp_server
    exit $LASTEXITCODE
}

& python -m workbuddy_skydive.mcp_server
exit $LASTEXITCODE
