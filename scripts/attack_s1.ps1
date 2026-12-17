param(
    [int]$Duration = 20,
    [int]$Concurrency = 60,
    [string]$Target = "http://127.0.0.1:8080",
    [string]$AttackerIP = "10.0.66.66"
)
$LabRoot = Split-Path -Parent $PSScriptRoot
$PyExe = "$LabRoot\.venv\Scripts\python.exe"
$env:PYTHONPATH = $LabRoot
& $PyExe -m scripts.attack_s1_http_flood --target $Target --duration $Duration --concurrency $Concurrency --ip $AttackerIP
