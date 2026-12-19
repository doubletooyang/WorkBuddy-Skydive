$PluginRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $PluginRoot ".venv\Scripts\python.exe"
$CleanupScript = Join-Path $PluginRoot "scripts\session_cleanup.py"
if (Test-Path $VenvPython) {
    & $VenvPython $CleanupScript 2>$null
} else {
    & python $CleanupScript 2>$null
}
exit 0
