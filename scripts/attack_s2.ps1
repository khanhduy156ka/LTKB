param(
    [int]$Duration = 22,
    [int]$Bots = 45,
    [double]$RpsPerBot = 3.0,
    [string]$Target = "http://127.0.0.1:8080"
)
$LabRoot = Split-Path -Parent $PSScriptRoot
$PyExe = "$LabRoot\.venv\Scripts\python.exe"
$env:PYTHONPATH = $LabRoot
& $PyExe -m scripts.attack_s2_low_rate_distributed --target $Target --duration $Duration --bots $Bots --rps-per-bot $RpsPerBot
