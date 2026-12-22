param(
    [int]$Duration = 20,
    [int]$Concurrency = 60,
    [int]$Bots = 6,
    [string]$Target = "http://127.0.0.1:8080",
    [string]$AttackerIP = ""
)
$LabRoot = Split-Path -Parent $PSScriptRoot
$PyExe = "$LabRoot\.venv\Scripts\python.exe"
$env:PYTHONPATH = $LabRoot
$pyArgs = @("-m", "scripts.attack_s1_http_flood", "--target", $Target, "--duration", $Duration, "--concurrency", $Concurrency, "--bots", $Bots)
if ($Bots -eq 1 -and -not [string]::IsNullOrWhiteSpace($AttackerIP)) {
    $pyArgs += @("--ip", $AttackerIP)
}
& $PyExe @pyArgs
