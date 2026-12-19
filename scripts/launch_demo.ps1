param(
    [ValidateSet("act", "guide")]
    [string]$Mode = "act",
    [ValidateSet("vad", "ptt", "muted")]
    [string]$Mic = "vad",
    [switch]$NoTts,
    [switch]$SmokeTest
)

$ErrorActionPreference = "Stop"
$PluginRoot = Split-Path -Parent $PSScriptRoot
$env:PYTHONUTF8 = "1"
$env:SKYDIVE_PLUGIN_ROOT = $PluginRoot
$env:PYTHONPATH = Join-Path $PluginRoot "src"

$VenvPython = Join-Path $PluginRoot ".venv\Scripts\python.exe"
$Py = if (Test-Path $VenvPython) { $VenvPython } else { "python" }

$ArgsList = @("-m", "workbuddy_skydive.demo_harness", "--mode", $Mode, "--mic", $Mic)
if ($NoTts) { $ArgsList += "--no-tts" }
if ($SmokeTest) { $ArgsList += "--smoke-test" }

& $Py @ArgsList
exit $LASTEXITCODE
