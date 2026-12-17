$LabRoot = Split-Path -Parent $PSScriptRoot
$LogsDir = "$LabRoot\logs"

foreach ($name in @("proxy", "origin")) {
    $pidFile = "$LogsDir\$name.pid"
    if (Test-Path $pidFile) {
        $rawPid = Get-Content $pidFile -Raw -ErrorAction SilentlyContinue
        $procId = if ($rawPid) { $rawPid.Trim() } else { "" }
        if ($procId -match "^\d+$") {
            $p = Get-Process -Id ([int]$procId) -ErrorAction SilentlyContinue
            if ($p) {
                & taskkill /PID $procId /T /F 2>$null | Out-Null
                Write-Host "[STOP] Da dung $name (PID $procId va tien trinh con)" -ForegroundColor Yellow
            }
        }
        Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
    }
}
